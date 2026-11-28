# Hockey GM Assistant – v2 starter

This package adds a data pipeline and a mobile-friendly player comparison page.

**Important:** scraping from Hockey GM's live page has not been verified from this package yet. The workflow is intentionally fail-safe: it does not invent price/points data and marks unavailable fields.

## Data rules
- Hockey GM official page is the only source for Hockey GM prices and points.
- NHL API schedule is used only for team games remaining in the selected period.
- Period game days and team games are separate values.
- The period dates are configured in `scrape.py` and must be adjusted at period changes.

## Install
1. Upload/replace `index.html` in the repository root.
2. Upload `scrape.py` in the root.
3. Upload `.github/workflows/update-data.yml` (create the folders).
4. Create `data/` and upload the initial `players.json` from this package.
5. In GitHub, open **Actions** and run **Refresh Hockey GM data** manually once. The workflow also runs every 4 hours.

The workflow commits `data/players.json` only if changed.

## Data fields
`players.json` has `updated_at`, `period`, `period_game_days`, `period_game_days_played`, `period_game_days_remaining`, `source_status`, and a `players` list.

If official player data parsing fails, the workflow reports the failure and keeps the previous file instead of overwriting with empty/fake values.
