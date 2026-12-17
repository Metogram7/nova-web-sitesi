import os
import re
import json
import hmac
import ipaddress
import time
import uuid
import asyncio
import traceback
from datetime import datetime, timezone, timedelta

import aiofiles
import aiohttp
from quart import Quart, request, jsonify, websocket, Response
from quart_cors import cors

from config import (
    HISTORY_FILE, LAST_SEEN_FILE, CACHE_FILE, TOKENS_FILE, SHARED_CHATS_FILE,
    REPORTS_FILE, ACCOUNT_DELETE_FILE, CONTACT_EMAIL,
    GEMINI_API_KEYS, GEMINI_MODEL_NAME, GEMINI_MODELS, DEEPSEEK_API_KEY,
    FALLBACK_PROVIDERS, PUBLIC_BASE_URL, ADMIN_TOKEN,
    MAX_REQUEST_BYTES, SHARE_TTL_DAYS, SHARE_MAX_MESSAGES,
    MAX_HISTORY_MESSAGES, MAX_CHATS_PER_USER,
    FREE_MAX_INPUT_CHARS, PLUS_MAX_INPUT_CHARS,
    FREE_MAX_IMAGE_BYTES, PLUS_MAX_IMAGE_BYTES,
    FREE_MAX_OUTPUT_TOKENS, PLUS_MAX_OUTPUT_TOKENS,
    FREE_HISTORY_MESSAGES, PLUS_HISTORY_MESSAGES,
    FREE_DAILY_LIMIT, PLUS_DAILY_LIMIT, GLOBAL_DAILY_REQUESTS,
)
from cache import _resp_cache as resp_cache_inst
from gemini import (gemma_cevap_async, gemma_cevap_stream, get_nova_date,
                    get_last_model_errors)
from night_shift import (ns_agent_loop, ns_detect_request, ns_detect_cancel,
                         ns_create_from_message, ns_cancel_latest, ns_active_count,
                         ns_load, ns_save, ns_set_session, register_routes)
import templates
import plus as plus_mod
import limits

app = Quart(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES
app = cors(app, allow_origin="*", allow_headers="*", allow_methods="*")

# ============================================================
# GLOBAL DURUM
# ============================================================
session: aiohttp.ClientSession | None = None
GLOBAL_CACHE = {"history": {}, "last_seen": {}, "api_cache": {}, "tokens": [],
                "reports": [], "account_delete_requests": []}
DIRTY_FLAGS = {"history": False, "last_seen": False, "api_cache": False, "tokens": False,
               "reports": False, "account_delete_requests": False}
_LIST_KEYS = ("tokens", "reports", "account_delete_requests")
SHARED_CHATS: dict[str, dict] = {}
SHARED_DIRTY = False
STARTED_AT = time.time()

_MEM_SAVE_LOCK = asyncio.Lock()
_SHARED_SAVE_LOCK = asyncio.Lock()

register_routes(app)
plus_mod.register_plus_routes(app)

MIN_APP_VERSION = os.getenv("MIN_APP_VERSION", "7.0.0")
LATEST_APP_VERSION = os.getenv("LATEST_APP_VERSION", "7.0.1")


# ============================================================
# YAŞAM DÖNGÜSÜ
# ============================================================
@app.before_serving
async def startup():
    print("=" * 50)
    print(f"[START] Nova 5.0 baslatiliyor... Port: {os.environ.get('PORT', 5000)}")
    ds = " + DeepSeek" if DEEPSEEK_API_KEY else ""
    print(f"[KEYS] {len(GEMINI_API_KEYS)} Gemini{ds} API anahtari yuklendi.")
    owners = sorted(plus_mod.PLUS_OWNER_IDS)
    print(f"[PLAN] Plus sahibi: {len(owners)} kullanici" + (f" -> {', '.join(owners)}" if owners else ""))
    print(f"[LIMIT] Free {FREE_DAILY_LIMIT}/gun, Plus {PLUS_DAILY_LIMIT}/gun, global {GLOBAL_DAILY_REQUESTS}/gun")
    print("=" * 50)
    global session
    connector = aiohttp.TCPConnector(ssl=False, limit=200, limit_per_host=15)
    session = aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=45, connect=10),
        connector=connector,
        json_serialize=json.dumps,
    )
    await load_data_to_memory()
    await load_shared_chats()
    await plus_mod.plus_load()
    await limits.limits_load()
    ns_set_session(session)
    await ns_load()

    async def _ns_loop():
        await ns_agent_loop(session)

    app.add_background_task(keep_alive)
    app.add_background_task(background_save_worker)
    app.add_background_task(_ns_loop)


