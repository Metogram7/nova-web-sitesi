import re
import asyncio
from datetime import datetime, timezone, timedelta

from config import SCRAPER_RULES, DEFAULT_SCRAPERS, LIVE_DATA_TIMEOUT_SECS, MUST_SEARCH, NO_SEARCH
from cache import cache_get, cache_set
from . import general, finance, news, sports, weather

SCRAPER_REGISTRY = {
    "ddg_instant": general.scrape_ddg_instant,
    "ddg_html": general.scrape_ddg_html,
    "bing": general.scrape_bing,
    "gnews": news.scrape_google_news_rss,
    "exchange": finance.scrape_exchange_rate,
    "crypto": finance.scrape_coingecko,
    "yahoo": finance.scrape_yahoo_finance,
    "bist": finance.scrape_bist,
    "turkish_news": news.scrape_turkish_news_sites,
    "sporx": sports.scrape_sporx_table,
    "espn": sports.scrape_espn_table,
    "espn_scores": sports.scrape_espn_scores,
    "mackolik": sports.scrape_mackolik,
    "flashscore": sports.scrape_flashscore,
    "weather": weather.scrape_weather,
    "prayer": weather.scrape_prayer_times,
    "clock": general.get_clock,
    "earthquake": general.scrape_earthquake,
    "wikipedia": general.scrape_wikipedia,
    "rss_news": news.scrape_rss_news,
    "newsapi": general.scrape_newsapi,
    "alpha_vantage": finance.scrape_alpha_vantage,
    "apifootball": sports.scrape_apifootball,
}


async def run_scrapers(query, names, sess):
    tasks = []
    for n in dict.fromkeys(names):
        fn = SCRAPER_REGISTRY.get(n)
        if fn:
            tasks.append(asyncio.ensure_future(fn(query, sess)))
    if not tasks:
        return []
    # Onemli: yavas bir scraper tum sonuclari cope attirmasin. Suresi dolan
    # gorevler iptal edilir, tamamlananlarin sonucu yine de kullanilir.
    done, pending = await asyncio.wait(tasks, timeout=LIVE_DATA_TIMEOUT_SECS)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
    results = []
    for task in tasks:
        if task not in done or task.cancelled() or task.exception() is not None:
            continue
        value = task.result()
        if isinstance(value, list):
            results.extend(value)
    return results


# Yapisal/kesin veriler her zaman arama motoru metinlerinden once gelmeli.
# Aksi halde "Dolar arsivi; guncel fiyati..." gibi SEO metinleri listeyi doldurup
# gercek kur/skor bilgisini 600 karakterlik limite sokmuyordu.
SOURCE_PRIORITY = [
    "system_clock", "exchangerate_api", "frankfurter", "tcmb", "alpha_vantage", "bigpara",
    "coingecko", "coinbase", "kraken", "binance", "yahoo_finance", "yahoo_bist",
    "sporx_table", "mackolik_match", "mackolik_live", "mackolik_table", "flashscore", "apifootball",
    "open_meteo", "open_meteo_daily", "aladhan_api", "kandilli", "weather", "prayer",
    "gnews", "rss_news", "turkish_news", "newsapi",
    "ddg_instant", "ddg_abstract", "ddg_topic", "wikipedia_tr", "ddg_html", "bing",
]
_PRIORITY_RANK = {name: i for i, name in enumerate(SOURCE_PRIORITY)}

# Bu kaynaklar "dogrulanmis tek bir sayi/bilgi" dondurur.
STRUCTURED_SOURCES = {
    "system_clock", "exchangerate_api", "frankfurter", "tcmb", "alpha_vantage", "bigpara",
    "coingecko", "coinbase", "kraken", "binance", "yahoo_finance", "yahoo_bist",
    "sporx_table", "mackolik_match", "mackolik_live", "mackolik_table", "flashscore",
    "apifootball", "open_meteo", "open_meteo_daily", "aladhan_api", "kandilli", "weather", "prayer",
}

# Kullanici bu tur sorularda kesin veri bekler; arama motoru SEO metinleriyle
# cevap verilirse model uydurmaya basliyor.
_EXACT_DATA_RE = re.compile(
    r"(puan\s*durumu|puan\s*tablosu|siralama|sıralama|skor|mac\s*sonuc|maç\s*sonuç|"
    r"kim\s*kazandi|kim\s*kazandı|bitti\s*mi|kac\s*tl|kaç\s*tl|ne\s*kadar|kur|fiyat|"
    r"borsa|hisse|hava\s*durumu|kac\s*derece|kaç\s*derece|saat\s*kac|saat\s*kaç|"
    r"kac\s*dolar|kaç\s*dolar|dolar|euro|bitcoin|btc)",
    re.IGNORECASE | re.UNICODE,
)


