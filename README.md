# Rugby Schedule — Top 14 & Pro D2

A frontend-only, no-build page that shows Top 14 and Pro D2 fixtures and results, with a "liquid glass" UI.

- **My team**: pick any Top 14 / Pro D2 club as your favorite (saved in `localStorage`). You get its next match with a countdown, venue, TV, last-5 form, the upcoming fixtures and the results.
- **Top 14 / Pro D2**: the full season by round. The page opens on the current round, and your team's matches are highlighted.
- **Standings**: tap any team (or the list button at top-left) to open its league table. You get the team's rank, points, W/D/L, bonus points and points for/against, plus zone markers (semi-finals, playoffs, access match, relegation).

## Why it loads fast
- One HTML file with inline CSS/JS. No framework, no web fonts, no build.
- The whole season is in one static `data.json` (~15 KB gzipped), preloaded in `<head>`.
- Club badges are self-hosted WebP (96px for lists, 192px for large badges, ~4 KB each), lazily loaded, with no third-party image host. Rounds off-screen use `content-visibility:auto`.
- After first paint, the page refreshes in the background only the rounds being played right now, straight from the API, so live scores stay up to date.

## Run locally
```sh
make serve                    # or: python3 scripts/serve.py
```
This opens http://localhost:8000 with caching disabled, so a reload always picks up your edits. It also prints a URL for your phone on the same Wi-Fi, handy for checking the glass effect on iOS Safari. Use `make serve PORT=3000` for another port, and `make data` to refresh the fixtures.

## Refresh data
```sh
make data          # full refresh: fixtures + results + standings (~3 min, API rate limit)
make standings     # standings only (~2 s)
```
- Fixtures and results come from TheSportsDB.
- Official standings are read from the LNR sites (top14.lnr.fr / prod2.lnr.fr); their club names are matched to TheSportsDB teams automatically.
- Badges are re-encoded to WebP into `badges/` (needs `cwebp`: `brew install webp`, or `apt install webp` in CI). File names include a hash of the source URL, so they can be cached forever. Without `cwebp`, the page falls back to the remote PNGs.
- Logos that are all white or all black are detected at build time, so the page can show a variant that's readable in light and dark mode.
The free API is rate limited, so a full run takes about 2–3 minutes. On GitHub, `.github/workflows/update-data.yml` runs it twice a day and commits `data.json`. Deploy the folder as is to GitHub Pages, Netlify, Cloudflare Pages, or similar.

Data: [TheSportsDB](https://www.thesportsdb.com) (free public key).