@app.after_serving
async def cleanup():
    global session
    await save_memory_to_disk(force=True)
    await save_shared_chats()
    await ns_save()
    await plus_mod.plus_save()
    await limits.limits_save()
    if session:
        await session.close()


def get_path(filename):
    from config import BASE_DIR
    return os.path.join(BASE_DIR, filename)


# ============================================================
# VERİ YÖNETİMİ
# ============================================================
async def load_data_to_memory():
    files_map = {"history": HISTORY_FILE, "last_seen": LAST_SEEN_FILE,
                 "api_cache": CACHE_FILE, "tokens": TOKENS_FILE,
                 "reports": REPORTS_FILE, "account_delete_requests": ACCOUNT_DELETE_FILE}
    for key, fn in files_map.items():
        if os.path.exists(fn):
            async with aiofiles.open(fn, mode='r', encoding='utf-8') as f:
                content = await f.read()
                if content:
                    try:
                        GLOBAL_CACHE[key] = json.loads(content)
                    except Exception:
                        GLOBAL_CACHE[key] = [] if key in _LIST_KEYS else {}
        else:
            GLOBAL_CACHE[key] = [] if key in _LIST_KEYS else {}


async def load_shared_chats():
    global SHARED_CHATS
    if os.path.exists(SHARED_CHATS_FILE):
        async with aiofiles.open(SHARED_CHATS_FILE, 'r', encoding='utf-8') as f:
            content = await f.read()
            if content:
                try:
                    SHARED_CHATS = json.loads(content)
                    print(f"[OK] {len(SHARED_CHATS)} paylasilan sohbet yuklendi.")
                except Exception:
                    SHARED_CHATS = {}


async def save_shared_chats():
    global SHARED_DIRTY
    async with _SHARED_SAVE_LOCK:
        try:
            tmp = SHARED_CHATS_FILE + ".tmp"
            async with aiofiles.open(tmp, 'w', encoding='utf-8') as f:
                await f.write(json.dumps(SHARED_CHATS, ensure_ascii=False, indent=2))
            os.replace(tmp, SHARED_CHATS_FILE)
            SHARED_DIRTY = False
        except Exception as e:
            print(f"[!] Shared chats kayit hatasi: {e}")


async def background_save_worker():
    tick = 0
    while True:
        await asyncio.sleep(20)
        tick += 1
        try:
            await save_memory_to_disk()
            await limits.limits_save()
            if SHARED_DIRTY:
                await save_shared_chats()
            if tick % 90 == 0:  # ~30 dakikada bir temizlik
                removed = cleanup_expired_shares()
                if removed:
                    print(f"[SHARE] {removed} süresi dolmuş sohbet silindi.")
                    await save_shared_chats()
        except Exception as e:
            print(f"[SAVE] Arka plan kayıt hatası: {e}")


async def save_memory_to_disk(force=False):
    async with _MEM_SAVE_LOCK:
        files_map = {"history": HISTORY_FILE, "last_seen": LAST_SEEN_FILE,
                     "api_cache": CACHE_FILE, "tokens": TOKENS_FILE,
                     "reports": REPORTS_FILE, "account_delete_requests": ACCOUNT_DELETE_FILE}
        for key, fn in files_map.items():
            if DIRTY_FLAGS[key] or force:
                try:
                    tmp = fn + ".tmp"
                    async with aiofiles.open(tmp, mode='w', encoding='utf-8') as f:
                        await f.write(json.dumps(GLOBAL_CACHE[key], ensure_ascii=False, indent=2))
                    os.replace(tmp, fn)
                    DIRTY_FLAGS[key] = False
                except Exception as e:
                    print(f"[!] Kayit ({key}): {e}")


def cleanup_expired_shares() -> int:
    now = datetime.now(timezone.utc)
    removed = 0
    for sid, data in list(SHARED_CHATS.items()):
        exp = data.get("expires_at")
        if not exp:
            continue
        try:
            if datetime.fromisoformat(str(exp)) <= now:
                SHARED_CHATS.pop(sid, None)
                removed += 1
        except Exception:
            continue
    return removed


