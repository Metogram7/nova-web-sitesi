import os
import re

# ============================================================
# DOSYA YOLLARI
# ============================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

def get_path(filename):
    return os.path.join(BASE_DIR, filename)

HISTORY_FILE      = get_path("chat_history.json")
LAST_SEEN_FILE    = get_path("last_seen.json")
CACHE_FILE        = get_path("cache.json")
TOKENS_FILE       = get_path("tokens.json")
SHARED_CHATS_FILE = get_path("shared_chats.json")
NIGHT_SHIFT_FILE  = get_path("night_shift_tasks.json")
PLUS_FILE         = get_path("plus_users.json")
USAGE_FILE        = get_path("usage.json")
REPORTS_FILE      = get_path("reports.json")
ACCOUNT_DELETE_FILE = get_path("account_delete_requests.json")

# Play Console / iletişim adresi (gizlilik politikası sayfasında gösterilir)
CONTACT_EMAIL = os.getenv("CONTACT_EMAIL", "metehanakkaya30@gmail.com").strip()

# Genel yayın adresi (paylaşım linkleri, assetlinks vb.)
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "https://nova-chat-d50f.onrender.com").rstrip("/")
STORE_URL       = os.getenv("STORE_URL", "https://play.google.com/store/apps/details?id=com.novawebb.app")

# ============================================================
# API KEY'LER
# ============================================================
def _env_any(*names, default=""):
    for name in names:
        value = os.getenv(name, "").strip()
        if value:
            return value
    return default


# GEMINI_API_KEY_A eski kurulumlardan kalan bir slottur; farkli
# zamanlarda DeepSeek veya Gemini anahtari icin kullanildi. Hangi
# anahtarin konduguna gore otomatik yonlendirilir:
#   AIza...    -> Gemini
#   sk-or-...  -> OpenRouter (ucretsiz yedek)
#   gsk_...    -> Groq (ucretsiz yedek)
#   sk-...     -> DeepSeek
# Boylece panelde yanlis kutuya konan anahtar da calisir.
_LEGACY_KEY_A = _env_any("GEMINI_API_KEY_A")
_DEEPSEEK_KEY = _env_any("DEEPSEEK_API_KEY")
_OPENROUTER_KEY = _env_any("OPENROUTER_API_KEY")
_GROQ_KEY = _env_any("GROQ_API_KEY")

GEMINI_API_KEYS = [k.strip() for k in [
    os.getenv("GEMINI_API_KEY_B", ""),
    os.getenv("GEMINI_API_KEY_C", ""),
    os.getenv("GEMINI_API_KEY_D", ""),
    os.getenv("GEMINI_API_KEY_E", ""),
    os.getenv("GEMINI_API_KEY_F", ""),
] if k.strip()]

if _LEGACY_KEY_A:
    if _LEGACY_KEY_A.startswith("AIza"):
        GEMINI_API_KEYS.append(_LEGACY_KEY_A)
    elif _LEGACY_KEY_A.startswith("sk-or-") and not _OPENROUTER_KEY:
        _OPENROUTER_KEY = _LEGACY_KEY_A
    elif _LEGACY_KEY_A.startswith("gsk_") and not _GROQ_KEY:
        _GROQ_KEY = _LEGACY_KEY_A
    elif not _DEEPSEEK_KEY:
        _DEEPSEEK_KEY = _LEGACY_KEY_A

# Ayni anahtar birden fazla slota girilmisse tekrar denemesin.
GEMINI_API_KEYS = list(dict.fromkeys(GEMINI_API_KEYS))

DEEPSEEK_API_KEY     = _DEEPSEEK_KEY
COINGECKO_API_KEY    = os.getenv("COINGECKO_API_KEY", "").strip()
EXCHANGERATE_API_KEY = os.getenv("EXCHANGERATE_API_KEY", "").strip()
OPENWEATHER_API_KEY  = os.getenv("OPENWEATHER_API_KEY", "").strip()
NEWS_API_KEY         = os.getenv("NEWS_API_KEY", "").strip()
ALPHA_VANTAGE_KEY    = os.getenv("ALPHA_VANTAGE_KEY", "").strip()
APIFOOTBALL_KEY      = os.getenv("APIFOOTBALL_KEY", "").strip()

