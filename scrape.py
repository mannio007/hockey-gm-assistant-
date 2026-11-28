#!/usr/bin/env python3
"""Fetch Hockey GM data (official prices/points) and NHL team schedules.

Parsing of Hockey GM is deliberately conservative. It identifies columns from table
headers and only emits rows when player name, team, and at least one official
stat/price column can be recognized. Never fills unknown values with guesses.
"""
import json, re, sys
from datetime import datetime, date
from zoneinfo import ZoneInfo
from pathlib import Path
import requests
from bs4 import BeautifulSoup

HGM_URL = "https://hockeygm.fi/hockeygm/pelaajahaku"
# Current HGM period 2; update these at period transitions.
PERIOD_START = date(2026, 11, 5)
PERIOD_END = date(2026, 12, 13)
SEASON = "20262027"
OUT = Path("data/players.json")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; HockeyGMAssistant/1.0)"}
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
    return re.sub(r"\s+", " ", (s or "").replace("\xa0"," ")).strip()

def num(s):
    s=clean(s).replace("€","").replace("EUR","").replace(" ","")
    s=s.replace(",",".")
    if not s: return None
    try:
        # decimal or integer
        return float(s) if "." in s else int(s)
    except ValueError: return None

def parse_hgm():
    response=requests.get(HGM_URL,headers=HEADERS,timeout=30)
    response.raise_for_status()
    soup=BeautifulSoup(response.text,"html.parser")
    rows=[]
    for table in soup.find_all("table"):
        trs=table.find_all("tr")
        if not trs: continue
        header=[clean(c.get_text(" ",strip=True)).lower() for c in trs[0].find_all(["th","td"])]
        # Find header row in first few rows, as some tables include a title row.
        for hi,tr in enumerate(trs[:4]):
            h=[clean(c.get_text(" ",strip=True)).lower() for c in tr.find_all(["th","td"])]
            if any(x in " ".join(h) for x in ["pelaaja","arvo","hgmp","piste"]):
                header=h; start=hi+1; break
        else: continue
        def col(*patterns):
            for i,h in enumerate(header):
                if any(p in h for p in patterns): return i
            return None
        name_i=col("pelaaja","player")
        team_i=col("joukkue","team")
        price_i=col("arvo","hinta","price")
        points_i=col("hgmp","hgm-piste","hgm piste","pisteet")
        games_i=col("o","ottelut","games")
        pos_i=col("pelipaikka","position")
        if name_i is None or (price_i is None and points_i is None): continue
        for tr in trs[start:]:
            cells=[clean(c.get_text(" ",strip=True)) for c in tr.find_all(["td","th"])]
            if not cells or len(cells)<=name_i: continue
            name=cells[name_i]
            if not name or name.lower() in ("pelaaja","player"): continue
            team=cells[team_i] if team_i is not None and team_i<len(cells) else ""
            price=num(cells[price_i]) if price_i is not None and price_i<len(cells) else None
            points=num(cells[points_i]) if points_i is not None and points_i<len(cells) else None
            gp=num(cells[games_i]) if games_i is not None and games_i<len(cells) else None
            pos=cells[pos_i] if pos_i is not None and pos_i<len(cells) else ""
            rows.append({"name":name,"team":team,"team_code":TEAM_CODES.get(team),"position":pos,
                         "official_price_eur":price,"hgm_points":points,"games_played":gp,
                         "games_remaining":None,"schedule_source":"NHL API"})
    # de-duplicate by name/team, preserving most complete entry
    unique={}
    for p in rows:
        key=(p["name"],p["team"])
        if key not in unique or sum(v is not None for v in p.values())>sum(v is not None for v in unique[key].values()):
            unique[key]=p
    if not unique:
        raise RuntimeError("Hockey GM page fetched, but no recognizable player table was parsed. No file overwritten.")
    return list(unique.values()), soup

def fetch_team_games(code):
    url=f"https://api-web.nhle.com/v1/club-schedule-season/{code}/{SEASON}"
    r=requests.get(url,headers=HEADERS,timeout=25)
    r.raise_for_status()
    data=r.json()
    games=data.get("games",[])
    return sum(1 for g in games if PERIOD_START.isoformat() <= g.get("gameDate","") <= PERIOD_END.isoformat()
               and g.get("gameState","") not in ("OFF","FINAL","F") and g.get("gameDate","") >= date.today().isoformat())

def main():
    OUT.parent.mkdir(parents=True,exist_ok=True)
    players, soup=parse_hgm()
    # Schedule requests once per NHL team.
    remaining={}
    for code in sorted({p.get("team_code") for p in players if p.get("team_code")}):
        try: remaining[code]=fetch_team_games(code)
        except Exception as e:
            print(f"Schedule lookup failed for {code}: {e}",file=sys.stderr)
            remaining[code]=None
    for p in players:
        p["games_remaining"]=remaining.get(p.get("team_code"))
    period_text=clean(soup.get_text(" ",strip=True))
    m=re.search(r"(\d+)\s*/\s*(\d+)\s*pelipäivää pelattu",period_text,re.I)
    played=int(m.group(1)) if m else None
    total=int(m.group(2)) if m else None
    payload={
        "updated_at":datetime.now(ZoneInfo("Europe/Helsinki")).isoformat(timespec="seconds"),
        "period":{"number":2,"start":PERIOD_START.isoformat(),"end":PERIOD_END.isoformat()},
        "period_game_days":total,"period_game_days_played":played,
        "period_game_days_remaining":total-played if total is not None and played is not None else None,
        "source_status":{"hockeygm":"parsed","nhl_schedule":"NHL API","period_days":"page text" if total else "not found"},
        "players":players
    }
    OUT.write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"Saved {len(players)} player rows to {OUT}")

if __name__=="__main__":
    main()