def _share_expired(data: dict) -> bool:
    exp = data.get("expires_at")
    if not exp:
        return False
    try:
        return datetime.fromisoformat(str(exp)) <= datetime.now(timezone.utc)
    except Exception:
        return False


# ============================================================
# YARDIMCILAR
# ============================================================
def _client_ip() -> str:
    """Güvenilir istemci IP'si.

    X-Forwarded-For zincirinin EN SOLDAKİ değeri istemci tarafından
    serbestçe uydurulabilir. Onu kullanmak IP bazlı günlük kotayı ve
    dakikalık limitleri tamamen bypass edilebilir yapıyordu.
    Tek proxy'li kurulumlarda (Render) güvenilir değer, zincirin en
    sağındaki — proxy'nin eklediği — geçerli IP adresidir.
    """
    fwd = request.headers.get("X-Forwarded-For", "")
    for candidate in reversed([p.strip() for p in fwd.split(",") if p.strip()]):
        try:
            ipaddress.ip_address(candidate)
            return candidate
        except ValueError:
            continue
    return request.remote_addr or "unknown"


def _admin_ok() -> bool:
    if not ADMIN_TOKEN:
        return False
    return hmac.compare_digest(request.headers.get("X-Admin-Token", ""), ADMIN_TOKEN)


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


def _sse_headers() -> dict:
    return {
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
    }


def _limit_headers(decision: dict) -> dict:
    headers = _sse_headers()
    if decision.get("retry_after"):
        headers["Retry-After"] = str(decision["retry_after"])
    if decision.get("limit") is not None:
        headers["X-RateLimit-Limit"] = str(decision["limit"])
        headers["X-RateLimit-Remaining"] = str(decision.get("remaining", 0))
        headers["X-RateLimit-Reset"] = str(decision.get("reset_at", ""))
    return headers


async def _limit_stream(decision: dict):
    msg = decision.get("message") or "Şu an devam edemiyorum, birazdan tekrar dene."
    yield _sse({"type": "status", "text": msg})
    yield _sse({"type": "token", "text": msg})
    yield "data: [DONE]\n\n"


def _limit_response(decision: dict, stream: bool, is_plus: bool):
    if stream:
        return Response(_limit_stream(decision), mimetype="text/event-stream",
                        headers=_limit_headers(decision))
    body = {
        "error": decision.get("message"),
        "code": decision.get("code"),
        "limit": decision.get("limit"),
        "used": decision.get("used"),
        "remaining": decision.get("remaining", 0),
        "reset_at": decision.get("reset_at"),
        "retry_after": decision.get("retry_after"),
        "is_plus": is_plus,
        "status": "limit",
    }
    return jsonify(body), 429, _limit_headers(decision)


def _normalize_client_history(raw) -> list[dict]:
    out: list[dict] = []
    if not isinstance(raw, list):
        return out
    for m in raw[-MAX_HISTORY_MESSAGES:]:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or m.get("sender") or "user").lower()
        text = m.get("content") if m.get("content") is not None else m.get("message")
        if not isinstance(text, str) or not text.strip():
            continue
        out.append({
            "sender": "user" if role in ("user", "human") else "nova",
            "message": text.strip()[:4000],
        })
    return out


def _append_history(user_id: str, chat_id: str, user_msg: str, response: str):
    chats = GLOBAL_CACHE["history"].setdefault(user_id, {})
    hist = chats.setdefault(chat_id, [])
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    hist.append({"sender": "user", "message": user_msg[:4000], "ts": now})
    hist.append({"sender": "nova", "message": response[:12000], "ts": now})
    if len(hist) > MAX_HISTORY_MESSAGES:
        del hist[:-MAX_HISTORY_MESSAGES]
    if len(chats) > MAX_CHATS_PER_USER:
        for key in list(chats)[:len(chats) - MAX_CHATS_PER_USER]:
            if key != chat_id:
                chats.pop(key, None)
    DIRTY_FLAGS["history"] = True


