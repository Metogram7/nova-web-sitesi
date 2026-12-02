"""Kota ve rate limit yönetimi (API maliyetini kontrol altında tutar).

Üç katman:
1. Kullanıcı bazlı günlük kota (free / plus / owner)
2. IP bazlı günlük kota + dakikalık burst (misafir ID'lerin yeniden üretilmesini engeller)
3. Eşzamanlılık ve minimum istek aralığı (spam / paralel çağrı)

Sayaçlar günlük olarak Türkiye saati 00:00'da sıfırlanır ve usage.json'a yazılır.
"""

import asyncio
import json
import os
import time
from collections import deque
from datetime import datetime, timedelta, timezone

import aiofiles

from config import (
    USAGE_FILE,
    FREE_DAILY_LIMIT, PLUS_DAILY_LIMIT, OWNER_DAILY_LIMIT,
    FREE_PER_MINUTE, PLUS_PER_MINUTE,
    FREE_MIN_INTERVAL, PLUS_MIN_INTERVAL,
    IP_PER_MINUTE, IP_DAILY_LIMIT,
    MAX_CONCURRENT_PER_USER, MAX_CONCURRENT_GLOBAL,
    GLOBAL_DAILY_REQUESTS,
    FREE_NS_DAILY, PLUS_NS_DAILY, NS_MAX_ACTIVE_PER_USER, NS_GLOBAL_DAILY,
)

TR_TZ = timezone(timedelta(hours=3))
_LOCK = asyncio.Lock()

_STATE = {
    "date": "",
    "users": {},      # user_id -> günlük sohbet sayısı
    "ips": {},        # ip -> günlük sohbet sayısı
    "ns_users": {},   # user_id -> günlük gece görevi sayısı
    "ns_ips": {},
    "global": 0,
    "ns_global": 0,
}

_MINUTE = {"users": {}, "ips": {}}   # key -> deque[timestamp]
_LAST = {}                            # user_id -> son istek zamanı
_INFLIGHT = {"global": 0, "users": {}}
_CHECK_COUNT = 0


# ============================================================
# YARDIMCILAR
# ============================================================
def _today() -> str:
    return datetime.now(TR_TZ).strftime("%Y-%m-%d")


def _reset_at() -> str:
    now = datetime.now(TR_TZ)
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return tomorrow.isoformat(timespec="seconds")


def _reset_if_needed():
    today = _today()
    if _STATE["date"] != today:
        _STATE.update({
            "date": today,
            "users": {}, "ips": {},
            "ns_users": {}, "ns_ips": {},
            "global": 0, "ns_global": 0,
        })
        _MINUTE["users"].clear()
        _MINUTE["ips"].clear()
        _LAST.clear()


def _cleanup():
    """Boş/eski dakikalık kayıtları temizle (bellek sızıntısını önler)."""
    global _CHECK_COUNT
    _CHECK_COUNT += 1
    if _CHECK_COUNT % 200 != 0:
        return
    now = time.time()
    for bucket in ("users", "ips"):
        for key in list(_MINUTE[bucket]):
            dq = _MINUTE[bucket][key]
            while dq and now - dq[0] > 60:
                dq.popleft()
            if not dq:
                _MINUTE[bucket].pop(key, None)
    for key in list(_LAST):
        if now - _LAST[key] > 3600:
            _LAST.pop(key, None)


def _minute_count(bucket: str, key: str) -> int:
    dq = _MINUTE[bucket].get(key)
    if not dq:
        return 0
    now = time.time()
    while dq and now - dq[0] > 60:
        dq.popleft()
    return len(dq)


def _hit_minute(bucket: str, key: str):
    _MINUTE[bucket].setdefault(key, deque()).append(time.time())


def _deny(code: str, message: str, *, limit=None, used=None,
          retry_after=None) -> dict:
    return {
        "allowed": False,
        "code": code,
        "message": message,
        "limit": limit,
        "used": used,
        "remaining": 0,
        "retry_after": retry_after,
        "reset_at": _reset_at(),
    }


def _ok(*, limit, used) -> dict:
    remaining = None if limit == 0 else max(0, limit - used)
    return {
        "allowed": True,
        "code": "ok",
        "message": "",
        "limit": limit,
        "used": used,
        "remaining": remaining,
        "retry_after": None,
        "reset_at": _reset_at(),
    }


