# Rugby Schedule — Top 14 & Pro D2

Static, frontend-only web application that displays matches, results and official standings for the French Top 14 and Pro D2 championships. There is no build step and no runtime dependency: one HTML document with inlined CSS and JavaScript, one JSON dataset and a set of pre-encoded WebP images.

## Features

| View | Description |
|---|---|
| **My Team** | Favorite team (persisted in `localStorage`). Shows the next match with kickoff time, relative day ("Today", "Tomorrow", otherwise full date), venue, broadcaster and home/away flag; a live countdown is displayed only within 48 h of kickoff (the days unit is omitted below 24 h), and the card re-renders automatically when the 48 h window opens; last five results; current rank and points; upcoming matches; results with W/D/L outcome. |
| **Top 14 / Pro D2** | Full season grouped by round. On load the view scrolls to the current round, defined as the first round with an unfinished match no older than three days. Matches involving the favorite team are highlighted. A sticky round picker tracks the round in view (`IntersectionObserver`). |
| **Standings sheet** | Opened by activating any team (match row, next-match block, rank link) or the toolbar list button. Shows a summary card for the selected team (rank, points, P/W/D/L, bonus points, points for/against, difference) and the full league table with zone markers: semi-finals (1–2), playoffs (3–6), access match (n−1), relegation (n). Points deductions are derived client-side as `4·W + 2·D + bonus − Pts` when positive; they are shown as "−N deducted" in the summary card and as an asterisk in the table, with a footnote listing each team's points before and after the deduction. Displayed totals are always the official LNR values. |
| **Team picker sheet** | Searchable list of all teams grouped by league. Search is case- and diacritic-insensitive. |

### Home Screen installation (iOS)

The application can be installed with Safari's **Share → Add to Home Screen**. It then runs standalone (`apple-mobile-web-app-capable`, translucent status bar, safe-area insets). The Home Screen icon is the favorite team's badge:

- **Icon selection**: `<link rel="apple-touch-icon" id="touchIcon">` defaults to `icons/default.png`. An inline `<head>` script replaces it with the stored favorite icon (`localStorage["rs.icon"]`) before any other script runs. The application updates it again whenever the favorite changes.
- **Capture timing**: iOS reads the touch icon and the current URL once, at installation. A web page cannot update an installed icon. Changing the team afterwards requires removing and re-adding the app; the team picker shows this notice when running standalone.
- **Start URL**: Home Screen web apps may start with storage separate from Safari's. The favorite is therefore mirrored in the URL (`?team=<teamId>`), which iOS uses as the start URL. On launch, the parameter seeds the favorite only when storage holds none.
- **Ownership**: the Favorite team module (`createFavorite` in `index.html`) owns the favorite and all of its mirrors: `localStorage["rs.fav"]`, `localStorage["rs.icon"]`, `?team=` and the touch icon. Its interface is `.id`, `.set(id)` and `.sync(teams)`. Mirrors are re-applied on `popstate`, because dismissing a sheet with Back restores a history entry recorded before the selection.
- **Install hint**: a dismissible hint card is shown in My Team on iOS Safari when not running standalone.

Navigation state is reflected in the URL hash (`#team`, `#top14`, `#prod2`). Open sheets own a history entry, so the browser Back action dismisses them.

All times are rendered in the client's time zone using `Intl.DateTimeFormat` with a 24-hour clock (`hourCycle: "h23"`).

## Architecture

```
index.html ──fetch──▶ data.json ──references──▶ badges/<team>-<hash>-{96,192}.webp
     │
     └── background refresh (every 120 s, visible tab only)
             └──▶ TheSportsDB eventsround.php (rounds in progress only)
```