async def _maybe_night_shift(user_id: str, user_msg: str, is_plus: bool,
                             owner: bool, ip: str):
    """Sohbet mesajı gece görevi isteği/iptali içeriyorsa işler."""
    try:
        if ns_detect_cancel(user_msg):
            cancelled = await ns_cancel_latest(user_id)
            if cancelled:
                return {"type": "night_shift_cancelled", "task": cancelled}
            return None
        if ns_detect_request(user_msg):
            decision = limits.check_night_shift(
                user_id, ip, is_plus, owner, ns_active_count(user_id)
            )
            if not decision["allowed"]:
                return {"type": "night_shift_limit",
                        "text": decision.get("message", "Gece görevi limitine ulaştın.")}
            new_task = await ns_create_from_message(user_id, user_msg, session, is_plus=is_plus)
            if new_task:
                return {"type": "night_shift_created", "task": new_task}
    except Exception as e:
        print(f"[NS] Chat entegrasyon hatası: {e}")
    return None


# ============================================================
# ROUTE'LAR
# ============================================================
@app.route("/")
async def home():
    return (f"Nova 5.0 — {get_nova_date()} | 17 kaynak aktif ✅ | "
            f"Cache: {len(resp_cache_inst)} | Paylaşımlar: {len(SHARED_CHATS)}")


@app.route("/api/health")
@app.route("/health")
async def health():
    return jsonify({
        "status": "ok",
        "service": "nova-backend",
        "uptime_secs": int(time.time() - STARTED_AT),
        "model": GEMINI_MODEL_NAME,
        "model_fallbacks": GEMINI_MODELS[1:],
        "model_last_error": get_last_model_errors(),
        "fallback_providers": [p["name"] for p in FALLBACK_PROVIDERS],
        "gemini_keys": len(GEMINI_API_KEYS),
        "deepseek": bool(DEEPSEEK_API_KEY),
        "cache": len(resp_cache_inst),
        "shared_chats": len(SHARED_CHATS),
        "plus_users": len(plus_mod.list_plus()),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }), 200


@app.route("/.well-known/assetlinks.json", methods=["GET"])
async def assetlinks():
    data = [
        {
            "relation": ["delegate_permission/common.handle_all_urls"],
            "target": {
                "namespace": "android_app",
                "package_name": "com.novawebb.app",
                "sha256_cert_fingerprints": [
                    "EA:47:D9:95:CC:7E:54:72:93:8F:C6:22:F1:D3:2F:C4:F9:F0:01:12:B0:85:27:80:CF:A8:88:47:CD:C0:60:05"
                ]
            },
        }
    ]
    return Response(json.dumps(data), mimetype="application/json")


@app.route("/api/min_version", methods=["GET"])
async def min_version():
    return jsonify({
        "min_version": MIN_APP_VERSION,
        "latest_version": LATEST_APP_VERSION,
        "update_message": "Yeni özellikler seni bekliyor! 🚀",
        "force_update": False,
    }), 200


@app.route("/api/user_status", methods=["GET"])
async def user_status():
    user_id = request.args.get("userId", "anon")
    is_plus = plus_mod.is_plus(user_id)
    owner = plus_mod.is_owner(user_id)
    snapshot = limits.usage_snapshot(user_id, _client_ip(), is_plus, owner)

    payload = plus_mod.plus_status_payload(user_id)
    payload.update(snapshot)
    payload["features"] = {
        "max_input_chars": PLUS_MAX_INPUT_CHARS if is_plus else FREE_MAX_INPUT_CHARS,
        "max_output_tokens": PLUS_MAX_OUTPUT_TOKENS if is_plus else FREE_MAX_OUTPUT_TOKENS,
        "history_messages": PLUS_HISTORY_MESSAGES if is_plus else FREE_HISTORY_MESSAGES,
        "max_image_bytes": PLUS_MAX_IMAGE_BYTES if is_plus else FREE_MAX_IMAGE_BYTES,
        "night_shift_per_day": snapshot.get("night_shift_limit"),
    }
    payload["timestamp"] = datetime.now(timezone.utc).isoformat()
    return jsonify(payload), 200


