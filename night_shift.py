import asyncio
import json
import os
import re
import traceback
import uuid
from datetime import datetime, timezone, timedelta

import aiofiles
from quart import jsonify, request, websocket

from config import (
    NIGHT_SHIFT_FILE, GEMINI_API_KEYS, REPORT_TIMEOUT_SECS,
)
from gemini import _generate_with_gemini
from scrapers import fetch_live_data_full
from utils import rand_headers, clean_html, safe_get, safe_post
import limits
import plus as plus_mod

# ============================================================
# GECE GÖREVİ SİSTEMİ (Night Shift Autonomous Agent)
# ============================================================
NS_TZ = timezone(timedelta(hours=3))  # Türkiye saati — mevcut backend ile uyumlu
# ws -> user_id (None = eski istemciler için tüm görevleri alır)
NS_WS_CLIENTS: dict = {}
NS_AGENT_TICK_SECS = 15
NS_MAX_ITERATIONS = 3          # evaluate → yeniden araştırma döngüsü sınırı
NS_TASK_TTL_HOURS = 7 * 24     # geçmiş görevler 7 gün sonra temizlenir
NS_MAX_FAILURES = 3            # üst üste hata sonrası görev FAILED olur
NS_TASKS: dict = {}
NS_SESSION = None
_NS_SAVE_LOCK = asyncio.Lock()


def ns_set_session(sess):
    global NS_SESSION
    NS_SESSION = sess


def ns_now() -> datetime:
    return datetime.now(NS_TZ)


def ns_iso(dt: datetime | None) -> str:
    return dt.isoformat(timespec="seconds") if dt else ""


def ns_new_id() -> str:
    return "NS-" + str(uuid.uuid4())[:8].upper()


def ns_parse_dt(text: str) -> datetime | None:
    """'2026-08-17T07:00:00' veya '+0300' offset'li ISO tarihini parse et."""
    if not text:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            dt = datetime.strptime(text.strip(), fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=NS_TZ)
            return dt.astimezone(NS_TZ)
        except Exception:
            continue
    try:
        return datetime.fromisoformat(text).astimezone(NS_TZ)
    except Exception:
        return None


def ns_active_count(user_id: str) -> int:
    """Kullanıcının devam eden (PENDING/RUNNING/WAITING) görev sayısı."""
    if not user_id:
        return 0
    return sum(
        1 for t in NS_TASKS.values()
        if t.get("userId") == user_id and t.get("status") in ("PENDING", "RUNNING", "WAITING")
    )


def ns_new_task(user_id: str, parsed: dict) -> dict:
    now = ns_now()
    task = {
        "id": ns_new_id(),
        "userId": user_id,
        "title": parsed.get("title") or "Gece Görevi",
        "description": parsed.get("description") or "",
        "researchTopics": [t for t in parsed.get("research_topics", []) if str(t).strip()] or [],
        "webResources": [r for r in parsed.get("web_resources", []) if str(r).strip()] or [],
        "outputType": parsed.get("output_type") or "rapor",
        "reportFormat": parsed.get("report_format") or "pdf",
        "plan": parsed.get("_plan") or "free",
        "status": "PENDING",
        "progress": 0,
        "currentStep": "waiting",
        "steps": [],
        "researchResults": [],
        "errors": [],
        "actions": [],
        "files": [],
        "failures": 0,
        "createdAt": ns_iso(now),
        "startedAt": ns_iso(parsed.get("_start_dt") or now),
        "dueTime": ns_iso(parsed.get("_due_dt")),
        "startedRealAt": "",
        "completedAt": "",
        "cancelledAt": "",
        "reportText": "",
        "reportReady": False,
        "iteration": 0,
    }
    task["steps"] = [
        {"name": "analysis",     "label": "Görev analizi",            "status": "pending"},
        {"name": "plan",         "label": "Araştırma planı",          "status": "pending"},
        {"name": "research",     "label": "Web araştırması",          "status": "pending"},
        {"name": "evaluate",     "label": "Bulguların değerlendirilmesi", "status": "pending"},
        {"name": "combine",      "label": "Sonuçların birleştirilmesi",   "status": "pending"},
        {"name": "report",       "label": "Rapor oluşturma",          "status": "pending"},
        {"name": "finalize",     "label": "Görevin tamamlanması",     "status": "pending"},
    ]
    return task


# ── Zaman ifadesi ayrıştırma (regex fallback) ──────────────────
_TIME_RE_KEYS = [
    (r"(?i)sabah\s*(saat\s*)?(\d{1,2})(?:\.(\d{2})|:(\d{2}))?", "morning"),
    (r"(?i)yarın\s*(saat\s*)?(\d{1,2})(?:\.(\d{2})|:(\d{2}))?", "tomorrow"),
    (r"(?i)saat\s*(\d{1,2})(?:\.(\d{2})|:(\d{2}))", "today"),
    (r"(?i)(\d{1,2})\s*saat\s*sonra", "in_hours"),
    (r"(?i)(\d{1,2})\s*dakika\s*sonra", "in_minutes"),
]


