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
PERIOD_START = date(2026, 11, 5)
PERIOD_END = date(2026, 12, 13)
SEASON = "20262027"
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
    """Load Hockey GM's all-teams player list, grouped by the site's own team headings."""
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(locale="fi-FI")
        page.goto(HGM_URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(7000)
        link_texts = [clean(x) for x in page.locator("a").all_text_contents()]
        print("HGM TEAM LINKS:", json.dumps([x for x in link_texts if "joukkue" in x.lower()], ensure_ascii=False))
        for i in range(page.locator("a").count()):
            a = page.locator("a").nth(i)
            try:
                label = clean(a.inner_text(timeout=500)).lower()
                if "kaikkien joukkueiden" in label or "kaikki joukkueet" in label:
                    a.click(timeout=3000)
                    page.wait_for_timeout(4000)
                    break
            except Exception:
                pass
        print("HGM INPUT DEBUG:", json.dumps(page.locator("input").evaluate_all("els => els.map(e => ({type:e.type,id:e.id,name:e.name,value:e.value,checked:e.checked,aria:e.getAttribute('aria-label'),parent:e.parentElement?.innerText?.trim()?.slice(0,100)}))"), ensure_ascii=False))
        print("HGM TEAM SELECT HTML:", page.locator("#player_teams").evaluate("e => e.parentElement.outerHTML.slice(0,6000)"))
        page.locator("#player_position").select_option(label="Kaikki")
        page.wait_for_timeout(3000)
        soup = BeautifulSoup(page.content(), "html.parser")
        for ti, table in enumerate(soup.find_all("table")):
            trs = table.find_all("tr")
            if trs:
                print("HGM TABLE META", ti, "tbodies", len(table.find_all("tbody", recursive=False)))
                for bi, body in enumerate(table.find_all("tbody", recursive=False)):
                    br = body.find_all("tr", recursive=False)
                    print("HGM TBODY", bi, "rows", len(br), "first", json.dumps([[clean(x.get_text(" ", strip=True)) for x in tr.find_all(["td", "th"])] for tr in br[:3]], ensure_ascii=False))
                print("HGM ROW ATTRS", json.dumps([{"i":i,"attrs":tr.attrs,"text":clean(tr.get_text(" ",strip=True))[:100]} for i,tr in enumerate(trs[:12])], ensure_ascii=False))
        browser.close()
        return soup

def parse_hgm_table(html, team):
    soup = BeautifulSoup(html, "html.parser")
    players = []
    for table in soup.find_all("table"):
        trs = table.find_all("tr")
        if not trs:
            continue
        header_idx = None
        header = []
        for hi, tr in enumerate(trs[:5]):
            h = [clean(c.get_text(" ", strip=True)).lower() for c in tr.find_all(["th", "td"])]
            joined = " ".join(h)
            if ("hgmp" in joined or "hgm" in joined) and ("arvo" in joined or "hinta" in joined):
                header_idx, header = hi, h
                break
        if header_idx is None:
            continue
        def col(*terms):
            for i, x in enumerate(header):
                if any(term in x for term in terms):
                    return i
            return None
        name_i = col("pelaaja", "player", "nimi")
        price_i = col("arvo", "hinta", "price")
        points_i = col("hgmp", "hgm-piste", "hgm piste", "pisteet")
        games_i = col("o", "ottelut", "games")
        pos_i = col("pelipaikka", "position")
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
                "position": cells[pos_i] if pos_i is not None and pos_i < len(cells) else "",
                "official_price_eur": price, "hgm_points": points, "games_played": gp,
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
    if sum(per_team_counts.values()) == 0:
        raise RuntimeError("No Hockey GM team player lists were parsed. Existing data was preserved.")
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

def fetch_team_games(code, today):
    url=f"https://api-web.nhle.com/v1/club-schedule-season/{code}/{SEASON}"
    r=SESSION.get(url,timeout=25); r.raise_for_status()
    games=r.json().get("games",[])
    return sum(1 for g in games if PERIOD_START.isoformat() <= g.get("gameDate","") <= PERIOD_END.isoformat()
               and g.get("gameDate","") >= today.isoformat()
               and g.get("gameState","") not in ("OFF","FINAL","F"))

def main():
    players,soup,per_team_counts=parse_hgm()
    today=datetime.now(ZoneInfo("Europe/Helsinki")).date()
    rosters=fetch_nhl_rosters()
    matched=sum(1 for p in players if name_key(p["name"]) in rosters)
    remaining={}
    for code in sorted({p["team_code"] for p in players if p.get("team_code")}):
        try: remaining[code]=fetch_team_games(code,today)
        except Exception as e:
            print(f"Schedule lookup failed for {code}: {e}",file=sys.stderr)
            remaining[code]=None
    for p in players:
        p["games_remaining"]=remaining.get(p.get("team_code"))
        if not p.get("team_code"):
            p["schedule_source"]="NHL roster match not found"
    text=clean(soup.get_text(" ",strip=True))
    m=re.search(r"(\d+)\s*/\s*(\d+)\s*pelipäivää pelattu",text,re.I)
    played=int(m.group(1)) if m else None
    total=int(m.group(2)) if m else None
    payload={"updated_at":datetime.now(ZoneInfo("Europe/Helsinki")).isoformat(timespec="seconds"),
      "period":{"number":2,"start":PERIOD_START.isoformat(),"end":PERIOD_END.isoformat()},
      "period_game_days":total,"period_game_days_played":played,
      "period_game_days_remaining":total-played if total is not None and played is not None else None,
      "source_status":{"hockeygm":"Official Hockey GM team filters","nhl_rosters":"NHL API (cross-check only)",
                       "nhl_schedule":"NHL API","roster_matches":matched,
                       "players_by_hgm_team":per_team_counts,
                       "period_days":"page text" if total is not None else "not found",
                       "note":"Player team comes directly from Hockey GM. games_remaining is the NHL franchise team's remaining NHL games in this Hockey GM period; it does not confirm individual availability."},
      "players":players}
    OUT.parent.mkdir(parents=True,exist_ok=True)
    OUT.write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"Saved {len(players)} Hockey GM player rows; matched {matched} to NHL teams; schedules for {len(remaining)} teams.")

if __name__=="__main__": main()
