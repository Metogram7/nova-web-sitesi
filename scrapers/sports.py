import json
import re

from config import APIFOOTBALL_KEY
from utils import clean_html, safe_get, safe_get_bytes, rand_headers


# Mackolik sayfasi JS ile degil, SSR ile geliyor:
#  - puan durumu tablosu <tr data-team-name="..."> olarak HTML'de
#  - oynanan maclar ise <script> icindeki JSON'da (HTML-escaped) duruyor
# Eski "match-home" / "event__match" secicileri artik sayfada yok.
MACKOLIK_STANDINGS_URL = (
    "https://www.mackolik.com/puan-durumu/"
    "t%C3%BCrkiye-s%C3%BCper-lig/482ofyysbdbeoxauk19yg7tdt"
)

SPOR_TAKIMLARI = [
    "fenerbahçe", "galatasaray", "beşiktaş", "trabzonspor", "başakşehir",
    "sivasspor", "konyaspor", "antalyaspor", "alanyaspor", "kasımpaşa",
    "kayserispor", "göztepe", "samsunspor", "rizespor", "gaziantep",
    "kocaelispor", "eyüpspor", "gençlerbirliği", "amed", "çorum",
]

_MATCH_RE = re.compile(
    r'"date_time_utc":"([^"]+)","match_time":"[^"]*","status":"([^"]*)",'
    r'"fts_A":(\d+|null),"fts_B":(\d+|null),"hts_A":(\d+|null),"hts_B":(\d+|null),'
    r'"team_A":\{[^{}]*?"name":"([^"]*)".*?"team_B":\{[^{}]*?"name":"([^"]*)"',
    re.S,
)
_ROW_RE = re.compile(r'<tr[^>]*data-team-name="([^"]+)"[^>]*>(.*?)</tr>', re.S)
_TD_RE = re.compile(r'<td[^>]*>(.*?)</td>', re.S)


def _norm(text: str) -> str:
    text = (text or "").lower()
    for a, b in (("ı", "i"), ("ş", "s"), ("ğ", "g"), ("ü", "u"),
                 ("ö", "o"), ("ç", "c"), ("â", "a"), ("î", "i")):
        text = text.replace(a, b)
    return re.sub(r"\s+", " ", text).strip()


def _json_text(value: str) -> str:
    """JSON icindeki \\u00e7 gibi kacislari cozer."""
    try:
        return json.loads(f'"{value}"')
    except Exception:
        return value


def _find_team(msg: str) -> str | None:
    n = _norm(msg)
    for team in SPOR_TAKIMLARI:
        if _norm(team) in n:
            return _norm(team)
    return None


def _find_team_raw(msg: str) -> str | None:
    """Kullanicinin yazdigi takim adini Turkce haliyle dondurur."""
    n = _norm(msg)
    for team in SPOR_TAKIMLARI:
        if _norm(team) in n:
            return team
    return None


def _wants_table(msg: str) -> bool:
    n = _norm(msg)
    return any(w in n for w in ("puan durumu", "puan tablosu", "siralama", "lider", "kacinci"))


async def _fetch_mackolik(sess) -> str:
    status, html = await safe_get(
        sess, MACKOLIK_STANDINGS_URL,
        headers=rand_headers({"Referer": "https://www.mackolik.com/", "Accept": "text/html"}),
        timeout=10,
    )
    if status != 200 or not html:
        return ""
    return html


def _parse_matches(html: str) -> list[dict]:
    text = html.replace("&quot;", '"').replace("&amp;", "&")
    matches = []
    for date_s, status, fa, fb, _ha, _hb, team_a, team_b in _MATCH_RE.findall(text):
        if status != "Played" or fa == "null" or fb == "null":
            continue
        matches.append({
            "date": date_s[:10],
            "home": _json_text(team_a),
            "away": _json_text(team_b),
            "score": f"{fa}-{fb}",
        })
    return matches


def _parse_table(html: str) -> list[str]:
    """O | +/- | G | B | M | A | Y | Av | P"""
    rows = []
    for idx, (team, block) in enumerate(_ROW_RE.findall(html), start=1):
        cells = [clean_html(c) for c in _TD_RE.findall(block)]
        values = [c for c in cells[3:] if re.fullmatch(r"-?\d+", c)]
        if len(values) < 8:
            continue
        o, _pm, g, b, m, a, y, av, p = (values + ["?"] * 9)[:9]
        rows.append(
            f"{idx}. {clean_html(team)} | O:{o} G:{g} B:{b} M:{m} A:{a} Y:{y} Av:{av} P:{p}"
        )
    return rows