def ns_fallback_time(text: str) -> datetime | None:
    now = ns_now()
    for pat, kind in _TIME_RE_KEYS:
        m = re.search(pat, text)
        if not m:
            continue
        try:
            if kind == "morning":
                h = int(m.group(2)); mm = int(m.group(3) or m.group(4) or 0)
                dt = now.replace(hour=h, minute=mm, second=0, microsecond=0)
                return dt + timedelta(days=1) if dt <= now else dt
            if kind == "tomorrow":
                h = int(m.group(2)); mm = int(m.group(3) or m.group(4) or 0)
                return (now + timedelta(days=1)).replace(hour=h, minute=mm, second=0, microsecond=0)
            if kind == "today":
                h = int(m.group(1)); mm = int(m.group(2) or m.group(3) or 0)
                dt = now.replace(hour=h, minute=mm, second=0, microsecond=0)
                return dt + timedelta(days=1) if dt <= now else dt
            if kind == "in_hours":
                return now + timedelta(hours=int(m.group(1)))
            if kind == "in_minutes":
                return now + timedelta(minutes=int(m.group(1)))
        except Exception:
            continue
    return None


# ── Görev isteği algılama ──────────────────────────────────────
_NS_TIME_HINT_RE = re.compile(
    r"(sabah|yarın|saat\s*\d{1,2}|saatlerinde|\d{1,2}\s*saat\s*sonra|"
    r"\d{1,2}\s*dakika\s*sonra|\d{1,2}(?:\.\d{2}|:\d{2}))", re.IGNORECASE)
_NS_RESEARCH_HINT_RE = re.compile(
    r"(araştır|araştırma|incele|analiz\s*et|topla|karşılaştır|öğren|hazırla|rapor|bul|keşfet)", re.IGNORECASE)


def ns_detect_request(message: str) -> bool:
    m = (message or "").lower()
    if "gece görevi" in m or "gece görevi oluştur" in m:
        return True
    if any(w in m for w in ["uyurken", "gece boyunca", "uyanınca", "sabaha kadar"]):
        return True
    return bool(_NS_TIME_HINT_RE.search(m) and _NS_RESEARCH_HINT_RE.search(m))


def ns_detect_cancel(message: str) -> bool:
    m = (message or "").lower()
    if ("iptal et" in m or "durdur" in m or "vazgeç" in m) and ("gece görevi" in m or "görev" in m):
        return True
    return False


# ── Gemini ile yapılandırılmış görev ayrıştırma ────────────────
def _ns_parse_sys() -> str:
    """Bugünün tarihini dinamik olarak içeren ayrıştırıcı prompt'u."""
    now = ns_now()
    return f"""Sen bir görev ayrıştırıcısısın. Kullanıcının doğal dildeki isteğini yapılandırılmış JSON'a çevirirsin.
SADECE geçerli JSON döndür, başka hiçbir şey yazma. Şema:
{{
 "title": "kısa görev başlığı",
 "description": "görevin tam açıklaması",
 "research_topics": ["araştırılacak konular"],
 "web_resources": ["önerilen web kaynakları (github, pub.dev, haber siteleri vb.)"],
 "start_time": "ISO tarihi YYYY-MM-DDTHH:MM:SS veya boş",
 "due_time": "ISO tarihi YYYY-MM-DDTHH:MM:SS (teslim zamanı) — mutlaka doldur",
 "output_type": "rapor",
 "report_format": "pdf"
}}
Zaman hesaplamasını kendin yap: 'sabah 07:00' → bugün saat 07:00 (geçtiyse yarın), 'yarın 09:30' → yarın, '3 saat sonra' → şimdi +3 saat, 'saat 06:45' → bugün 06:45 (geçtiyse yarın).
Şu anki tarih/saat: {now.strftime('%Y-%m-%d %H:%M')} (Türkiye saati)."""


async def ns_parse_request(message: str, sess) -> dict | None:
    if not GEMINI_API_KEYS:
        return None
    sys_prompt = _ns_parse_sys()
    try:
        payload = {
            "contents": [{"role": "user", "parts": [{"text": message[:1200]}]}],
            "systemInstruction": {"parts": [{"text": sys_prompt}]},
            "generationConfig": {"temperature": 0.1, "maxOutputTokens": 600,
                                 "responseMimeType": "application/json"},
        }
        text = await _generate_with_gemini(sess, payload, sys_prompt, message, "")
        text = (text or "").strip()
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end == -1:
            return None
        parsed = json.loads(text[start:end + 1])
        if not isinstance(parsed, dict) or not parsed.get("description"):
            return None
        parsed.setdefault("title", parsed.get("description", "Gece Görevi")[:60])
        parsed.setdefault("research_topics", [])
        parsed.setdefault("web_resources", [])
        parsed.setdefault("output_type", "rapor")
        parsed.setdefault("report_format", "pdf")
        return parsed
    except Exception as e:
        print(f"[NS] Parse hatası: {e}")
        return None


