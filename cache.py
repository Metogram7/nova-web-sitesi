import hashlib
import time

from config import (
    RESP_CACHE_TTL, RESP_CACHE_MAX, SEARCH_CACHE_TTL, SEARCH_CACHE_MAX,
)


class _TTLCache:
    def __init__(self, ttl, max_size=None):
        self._store: dict[str, tuple[str, float]] = {}
        self.ttl = ttl
        self.max_size = max_size

    @staticmethod
    def _key(text: str) -> str:
        return hashlib.sha256(text.strip().lower().encode("utf-8", "ignore")).hexdigest()

    def _purge_expired(self):
        now = time.time()
        expired = [k for k, (_, ts) in self._store.items() if now - ts >= self.ttl]
        for k in expired:
            self._store.pop(k, None)

    def get(self, text: str) -> str | None:
        k = self._key(text)
        if k in self._store:
            val, ts = self._store[k]
            if time.time() - ts < self.ttl:
                return val
            del self._store[k]
        return None

    def set(self, text: str, value: str):
        # Periyodik temizlik: süresi geçmiş kayıtlar bellekte birikmesin.
        if len(self._store) > 32 and len(self._store) % 32 == 0:
            self._purge_expired()
        if self.max_size and len(self._store) >= self.max_size:
            self._purge_expired()
            if len(self._store) >= self.max_size:
                oldest = min(self._store, key=lambda k: self._store[k][1])
                del self._store[oldest]
        self._store[self._key(text)] = (value, time.time())

    def clear(self):
        self._store.clear()

    def __len__(self):
        return len(self._store)


_resp_cache = _TTLCache(ttl=RESP_CACHE_TTL, max_size=RESP_CACHE_MAX)
_search_cache = _TTLCache(ttl=SEARCH_CACHE_TTL, max_size=SEARCH_CACHE_MAX)


def resp_cache_get(msg: str) -> str | None:
    return _resp_cache.get(msg)


def resp_cache_set(msg: str, response: str):
    if response:
        _resp_cache.set(msg, response)


def make_resp_key(message: str, conversation=None, custom_prompt: str = "", is_plus: bool = False) -> str:
    """Cevap cache anahtarı.

    Sadece mesaj metni değil; son 2 mesaj ve özel talimat da anahtara girer.
    Böylece aynı soru farklı bağlamlarda yanlış cevap dönmez.
    """
    h = hashlib.sha256()
    h.update(("p" if is_plus else "f").encode())
    h.update(b"|")
    h.update(message.strip().lower().encode("utf-8", "ignore"))
    for m in (conversation or [])[-2:]:
        h.update(b"|")
        h.update(str(m.get("sender", "")).encode("utf-8", "ignore"))
        h.update(b":")
        h.update(str(m.get("message", ""))[:300].lower().encode("utf-8", "ignore"))
    if custom_prompt:
        h.update(b"|c:")
        h.update(custom_prompt[:300].lower().encode("utf-8", "ignore"))
    return h.hexdigest()


def resp_cache_get_key(key: str) -> str | None:
    return _resp_cache.get(key)


def resp_cache_set_key(key: str, response: str):
    if response:
        _resp_cache.set(key, response)


def cache_get(query: str) -> str | None:
    return _search_cache.get(query)


def cache_set(query: str, result: str):
    if result:
        _search_cache.set(query, result)