# ============================================================
# GEMINI AYARLARI
# ============================================================
GEMINI_MODEL_NAME    = os.getenv("GEMINI_MODEL_NAME", "gemini-2.5-flash-lite")
# Kotasi biten/deprecated modele takilip kalmamak icin sirayla denenen modeller.
GEMINI_MODEL_FALLBACKS = [
    m.strip() for m in os.getenv(
        "GEMINI_MODEL_FALLBACKS", "gemini-2.5-flash,gemini-2.0-flash"
    ).split(",") if m.strip()
]
GEMINI_MODELS = [GEMINI_MODEL_NAME] + [
    m for m in GEMINI_MODEL_FALLBACKS if m != GEMINI_MODEL_NAME
]
GEMINI_REST_URL_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
MODEL_TIMEOUT_SECS   = 18
GEN_DEADLINE_SECS    = int(os.getenv("GEN_DEADLINE_SECS", "45"))
REPORT_TIMEOUT_SECS  = int(os.getenv("REPORT_TIMEOUT_SECS", "60"))
LIVE_DATA_TIMEOUT_SECS = 12
KEY_COOLDOWN_SECS    = 60

# ============================================================
# DEEPSEEK AYARLARI (GEMINI_API_KEY_A slot'u kullanılır)
# ============================================================
DEEPSEEK_MODEL_NAME    = "deepseek-chat"
DEEPSEEK_REST_URL      = "https://api.deepseek.com/v1/chat/completions"

# ============================================================
# EK SAGLAYICI (OpenAI uyumlu: OpenRouter, Groq, Cerebras...)
# ============================================================
# DeepSeek (bakiye) ve Gemini (kota/anahtar) birlikte duser
# durumda devreye giren ucretsiz yedek. API anahtari girilmeyen
# slot tamamen atlanir; kod degisikligi gerekmez.
#
# Slot 1 - OpenRouter: https://openrouter.ai/keys
#   OPENROUTER_API_KEY=sk-or-...
#   Varsayilan model "openrouter/free": ucretsiz modelleri
#   otomatik secer, tek tek model adi takip etmek gerekmez.
# Slot 2 - Groq: https://console.groq.com/keys
#   GROQ_API_KEY=gsk_...
# Slot 3 - Herhangi bir OpenAI uyumlu servis
#   FALLBACK_API_KEY_3 + FALLBACK_BASE_URL_3 + FALLBACK_MODELS_3
def _env_any(*names, default=""):
    for name in names:
        value = os.getenv(name, "").strip()
        if value:
            return value
    return default


def _fallback_slot(num, name, resolved_key, url_env, model_env, default_url, default_models):
    key = (resolved_key or _env_any(f"FALLBACK_API_KEY_{num}")).strip()
    if not key:
        return None
    url = _env_any(url_env, f"FALLBACK_BASE_URL_{num}", default=default_url)
    models_raw = _env_any(model_env, f"FALLBACK_MODELS_{num}", default=default_models)
    models = [m.strip() for m in models_raw.split(",") if m.strip()]
    if not url or not models:
        return None
    return {"name": name, "key": key, "url": url, "models": models}


FALLBACK_PROVIDERS = [
    p for p in [
        _fallback_slot(
            1, "openrouter", _OPENROUTER_KEY,
            "OPENROUTER_BASE_URL", "OPENROUTER_MODELS",
            "https://openrouter.ai/api/v1/chat/completions",
            "openrouter/free",
        ),
        _fallback_slot(
            2, "groq", _GROQ_KEY,
            "GROQ_BASE_URL", "GROQ_MODELS",
            "https://api.groq.com/openai/v1/chat/completions",
            "llama-3.3-70b-versatile,llama-3.1-8b-instant",
        ),
        _fallback_slot(
            3, "fallback", _env_any("FALLBACK_API_KEY_3"),
            "FALLBACK_BASE_URL_3", "FALLBACK_MODELS_3",
            "", "",
        ),
    ] if p
]