def ns_fallback_parse(message: str) -> dict:
    topics = []
    for kw in ["flutter", "github", "paket", "paketler", "rakip uygulama", "rakip", "uygulama",
               "haber", "yapay zeka", "ai", "pazar", "teknoloji", "güncelleme"]:
        if kw in message.lower():
            topics.append(message.lower().strip()[:90])
            break
    if not topics:
        topics = [message.strip()[:90]]
    due = ns_fallback_time(message) or ns_now() + timedelta(hours=6)
    return {
        "title": "Gece Görevi",
        "description": message.strip(),
        "research_topics": topics,
        "web_resources": [],
        "output_type": "rapor",
        "report_format": "pdf",
        "_due_dt": due,
    }


async def ns_create_from_message(user_id: str, message: str, sess,
                                 is_plus: bool = False) -> dict | None:
    try:
        parsed = await ns_parse_request(message, sess)
        if not parsed:
            parsed = ns_fallback_parse(message)
        parsed["_due_dt"] = ns_parse_dt(parsed.get("due_time")) or ns_fallback_time(message) \
                            or ns_now() + timedelta(hours=6)
        parsed["_start_dt"] = ns_parse_dt(parsed.get("start_time")) or ns_now()
        parsed["_plan"] = "plus" if is_plus else "free"
        task = ns_new_task(user_id, parsed)
        NS_TASKS[task["id"]] = task
        await ns_save()
        await ns_broadcast("task_created", task)
        return task
    except Exception as e:
        print(f"[NS] Oluşturma hatası: {e}")
        return None


async def ns_cancel_latest(user_id: str) -> dict | None:
    tasks = list(NS_TASKS.values())
    active = [t for t in tasks if t["userId"] == user_id and t["status"] in ("PENDING", "RUNNING", "WAITING")]
    if not active:
        return None
    active.sort(key=lambda t: t.get("createdAt", ""), reverse=True)
    task = active[0]
    task["status"] = "CANCELLED"
    task["cancelledAt"] = ns_iso(ns_now())
    task["actions"].append("Görev kullanıcı tarafından iptal edildi.")
    await ns_save()
    await ns_broadcast("task_cancelled", task)
    return task


# ── Veri kalıcılığı ────────────────────────────────────────────
async def ns_load():
    global NS_TASKS
    if os.path.exists(NIGHT_SHIFT_FILE):
        try:
            async with aiofiles.open(NIGHT_SHIFT_FILE, 'r', encoding='utf-8') as f:
                content = await f.read()
            if content:
                loaded = json.loads(content)
                if isinstance(loaded, dict):
                    NS_TASKS = loaded
                    print(f"[NS] {len(NS_TASKS)} gece görevi yüklendi.")
                    return
        except Exception as e:
            print(f"[NS] Yükleme hatası: {e}")
    NS_TASKS = {}


async def ns_save():
    async with _NS_SAVE_LOCK:
        try:
            tmp = NIGHT_SHIFT_FILE + ".tmp"
            async with aiofiles.open(tmp, 'w', encoding='utf-8') as f:
                await f.write(json.dumps(NS_TASKS, ensure_ascii=False, indent=2, default=str))
            os.replace(tmp, NIGHT_SHIFT_FILE)
        except Exception as e:
            print(f"[NS] Kayıt hatası: {e}")


def ns_cleanup_old_tasks() -> int:
    """TTL'i dolmuş bitmiş görevleri temizler (bellek/dosya şişmesini önler)."""
    cutoff = ns_now() - timedelta(hours=NS_TASK_TTL_HOURS)
    removed = 0
    for tid, t in list(NS_TASKS.items()):
        if t.get("status") in ("PENDING", "RUNNING", "WAITING"):
            continue
        ts = ns_parse_dt(t.get("completedAt") or t.get("cancelledAt") or t.get("createdAt"))
        if ts and ts < cutoff:
            NS_TASKS.pop(tid, None)
            removed += 1
    return removed


