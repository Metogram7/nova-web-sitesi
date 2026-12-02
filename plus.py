"""Plus abonelik sistemi.

Kalıcı depo: plus_users.json
- Sahip (owner) kullanıcılar PLUS_OWNER_IDS env değişkeninden gelir ve sınırsızdır.
- Diğer kullanıcılar admin uçlarıyla süreli/süresiz plus yapılabilir.
- /api/user_status bu modülü kullanır; frontend yalnızca `is_plus` alanını okur.
"""

import asyncio
import hmac
import json
import os
from datetime import datetime, timedelta, timezone

import aiofiles
from quart import jsonify, request

from config import ADMIN_TOKEN, PLUS_DEFAULT_DAYS, PLUS_FILE, PLUS_OWNER_IDS

# user_id -> {"plan", "active", "expires_at", "source", "note", "updated_at"}
_PLUS: dict[str, dict] = {}
_LOCK = asyncio.Lock()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat(timespec="seconds") if dt else None


def _parse_dt(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


# ============================================================
# SORGULAR
# ============================================================
def is_owner(user_id: str) -> bool:
    return bool(user_id) and user_id in PLUS_OWNER_IDS


def is_plus(user_id: str) -> bool:
    if not user_id:
        return False
    if is_owner(user_id):
        return True
    rec = _PLUS.get(user_id)
    if not rec or rec.get("active") is False:
        return False
    exp = _parse_dt(rec.get("expires_at"))
    if exp is not None and exp <= _utcnow():
        return False
    return True


def plan_of(user_id: str) -> str:
    if is_owner(user_id):
        return "owner"
    return "plus" if is_plus(user_id) else "free"


def plus_expires_at(user_id: str) -> str | None:
    if is_owner(user_id):
        return None
    rec = _PLUS.get(user_id)
    if not rec or not is_plus(user_id):
        return None
    return rec.get("expires_at")


def plus_status_payload(user_id: str) -> dict:
    plan = plan_of(user_id)
    return {
        "userId": user_id,
        "is_plus": plan in ("plus", "owner"),
        "plan": "plus" if plan in ("plus", "owner") else "free",
        "role": plan,
        "unlimited": plan == "owner",
        "plus_expires_at": plus_expires_at(user_id),
    }


# ============================================================
# YÖNETİM
# ============================================================
def grant(user_id: str, days: int | None = None, plan: str = "plus",
          source: str = "manual", note: str = "") -> dict:
    """Kullanıcıya plus verir. days=0 veya None -> varsayılan süre, days<0 -> süresiz."""
    if not user_id:
        raise ValueError("userId gerekli")
    if days is None:
        days = PLUS_DEFAULT_DAYS
    days = int(days)
    expires = None if days < 0 else _utcnow() + timedelta(days=days)
    rec = {
        "plan": plan or "plus",
        "active": True,
        "expires_at": _iso(expires),
        "source": source or "manual",
        "note": (note or "")[:200],
        "updated_at": _iso(_utcnow()),
    }
    _PLUS[user_id] = rec
    return {"userId": user_id, **rec}


def revoke(user_id: str) -> bool:
    rec = _PLUS.get(user_id)
    if not rec:
        return False
    rec["active"] = False
    rec["expires_at"] = _iso(_utcnow())
    rec["updated_at"] = _iso(_utcnow())
    return True


def list_plus() -> list[dict]:
    out = []
    for uid, rec in sorted(_PLUS.items()):
        out.append({"userId": uid, **rec, "is_plus": is_plus(uid)})
    return out


# ============================================================
# KALICILIK
# ============================================================
async def plus_load():
    global _PLUS
    if not os.path.exists(PLUS_FILE):
        _PLUS = {}
        return
    try:
        async with aiofiles.open(PLUS_FILE, "r", encoding="utf-8") as f:
            content = await f.read()
        loaded = json.loads(content) if content else {}
        _PLUS = loaded if isinstance(loaded, dict) else {}
        print(f"[PLUS] {len(_PLUS)} kullanıcı kaydı yüklendi.")
    except Exception as e:
        print(f"[PLUS] Yükleme hatası: {e}")
        _PLUS = {}


async def plus_save():
    async with _LOCK:
        try:
            tmp = PLUS_FILE + ".tmp"
            async with aiofiles.open(tmp, "w", encoding="utf-8") as f:
                await f.write(json.dumps(_PLUS, ensure_ascii=False, indent=2))
            os.replace(tmp, PLUS_FILE)
        except Exception as e:
            print(f"[PLUS] Kayıt hatası: {e}")


# ============================================================
# ADMIN ROUTE'LARI
# ============================================================
def _admin_ok() -> bool:
    if not ADMIN_TOKEN:
        return False
    token = request.headers.get("X-Admin-Token", "")
    return hmac.compare_digest(token, ADMIN_TOKEN)


def _admin_error():
    if not ADMIN_TOKEN:
        return jsonify({"error": "Admin uçları kapalı (ADMIN_TOKEN tanımlı değil)."}), 503
    return jsonify({"error": "Yetkisiz."}), 401


def register_plus_routes(app):
    @app.route("/api/plus/status", methods=["GET"])
    async def plus_status_api():
        user_id = request.args.get("userId", "anon")
        return jsonify(plus_status_payload(user_id)), 200

    @app.route("/api/admin/plus/list", methods=["GET"])
    async def plus_admin_list():
        if not _admin_ok():
            return _admin_error()
        return jsonify({"users": list_plus(), "owners": sorted(PLUS_OWNER_IDS)}), 200

    @app.route("/api/admin/plus/grant", methods=["POST"])
    async def plus_admin_grant():
        if not _admin_ok():
            return _admin_error()
        data = await request.get_json(silent=True) or {}
        user_id = str(data.get("userId", "")).strip()
        if not user_id:
            return jsonify({"error": "userId gerekli"}), 400
        try:
            days = int(data.get("days", PLUS_DEFAULT_DAYS))
        except (TypeError, ValueError):
            return jsonify({"error": "days sayı olmalı"}), 400
        rec = grant(
            user_id,
            days=days,
            plan=str(data.get("plan", "plus")),
            source="admin",
            note=str(data.get("note", "")),
        )
        await plus_save()
        return jsonify({"success": True, "user": rec}), 200

    @app.route("/api/admin/plus/revoke", methods=["POST"])
    async def plus_admin_revoke():
        if not _admin_ok():
            return _admin_error()
        data = await request.get_json(silent=True) or {}
        user_id = str(data.get("userId", "")).strip()
        if not user_id:
            return jsonify({"error": "userId gerekli"}), 400
        if not revoke(user_id):
            return jsonify({"error": "Kayıt bulunamadı"}), 404
        await plus_save()
        return jsonify({"success": True, "userId": user_id}), 200