def needs_exact_data(query: str) -> bool:
    return bool(_EXACT_DATA_RE.search(query or ""))



def _fallback_raw(items, max_chars=1500):
    ordered = sorted(items, key=lambda r: _PRIORITY_RANK.get(r.get("src", ""), 999))
    parts, seen, total = [], set(), 0
    for r in ordered:
        s = (r.get("snippet") or "").strip()
        if not s:
            continue
        key = s[:70]
        if key in seen:
            continue
        seen.add(key)
        parts.append(s)
        total += len(s) + 3
        if total >= max_chars:
            break
    return " | ".join(parts)[:max_chars] if parts else ""


async def fetch_live_data_full(query, sess):
    cached = cache_get(query)
    if cached:
        return cached
    msg = query.lower()
    # Deterministik + oncelikli sira: set() kullanildiginda siralama her
    # process'te degisiyordu ve gercek veri bazen kesilip atiliyordu.
    selected = list(DEFAULT_SCRAPERS)
    for pattern, scrapers in SCRAPER_RULES:
        if re.search(pattern, msg):
            for name in scrapers:
                if name not in selected:
                    selected.append(name)
    print(f"[WEB] '{query}' -> scraper'lar: {selected}")
    try:
        results = await asyncio.wait_for(
            run_scrapers(query, selected, sess),
            timeout=LIVE_DATA_TIMEOUT_SECS,
        )
    except asyncio.TimeoutError:
        print(f"[!] Web toplama timeout ({LIVE_DATA_TIMEOUT_SECS}s): {query}")
        results = []
    if len(results) < 2:
        print(f"[!] Az sonuc ({len(results)}), Bing ekleniyor...")
        try:
            results.extend(await asyncio.wait_for(general.scrape_bing(query, sess), timeout=4))
        except asyncio.TimeoutError:
            print("[!] Bing fallback timeout")
    seen, unique = set(), []
    for r in results:
        k = r.get("snippet", "")[:70]
        if k and k not in seen:
            seen.add(k)
            unique.append(r)
    print(f"[DATA] {len(unique)} benzersiz sonuc")
    if not unique:
        return ""
    if needs_exact_data(query) and not any(r.get("src") in STRUCTURED_SOURCES for r in unique):
        print("[!] Kesin veri istendi ama yapisal kaynak donmedi; uydurma engellendi.")
        return ""
    summary = _fallback_raw(unique)
    if summary:
        cache_set(query, summary)
    return summary


async def should_search(message, sess):
    msg = message.lower().strip()
    for pat in NO_SEARCH:
        if re.search(pat, msg):
            return False, ""
    for pat in MUST_SEARCH:
        if re.search(pat, msg):
            return True, _optimize_query(message, msg)
    return False, ""


def _optimize_query(original, msg):
    today = datetime.now(timezone(timedelta(hours=3))).strftime("%d.%m.%Y")
    teams = ["fenerbahçe", "galatasaray", "beşiktaş", "trabzonspor", "başakşehir",
             "sivasspor", "konyaspor", "antalyaspor", "alanyaspor"]

    # 1) Puan durumu / siralamasi -> ligi KORUYARAK ara.
    #    (Eskiden her "puan durumu" sorgusu "super lig"e cevrilip
    #     "premier lig puan durumu" sorusuna yanlis veri veriyordu.)
    if re.search(r"(puan\s*durumu|puan\s*tablosu|s[iı]ralama|sıra\s*durumu|lider)", msg):
        _, league_label = sports.detect_league(msg)
        return f"{league_label} puan durumu {today}"

    # 2) Kripto, dovizden ONCE kontrol edilmeli.
    #    "bitcoin kac dolar?" sorusu "dolar TL kuru"na cevriliyordu.
    if re.search(r"(bitcoin|btc|ethereum|eth|kripto|bnb|solana|dogecoin|xrp|cardano|coin)", msg):
        return f"{original} güncel fiyat USD TRY {today}"

    # 3) Doviz / emtia
    if re.search(r"(altın|gram\s*altın|çeyrek)", msg):     return f"gram altın fiyatı {today}"
    if re.search(r"(dolar|usd)", msg):                     return f"dolar TL kuru anlık {today}"
    if re.search(r"(euro|eur)", msg):                      return f"euro TL kuru anlık {today}"
    if re.search(r"(sterlin|gbp)", msg):                   return f"sterlin TL kuru anlık {today}"

    # 4) Takim / mac
    for team in teams:
        if team in msg:
            return f"{team} son maç sonucu {today}"

    if "saat kaç" in msg:                                  return "türkiye saat"
    if re.search(r"(son\s*dakika|haber)", msg):            return f"{original} {today}"
    return original