# ── WS yayını ──────────────────────────────────────────────────
async def ns_broadcast(event_type: str, task: dict):
    if not NS_WS_CLIENTS:
        return
    try:
        payload = json.dumps({"type": event_type, "task": task}, ensure_ascii=False, default=str)
        task_user = task.get("userId")
        dead = []
        for ws, uid in list(NS_WS_CLIENTS.items()):
            # Abone olan istemciler yalnızca kendi görevlerini alır.
            # user_id'siz (eski istemci) bağlantılar geriye dönük tümünü alır.
            if uid and task_user and uid != task_user:
                continue
            try:
                await ws.send(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            NS_WS_CLIENTS.pop(ws, None)
    except Exception as e:
        print(f"[NS] WS yayın hatası: {e}")


def ns_update_step(task: dict, name: str, status: str):
    for s in task["steps"]:
        if s["name"] == name:
            s["status"] = status
            return


def ns_set_progress(task: dict, pct: int):
    task["progress"] = max(0, min(100, int(pct)))


async def ns_persist(task: dict, event_type: str = "task_update"):
    await ns_save()
    await ns_broadcast(event_type, task)


# ── Web araştırması (URL'li, mevcut scraper altyapısıyla) ──────
async def ns_research_query(query: str, sess) -> list[dict]:
    results: list[dict] = []
    seen = set()

    def add(r: dict):
        k = (r.get("url") or r.get("title") or "")[:80]
        if k and k not in seen:
            seen.add(k)
            results.append(r)

    # DDG HTML (link + başlık + özet)
    try:
        hdr = rand_headers()
        hdr["Accept-Encoding"] = "gzip, deflate"  # brotli desteklenmezse hata olmasın
        status, html = await safe_post(sess, "https://html.duckduckgo.com/html/",
                                       data={"q": query, "kl": "tr-tr"}, headers=hdr, timeout=14)
        if status == 200 and html:
            links = re.findall(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html, re.DOTALL)
            snips = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', html, re.DOTALL)
            for i, (href, title) in enumerate(links[:8]):
                t = clean_html(title)
                if not t:
                    continue
                add({"url": href, "title": t,
                     "snippet": clean_html(snips[i]) if i < len(snips) else "",
                     "date": "", "src": "duckduckgo"})
    except Exception as e:
        print(f"[NS] DDG hatası: {e}")
    # Bing (link + başlık + özet)
    try:
        bing_hdr = rand_headers({"Referer": "https://www.bing.com/"})
        bing_hdr["Accept-Encoding"] = "gzip, deflate"
        status, html = await safe_get(sess, "https://www.bing.com/search",
            params={"q": query, "setlang": "tr", "cc": "TR", "mkt": "tr-TR", "count": "8"},
            headers=bing_hdr, timeout=14)
        if status == 200 and html:
            blocks = re.findall(r'<li[^>]*class="b_algo"[^>]*>(.*?)</li>', html, re.DOTALL)
            for block in blocks[:6]:
                a = re.search(r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.DOTALL)
                p = re.search(r'<p[^>]*>(.*?)</p>', block, re.DOTALL)
                if a:
                    href, title = a.group(1), clean_html(a.group(2))
                    if title:
                        add({"url": href, "title": title,
                             "snippet": clean_html(p.group(1)) if p else "",
                             "date": "", "src": "bing"})
    except Exception as e:
        print(f"[NS] Bing hatası: {e}")
    # Google News RSS (tarih dahil)
    try:
        url = f"https://news.google.com/rss/search?q={query.replace(' ', '+')}&hl=tr&gl=TR&ceid=TR:tr"
        status, xml = await safe_get(sess, url, timeout=10)
        if status == 200 and xml:
            items = re.findall(r'<item>(.*?)</item>', xml, re.DOTALL)
            for item in items[:5]:
                title_m = re.search(r'<title>(.*?)</title>', item)
                date_m  = re.search(r'<pubDate>(.*?)</pubDate>', item)
                link_m  = re.search(r'<link>(.*?)</link>', item)
                if title_m and clean_html(title_m.group(1)):
                    add({"url": link_m.group(1).strip() if link_m else "",
                         "title": clean_html(title_m.group(1)),
                         "snippet": "",
                         "date": date_m.group(1).strip()[:16] if date_m else "",
                         "src": "google_news"})
    except Exception as e:
        print(f"[NS] GNews hatası: {e}")
    return results[:10]


async def ns_summarize_topic(task: dict, topic: str, sources: list[dict], sess) -> str:
    if not sources or not GEMINI_API_KEYS:
        return ""
    blobs = []
    for s in sources[:5]:
        part = s.get("title", "")
        if s.get("snippet"):
            part += " — " + s["snippet"]
        if part:
            blobs.append(part[:400])
    if not blobs:
        return ""
    sys = "Sen araştırma asistanısın. Verilen kaynak özetlerinden, konu için net bir Türkçe özet üret. Kaynak adı ve tarih varsa belirt. 3-6 cümle."
    user = f"KONU: {topic}\n\nKAYNAKLAR:\n" + "\n".join(f"- {b}" for b in blobs)
    payload = {
        "contents": [{"role": "user", "parts": [{"text": user[:6000]}]}],
        "systemInstruction": {"parts": [{"text": sys}]},
        "generationConfig": {"temperature": 0.3, "maxOutputTokens": 700},
    }
    try:
        return (await _generate_with_gemini(sess, payload, sys, topic, "")) or ""
    except Exception as e:
        print(f"[NS] Özet hatası: {e}")
        return ""


# ── AGENT DÖNGÜSÜ (PLAN → EXECUTE → OBSERVE → EVALUATE → NEXT) ──
async def ns_step_analyze(task: dict, sess) -> None:
    if not GEMINI_API_KEYS:
        task["researchTopics"] = task["researchTopics"] or [task["description"][:120]]
        return
    sys = """Sen bir görev planlayıcısısın. Verilen görev için araştırma konularını netleştir.
SADECE JSON döndür: {"topics": ["konu1", "konu2", ...]} — 2-6 konu, kısa ve spesifik olsun."""
    user = f"GÖREV: {task['title']}\nAÇIKLAMA: {task['description']}"
    payload = {
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "systemInstruction": {"parts": [{"text": sys}]},
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 400, "responseMimeType": "application/json"},
    }
    try:
        text = await _generate_with_gemini(sess, payload, sys, user, "")
        start, end = (text or "").find("{"), (text or "").rfind("}")
        if start != -1 and end != -1:
            data = json.loads(text[start:end + 1])
            topics = [t for t in data.get("topics", []) if str(t).strip()]
            if topics:
                task["researchTopics"] = topics[:8]
    except Exception as e:
        print(f"[NS] Analiz hatası: {e}")


