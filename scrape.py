#!/usr/bin/env python3
"""Read the JavaScript-rendered Hockey GM player search with Chromium."""
import json, re, sys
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

def clean(s):
    return re.sub(r"\\s+", " ", (s or "").replace("\\xa0"," ")).strip()

def num(s):
    s=clean(s).replace("€","").replace("EUR","").replace(" ","").replace(",",".")
    if not s: return None
    m=re.search(r"-?\\d+(?:\\.\\d+)?", s)
    if not m: return None
    v=float(m.group())
    return int(v) if v.is_integer() else v

def fetch_html():
    with sync_playwright() as p:
        browser=p.chromium.launch()
        page=browser.new_page(locale="fi-FI")
        page.goto(HGM_URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(7000)
        # The all-teams link may load the grouped list without changing the URL.
        links=page.locator("a")
        for i in range(links.count()):
            a=links.nth(i)
            try:
                label=clean(a.inner_text(timeout=500)).lower()
                if "kaikkien joukkueiden" in label or "kaikki joukkueet" in label:
                    a.click(timeout=3000)
                    page.wait_for_timeout(4000)
                    break
            except Exception:
                pass
        html=page.content()
        browser.close()
        return html

def infer_team(table):
    for node in table.find_all_previous(["h1","h2","h3","h4","strong","b"], limit=12):
        t=clean(node.get_text(" ",strip=True))
        for team in TEAM_CODES:
            if t.lower()==team.lower() or team.lower() in t.lower():
                return team
    return ""

def parse_hgm():
    html=fetch_html()
    soup=BeautifulSoup(html,"html.parser")
    players=[]
    for table in soup.find_all("table"):
        trs=table.find_all("tr")
        if not trs: continue
        header_idx=None
        header=[]
        for hi,tr in enumerate(trs[:5]):
            h=[clean(c.get_text(" ",strip=True)).lower() for c in tr.find_all(["th","td"])]
            joined=" ".join(h)
            if ("hgmp" in joined or "hgm" in joined) and ("arvo" in joined or "hinta" in joined):
                header_idx=hi; header=h; break
        if header_idx is None: continue
        def col(*terms):
            for i,x in enumerate(header):
                if any(term in x for term in terms): return i
            return None
        name_i=col("pelaaja","player","nimi")
        price_i=col("arvo","hinta","price")
        points_i=col("hgmp","hgm-piste","hgm piste","pisteet")
        games_i=col("o","ottelut","games")
        pos_i=col("pelipaikka","position")
        team=infer_team(table)
        for tr in trs[header_idx+1:]:
            cells=[clean(c.get_text(" ",strip=True)) for c in tr.find_all(["td","th"])]
            if not cells: continue
            if name_i is None:
                # On some layouts the player-name column has no visible heading.
                name_i=0
            if len(cells)<=name_i: continue
            name=cells[name_i]
            if not name or name.lower() in ("pelaaja","player","kaikki"): continue
            price=num(cells[price_i]) if price_i is not None and price_i<len(cells) else None
            points=num(cells[points_i]) if points_i is not None and points_i<len(cells) else None
            gp=num(cells[games_i]) if games_i is not None and games_i<len(cells) else None
            if price is None and points is None: continue
            players.append({"name":name,"team":team,"team_code":TEAM_CODES.get(team),
                            "position":cells[pos_i] if pos_i is not None and pos_i<len(cells) else "",
                            "official_price_eur":price,"hgm_points":points,"games_played":gp,
                            "games_remaining":None,"schedule_source":"NHL API"})
    unique={}
    for p in players:
        key=(p["name"],p["team"])
        unique[key]=p
    if not unique:
        raise RuntimeError("Chromium loaded Hockey GM, but no player rows were recognized. Existing data was preserved.")
    return list(unique.values()), soup

def fetch_team_games(code):
    url=f"https://api-web.nhle.com/v1/club-schedule-season/{code}/{SEASON}"
    r=requests.get(url,headers=HEADERS,timeout=25); r.raise_for_status()
    games=r.json().get("games",[])
    today=date.today().isoformat()
    return sum(1 for g in games if PERIOD_START.isoformat() <= g.get("gameDate","") <= PERIOD_END.isoformat()
               and g.get("gameDate","") >= today and g.get("gameState","") not in ("OFF","FINAL","F"))

def main():
    players,soup=parse_hgm()
    remaining={}
    for code in sorted({p["team_code"] for p in players if p.get("team_code")}):
        try: remaining[code]=fetch_team_games(code)
        except Exception as e:
            print(f"Schedule lookup failed for {code}: {e}",file=sys.stderr)
            remaining[code]=None
    for p in players: p["games_remaining"]=remaining.get(p.get("team_code"))
    text=clean(soup.get_text(" ",strip=True))
    m=re.search(r"(\\d+)\\s*/\\s*(\\d+)\\s*pelipäivää pelattu",text,re.I)
    played=int(m.group(1)) if m else None
    total=int(m.group(2)) if m else None
    payload={"updated_at":datetime.now(ZoneInfo("Europe/Helsinki")).isoformat(timespec="seconds"),
      "period":{"number":2,"start":PERIOD_START.isoformat(),"end":PERIOD_END.isoformat()},
      "period_game_days":total,"period_game_days_played":played,
      "period_game_days_remaining":total-played if total is not None and played is not None else None,
      "source_status":{"hockeygm":"Chromium-rendered page","nhl_schedule":"NHL API",
                       "period_days":"page text" if total is not None else "not found",
                       "note":"games_remaining is team schedule remaining, not confirmed individual availability"},
      "players":players}
    OUT.parent.mkdir(parents=True,exist_ok=True)
    OUT.write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"Saved {len(players)} Hockey GM player rows to {OUT}")

if __name__=="__main__": main()