# ============================================================
# SOHBET KOTASI
# ============================================================
def check_and_acquire_chat(user_id: str, ip: str, is_plus: bool,
                           owner: bool = False) -> dict:
    """Kotayı kontrol eder; uygunsa sayaçları artırır ve in-flight'a ekler.

    Başarılıysa mutlaka `release_chat(user_id)` çağrılmalıdır.
    """
    _reset_if_needed()
    _cleanup()
    user_id = user_id or "anon"
    ip = ip or "unknown"
    now = time.time()

    if GLOBAL_DAILY_REQUESTS > 0 and _STATE["global"] >= GLOBAL_DAILY_REQUESTS:
        return _deny("global_daily", "Bugünlük genel kapasite doldu. Yarın tekrar dene. 🙏",
                     limit=GLOBAL_DAILY_REQUESTS, used=_STATE["global"])

    if not owner and IP_DAILY_LIMIT > 0 and _STATE["ips"].get(ip, 0) >= IP_DAILY_LIMIT:
        return _deny("ip_daily", "Bu ağdan bugünlük yeterince mesaj gönderildi. Yarın devam edebilirsin.",
                     limit=IP_DAILY_LIMIT, used=_STATE["ips"].get(ip, 0))

    if owner:
        daily_limit = OWNER_DAILY_LIMIT  # 0 = sınırsız
    else:
        daily_limit = PLUS_DAILY_LIMIT if is_plus else FREE_DAILY_LIMIT
    used = _STATE["users"].get(user_id, 0)
    if daily_limit > 0 and used >= daily_limit:
        return _deny(
            "user_daily",
            ("Günlük Plus limitine ulaştın. Yarın devam edebilirsin."
             if is_plus else
             "Günlük ücretsiz mesaj limitine ulaştın. Reklam izleyerek devam edebilir veya Plus'a geçebilirsin."),
            limit=daily_limit, used=used,
        )

    if not owner and _minute_count("ips", ip) >= IP_PER_MINUTE:
        return _deny("ip_minute", "Çok hızlı istek gönderiliyor. Birkaç saniye bekleyip tekrar dene.",
                     limit=IP_PER_MINUTE, retry_after=5)

    per_minute = PLUS_PER_MINUTE if is_plus else FREE_PER_MINUTE
    if _minute_count("users", user_id) >= per_minute:
        return _deny("user_minute", "Çok hızlı yazıyorsun 🙂 Birkaç saniye sonra tekrar dene.",
                     limit=per_minute, retry_after=3)

    min_interval = PLUS_MIN_INTERVAL if is_plus else FREE_MIN_INTERVAL
    last = _LAST.get(user_id, 0)
    if last and now - last < min_interval:
        return _deny("interval", "Çok hızlı istek. Bir saniye sonra tekrar dene.",
                     retry_after=max(1, int(min_interval - (now - last)) + 1))

    if _INFLIGHT["global"] >= MAX_CONCURRENT_GLOBAL:
        return _deny("global_busy", "Şu an yoğunluk var, birazdan tekrar dene.",
                     retry_after=3)

    if _INFLIGHT["users"].get(user_id, 0) >= MAX_CONCURRENT_PER_USER:
        return _deny("user_busy", "Önceki cevap hâlâ hazırlanıyor. Bitmesini bekle.",
                     retry_after=2)

    # ---- commit ----
    _STATE["users"][user_id] = used + 1
    _STATE["ips"][ip] = _STATE["ips"].get(ip, 0) + 1
    _STATE["global"] += 1
    _hit_minute("users", user_id)
    _hit_minute("ips", ip)
    _LAST[user_id] = now
    _INFLIGHT["global"] += 1
    _INFLIGHT["users"][user_id] = _INFLIGHT["users"].get(user_id, 0) + 1
    return _ok(limit=daily_limit, used=used + 1)


def release_chat(user_id: str):
    user_id = user_id or "anon"
    if _INFLIGHT["global"] > 0:
        _INFLIGHT["global"] -= 1
    cur = _INFLIGHT["users"].get(user_id, 0)
    if cur > 1:
        _INFLIGHT["users"][user_id] = cur - 1
    else:
        _INFLIGHT["users"].pop(user_id, None)