async def ns_step_research(task: dict, sess) -> bool:
    """Bir sonraki araştırılmamış konuyu işler. Tümü bittiğinde False döner."""
    done = {r.get("topic") for r in task.get("researchResults", [])}
    remaining = [t for t in task["researchTopics"] if t not in done]
    if not remaining:
        return False
    topic = remaining[0]
    task["currentStep"] = f"research:{topic[:40]}"
    task["actions"].append(f"⏳ Araştırılıyor: {topic}")
    query = topic[:200]
    sources = await ns_research_query(query, sess)
    if not sources and len(task.get("errors", [])) < 3:
        try:
            summary = await fetch_live_data_full(query, sess)
            if summary:
                sources = [{"url": "", "title": topic, "snippet": summary[:300], "date": "", "src": "fallback"}]
        except Exception:
            pass
    entry = {"topic": topic, "query": query, "sources": sources,
             "summary": "", "researchedAt": ns_iso(ns_now())}
    if sources:
        entry["summary"] = await ns_summarize_topic(task, topic, sources, sess)
        task["actions"].append(f"✓ Araştırma tamamlandı: {topic} ({len(sources)} kaynak)")
    else:
        entry["summary"] = ""
        task["errors"].append({"step": "research", "message": f"'{topic}' için kaynak bulunamadı.", "at": ns_iso(ns_now())})
        task["actions"].append(f"⚠ Kaynak bulunamadı: {topic} — atlandı")
    task["researchResults"].append(entry)
    total = max(len(task["researchTopics"]), 1)
    done_count = len([r for r in task["researchResults"] if r.get("sources")])
    ns_set_progress(task, 15 + int(55 * min(done_count + 1, total) / total))
    await ns_persist(task)
    return True


async def ns_step_evaluate(task: dict, sess) -> bool:
    """Eksik araştırma var mı? Varsa ek sorgular döndürür."""
    if not GEMINI_API_KEYS or task["iteration"] >= NS_MAX_ITERATIONS:
        task["iteration"] += 1
        return False
    missing = [r for r in task["researchResults"] if not r.get("sources")]
    if missing:
        for r in missing:
            task["researchTopics"].append(f"{r['topic']} güncel bilgi")
        task["iteration"] += 1
        task["actions"].append("⚠ Eksik araştırmalar tespit edildi, yeniden deneniyor.")
        await ns_persist(task)
        return True
    sys = """Sen bir kalite değerlendiricisisin. Verilen araştırma özetlerinde önemli boşluk var mı?
SADECE JSON döndür: {"complete": true/false, "extra_topics": ["varsa ek konular"]}"""
    blobs = "\n".join(f"- {r['topic']}: {r['summary'][:200]}" for r in task["researchResults"] if r.get("summary"))
    payload = {
        "contents": [{"role": "user", "parts": [{"text": f"ARAŞTIRMA:\n{blobs[:5000]}"}]}],
        "systemInstruction": {"parts": [{"text": sys}]},
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 400, "responseMimeType": "application/json"},
    }
    try:
        text = await _generate_with_gemini(sess, payload, sys, "değerlendir", "")
        start, end = (text or "").find("{"), (text or "").rfind("}")
        if start != -1 and end != -1:
            data = json.loads(text[start:end + 1])
            if not data.get("complete", True):
                extra = [t for t in data.get("extra_topics", []) if str(t).strip()]
                if extra:
                    task["researchTopics"].extend(extra[:4])
                    task["iteration"] += 1
                    task["actions"].append("⚠ Eksik bilgi tespit edildi, ek araştırma yapılıyor.")
                    await ns_persist(task)
                    return True
    except Exception as e:
        print(f"[NS] Değerlendirme hatası: {e}")
    task["iteration"] += 1
    return False