# Yedek saglayici varsa Gemini denemelerine ayrilan sure kisaltilir;
# Boylece toplam sure siniri icinde yedege de sans kalir.
FALLBACK_TIMEOUT_SECS = int(os.getenv("FALLBACK_TIMEOUT_SECS", "20"))

# ============================================================
# CACHE AYARLARI
# ============================================================
RESP_CACHE_TTL   = int(os.getenv("RESP_CACHE_TTL", "600"))
RESP_CACHE_MAX   = int(os.getenv("RESP_CACHE_MAX", "500"))
SEARCH_CACHE_TTL = int(os.getenv("SEARCH_CACHE_TTL", "180"))
SEARCH_CACHE_MAX = int(os.getenv("SEARCH_CACHE_MAX", "1000"))

# ============================================================
# PLUS SİSTEMİ
# ============================================================
# Sahibine/ekiplere sınırsız erişim. Virgülle ayrılmış kullanıcı ID'leri.
# Eski isim (PLUS_USER_IDS) ile geriye dönük uyumludur.
PLUS_OWNER_IDS = {
    x.strip() for x in
    (os.getenv("PLUS_OWNER_IDS") or os.getenv("PLUS_USER_IDS", "")).split(",")
    if x.strip()
}
PLUS_DEFAULT_DAYS = int(os.getenv("PLUS_DEFAULT_DAYS", "30"))
# Admin uçlarını koruyan token. Boşsa admin uçları kapalıdır.
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "").strip()

# ============================================================
# KOTA / RATE LIMIT (maliyet kontrolü)
# ============================================================
FREE_DAILY_LIMIT   = int(os.getenv("FREE_DAILY_LIMIT", "40"))
PLUS_DAILY_LIMIT   = int(os.getenv("PLUS_DAILY_LIMIT", "300"))
OWNER_DAILY_LIMIT  = int(os.getenv("OWNER_DAILY_LIMIT", "0"))   # 0 = sınırsız

FREE_PER_MINUTE    = int(os.getenv("FREE_PER_MINUTE", "8"))
PLUS_PER_MINUTE    = int(os.getenv("PLUS_PER_MINUTE", "30"))
FREE_MIN_INTERVAL  = float(os.getenv("FREE_MIN_INTERVAL", "0.8"))
PLUS_MIN_INTERVAL  = float(os.getenv("PLUS_MIN_INTERVAL", "0.2"))

IP_PER_MINUTE      = int(os.getenv("IP_PER_MINUTE", "40"))
IP_DAILY_LIMIT     = int(os.getenv("IP_DAILY_LIMIT", "300"))

MAX_CONCURRENT_PER_USER = int(os.getenv("MAX_CONCURRENT_PER_USER", "2"))
MAX_CONCURRENT_GLOBAL   = int(os.getenv("MAX_CONCURRENT_GLOBAL", "24"))
GLOBAL_DAILY_REQUESTS   = int(os.getenv("GLOBAL_DAILY_REQUESTS", "5000"))

FREE_NS_DAILY  = int(os.getenv("FREE_NS_DAILY", "1"))
PLUS_NS_DAILY  = int(os.getenv("PLUS_NS_DAILY", "3"))
NS_MAX_ACTIVE_PER_USER = int(os.getenv("NS_MAX_ACTIVE_PER_USER", "1"))
NS_GLOBAL_DAILY = int(os.getenv("NS_GLOBAL_DAILY", "100"))

# ============================================================
# İÇERİK LİMİTLERİ (token/maliyet koruması)
# ============================================================
FREE_MAX_INPUT_CHARS  = int(os.getenv("FREE_MAX_INPUT_CHARS", "4000"))
PLUS_MAX_INPUT_CHARS  = int(os.getenv("PLUS_MAX_INPUT_CHARS", "8000"))
FREE_MAX_IMAGE_BYTES  = int(os.getenv("FREE_MAX_IMAGE_BYTES", str(10 * 1024 * 1024)))
PLUS_MAX_IMAGE_BYTES  = int(os.getenv("PLUS_MAX_IMAGE_BYTES", str(16 * 1024 * 1024)))
MAX_REQUEST_BYTES     = int(os.getenv("MAX_REQUEST_BYTES", str(20 * 1024 * 1024)))