async def scrape_mackolik(query, sess):
    results = []
    msg = query.lower()
    team = _find_team(msg)
    wants_table = _wants_table(msg)
    n = _norm(msg)
    do_score = bool(team) or any(
        w in n for w in ("mac", "skor", "sonuc", "kazandi", "bitti", "gol", "fikstur")
    )
    if not do_score and not wants_table:
        return results

    html = await _fetch_mackolik(sess)
    if not html:
        return results

    if do_score:
        matches = _parse_matches(html)
        if team:
            matches = [m for m in matches
                       if team in _norm(m["home"]) or team in _norm(m["away"])]
        matches.sort(key=lambda m: m["date"], reverse=True)
        for m in matches[:3]:
            results.append({
                "snippet": f"[{m['date']}] {m['home']} {m['score']} {m['away']}",
                "src": "mackolik_match",
            })

    if wants_table or not results:
        rows = _parse_table(html)
        for row in rows[:6]:
            results.append({"snippet": row, "src": "mackolik_table"})
        if team:
            for row in rows:
                if team in _norm(row):
                    results.append({"snippet": row, "src": "mackolik_table"})
                    break
    return results


# ------------------------------------------------------------
# SPORX PUAN DURUMU (hizli + tum buyuk ligler, ~280KB SSR sayfa)
# Mackolik sayfasi 3.3MB ve bazen datacenter IP'lerden bloklanabiliyor;
# puan durumu icin sporx birincil kaynak.
# ------------------------------------------------------------
SPORX_LEAGUES = [
    (("premier lig", "premier league", "ingiltere"), "ingiltere-premier-lig", "Premier Lig"),
    (("la liga", "ispanya"), "ispanya-la-liga", "La Liga"),
    (("serie a", "italya"), "italya-serie-a", "Serie A"),
    (("bundesliga", "almanya"), "almanya-bundesliga", "Bundesliga"),
    (("ligue 1", "fransa"), "fransa-ligue-1", "Ligue 1"),
    (("şampiyonlar ligi", "sampiyonlar ligi", "şampiyonlar"), "sampiyonlar-ligi", "Şampiyonlar Ligi"),
    (("süper lig", "super lig", "türkiye", "turkiye"), "turkiye-super-lig", "Süper Lig"),
]
DEFAULT_LEAGUE = ("turkiye-super-lig", "Süper Lig")

_SPORX_BODY_RE = re.compile(r'<tbody id="genel"[^>]*>(.*?)</tbody>', re.S)
_SPORX_ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
_SPORX_TEAM_RE = re.compile(r'class="td-team"[^>]*>.*?<a[^>]*>(.*?)</a>', re.S)


def detect_league(query: str) -> tuple[str, str]:
    """(sporx slug, okunabilir lig adi)"""
    n = _norm(query)
    for keys, slug, label in SPORX_LEAGUES:
        if any(_norm(k) in n for k in keys):
            return slug, label
    return DEFAULT_LEAGUE


def _parse_sporx_table(html: str) -> list[str]:
    body = _SPORX_BODY_RE.search(html)
    if not body:
        return []
    rows = []
    for row in _SPORX_ROW_RE.findall(body.group(1)):
        team_m = _SPORX_TEAM_RE.search(row)
        if not team_m:
            continue
        cells = [clean_html(c) for c in _TD_RE.findall(row)]
        values = [c for c in cells if re.fullmatch(r"-?\d+", c)]
        if len(values) < 9:
            continue
        rank, o, g, b, m, a, y, av, p = values[:9]
        rows.append(
            f"{rank}. {clean_html(team_m.group(1))} | O:{o} G:{g} B:{b} M:{m} A:{a} Y:{y} Av:{av} P:{p}"
        )
    return rows