async def ns_build_report(task: dict, sess) -> str:
    if not GEMINI_API_KEYS:
        return _ns_report_fallback(task)
    sys = """Sen profesyonel bir rapor yazarısın. Verilen araştırma verilerinden TÜRKÇE markdown rapor oluştur.
Bölümler:
# {Başlık}
**Rapor Tarihi:** ...
## 1. Yönetici Özeti
## 2. Bulgular
## 3. Karşılaştırma ve Değerlendirme
## 4. Önemli Sonuçlar
## 5. Kaynaklar
Kaynaklar bölümünde URL'ler madde olarak listelensin."""
    lines = [f"GÖREV: {task['title']}", f"AÇIKLAMA: {task['description']}"]
    for r in task.get("researchResults", []):
        lines.append(f"\n### Konu: {r['topic']}\nÖzet: {r['summary'][:800] if r['summary'] else '(özet yok)'}")
        for s in r.get("sources", [])[:5]:
            lines.append(f"- Kaynak: {s.get('title', '')} | {s.get('url', '')} | {s.get('date', '')}")
    user = "\n".join(lines)[:12000]
    max_tokens = 4096 if task.get("plan") == "plus" else 2600
    payload = {
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "systemInstruction": {"parts": [{"text": sys}]},
        "generationConfig": {"temperature": 0.4, "maxOutputTokens": max_tokens},
    }
    try:
        return (await _generate_with_gemini(
            sess, payload, sys, task["title"], "", timeout=REPORT_TIMEOUT_SECS
        )) or _ns_report_fallback(task)
    except Exception:
        return _ns_report_fallback(task)


def _ns_report_fallback(task: dict) -> str:
    parts = [f"# {task['title']}", "", "**Rapor Tarihi:** " + ns_iso(ns_now()),
             "", "## 1. Yönetici Özeti", "", task["description"], "", "## 2. Bulgular"]
    for r in task.get("researchResults", []):
        parts += ["", f"### {r['topic']}", "", r["summary"] or "Özet alınamadı."]
        for s in r.get("sources", [])[:5]:
            parts.append(f"- {s.get('title', '')} {s.get('url', '')}")
    parts += ["", "## 3. Önemli Sonuçlar",
              "", "Araştırma tamamlandı; detaylar yukarıdaki bölümlerde yer almaktadır.",
              "", "## 4. Kaynaklar"]
    for r in task.get("researchResults", []):
        for s in r.get("sources", [])[:5]:
            parts.append(f"- {s.get('title', '')} — {s.get('url', '')}")
    return "\n".join(parts)


async def ns_advance(task: dict, sess) -> None:
    step = task.get("currentStep", "")
    if step in ("waiting", "analysis", ""):
        task["status"] = "RUNNING"
        task["startedRealAt"] = ns_iso(ns_now())
        task["currentStep"] = "analysis"
        task["actions"].append("🌙 Görev başlatıldı — analiz ediliyor.")
        ns_update_step(task, "analysis", "active")
        ns_set_progress(task, 5)
        await ns_step_analyze(task, sess)
        ns_update_step(task, "analysis", "done")
        task["currentStep"] = "plan"
        task["actions"].append("✓ Görev analiz edildi.")
        ns_update_step(task, "plan", "active")
        ns_set_progress(task, 10)
        task["actions"].append("✓ Araştırma planı oluşturuldu.")
        ns_update_step(task, "plan", "done")
        task["currentStep"] = "research"
        task["actions"].append("⏳ Web araştırması başladı.")
        ns_update_step(task, "research", "active")
        await ns_persist(task)
        return
    if step.startswith("research"):
        if await ns_step_research(task, sess):
            return
        # araştırma bitti
        ns_update_step(task, "research", "done")
        task["actions"].append("✓ Web araştırması tamamlandı.")
        task["currentStep"] = "evaluate"
        task["actions"].append("⏳ Bulgular değerlendiriliyor.")
        ns_update_step(task, "evaluate", "active")
        ns_set_progress(task, 75)
        await ns_persist(task)
        return
    if step == "evaluate":
        if await ns_step_evaluate(task, sess):
            ns_update_step(task, "evaluate", "active")
            task["currentStep"] = "research"
            task["actions"].append("⏳ Ek araştırma yapılıyor.")
            await ns_persist(task)
            return
        ns_update_step(task, "evaluate", "done")
        task["actions"].append("✓ Bulgular değerlendirildi.")
        task["currentStep"] = "combine"
        ns_update_step(task, "combine", "active")
        ns_set_progress(task, 85)
        task["actions"].append("✓ Sonuçlar birleştirildi.")
        ns_update_step(task, "combine", "done")
        task["currentStep"] = "report"
        ns_update_step(task, "report", "active")
        ns_set_progress(task, 92)
        task["actions"].append("⏳ Türkçe rapor oluşturuluyor.")
        await ns_persist(task)
        return
    if step == "report":
        try:
            task["reportText"] = await asyncio.wait_for(
                ns_build_report(task, sess), timeout=REPORT_TIMEOUT_SECS + 10
            )
        except asyncio.TimeoutError:
            print(f"[NS] Rapor zaman aşımı: {task['id']}")
            task["reportText"] = _ns_report_fallback(task)
        task["reportReady"] = True
        ns_update_step(task, "report", "done")
        task["actions"].append("✓ Rapor oluşturuldu.")
        task["currentStep"] = "finalize"
        ns_update_step(task, "finalize", "active")
        ns_set_progress(task, 98)
        task["files"].append({"name": f"{task['id']}_rapor.pdf", "type": "pdf", "status": "ready"})
        await ns_persist(task)
        return
    if step == "finalize":
        due = ns_parse_dt(task.get("dueTime"))
        if due and ns_now() < due:
            task["status"] = "WAITING"
            task["actions"].append("⏳ Rapor hazır — teslim saatinde tamamlanacak.")
        else:
            task["status"] = "COMPLETED"
            task["completedAt"] = ns_iso(ns_now())
            ns_update_step(task, "finalize", "done")
            ns_set_progress(task, 100)
            task["actions"].append("✅ Gece görevi tamamlandı. Rapor hazır!")
        await ns_persist(task, "task_completed" if task["status"] == "COMPLETED" else "task_update")
        return


