#!/usr/bin/env python3
"""Fetch official Hockey GM player data and enrich it with NHL roster/schedule data."""
import json, re, sys, unicodedata
from datetime import datetime, date
from zoneinfo import ZoneInfo
from pathlib import Path
from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup
import requests

HGM_URL = "https://hockeygm.fi/hockeygm/pelaajahaku"
OUT = Path("data/players.json")
HEADERS = {"User-Agent": "Mozilla/5.0"}
TEAM_CODES = {
    "Anaheim":"ANA","Boston":"BOS","Buffalo":"BUF","Calgary":"CGY","Carolina":"CAR",
    "Chicago":"CHI","Colorado":"COL","Columbus":"CBJ","Dallas":"DAL","Detroit":"DET",
    "Edmonton":"EDM","Florida":"FLA","Los Angeles":"LAK","Minnesota":"MIN",
    "Montreal":"MTL","Nashville":"NSH","New Jersey":"NJD","NY Islanders":"NYI",
    "NY Rangers":"NYR","Ottawa":"OTT","Philadelphia":"PHI","Pittsburgh":"PIT",
    "San Jose":"SJS","Seattle":"SEA","St. Louis":"STL","Tampa Bay":"TBL",
    "Toronto":"TOR","Utah":"UTA","Vancouver":"VAN","Vegas":"VGK","Washington":"WSH",
    "Winnipeg":"WPG",
}
CODE_TO_NAME = {v:k for k,v in TEAM_CODES.items()}
SESSION = requests.Session()
SESSION.headers.update(HEADERS)

def clean(s):
    return re.sub(r"\s+", " ", (s or "").replace("\xa0"," ")).strip()

def norm_name(s):
    s = unicodedata.normalize("NFKD", clean(s).casefold())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+", s))

def name_key(s):
    return tuple(sorted(norm_name(s).split()))

def num(s):
    s=clean(s).replace("€","").replace("EUR","").replace(" ","").replace(",",".")
    if not s: return None
    m=re.search(r"-?\d+(?:\.\d+)?", s)
    if not m: return None
    v=float(m.group())
    return int(v) if v.is_integer() else v