@app.route("/api/chat", methods=["POST"])
async def chat():
    try:
        data = await request.get_json(silent=True)
        if not data or not isinstance(data, dict):
            return jsonify({"error": "Geçersiz JSON"}), 400

        user_id = str(data.get("userId") or "anon")[:128]
        chat_id = str(data.get("currentChat") or "default")[:128]
        user_msg = data.get("message") or ""
        if not isinstance(user_msg, str):
            return jsonify({"error": "message metin olmalı"}), 400
        user_msg = user_msg.strip()

        image_b64 = data.get("image")
        if image_b64 is not None and not isinstance(image_b64, str):
            return jsonify({"error": "image metin (base64) olmalı"}), 400
        if not user_msg and not image_b64:
            return jsonify({"error": "message veya image gerekli"}), 400

        custom = data.get("systemInstruction") or data.get("systemPrompt") or ""
        if not isinstance(custom, str):
            custom = str(custom)

        stream = bool(data.get("stream")) or request.headers.get("Accept") == "text/event-stream"

        is_plus = plus_mod.is_plus(user_id)
        owner = plus_mod.is_owner(user_id)

        # ---- içerik limitleri ----
        max_input = PLUS_MAX_INPUT_CHARS if is_plus else FREE_MAX_INPUT_CHARS
        if len(user_msg) > max_input:
            user_msg = user_msg[:max_input]
        if len(custom) > 1500:
            custom = custom[:1500]
        max_image = PLUS_MAX_IMAGE_BYTES if is_plus else FREE_MAX_IMAGE_BYTES
        if image_b64 and len(image_b64) > max_image:
            msg = "Görsel çok büyük. Daha küçük bir fotoğraf deneyebilir misin?"
            decision = {"message": msg, "code": "image_too_large",
                        "limit": max_image, "used": len(image_b64),
                        "remaining": 0, "reset_at": limits._reset_at(),
                        "retry_after": None}
            return _limit_response(decision, stream, is_plus)

        ip = _client_ip()

        # ---- kota / rate limit ----
        decision = limits.check_and_acquire_chat(user_id, ip, is_plus, owner)
        if not decision["allowed"]:
            return _limit_response(decision, stream, is_plus)

        # ---- konuşma geçmişi ----
        client_history = data.get("history")
        used_client_history = isinstance(client_history, list) and len(client_history) > 0
        if used_client_history:
            conversation = _normalize_client_history(client_history)
        else:
            conversation = GLOBAL_CACHE["history"].setdefault(user_id, {}).setdefault(chat_id, [])

        if stream:
            async def generate():
                full_resp = ""
                try:
                    ns_event = await _maybe_night_shift(user_id, user_msg, is_plus, owner, ip)
                    if ns_event:
                        yield _sse(ns_event)

                    async for chunk in gemma_cevap_stream(
                        user_msg, conversation, session, user_id, image_b64, custom, is_plus=is_plus
                    ):
                        if chunk.startswith("__STATUS__:"):
                            yield _sse({"type": "status", "text": chunk[11:]})
                        elif chunk:
                            full_resp += chunk
                            yield _sse({"type": "token", "text": chunk})

                    if full_resp and not used_client_history:
                        _append_history(user_id, chat_id, user_msg, full_resp)
                    yield "data: [DONE]\n\n"
                except asyncio.CancelledError:
                    raise
                except Exception:
                    traceback.print_exc()
                    yield _sse({"type": "token",
                                "text": "Bir hata oluştu, tekrar dener misin?"})
                    yield "data: [DONE]\n\n"
                finally:
                    limits.release_chat(user_id)

            return Response(generate(), mimetype="text/event-stream", headers=_sse_headers())

        ns_event = None
        try:
            ns_event = await _maybe_night_shift(user_id, user_msg, is_plus, owner, ip)
            response = await gemma_cevap_async(
                user_msg, conversation, session, user_id, image_b64, custom, is_plus=is_plus
            )
        finally:
            limits.release_chat(user_id)

        if not response or response.startswith("⚠️") or response.startswith("[!"):
            return jsonify({
                "response": response or "Bir hata olustu.",
                "status": "error",
                "is_plus": is_plus,
                "night_shift": ns_event,
            }), 200

        if not used_client_history:
            _append_history(user_id, chat_id, user_msg, response)

        return jsonify({
            "response": response,
            "status": "success",
            "timestamp": datetime.now().isoformat(),
            "model": GEMINI_MODEL_NAME,
            "is_plus": is_plus,
            "daily_limit": decision.get("limit"),
            "remaining": decision.get("remaining"),
            "reset_at": decision.get("reset_at"),
            "night_shift": ns_event,
        }), 200

    except Exception:
        traceback.print_exc()
        return jsonify({"response": "[!] Sunucu hatası oluştu, tekrar dener misin?",
                        "status": "error"}), 500