async def ns_safe_advance(task: dict, sess) -> None:
    """Tek görev hatası tüm agent döngüsünü durdurmasın."""
    try:
        await ns_advance(task, sess)
        task["failures"] = 0
    except asyncio.CancelledError:
        raise
    except Exception as e:
        traceback.print_exc()
        task["failures"] = int(task.get("failures", 0)) + 1
        task.setdefault("errors", []).append({
            "step": task.get("currentStep", ""),
            "message": str(e)[:300],
            "at": ns_iso(ns_now()),
        })
        if task["failures"] >= NS_MAX_FAILURES:
            task["status"] = "FAILED"
            task["actions"].append("❌ Görev, tekrarlanan hatalar nedeniyle durduruldu.")
            await ns_persist(task, "task_failed")
        else:
            task["actions"].append(
                f"⚠ Adım hatası ({task['failures']}/{NS_MAX_FAILURES}), tekrar denenecek."
            )
            await ns_persist(task)


async def ns_agent_loop(sess):
    print("[NS] Gece görevi agent döngüsü başladı.")
    tick = 0
    while True:
        try:
            await asyncio.sleep(NS_AGENT_TICK_SECS)
            tick += 1
            now = ns_now()
            pending_advance = None
            for task in list(NS_TASKS.values()):
                if task["status"] == "PENDING":
                    st = ns_parse_dt(task.get("startedAt")) or now
                    if now >= st:
                        pending_advance = task
                        break
                elif task["status"] == "RUNNING":
                    pending_advance = task
                    break
                elif task["status"] == "WAITING":
                    due = ns_parse_dt(task.get("dueTime"))
                    if due and now >= due:
                        task["status"] = "COMPLETED"
                        task["completedAt"] = ns_iso(now)
                        ns_set_progress(task, 100)
                        task["actions"].append("✅ Gece görevi tamamlandı. Rapor hazır!")
                        await ns_persist(task, "task_completed")
            if pending_advance:
                await ns_safe_advance(pending_advance, sess)

            # Saatte bir: süresi dolmuş görevleri temizle.
            if tick % 240 == 0:
                removed = ns_cleanup_old_tasks()
                if removed:
                    print(f"[NS] {removed} eski görev temizlendi.")
                    await ns_save()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[NS] Agent döngü hatası: {e}")
            await asyncio.sleep(5)


# ── API ROUTE'LAR ──────────────────────────────────────────────
def _client_ip() -> str:
    fwd = request.headers.get("X-Forwarded-For", "")
    if fwd:
        return fwd.split(",")[0].strip() or "unknown"
    return request.remote_addr or "unknown"