def fetch_hgm_pages():
    """Fetch each team directly using Hockey GM's own team checkboxes."""
    pages = {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(locale="fi-FI")
        page.goto(HGM_URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(7000)
        page.locator("#player_position").select_option(label="Kaikki")
        page.wait_for_timeout(2500)
        team_inputs = page.locator('input[type="checkbox"]')
        meta = team_inputs.evaluate_all("els => els.map((e,i) => ({i, label:e.parentElement?.innerText?.trim()}))")
        indexes = {clean(item.get("label","")):item["i"] for item in meta if clean(item.get("label","")) in TEAM_CODES}
        missing = sorted(set(TEAM_CODES) - set(indexes))
        if missing:
            browser.close()
            raise RuntimeError("Hockey GM team checkboxes missing: " + ", ".join(missing) + ". Existing data was preserved.")
        period_soup = BeautifulSoup(page.content(), "html.parser")
        def table_row_count():
            return page.locator("table").evaluate_all("ts => ts.reduce((n,t) => n + Math.max(0,t.querySelectorAll('tr').length - 1),0)")
        all_count = table_row_count()
        print(f"Hockey GM all-position baseline: {all_count} rows")
        if all_count < 500:
            browser.close()
            raise RuntimeError("Hockey GM all-position list did not load completely. Existing data was preserved.")
        for team in TEAM_CODES:
            team_inputs = page.locator('input[type="checkbox"]')
            for other in TEAM_CODES:
                cb = team_inputs.nth(indexes[other])
                if other != team and cb.is_checked():
                    cb.evaluate("(el) => el.click()")
                    page.wait_for_timeout(250)
            cb = page.locator('input[type="checkbox"]').nth(indexes[team])
            if not cb.is_checked():
                cb.evaluate("(el) => el.click()")
            try:
                page.wait_for_function(
                    "() => { const n = Array.from(document.querySelectorAll('table')).reduce((v,t) => v + Math.max(0,t.querySelectorAll('tr').length - 1),0); return n > 0 && n < 100; }",
                    timeout=12000
                )
            except Exception:
                current = table_row_count()
                browser.close()
                raise RuntimeError(f"Hockey GM filter for {team} did not narrow the list (rows={current}). Existing data was preserved.")
            count = table_row_count()
            if count > 100:
                browser.close()
                raise RuntimeError(f"Hockey GM filter for {team} returned {count} rows, expected one team. Existing data was preserved.")
            pages[team] = page.content()
            print(f"Hockey GM {team}: {count} filtered rows")
            cb = page.locator('input[type="checkbox"]').nth(indexes[team])
            if cb.is_checked():
                cb.evaluate("(el) => el.click()")
            try:
                page.wait_for_function(
                    f"() => Array.from(document.querySelectorAll('table')).reduce((v,t) => v + Math.max(0,t.querySelectorAll('tr').length - 1),0) >= {all_count - 5}",
                    timeout=10000
                )
            except Exception:
                browser.close()
                raise RuntimeError(f"Hockey GM filter for {team} could not be reset. Existing data was preserved.")
        browser.close()
    return pages, period_soup

def parse_hgm_table(html, team):
    soup = BeautifulSoup(html, "html.parser")
    players = []
    for table in soup.find_all("table"):
        trs = table.find_all("tr")
        if not trs:
            continue
        header_idx = None
        header = []
        section = ""
        for hi, tr in enumerate(trs[:5]):
            h = [clean(c.get_text(" ", strip=True)).lower() for c in tr.find_all(["th", "td"])]
            joined = " ".join(h)
            if ("hgmp" in joined or "hgm" in joined) and ("arvo" in joined or "hinta" in joined):
                header_idx, header = hi, h
                section = clean(tr.get_text(" ", strip=True)).split()[0].lower()
                break
        if header_idx is None:
            continue
        position = "M" if section.startswith("maaliv") else ("P" if section.startswith("puolust") else "H")
        def col(*terms):
            for i, x in enumerate(header):
                if any(term in x for term in terms):
                    return i
            return None
        name_i = col("pelaaja", "player", "nimi")
        price_i = col("arvo", "hinta", "price")
        points_i = col("hgmp", "hgm-piste", "hgm piste", "pisteet")
        games_i = next((i for i, x in enumerate(header) if x.strip() == "o"), col("ottelut", "games"))
        for tr in trs[header_idx + 1:]:
            cells = [clean(c.get_text(" ", strip=True)) for c in tr.find_all(["td", "th"])]
            ni = name_i if name_i is not None else 0
            if len(cells) <= ni:
                continue
            name = cells[ni]
            if not name or name.lower() in ("pelaaja", "player", "kaikki"):
                continue
            price = num(cells[price_i]) if price_i is not None and price_i < len(cells) else None
            points = num(cells[points_i]) if points_i is not None and points_i < len(cells) else None
            gp = num(cells[games_i]) if games_i is not None and games_i < len(cells) else None
            if price is None and points is None:
                continue
            players.append({
                "name": name, "team": team, "team_code": TEAM_CODES[team],
                "position": position, "official_price_eur": price,
                "hgm_points": points, "games_played": gp,
                "games_remaining": None, "schedule_source": "NHL team schedule"
            })
    return players

def parse_hgm():
    pages, period_soup = fetch_hgm_pages()
    unique = {}
    per_team_counts = {}
    for team, html in pages.items():
        rows = parse_hgm_table(html, team)
        per_team_counts[team] = len(rows)
        for player in rows:
            unique[(player["name"], player["team"])] = player
    if not unique:
        raise RuntimeError("Hockey GM team filters loaded, but no player rows were recognized. Existing data was preserved.")
    if any(count == 0 for count in per_team_counts.values()):
        empty = [team for team, count in per_team_counts.items() if count == 0]
        raise RuntimeError("No players parsed for Hockey GM teams: " + ", ".join(empty) + ". Existing data was preserved.")
    return list(unique.values()), period_soup, per_team_counts

def fetch_nhl_rosters():
    """Map player names from Hockey GM's surname-first format to NHL current rosters."""
    found={}
    for code in TEAM_CODES.values():
        url=f"https://api-web.nhle.com/v1/roster/{code}/current"
        try:
            r=SESSION.get(url,timeout=25); r.raise_for_status()
            roster=r.json()
            for group, pos in (("forwards","H"),("defensemen","P"),("goalies","M")):
                for person in roster.get(group,[]):
                    first=person.get("firstName",{})
                    last=person.get("lastName",{})
                    first=first.get("default","") if isinstance(first,dict) else str(first)
                    last=last.get("default","") if isinstance(last,dict) else str(last)
                    key=name_key(first+" "+last)
                    if not key: continue
                    entry={"team_code":code,"team":CODE_TO_NAME[code],"position":pos}
                    found.setdefault(key,[]).append(entry)
        except Exception as e:
            print(f"Roster lookup failed for {code}: {e}",file=sys.stderr)
    # Keep only unambiguous matches; do not guess for duplicate names.
    return {k:v[0] for k,v in found.items() if len(v)==1}


def fetch_dailyfaceoff_goalies():
    """Read the current Daily Faceoff slate; never invent an unlisted starter."""
    url = "https://www.dailyfaceoff.com/starting-goalies"
    r = SESSION.get(url, timeout=40)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    lines = [clean(x) for x in soup.get_text("\n").splitlines() if clean(x)]
    games = []
    match_re = re.compile(r"^(.+?)\s+at\s+(.+?)$", re.I)
    time_re = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
    statuses = {"Confirmed", "Likely", "Unconfirmed"}
    for i, line in enumerate(lines):
        match = match_re.match(line)
        if not match:
            continue
        away, home = match.groups()
        end = next((j for j in range(i + 1, len(lines)) if match_re.match(lines[j])), len(lines))
        block = lines[i + 1:end]
        game_time = next((x for x in block if time_re.match(x)), None)
        goalie_names, goalie_statuses = [], []
        for j, value in enumerate(block):
            if value not in statuses:
                continue
            goalie_statuses.append(value)
            name = None
            for k in range(j - 1, max(-1, j - 9), -1):
                candidate = re.sub(r"^Image:\s*", "", block[k]).strip()
                if (not candidate or candidate in statuses or candidate == "Show More"
                    or time_re.match(candidate) or re.match(r"^(W-L-OTL|GAA:|SV%:|SO:|Cap|Length|Expires)", candidate)
                    or candidate.isdigit()):
                    continue
                if candidate.lower() in ("line combos", "news", "stats", "schedule"):
                    continue
                name = candidate
                break
            goalie_names.append(name)
        if not goalie_names and not goalie_statuses:
            continue
        # The page lists the away goalie first and the home goalie second.
        while len(goalie_names) < 2:
            goalie_names.append(None)
        while len(goalie_statuses) < 2:
            goalie_statuses.append("Unconfirmed")
        games.append({
            "away_team": away, "home_team": home, "game_time_utc": game_time,
            "away_goalie": goalie_names[0], "away_status": goalie_statuses[0],
            "home_goalie": goalie_names[1], "home_status": goalie_statuses[1],
        })
    if not games:
        raise RuntimeError("Daily Faceoff page loaded, but no game/goalie cards were recognized.")
    print(f"Daily Faceoff: parsed {len(games)} games from {url}")
    for game in games:
        print("DFO_GAME", game["away_team"], "at", game["home_team"],
              "|", game["away_goalie"], game["away_status"],
              "|", game["home_goalie"], game["home_status"])
    return games

def inspect_gmkoutsi_periods():
    url = "https://gmkoutsi.com/nhl-pelipaivakalenteri/"
    r = SESSION.get(url, timeout=30)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    print("GMKOUTSI PERIOD BUTTONS:")
    for el in soup.find_all(["button", "a", "input"]):
        label = clean(el.get_text(" ", strip=True) or el.get("value", ""))
        if re.search(r"Jakso|Playoff", label, re.I):
            print(str(el)[:1200])
    print("GMKOUTSI PERIOD RELATED SCRIPT:")
    for script in soup.find_all("script"):
        src = script.get("src", "")
        body = script.string or script.get_text()
        if re.search(r"jakso|period|pelipaiva|pelipäiv", src + " " + body, re.I):
            print("SCRIPT", src, (body or "")[:5000])
    return soup

def fetch_period_info():
    """Read the active Hockey GM period and its official date range from the NHL schedule page."""
    r = SESSION.get("https://hockeygm.fi/nhl/", timeout=30)
    r.raise_for_status()
    text = clean(BeautifulSoup(r.text, "html.parser").get_text(" ", strip=True))
    current = re.search(r"(\d+)\.\s*Jakso:\s*(\d+)\s*/\s*(\d+)\s*pelipäivää pelattu", text, re.I)
    bounds = re.search(
        r"Jakso\s+(\d+)\s*\(\s*(\d{1,2})\.(\d{1,2})\.(\d{4})\s*-\s*(\d{1,2})\.(\d{1,2})\.(\d{4})\s*\)",
        text, re.I
    )
    if not current or not bounds:
        raise RuntimeError("Hockey GM active period number, game-day count, or date range could not be read. Existing data was preserved.")
    number, played, total = map(int, current.groups())
    if number != int(bounds.group(1)):
        raise RuntimeError("Hockey GM period number did not match the schedule date range. Existing data was preserved.")
    start = date(int(bounds.group(4)), int(bounds.group(3)), int(bounds.group(2)))
    end = date(int(bounds.group(7)), int(bounds.group(6)), int(bounds.group(5)))
    if end < start:
        raise RuntimeError("Hockey GM period end date precedes its start date. Existing data was preserved.")
    return {"number": number, "start": start, "end": end, "played": played, "total": total}


def fetch_team_games(code, today, period_start, period_end, season):
    url=f"https://api-web.nhle.com/v1/club-schedule-season/{code}/{season}"
    r=SESSION.get(url,timeout=25); r.raise_for_status()
    games=r.json().get("games",[])
    return sum(1 for g in games if period_start.isoformat() <= g.get("gameDate","") <= period_end.isoformat()
               and g.get("gameDate","") >= today.isoformat()
               and g.get("gameState","") not in ("OFF","FINAL","F"))

def main():
    try:
        goalies = fetch_dailyfaceoff_goalies()
        goalies_updated_at = datetime.now(ZoneInfo("Europe/Helsinki")).isoformat(timespec="seconds")
    except Exception as e:
        print(f"Daily Faceoff lookup failed: {e}", file=sys.stderr)
        goalies = []
        goalies_updated_at = None
    inspect_gmkoutsi_periods()
    players,soup,per_team_counts=parse_hgm()
    today=datetime.now(ZoneInfo("Europe/Helsinki")).date()
    period_info=fetch_period_info()
    period_start=period_info["start"]
    period_end=period_info["end"]
    season=f"{period_start.year}{period_start.year + 1}"
    print(f"Hockey GM active period {period_info['number']}: {period_start} to {period_end}; {period_info['played']}/{period_info['total']} game days played")
    rosters=fetch_nhl_rosters()
    matched=sum(1 for p in players if name_key(p["name"]) in rosters)
    remaining={}
    for code in sorted({p["team_code"] for p in players if p.get("team_code")}):
        try: remaining[code]=fetch_team_games(code,today,period_start,period_end,season)
        except Exception as e:
            print(f"Schedule lookup failed for {code}: {e}",file=sys.stderr)
            remaining[code]=None
    for p in players:
        p["games_remaining"]=remaining.get(p.get("team_code"))
        if not p.get("team_code"):
            p["schedule_source"]="NHL roster match not found"
    played=period_info["played"]
    total=period_info["total"]
    previous = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    if not goalies and previous.get("goalies"):
        goalies = previous["goalies"]
        goalies_updated_at = previous.get("goalies_updated_at")
    payload={"updated_at":datetime.now(ZoneInfo("Europe/Helsinki")).isoformat(timespec="seconds"),
      "goalies":goalies,"goalies_updated_at":goalies_updated_at,
      "period":{"number":period_info["number"],"start":period_start.isoformat(),"end":period_end.isoformat()},
      "period_game_days":total,"period_game_days_played":played,
      "period_game_days_remaining":total-played if total is not None and played is not None else None,
      "source_status":{"hockeygm":"Official Hockey GM team filters","nhl_rosters":"NHL API (cross-check only)",
                       "nhl_schedule":"NHL API","roster_matches":matched,
                       "players_by_hgm_team":per_team_counts,
                       "period_days":"official NHL schedule page",
                       "note":"Player team comes directly from Hockey GM. games_remaining is the NHL franchise team's remaining NHL games in this Hockey GM period; it does not confirm individual availability."},
      "players":players}
    OUT.parent.mkdir(parents=True,exist_ok=True)
    OUT.write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"Saved {len(players)} Hockey GM player rows; matched {matched} to NHL teams; schedules for {len(remaining)} teams.")

if __name__=="__main__": main()