async def scrape_sporx_table(query, sess):
    if not _wants_table(query):
        return []
    slug, label = detect_league(query)
    status, raw = await safe_get_bytes(
        sess, f"https://www.sporx.com/{slug}-puan-durumu",
        headers=rand_headers({"Accept": "text/html"}), timeout=12,
    )
    if status != 200 or not raw:
        return []
    html = raw.decode("iso-8859-9", "replace")
    rows = _parse_sporx_table(html)
    if not rows:
        return []
    results = [
        {"snippet": f"{label} puan durumu: {row}", "src": "sporx_table"}
        for row in rows[:6]
    ]
    team = _find_team(query)
    if team:
        for row in rows:
            if team in _norm(row):
                results.append({"snippet": f"{label} puan durumu: {row}", "src": "sporx_table"})
                break
    return results


# ------------------------------------------------------------
# ESPN (JSON API) — puan durumu + mac sonucu
# Sporx/Mackolik datacenter IP'lerinden bloklanabildigi icin
# bagimsiz ve hizli yedek kaynak. Anahtar gerekmez.
# ------------------------------------------------------------
_SPORX_TO_ESPN = {
    "ingiltere-premier-lig": ("eng.1", "Premier Lig"),
    "ispanya-la-liga": ("esp.1", "La Liga"),
    "italya-serie-a": ("ita.1", "Serie A"),
    "almanya-bundesliga": ("ger.1", "Bundesliga"),
    "fransa-ligue-1": ("fra.1", "Ligue 1"),
    "sampiyonlar-ligi": ("uefa.champions", "Şampiyonlar Ligi"),
    "turkiye-super-lig": ("tur.1", "Süper Lig"),
}
_ESPN_STANDINGS = "https://site.api.espn.com/apis/v2/sports/soccer"
_ESPN_SITE = "https://site.api.espn.com/apis/site/v2/sports/soccer"


async def _espn_json(sess, url):
    status, text = await safe_get(
        sess, url, headers=rand_headers({"Accept": "application/json"}), timeout=8,
    )
    if status != 200 or not text:
        return {}
    try:
        return json.loads(text)
    except Exception:
        return {}


def _espn_row(entry: dict) -> str:
    stats = {s.get("name"): s.get("displayValue", "") for s in entry.get("stats", [])}
    team = clean_html(entry.get("team", {}).get("displayName", ""))
    return (
        f"{stats.get('rank', '')}. {team} | O:{stats.get('gamesPlayed', '')} "
        f"G:{stats.get('wins', '')} B:{stats.get('ties', '')} M:{stats.get('losses', '')} "
        f"A:{stats.get('pointsFor', '')} Y:{stats.get('pointsAgainst', '')} "
        f"Av:{stats.get('pointDifferential', '')} P:{stats.get('points', '')}"
    )


async def scrape_espn_table(query, sess):
    if not _wants_table(query):
        return []
    sporx_slug, _ = detect_league(query)
    espn_slug, label = _SPORX_TO_ESPN.get(sporx_slug, ("tur.1", "Süper Lig"))
    data = await _espn_json(sess, f"{_ESPN_STANDINGS}/{espn_slug}/standings")
    try:
        entries = data["children"][0]["standings"]["entries"]
    except Exception:
        return []
    rows = [_espn_row(e) for e in entries]
    if not rows:
        return []
    results = [
        {"snippet": f"{label} puan durumu: {row}", "src": "espn_table"}
        for row in rows[:6]
    ]
    team = _find_team(query)
    if team:
        for row in rows:
            if team in _norm(row):
                results.append({"snippet": f"{label} puan durumu: {row}", "src": "espn_table"})
                break
    return results


async def scrape_espn_scores(query, sess):
    team = _find_team(query)
    if not team:
        return []
    teams_data = await _espn_json(sess, f"{_ESPN_SITE}/tur.1/teams")
    try:
        teams = teams_data["sports"][0]["leagues"][0]["teams"]
    except Exception:
        return []
    team_id = None
    for item in teams:
        name = _norm(item.get("team", {}).get("displayName", ""))
        if name == team or team in name or name in team:
            team_id = item["team"].get("id")
            break
    if not team_id:
        return []

    data = await _espn_json(sess, f"{_ESPN_SITE}/tur.1/teams/{team_id}/schedule")
    played = []
    for event in data.get("events", []):
        comp = (event.get("competitions") or [{}])[0]
        if not comp.get("status", {}).get("type", {}).get("completed"):
            continue
        sides = sorted(
            comp.get("competitors", []),
            key=lambda s: 0 if s.get("homeAway") == "home" else 1,
        )
        if len(sides) != 2:
            continue
        home, away = sides
        home_name = clean_html(home.get("team", {}).get("displayName", ""))
        away_name = clean_html(away.get("team", {}).get("displayName", ""))
        home_score = home.get("score", {}).get("displayValue", "")
        away_score = away.get("score", {}).get("displayValue", "")
        played.append((event.get("date", "")[:10], f"{home_name} {home_score}-{away_score} {away_name}"))
    if not played:
        return []
    played.sort()
    display = _find_team_raw(query) or team.title()
    return [
        {"snippet": f"{display} son maç: {line} ({date})", "src": "espn_scores"}
        for date, line in played[-2:]
    ]