def register_routes(app):
    @app.route("/api/night_shift/create", methods=["POST"])
    async def ns_create_api():
        try:
            data = await request.get_json(silent=True)
            if not data or not data.get("message"):
                return jsonify({"error": "message gerekli"}), 400
            user_id = str(data.get("userId") or "anon")[:128]

            tz_min = data.get("client_tz_offset_minutes")
            global NS_TZ
            if tz_min is not None:
                try:
                    minutes = int(tz_min)
                    if -12 * 60 <= minutes <= 14 * 60:
                        NS_TZ = timezone(timedelta(minutes=minutes))
                except Exception:
                    pass

            is_plus = plus_mod.is_plus(user_id)
            owner = plus_mod.is_owner(user_id)

            # Kota / maliyet kontrolü
            decision = limits.check_night_shift(
                user_id, _client_ip(), is_plus, owner, ns_active_count(user_id)
            )
            if not decision["allowed"]:
                return jsonify({
                    "error": decision.get("message", "Gece görevi limitine ulaştın."),
                    "code": decision.get("code"),
                    "limit": decision.get("limit"),
                    "used": decision.get("used"),
                    "remaining": decision.get("remaining", 0),
                    "reset_at": decision.get("reset_at"),
                }), 429

            sess = NS_SESSION
            task = await ns_create_from_message(
                user_id, str(data["message"])[:4000], sess, is_plus=is_plus
            )
            if not task:
                return jsonify({"error": "Görev oluşturulamadı"}), 500
            return jsonify({"success": True, "task": task}), 200
        except Exception as e:
            traceback.print_exc()
            return jsonify({"error": str(e)}), 500

    @app.route("/api/night_shift/list", methods=["GET"])
    async def ns_list_api():
        user_id = request.args.get("userId", "anon")
        tasks = [t for t in NS_TASKS.values() if t["userId"] == user_id]
        tasks.sort(key=lambda t: t.get("createdAt", ""), reverse=True)
        return jsonify({"tasks": tasks[:50]}), 200

    @app.route("/api/night_shift/status", methods=["GET"])
    async def ns_status_api():
        task_id = request.args.get("id")
        task = NS_TASKS.get(task_id)
        if not task:
            return jsonify({"error": "Görev bulunamadı"}), 404
        uid = request.args.get("userId")
        if uid and task.get("userId") != uid:
            return jsonify({"error": "Bu görev size ait değil"}), 403
        return jsonify({"task": task}), 200

    @app.route("/api/night_shift/cancel", methods=["POST"])
    async def ns_cancel_api():
        try:
            data = await request.get_json() or {}
            task_id = data.get("id")
            user_id = str(data.get("userId") or "anon")[:128]
            if task_id:
                task = NS_TASKS.get(task_id)
                if not task:
                    return jsonify({"error": "Görev bulunamadı"}), 404
                if task.get("userId") != user_id:
                    return jsonify({"error": "Bu görev size ait değil"}), 403
                if task["status"] not in ("PENDING", "RUNNING", "WAITING"):
                    return jsonify({"error": "Bu görev artık iptal edilemez"}), 400
                task["status"] = "CANCELLED"
                task["cancelledAt"] = ns_iso(ns_now())
                task["actions"].append("Görev kullanıcı tarafından iptal edildi.")
                await ns_persist(task, "task_cancelled")
                return jsonify({"success": True, "task": task}), 200
            task = await ns_cancel_latest(user_id)
            if not task:
                return jsonify({"error": "İptal edilecek aktif görev yok"}), 404
            return jsonify({"success": True, "task": task}), 200
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/api/night_shift/report", methods=["GET"])
    async def ns_report_api():
        task_id = request.args.get("id")
        task = NS_TASKS.get(task_id)
        if not task:
            return jsonify({"error": "Görev bulunamadı"}), 404
        uid = request.args.get("userId")
        if uid and task.get("userId") != uid:
            return jsonify({"error": "Bu görev size ait değil"}), 403
        return jsonify({"taskId": task_id, "reportText": task.get("reportText", ""),
                        "title": task["title"], "status": task["status"]}), 200

    # ── /ws/night_shift — canlı görev güncellemeleri ───────────────
    @app.websocket("/ws/night_shift")
    async def ws_night_shift_handler():
        ws = websocket._get_current_object()
        # Yeni istemciler ?userId=... ile abone olabilir. Eski istemciler
        # parametresiz bağlanır ve geriye dönük uyumluluk için tüm
        # görev güncellemelerini alır.
        try:
            uid = (websocket.args.get("userId") or "").strip() or None
        except Exception:
            uid = None
        NS_WS_CLIENTS[ws] = uid
        print(f"[NS] WS client bağlandı ({len(NS_WS_CLIENTS)} toplam, user={uid or '-'})")
        try:
            while True:
                try:
                    raw = await asyncio.wait_for(ws.receive(), timeout=30)
                except asyncio.TimeoutError:
                    # Bağlantıyı canlı tut; kopmuş soketleri fark et.
                    try:
                        await ws.send(json.dumps({"type": "ping"}))
                    except Exception:
                        break
                    continue
                if not raw:
                    break
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if not isinstance(msg, dict):
                    continue
                mtype = str(msg.get("type") or "")
                if mtype == "subscribe":
                    new_uid = str(msg.get("userId") or "").strip() or None
                    NS_WS_CLIENTS[ws] = new_uid
                    await ws.send(json.dumps(
                        {"type": "subscribed", "userId": new_uid or ""},
                        ensure_ascii=False,
                    ))
                elif mtype == "ping":
                    await ws.send(json.dumps({"type": "pong"}))
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        finally:
            NS_WS_CLIENTS.pop(ws, None)
            print(f"[NS] WS client ayrıldı ({len(NS_WS_CLIENTS)} toplam)")