@app.route("/api/delete_chat", methods=["POST"])
async def delete_chat():
    try:
        data = await request.get_json(silent=True) or {}
        user_id = str(data.get("userId") or "anon")
        chat_id = data.get("chatId")
        if not chat_id:
            return jsonify({"success": False, "error": "chatId gerekli"}), 400
        chats = GLOBAL_CACHE["history"].get(user_id, {})
        if chat_id in chats:
            del chats[chat_id]
            DIRTY_FLAGS["history"] = True
        return jsonify({"success": True}), 200
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/history", methods=["GET"])
async def get_history():
    user_id = request.args.get("userId", "anon")
    chat_id = request.args.get("chatId")
    chats = GLOBAL_CACHE["history"].get(user_id, {})
    if chat_id:
        return jsonify({"chatId": chat_id, "messages": chats.get(chat_id, [])}), 200
    return jsonify(chats), 200


@app.route("/api/share_chat", methods=["POST"])
async def share_chat_api():
    global SHARED_DIRTY
    try:
        data = await request.get_json(silent=True)
        if not data or not isinstance(data, dict):
            return jsonify({"error": "Geçersiz JSON"}), 400

        raw_messages = data.get("messages") or []
        if not isinstance(raw_messages, list) or not raw_messages:
            return jsonify({"error": "messages gerekli"}), 400
        if len(raw_messages) > SHARE_MAX_MESSAGES:
            raw_messages = raw_messages[:SHARE_MAX_MESSAGES]

        messages = []
        total_chars = 0
        for m in raw_messages:
            if not isinstance(m, dict):
                continue
            text = m.get("text") if m.get("text") is not None else m.get("message")
            if not isinstance(text, str):
                continue
            text = text[:4000]
            total_chars += len(text)
            if total_chars > 200_000:
                break
            messages.append({
                "sender": str(m.get("sender", "user"))[:64],
                "text": text,
                "type": m.get("type", 0),
                "time": str(m.get("time", ""))[:32],
            })

        if not messages:
            return jsonify({"error": "Paylaşılacak mesaj yok"}), 400

        share_id = str(uuid.uuid4())[:8].upper()
        while share_id in SHARED_CHATS:
            share_id = str(uuid.uuid4())[:8].upper()

        shared_data = {
            "id": share_id,
            "title": str(data.get("title", "Rona AI Sohbeti"))[:120],
            "user_name": str(data.get("userName", "Kullanıcı"))[:60],
            "messages": messages,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "expires_at": (datetime.now(timezone.utc) + timedelta(days=SHARE_TTL_DAYS)).isoformat(),
            "view_count": 0,
        }

        SHARED_CHATS[share_id] = shared_data
        SHARED_DIRTY = True
        await save_shared_chats()

        base = PUBLIC_BASE_URL or request.host_url.rstrip("/")
        return jsonify({
            "success": True,
            "share_id": share_id,
            "id": share_id,
            "share_url": f"{base}/share/{share_id}",
            "expires_at": shared_data["expires_at"],
        }), 200

    except Exception as e:
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/share/<share_id>", methods=["GET"])
async def view_shared_chat(share_id):
    global SHARED_DIRTY
    share_id = share_id.upper()
    data = SHARED_CHATS.get(share_id)

    if data and _share_expired(data):
        SHARED_CHATS.pop(share_id, None)
        SHARED_DIRTY = True
        data = None

    if not data:
        accept = request.headers.get("Accept", "")
        if "application/json" in accept:
            return jsonify({"error": "Sohbet bulunamadı veya süresi doldu."}), 404
        return "<h2 style='font-family:sans-serif;text-align:center;margin-top:60px'>Sohbet bulunamadı veya süresi doldu 😔</h2>", 404

    data["view_count"] = data.get("view_count", 0) + 1
    SHARED_DIRTY = True

    accept = request.headers.get("Accept", "")
    if "application/json" in accept:
        return jsonify(data), 200

    return Response(templates.shared_chat_html(share_id, data), mimetype="text/html",
                    headers={"Cache-Control": "no-store"})


