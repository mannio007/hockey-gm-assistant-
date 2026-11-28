#!/usr/bin/env python3
"""Fetch the current NHL starting-goalie slate from Daily Faceoff."""
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

URL = "https://www.dailyfaceoff.com/starting-goalies"
OUT = Path("data/goalies.json")

def main():
    response = requests.get(URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=40)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    script = soup.find("script", id="__NEXT_DATA__")
    if not script or not script.string:
        raise RuntimeError("Daily Faceoff game data was not found; existing goalie data was preserved.")
    page = json.loads(script.string)
    source_games = page.get("props", {}).get("pageProps", {}).get("data", [])
    games = []
    for item in source_games:
        if not isinstance(item, dict) or not item.get("dateGmt"):
            continue
        games.append({
            "away_team": item.get("awayTeamName"),
            "home_team": item.get("homeTeamName"),
            "game_time_utc": item.get("dateGmt"),
            "away_goalie": item.get("awayGoalieName"),
            "away_status": item.get("awayNewsStrengthName") or "Unconfirmed",
            "home_goalie": item.get("homeGoalieName"),
            "home_status": item.get("homeNewsStrengthName") or "Unconfirmed",
        })
    if not games:
        raise RuntimeError("Daily Faceoff returned no games; existing goalie data was preserved.")
    payload = {
        "updated_at": datetime.now(ZoneInfo("Europe/Helsinki")).isoformat(timespec="seconds"),
        "source": "Daily Faceoff",
        "games": games,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved {len(games)} NHL games from Daily Faceoff.")
    for game in games:
        print(game["away_team"], "at", game["home_team"], "|",
              game["away_goalie"], game["away_status"], "|",
              game["home_goalie"], game["home_status"])

if __name__ == "__main__":
    main()