FREE_MAX_OUTPUT_TOKENS = int(os.getenv("FREE_MAX_OUTPUT_TOKENS", "800"))
PLUS_MAX_OUTPUT_TOKENS = int(os.getenv("PLUS_MAX_OUTPUT_TOKENS", "1600"))
FREE_HISTORY_MESSAGES  = int(os.getenv("FREE_HISTORY_MESSAGES", "8"))
PLUS_HISTORY_MESSAGES  = int(os.getenv("PLUS_HISTORY_MESSAGES", "16"))
FREE_HISTORY_CHARS     = int(os.getenv("FREE_HISTORY_CHARS", "3000"))
PLUS_HISTORY_CHARS     = int(os.getenv("PLUS_HISTORY_CHARS", "6000"))

MAX_HISTORY_MESSAGES   = int(os.getenv("MAX_HISTORY_MESSAGES", "40"))
MAX_CHATS_PER_USER     = int(os.getenv("MAX_CHATS_PER_USER", "50"))
SHARE_TTL_DAYS         = int(os.getenv("SHARE_TTL_DAYS", "30"))
SHARE_MAX_MESSAGES     = int(os.getenv("SHARE_MAX_MESSAGES", "100"))

_NO_CACHE_RE = re.compile(
    r"(saat|bugün|şimdi|anlık|dolar|euro|bitcoin|btc|hava|fiyat|kur|"
    r"skor|maç|borsa|hisse|haber|deprem|puan\s*durumu)",
    re.IGNORECASE | re.UNICODE,
)

def is_cacheable(msg: str) -> bool:
    return not _NO_CACHE_RE.search(msg)

# ============================================================
# USER AGENT POOL
# ============================================================
UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_3) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64; rv:123.0) Gecko/20100101 Firefox/123.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:124.0) Gecko/20100101 Firefox/124.0",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_3 like Mac OS X) AppleWebKit/605.1.15 Version/17.3 Mobile/15E148 Safari/604.1",
]

# ============================================================
# SCRAPER KURALLARI
# ============================================================
SCRAPER_RULES = [
    (r"(dolar|euro|sterlin|gbp|usd|eur|kur|döviz|frank|yen|riyal|ruble)", ["exchange", "alpha_vantage", "ddg_html"]),
    (r"(bitcoin|btc|ethereum|eth|kripto|bnb|solana|dogecoin|coin|xrp|cardano|ada)", ["crypto", "ddg_html"]),
    (r"(bist|borsa\s*istanbul|thyao|thy|garan|akbnk|garanti|akbank|yapı\s*kredi|ykbnk|arçelik|arclk|ereğli|eregl|aselsan|asels|tupraş|tuprs|sabancı|sahol|koç|kchol|bimas|bim|migros)", ["bist", "ddg_html"]),
    (r"(altın|gram\s*altın|çeyrek\s*altın|gold|gümüş|petrol|emtia)", ["yahoo", "exchange"]),
    (r"(nasdaq|s&p|dow\s*jones|apple\s*hisse|tesla\s*hisse|nvidia\s*hisse)", ["yahoo"]),
    (r"(hava\s*durumu|hava\s*nasıl|kaç\s*derece|sıcaklık|yağmur\s*var|kar\s*var|rüzgar|nem\s*oranı)", ["weather"]),
    (r"(iftar|sahur|namaz\s*vakti|ezan|imsak|akşam\s*ezanı)", ["prayer"]),
    (r"saat\s*kaç", ["clock"]),
    (r"(deprem|sarsıntı|kandilli|richter|kaç\s*şiddet)", ["earthquake", "gnews"]),
    (r"(puan\s*durumu|puan\s*tablosu|süper\s*lig\s*(sıra|puan|lider|kaçıncı))", ["sporx", "ddg_html"]),
    (r"(fenerbahçe|galatasaray|beşiktaş|trabzonspor|başakşehir|sivasspor|konyaspor|alanyaspor|kasımpaşa|antalyaspor)", ["flashscore", "mackolik", "gnews", "apifootball"]),
    (r"(maç\s*sonuç|skor\s*kaç|kim\s*kazandı|bitti\s*mi|gol\s*attı|transfer\s*haberi)", ["flashscore", "mackolik", "gnews", "apifootball"]),
    (r"(son\s*dakika|breaking|acil\s*haber|flaş)", ["rss_news", "gnews", "newsapi"]),
    (r"(gündem|ne\s*oluyor|bugün\s*ne\s*var|haberler|önemli\s*haber)", ["rss_news", "gnews", "turkish_news", "newsapi"]),
    (r"(nedir|kimdir|nerede|ne\s*zaman|tarihçe|hakkında|tarihi)", ["wikipedia", "ddg_instant"]),
    (r"(seçim|cumhurbaşkanı|bakan|hükümet|tbmm|meclis).*(güncel|son|bugün|şu\s*an)", ["rss_news", "gnews"]),
    (r"(ekonomi|enflasyon|faiz|tüfe|büyüme|gdp|gsyh).*(son|güncel|bugün|açıklandı)", ["rss_news", "ddg_html"]),
]
DEFAULT_SCRAPERS = ["ddg_instant", "ddg_html"]