1. **First paint**: `index.html` renders the shell immediately; `data.json` is requested in parallel via `<link rel="preload">`.
2. **Hydration**: once the dataset is parsed, the active view is rendered client-side from template literals.
3. **Live refresh**: after first render (`requestIdleCallback`), the client re-fetches only the rounds that contain matches between −4 days and +2 days of the current time and not yet final, at most four requests. Scores, status and kickoff time are merged into the in-memory dataset. Standings are not refreshed client-side (see [Limitations](#limitations)).

### Repository layout

```
index.html                      Application (markup, styles, script)
data.json                       Generated dataset (do not edit by hand)
badges/                         Generated WebP team badges
icons/                          Generated 180×180 PNG Home Screen icons
scripts/update_data.py          Data pipeline (Python 3 standard library only)
scripts/update_results.py       Final scores and standings of recent matches
scripts/serve.py                Local development server
tests/favorite.html             Favorite team module tests (open in a browser)
Makefile                        Developer entry points
.github/workflows/update-data.yml  Scheduled data refresh
.github/workflows/update-results.yml  Results refresh after matches
```

## Data pipeline

`scripts/update_data.py` aggregates three sources into `data.json`:

| Source | Content | Access |
|---|---|---|
| [TheSportsDB](https://www.thesportsdb.com) v1 API, free key `123` | Matches, results, venues, team names and badge URLs | `eventsround.php` per league and round. Rounds 1–30, then playoff codes 125 (playoffs), 150 (semi-finals), 160 (access match), 200 (final). |
| LNR websites (`top14.lnr.fr/classement`, `prod2.lnr.fr/classement`) | Official standings | Server-rendered HTML table, parsed at build time. |
| LNR websites (`top14.lnr.fr/calendrier-et-resultats`, `prod2.lnr.fr/calendrier-et-resultats`) | Broadcasters | One embedded JSON object per match (`hosting_club`, `visiting_club`, `date`, `broadcasters`), for the single round the page currently shows. TheSportsDB carries no broadcaster data for either league. |
| TheSportsDB badge CDN | Team badges | Original PNG (512 px), re-encoded locally to WebP. |

Processing steps:

- **Rate limiting**: the free TheSportsDB key is limited to about 30 requests per minute per IP. Requests are spaced by 3 s. On HTTP 429 the pipeline honors the `Retry-After` header. Up to six attempts are made per request.
- **Team matching**: LNR team names differ from TheSportsDB names (e.g. `LOU Rugby` → `Lyon OU`, `RC Toulon` → `RC Toulonnais`). Names and LNR URL slugs are normalized (NFD, diacritics removed, stop words such as `rugby`, `stade`, `rc` dropped). Pairs are scored by longest common token prefix (minimum 4 characters) and assigned greedily by descending score within each league. Unmatched rows are reported on stderr.
- **Broadcasters**: each LNR calendar page exposes only the round the site considers current; neither round URLs nor query parameters select another round. Teams are mapped with the same matching as the standings, using the team names and URL slugs present on the page. A match is then assigned to the event with the same league, home and away team whose kickoff date is within ±3 days of the LNR date. Broadcaster names are normalized (`Canal +` → `Canal+`) and joined with ` · `. Because only one round per league is visible per run, values collected by earlier runs are carried over to rebuilt events of the same season (`keep_broadcasters`); the twice-daily CI schedule therefore accumulates broadcasters round by round.
- **Badge tone detection**: each badge is decoded by a minimal standard-library PNG decoder (8-bit, non-interlaced). Badges whose visible pixels are more than 90 % near-white (relative luminance > 0.85) are flagged `w`; more than 90 % near-black (< 0.15) are flagged `k`. The client inverts these in the color scheme where they would otherwise be invisible.
- **Home Screen icons**: each original badge is decoded, area-averaged in premultiplied alpha to 72 % of the icon edge (130 px) and centered on an opaque 180 × 180 background. The background is white, or `#1c1c1e` for all-white badges. The result is encoded as RGB PNG with the standard library (`zlib`) and written to `icons/<teamId>-<hash>.png`. `icons/default.png` (rugby ball, 4 × 4 supersampled) is used before a favorite is set. Icons are regenerated only when the badge URL hash changes.
- **Badge encoding**: each badge is encoded with `cwebp -q 80 -alpha_q 90 -m 6` at 96 px (list rows, ≤ 32 CSS px at 3×) and 192 px (summary and next-match blocks, ≤ 60 CSS px at 3×). File names embed the first 8 hex characters of the SHA-1 of the source URL, so files are content-addressed and safe to cache indefinitely. Stale files are deleted. If `cwebp` is unavailable, the step is skipped and the client falls back to the remote PNG.

### `data.json` schema

```jsonc
{
  "season": "2026-2027",
  "updated": 1766300000,              // Unix time of the full refresh
  "standingsUpdated": 1766300000,     // Unix time of the last standings refresh
  "leagues": { "top14": { "id": "4430", "name": "Top 14" }, "prod2": { "id": "5172", "name": "Pro D2" } },
  "teams": {
    "<teamId>": {
      "n": "Stade Toulousain",        // display name
      "b": "https://…/badge.png",     // remote badge URL (fallback)
      "l": "top14",                   // league key (regular season)
      "w": "badges/135339-41260b0e",  // optional: local WebP prefix, suffixed -96.webp / -192.webp
      "tone": "w",                    // optional: "w" all-white or "k" all-black badge
      "i": "icons/135339-41260b0e.png" // optional: 180×180 apple-touch-icon
    }
  },
  "events": [{                        // sorted by kickoff time
    "id": "…", "l": "top14", "r": 13, // league key, round (125/150/160/200 = playoff codes)
    "t": "2026-12-27T20:05:00",       // kickoff, UTC (no offset in source)
    "h": "<teamId>", "a": "<teamId>", // home, away
    "hs": null, "as": null,           // scores, null until played
    "st": "NS",                       // TheSportsDB status (NS, 1H, HT, 2H, FT, …)
    "v": "Stade Ernest-Wallon",       // venue
    "tv": "Canal+ · Canal+ Live"      // broadcasters (LNR), "" when unknown
  }],
  "standings": {
    "top14": [{ "id": "<teamId>", "rank": 1, "pts": 42, "p": 12, "w": 9, "d": 0, "l": 3, "bp": 6, "pf": 458, "pa": 307 }]
  }
}
```

The file is about 68 KB uncompressed and 9 KB gzip-compressed.

## Design

The UI follows Apple's [Human Interface Guidelines](https://developer.apple.com/design/human-interface-guidelines) and the [Liquid Glass](https://developer.apple.com/documentation/technologyoverviews/liquid-glass) material guidance:

- **Layering**: Liquid Glass (`backdrop-filter` blur and saturation, specular rim) is restricted to the functional layer: floating tab bar, toolbar buttons, round picker and sheets. Content uses opaque grouped surfaces (iOS `secondarySystemGroupedBackground` equivalents).
- **Navigation**: floating tab bar with icon and label. It minimizes on downward scroll using transform and opacity only. Large title collapses into an inline title. Scroll-edge blur under the top and bottom bars.
- **Sheets**: inset sheet with grabber, leading close button and swipe-to-dismiss (pointer events; threshold 140 px or 0.6 px/ms).
- **Color**: iOS system color tokens for light and dark schemes (`prefers-color-scheme`). Text pairs were measured against WCAG 2.x and adjusted where the system values fail 4.5:1. For example, secondary label opacity is raised from 0.60 to 0.78 in light mode, and the light-mode accent is `#0062cc` instead of `#007aff`. Outcomes are encoded by letter (W/D/L) as well as color. Standings zones use divider lines as well as color.
- **Typography**: system font stack. Root size is `-apple-system-body` on WebKit, so text follows the iOS Dynamic Type setting. All sizes are in `rem`; minimum rendered size is 12 px.
- **Interaction**: minimum hit target 44 × 44 px, visible `:focus-visible` outline, `inert` on background content while a sheet is open, focus restored on dismissal.
- **User preferences**: `prefers-reduced-motion`, `prefers-reduced-transparency` (glass replaced by opaque surfaces) and `prefers-contrast: more` are honored.

## Performance

- **Single document**: one HTML document (≈ 52 KB, ≈ 17 KB gzip), no framework, no web fonts, no third-party requests on initial load.
- **Preloading**: dataset preloaded in parallel with HTML parsing.
- **Images**: self-hosted WebP badges, ≈ 3.2 KB average at 96 px. Compared with the TheSportsDB PNG thumbnails: −70 % at list size (315 KB → 96 KB for all 30 teams), −76 % at large size (907 KB → 219 KB). All `<img>` elements declare intrinsic dimensions and use `loading="lazy"` / `decoding="async"`.
- **Rendering**: round sections use `content-visibility: auto` with `contain-intrinsic-size`. `backdrop-filter` is limited to a handful of fixed elements. Scroll handling is passive and `requestAnimationFrame`-throttled.

## Development

Requirements: Python ≥ 3.9. Optional: `cwebp` for badge encoding (`brew install webp` on macOS, `apt install webp` on Debian/Ubuntu).

```sh
make serve               # dev server on http://localhost:8000 (PORT=3000 to override)
make data                # full refresh: matches, results, standings, broadcasters, badges (~3 min)
make data SEASON=2026-2027
make standings           # standings, broadcasters, badge tones, badges and icons only (seconds; ~20 s on first icon render)
```

`scripts/serve.py` serves the repository root with `Cache-Control: no-store`, opens the default browser (`--no-open` to disable) and prints a LAN URL for on-device testing. Real-device testing is recommended for glass and motion effects. Headless WebKit snapshots do not render `backdrop-filter` and may not advance CSS transitions.

The page must be served over HTTP; `file://` blocks the dataset request.

**Tests**: with `make serve` running, open <http://localhost:8000/tests/favorite.html>. The page extracts the Favorite team module from `index.html` (between the `<favorite>` comment markers), exercises it through its interface with fake storage, window and icon adapters, and reports `PASS n/n` or the failing cases. No test runner or dependency is required.

## Continuous data refresh

`.github/workflows/update-data.yml` runs the full pipeline at 06:00 and 23:00 UTC and on manual dispatch, then commits `data.json`, `badges/` and `icons/` if they changed. The workflow requires **Settings → Actions → General → Workflow permissions: Read and write**.

`.github/workflows/update-results.yml` runs `scripts/update_results.py` every 15 minutes. The script compares `data.json` with the clock and exits without a network request unless a match that kicked off between 95 min and 3 days ago lacks its final score, or a league table counts fewer matches than its teams have finished. Otherwise it reads the final scores from the LNR calendar (TheSportsDB for a round the calendar no longer shows) and the standings from LNR, and commits only if `data.json` changed. GitHub can start scheduled workflows several hours late or skip them; because the check relies on missing data rather than on time slots, a late run still catches up. `make check` lists what is currently missing.

## Deployment

The repository root is the deployable artifact. All asset paths are relative, so it can be served from a sub-path such as GitHub Pages project sites (`https://<user>.github.io/RugbySchedule/`), Netlify or Cloudflare Pages. Badge files are content-addressed and may be served with a long-lived `Cache-Control: immutable`. `index.html` and `data.json` should be revalidated.

## Limitations

- **Standings timing**: standings are refreshed only by the pipeline (twice daily and after matches in CI), not live. Updates depend on when GitHub starts the job and when LNR publishes the new table. LNR pages do not send CORS headers and cannot be read client-side.
- **Badge images**: they cannot be analyzed client-side either, because the badge CDN does not send CORS headers. Tone detection therefore runs at build time.
- **Kickoff times**: TheSportsDB timestamps carry no offset and are interpreted as UTC.
- **Standings zones**: zone boundaries assume the current competition format (2 direct semi-finalists, 4 playoff places, one access-match place, one relegation place).
- **Playoff matches**: these appear only once TheSportsDB publishes them.
- **Broadcasters**: available only for rounds that were the current round on the LNR calendar page during a pipeline run. The page switches rounds on the LNR schedule, which can be only a few days before kickoff, so the broadcaster of the next match may be missing until then.

## Credits

Matches and results: [TheSportsDB](https://www.thesportsdb.com). Standings: [Ligue Nationale de Rugby](https://www.lnr.fr). Team names and badges are the property of their respective owners.