async def scrape_flashscore(query, sess):
    results = []
    msg = query.lower()
    spor_teams = ["fenerbahçe", "galatasaray", "beşiktaş", "trabzonspor", "başakşehir",
                  "sivasspor", "konyaspor", "antalyaspor", "alanyaspor", "kasımpaşa", "kayserispor"]
    team = next((t for t in spor_teams if t in msg), None)
    status, html = await safe_get(sess, "https://www.flashscore.com.tr/futbol/turkiye/super-lig/sonuclar/",
        headers=rand_headers({"Referer": "https://www.flashscore.com.tr/"}), timeout=8)
    if status == 200 and html:
        blocks = re.findall(r'class="[^"]*event__match[^"]*"[^>]*>(.*?)</div>', html, re.DOTALL)
        for block in blocks[:15]:
            home_m  = re.search(r'class="[^"]*event__participant--home[^"]*"[^>]*>(.*?)</div>', block, re.DOTALL)
            away_m  = re.search(r'class="[^"]*event__participant--away[^"]*"[^>]*>(.*?)</div>', block, re.DOTALL)
            score_m = re.search(r'class="[^"]*event__score[^"]*"[^>]*>(.*?)</div>', block, re.DOTALL)
            if home_m and away_m:
                h = clean_html(home_m.group(1))
                a = clean_html(away_m.group(1))
                s = clean_html(score_m.group(1)) if score_m else "-"
                if team:
                    if team.lower() in h.lower() or team.lower() in a.lower():
                        results.append({"snippet": f"{h} {s} {a}", "src": "flashscore"})
                elif any(w in msg for w in ["maç", "skor", "sonuç", "puan"]):
                    results.append({"snippet": f"{h} {s} {a}", "src": "flashscore"})
    return results[:6]


async def scrape_apifootball(query, sess):
    if not APIFOOTBALL_KEY:
        return []
    results = []
    msg = query.lower()
    team_ids = {
        "fenerbahce": 636, "fenerbahçe": 636, "galatasaray": 506,
        "besiktas": 635, "beşiktaş": 635, "trabzonspor": 641,
        "basaksehir": 7457, "başakşehir": 7457,
    }
    team_id = next((tid for team, tid in team_ids.items() if team in msg), None)
    if not team_id:
        return results
    # api-sports.io dogrudan kullaniliyorsa x-apisports-key gerekir;
    # rapidapi uzerinden kullaniliyorsa x-rapidapi-key gerekir. Ikisini de gonderiyoruz.
    status, text = await safe_get(sess, "https://v3.football.api-sports.io/fixtures",
        params={"team": team_id, "last": 3, "timezone": "Europe/Istanbul"},
        headers=rand_headers({
            "Accept": "application/json",
            "x-apisports-key": APIFOOTBALL_KEY,
            "x-rapidapi-key": APIFOOTBALL_KEY,
            "x-rapidapi-host": "v3.football.api-sports.io",
        }), timeout=12)
    if status == 200 and text:
        try:
            d = json.loads(text)
            for fix in d.get("response", [])[:3]:
                f      = fix.get("fixture", {})
                teams  = fix.get("teams", {})
                goals  = fix.get("goals", {})
                home   = teams.get("home", {}).get("name", "?")
                away   = teams.get("away", {}).get("name", "?")
                gh, ga = goals.get("home"), goals.get("away")
                score  = f"{gh}-{ga}" if gh is not None else "Oynanmadı"
                date_s = f.get("date", "")[:10]
                stat   = f.get("status", {}).get("long", "")
                results.append({"snippet": f"{date_s} | {home} {score} {away} ({stat})", "src": "apifootball"})
        except Exception as e:
            print(f"API-Football parse: {e}")
    return results