@app.route("/join/<room_code>", methods=["GET"])
async def join_room(room_code):
    code = (room_code or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{3,16}", code):
        return "<h2 style='font-family:sans-serif;text-align:center;margin-top:60px'>Geçersiz oda kodu.</h2>", 404
    return Response(templates.join_room_html(code), mimetype="text/html")


@app.route("/api/debug/search")
async def debug_search():
    if not _admin_ok():
        return jsonify({"error": "Yetkisiz."}), 403
    from cache import _search_cache as sc
    from scrapers import fetch_live_data_full
    q = request.args.get("q", "dolar kaç")
    result = await fetch_live_data_full(q, session)
    return jsonify({
        "query": q,
        "result": result,
        "search_cache": len(sc),
        "resp_cache": len(resp_cache_inst),
        "shared_chats": len(SHARED_CHATS),
    })


@app.route("/api/admin/stats", methods=["GET"])
async def admin_stats():
    if not _admin_ok():
        return jsonify({"error": "Yetkisiz."}), 403
    from night_shift import NS_TASKS
    return jsonify({
        "users_with_history": len(GLOBAL_CACHE["history"]),
        "shared_chats": len(SHARED_CHATS),
        "night_shift_tasks": len(NS_TASKS),
        "plus_users": len(plus_mod.list_plus()),
        "owners": sorted(plus_mod.PLUS_OWNER_IDS),
        "usage": {
            "global_today": limits._STATE["global"],
            "ns_global_today": limits._STATE["ns_global"],
            "unique_users_today": len(limits._STATE["users"]),
        },
        "reports": len(GLOBAL_CACHE.get("reports", [])),
        "account_delete_requests": len(GLOBAL_CACHE.get("account_delete_requests", [])),
    }), 200


# ============================================================
# POLİTİKA UYUMLULUĞU (Play Console)
# ============================================================
@app.route("/api/report", methods=["POST"])
async def report_content():
    """UGC / AI içerik bildirimi (moderasyon)."""
    try:
        data = await request.get_json(silent=True)
        if not data or not isinstance(data, dict):
            return jsonify({"success": False, "error": "Geçersiz JSON"}), 400
        entry = {
            "id": str(uuid.uuid4())[:12],
            "type": str(data.get("type", "message"))[:32],      # message | user | ai_response
            "target": str(data.get("target", ""))[:200],
            "reporter": str(data.get("reporter", "anon"))[:200],
            "reason": str(data.get("reason", ""))[:500],
            "content": str(data.get("content", ""))[:2000],
            "room": str(data.get("room", ""))[:50],
            "created_at": datetime.now(timezone.utc).isoformat(),
            "status": "new",
        }
        GLOBAL_CACHE["reports"].append(entry)
        DIRTY_FLAGS["reports"] = True
        await save_memory_to_disk(force=True)
        print(f"[REPORT] {entry['type']} -> {entry['target']} by {entry['reporter']}")
        return jsonify({"success": True, "id": entry["id"]}), 200
    except Exception as e:
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/delete_user_data", methods=["POST"])
async def delete_user_data():
    """Hesap silme: kullanıcının sunucudaki sohbet geçmişini kaldır."""
    global SHARED_DIRTY
    try:
        data = await request.get_json(silent=True)
        user_id = str((data or {}).get("userId", ""))
        if not user_id:
            return jsonify({"success": False, "error": "userId gerekli"}), 400
        removed = 0
        if user_id in GLOBAL_CACHE["history"]:
            removed = len(GLOBAL_CACHE["history"].pop(user_id, {}))
            DIRTY_FLAGS["history"] = True
        # Kullanıcının paylaşılan sohbetleri de kaldır
        removed_shares = 0
        for sid, sdata in list(SHARED_CHATS.items()):
            if sdata.get("user_id") == user_id:
                SHARED_CHATS.pop(sid, None)
                removed_shares += 1
        if removed_shares:
            SHARED_DIRTY = True
            await save_shared_chats()
        await save_memory_to_disk(force=True)
        print(f"[DELETE_USER] {user_id}: {removed} sohbet, {removed_shares} paylaşım")
        return jsonify({"success": True, "removed_chats": removed,
                        "removed_shares": removed_shares}), 200
    except Exception as e:
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/account_delete_request", methods=["POST"])
async def account_delete_request():
    """Web üzerinden hesap silme talebi (uygulamaya erişemeyen kullanıcı)."""
    try:
        data = await request.get_json(silent=True)
        if not data or not isinstance(data, dict):
            return jsonify({"success": False, "error": "Geçersiz JSON"}), 400
        email = str(data.get("email", "")).strip()
        handle = str(data.get("handle", "")).strip()
        if "@" not in email or "." not in email.split("@")[-1]:
            return jsonify({"success": False, "error": "Geçerli bir e-posta gerekli."}), 400
        entry = {
            "id": str(uuid.uuid4())[:12],
            "email": email[:200],
            "handle": handle[:100],
            "created_at": datetime.now(timezone.utc).isoformat(),
            "status": "new",
        }
        GLOBAL_CACHE["account_delete_requests"].append(entry)
        DIRTY_FLAGS["account_delete_requests"] = True
        await save_memory_to_disk(force=True)
        print(f"[DELETE_REQ] {email} ({handle})")
        return jsonify({"success": True, "id": entry["id"]}), 200
    except Exception as e:
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/privacy", methods=["GET"])
async def privacy_policy():
    return Response(templates.privacy_html(CONTACT_EMAIL), mimetype="text/html")


@app.route("/terms", methods=["GET"])
async def terms_of_use():
    return Response(templates.terms_html(CONTACT_EMAIL), mimetype="text/html")


@app.route("/account/delete", methods=["GET"])
async def account_delete_page():
    return Response(templates.account_delete_html(CONTACT_EMAIL), mimetype="text/html")


# ============================================================
# WEBSOCKET
# ============================================================
@app.websocket("/ws/chat")
async def ws_chat_handler():
    await websocket.accept()
    while True:
        try:
            raw = await websocket.receive()
            if not raw:
                break
            msg = json.loads(raw)
            user_id = str(msg.get("userId") or "anon")[:128]
            chat_id = str(msg.get("chatId") or "live")[:128]
            user_msg = msg.get("message") or ""
            if not isinstance(user_msg, str):
                continue
            user_msg = user_msg.strip()
            if not user_msg:
                continue
            user_msg = user_msg[:FREE_MAX_INPUT_CHARS]
            image_b64 = msg.get("image")
            custom = msg.get("systemInstruction") or msg.get("systemPrompt") or ""

            is_plus = plus_mod.is_plus(user_id)
            owner = plus_mod.is_owner(user_id)
            ip = websocket.headers.get("X-Forwarded-For", "").split(",")[0].strip() \
                or (websocket.remote_addr or "unknown")
            decision = limits.check_and_acquire_chat(user_id, ip, is_plus, owner)
            if not decision["allowed"]:
                await websocket.send(json.dumps(
                    {"type": "token", "text": decision.get("message", "Limit doldu.")},
                    ensure_ascii=False))
                await websocket.send("[END]")
                continue

            history = GLOBAL_CACHE["history"].setdefault(user_id, {}).setdefault(chat_id, [])
            full_resp = ""
            try:
                async for chunk in gemma_cevap_stream(
                    user_msg, history, session, user_id, image_b64, custom, is_plus=is_plus
                ):
                    if chunk.startswith("__STATUS__:"):
                        await websocket.send(json.dumps(
                            {"type": "status", "text": chunk[11:]}, ensure_ascii=False))
                    elif chunk:
                        full_resp += chunk
                        await websocket.send(json.dumps(
                            {"type": "token", "text": chunk}, ensure_ascii=False))
            finally:
                limits.release_chat(user_id)

            await websocket.send("[END]")

            if full_resp and not full_resp.startswith("[!]"):
                _append_history(user_id, chat_id, user_msg, full_resp)

        except Exception as e:
            print(f"[WS-ERR]: {e}")
            try:
                await websocket.send("[!] Hata olustu, tekrar dener misin?")
                await websocket.send("[END]")
            except Exception:
                pass
            break


# ============================================================
# KEEP ALIVE (opsiyonel self-ping)
# ============================================================
async def keep_alive():
    url = os.getenv("SELF_PING_URL", "").strip()
    if not url:
        return
    while True:
        await asyncio.sleep(600)
        try:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as r:
                print(f"[PING] {r.status} {url}")
        except Exception as e:
            print(f"[PING] hata: {e}")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    if os.name == 'nt':
        try:
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
        except Exception:
            pass
    app.run(host="0.0.0.0", port=port, debug=False)