# ============================================================
# GECE GÖREVİ KOTASI
# ============================================================
def check_night_shift(user_id: str, ip: str, is_plus: bool, owner: bool = False,
                      active_count: int = 0) -> dict:
    _reset_if_needed()
    _cleanup()
    user_id = user_id or "anon"
    ip = ip or "unknown"

    if owner:
        # Sahip günlük kotadan muaf; yine de aynı anda tek aktif görev.
        if active_count >= NS_MAX_ACTIVE_PER_USER:
            return _deny("ns_active", "Aktif bir gece görevin var. Bitmesini bekle veya iptal et.",
                         limit=NS_MAX_ACTIVE_PER_USER, used=active_count)
        return _ok(limit=0, used=0)

    daily_limit = PLUS_NS_DAILY if is_plus else FREE_NS_DAILY
    used = _STATE["ns_users"].get(user_id, 0)
    if used >= daily_limit:
        return _deny(
            "ns_daily",
            ("Günlük gece görevi limitine ulaştın. Yarın devam edebilirsin."
             if is_plus else
             "Ücretsiz günlük gece görevi limitine ulaştın. Plus ile daha fazla görev oluşturabilirsin."),
            limit=daily_limit, used=used,
        )
    if active_count >= NS_MAX_ACTIVE_PER_USER:
        return _deny("ns_active", "Aktif bir gece görevin var. Bitmesini bekle veya iptal et.",
                     limit=NS_MAX_ACTIVE_PER_USER, used=active_count)
    if NS_GLOBAL_DAILY > 0 and _STATE["ns_global"] >= NS_GLOBAL_DAILY:
        return _deny("ns_global", "Bugünlük gece görevi kapasitesi doldu.",
                     limit=NS_GLOBAL_DAILY, used=_STATE["ns_global"])

    _STATE["ns_users"][user_id] = used + 1
    _STATE["ns_ips"][ip] = _STATE["ns_ips"].get(ip, 0) + 1
    _STATE["ns_global"] += 1
    return _ok(limit=daily_limit, used=used + 1)


# ============================================================
# DURUM SNAPSHOT'U
# ============================================================
def usage_snapshot(user_id: str, ip: str, is_plus: bool, owner: bool = False) -> dict:
    _reset_if_needed()
    user_id = user_id or "anon"
    if owner:
        daily_limit = OWNER_DAILY_LIMIT  # 0 = sınırsız
    else:
        daily_limit = PLUS_DAILY_LIMIT if is_plus else FREE_DAILY_LIMIT
    used = _STATE["users"].get(user_id, 0)
    return {
        "daily_limit": daily_limit,
        "used_today": used,
        "remaining": None if daily_limit == 0 else max(0, daily_limit - used),
        "reset_at": _reset_at(),
        "per_minute_limit": PLUS_PER_MINUTE if is_plus else FREE_PER_MINUTE,
        "per_minute_used": _minute_count("users", user_id),
        "night_shift_limit": 0 if owner else (PLUS_NS_DAILY if is_plus else FREE_NS_DAILY),
        "night_shift_used_today": _STATE["ns_users"].get(user_id, 0),
        "global_used_today": _STATE["global"],
    }


# ============================================================
# KALICILIK
# ============================================================
async def limits_load():
    global _STATE
    if not os.path.exists(USAGE_FILE):
        _STATE["date"] = _today()
        return
    try:
        async with aiofiles.open(USAGE_FILE, "r", encoding="utf-8") as f:
            content = await f.read()
        loaded = json.loads(content) if content else {}
        if isinstance(loaded, dict) and loaded.get("date") == _today():
            _STATE.update({
                "date": loaded.get("date", _today()),
                "users": {str(k): int(v) for k, v in (loaded.get("users") or {}).items()},
                "ips": {str(k): int(v) for k, v in (loaded.get("ips") or {}).items()},
                "ns_users": {str(k): int(v) for k, v in (loaded.get("ns_users") or {}).items()},
                "ns_ips": {str(k): int(v) for k, v in (loaded.get("ns_ips") or {}).items()},
                "global": int(loaded.get("global") or 0),
                "ns_global": int(loaded.get("ns_global") or 0),
            })
        else:
            _STATE["date"] = _today()
    except Exception as e:
        print(f"[LIMIT] Yükleme hatası: {e}")
        _STATE["date"] = _today()


async def limits_save():
    async with _LOCK:
        try:
            data = {
                "date": _STATE["date"] or _today(),
                "users": _STATE["users"],
                "ips": _STATE["ips"],
                "ns_users": _STATE["ns_users"],
                "ns_ips": _STATE["ns_ips"],
                "global": _STATE["global"],
                "ns_global": _STATE["ns_global"],
            }
            tmp = USAGE_FILE + ".tmp"
            async with aiofiles.open(tmp, "w", encoding="utf-8") as f:
                await f.write(json.dumps(data, ensure_ascii=False))
            os.replace(tmp, USAGE_FILE)
        except Exception as e:
            print(f"[LIMIT] Kayıt hatası: {e}")