# ============================================================
# ARAMA GEREKLİLİK KONTROLÜ
# ============================================================
MUST_SEARCH = [
    r"(puan\s*durumu|puan\s*tablosu|lig\s*sıralaması|süper\s*lig)",
    r"(fenerbahçe|galatasaray|beşiktaş|trabzonspor|başakşehir|sivasspor|konyaspor|antalyaspor|alanyaspor)",
    r"(maç\s*sonuç|skor\s*kaç|kim\s*kazandı|bitti\s*mi|gol\s*attı|transfer)",
    r"(dolar|euro|sterlin|gbp|usd|eur|kur|döviz|altın|gram\s*altın|çeyrek|gümüş|petrol)",
    r"(bitcoin|btc|ethereum|eth|kripto|bnb|solana|dogecoin|coin|xrp)",
    r"(bist|borsa\s*istanbul|borsa|hisse|thyao|garan|akbnk|garanti|akbank)",
    r"(nasdaq|s&p|dow|tesla|apple|nvidia|amazon|meta).*(hisse|fiyat|bugün)",
    r"(hava\s*durumu|hava\s*nasıl|kaç\s*derece|sıcaklık|yağmur\s*var|kar\s*var)",
    r"saat\s*kaç",
    r"(iftar|sahur|namaz\s*vakti|ezan|imsak)",
    r"(son\s*dakika|breaking|gündem|bugün\s*ne\s*oldu)",
    r"(haber|gelişme|açıkladı|duyurdu|atandı|istifa).*(bugün|şu\s*an|son)",
    r"(deprem|sarsıntı|richter|kandilli)",
    r"(enflasyon|faiz|tüfe|büyüme).*(son|güncel|açıklandı|kaç)",
    r"(şu\s*an|şimdi|bugün|anlık|güncel|en\s*son).*(ne|kim|kaç|nasıl|nerede|hangi)",
    r"(kim|ne|kaç).*(şu\s*an|şimdi|bugün|güncel|hâlâ|hala)",
]

NO_SEARCH = [
    r"(nasıl\s+yapılır|nasıl\s+çalışır|nasıl\s+yapabilirim)",
    r"(ne\s+demek|anlamı\s+nedir|tanımı\s+nedir|ne\s+anlama\s+gelir)",
    r"(tarihçe|tarihi|eskiden|antik|kadim|m\.ö|milattan)",
    r"(neden|niçin|niye\s+böyle)",
    r"(kod\s+yaz|program\s+yaz|python|javascript|html|css|örnek\s+kod|algoritma)",
    r"(şiir\s+yaz|hikaye\s+yaz|masal|roman|kompozisyon|metin\s+yaz)",
    r"(matematik|hesapla|kaçtır|toplam|çarp|böl|integral|türev|denklem)",
    r"(tarif\s+ver|nasıl\s+pişirilir|malzeme\s+listesi|yemek\s+tarifi)",
    r"(felsefe|teori|kavram|ilke|prensip|ideoloji)",
]
