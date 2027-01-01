#!/usr/bin/env python3
"""Build data.json for the Top 14 / Pro D2 schedule site.

Sources:
    TheSportsDB v1 API (free key)   matches, results, venues, badge URLs
    LNR websites (server-rendered)  official standings and broadcasters of the current
                                    round (top14.lnr.fr, prod2.lnr.fr)

Usage:
    python3 scripts/update_data.py [SEASON]          full refresh, e.g. 2026-2027 (~3 min)
    python3 scripts/update_data.py --standings-only  standings, broadcasters, badge tones, badges and icons only

Requirements: Python 3 standard library. Badge encoding requires `cwebp`
(libwebp); without it, badges are not encoded and the client uses remote PNGs.

TheSportsDB rate-limits the free key to ~30 requests/min per IP; requests are
spaced by DELAY seconds and HTTP 429 responses honor the Retry-After header.
"""
import hashlib
import html
import json
import shutil
import subprocess
import tempfile
import re
import struct
import unicodedata
import zlib
import sys
import time
import urllib.request
from datetime import date
from pathlib import Path

API = "https://www.thesportsdb.com/api/v1/json/123"
LEAGUES = {"top14": ("4430", "Top 14"), "prod2": ("5172", "Pro D2")}
# Regular season rounds + TheSportsDB playoff codes (125 barrage/quarters, 150 semis, 160 access match, 200 final)
ROUNDS = list(range(1, 31)) + [125, 150, 160, 200]
DELAY = 3.0


def current_season():
    t = date.today()
    y = t.year if t.month >= 7 else t.year - 1
    return f"{y}-{y + 1}"


def get(url, tries=6):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "rugby-schedule/1.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read().decode("utf-8") or "{}")
        except Exception as e:  # rate limit / transient: honour Retry-After
            ra = getattr(e, "headers", None) and e.headers.get("Retry-After")
            wait = (int(ra) + 2) if ra and ra.isdigit() else 15 * (i + 1)
            print(f"  retry in {wait:.0f}s ({e})", file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError(f"failed: {url}")


def slim(e, league):
    def num(v):
        return int(v) if v not in (None, "") else None

    return {
        "id": e["idEvent"],
        "l": league,
        "r": num(e.get("intRound")),
        "t": e.get("strTimestamp") or f'{e["dateEvent"]}T{e.get("strTime") or "00:00:00"}',
        "h": e["idHomeTeam"],
        "a": e["idAwayTeam"],
        "hs": num(e.get("intHomeScore")),
        "as": num(e.get("intAwayScore")),
        "st": e.get("strStatus") or "",
        "v": e.get("strVenue") or "",
        "tv": e.get("strTVStation") or "",
    }


# ---------------------------------------------------------------- standings (LNR)
LNR = {"top14": "https://top14.lnr.fr/classement", "prod2": "https://prod2.lnr.fr/classement"}
STOP = {"rugby", "rc", "us", "fc", "su", "ca", "as", "stade", "xv", "olympique", "club", "pb", "herault", "lot", "et", "garonne", "charente", "drome", "uson", "usa", "asm", "union"}


def fetch_text(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (rugby-schedule)", "Accept-Language": "fr"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def parse_lnr(page):
    """Return [{slug, name, pts, p, w, d, l, bp, pf, pa}] in rank order."""
    a = page.find("ranking ranking--full")
    b = page.find("</base-tabs>", a)
    if a < 0 or b < 0:
        return []
    rows = re.split(r'<div class="table-line ', page[a:b])
    fixed = [r for r in rows if r.startswith("table-line--ranking-full table-line--ranking-fixed")]
    scroll = [r for r in rows if r.startswith("table-line--ranking-full table-line--ranking-scrollable")]
    out = []
    for f, r in zip(fixed, scroll):
        slug = re.search(r"cdn\.lnr\.fr/club/([^/]+)/", f)
        text = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "|", r[r.find(">") + 1:])))
        cells = [c.strip() for c in text.split("|") if c.strip()]
        try:
            name, nums = cells[0], [int(x) for x in cells[1:10]]
        except (ValueError, IndexError):
            continue
        pts, p, w, d, l, bp, pf, pa, _diff = nums
        out.append({"slug": slug.group(1) if slug else "", "name": name, "pts": pts, "p": p, "w": w, "d": d, "l": l, "bp": bp, "pf": pf, "pa": pa})
    return out


def tokens(s):
    s = unicodedata.normalize("NFD", s.lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return [t for t in re.split(r"[^a-z0-9]+", s) if len(t) > 1 and t not in STOP]


def similarity(a, b):
    score = 0
    for x in a:
        best = 0
        for y in b:
            n = 0
            while n < min(len(x), len(y)) and x[n] == y[n]:
                n += 1
            best = max(best, n if n >= 4 or x == y else 0)
        score += best
    return score


def match_teams(rows, teams):
    """Map LNR rows to TheSportsDB team ids (greedy best-score assignment)."""
    pairs = []
    for i, r in enumerate(rows):
        a = tokens(r["name"] + " " + r["slug"].replace("-", " "))
        for tid, t in teams.items():
            pairs.append((similarity(a, tokens(t["n"])), i, tid))
    pairs.sort(reverse=True)
    used_r, used_t, out = set(), set(), {}
    for sc, i, tid in pairs:
        if sc and i not in used_r and tid not in used_t:
            used_r.add(i); used_t.add(tid); out[i] = tid
    return out


def add_standings(out):
    out["standings"] = {}
    for key, url in LNR.items():
        try:
            rows = parse_lnr(fetch_text(url))
        except Exception as e:
            print(f"standings {key}: failed ({e})", file=sys.stderr)
            continue
        league_teams = {tid: t for tid, t in out["teams"].items() if t["l"] == key}
        ids = match_teams(rows, league_teams)
        table = []
        for i, r in enumerate(rows):
            tid = ids.get(i)
            if not tid:
                print(f"  standings {key}: no match for {r['name']}", file=sys.stderr)
            table.append({"id": tid, "rank": i + 1, **{k: r[k] for k in ("pts", "p", "w", "d", "l", "bp", "pf", "pa")}})
            print(f"  {key} {i + 1:>2} {r['name']:<28} -> {out['teams'][tid]['n'] if tid else '??'}")
        out["standings"][key] = table
    out["standingsUpdated"] = int(time.time())


# ---------------------------------------------------------------- broadcasters (LNR)
# TheSportsDB has no broadcaster data for either league. The LNR calendar page embeds one
# JSON object per match of a single round (the round the site considers current), including
# its broadcasters. Values are collected on every run and kept in data.json afterwards.
LNR_CALENDAR = {"top14": "https://top14.lnr.fr/calendrier-et-resultats", "prod2": "https://prod2.lnr.fr/calendrier-et-resultats"}
LNR_MATCH = re.compile(r'\{"id":\d+,"week_id":')


def parse_lnr_calendar(page):
    """Return [{home, away, home_slug, away_slug, date: (day, month), tv: [names],
    status: "not-started" | "live" | "finished", score: [home, away]}] for the round shown."""
    dec, out, seen = json.JSONDecoder(), [], set()
    for m in LNR_MATCH.finditer(page):
        try:
            obj, _ = dec.raw_decode(page, m.start())
            h, a = obj["hosting_club"], obj["visiting_club"]
            day, month = (int(x) for x in obj["date"].split("/"))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if obj["id"] in seen:
            continue
        seen.add(obj["id"])
        slug = lambda c: (c.get("url") or "").rstrip("/").rsplit("/", 1)[-1]
        tv = [re.sub(r"\s*\+", "+", b["name"]).strip() for b in obj.get("broadcasters") or [] if b.get("name")]
        out.append({"home": h["name"], "away": a["name"], "home_slug": slug(h), "away_slug": slug(a), "date": (day, month), "tv": tv,
                    "status": obj.get("status"), "score": obj.get("score")})
    return out


def match_events(out, key, matches):
    """Yield (LNR match, event or None) for the parsed calendar of one league."""
    start_year = int(out["season"][:4])
    clubs = {}
    for m in matches:
        clubs.setdefault(m["home"], m["home_slug"]); clubs.setdefault(m["away"], m["away_slug"])
    rows = [{"name": n, "slug": sl} for n, sl in clubs.items()]
    ids = {rows[i]["name"]: tid for i, tid in match_teams(rows, {t: v for t, v in out["teams"].items() if v["l"] == key}).items()}
    for m in matches:
        h, a = ids.get(m["home"]), ids.get(m["away"])
        day, month = m["date"]
        when = date(start_year if month >= 7 else start_year + 1, month, day)
        cands = [e for e in out["events"] if e["l"] == key and e["h"] == h and e["a"] == a]
        best = min(cands, key=lambda e: abs((date.fromisoformat(e["t"][:10]) - when).days), default=None)
        if not (h and a and best) or abs((date.fromisoformat(best["t"][:10]) - when).days) > 3:
            print(f"  calendar {key}: no match for {m['home']} - {m['away']} ({day:02}/{month:02})", file=sys.stderr)
            best = None
        yield m, best


def add_broadcasters(out):
    """Set events[].tv from the LNR calendar for the round each league page currently shows."""
    for key, url in LNR_CALENDAR.items():
        try:
            matches = parse_lnr_calendar(fetch_text(url))
        except Exception as e:
            print(f"broadcasters {key}: failed ({e})", file=sys.stderr)
            continue
        found = 0
        for m, e in match_events(out, key, matches):
            if e and m["tv"]:
                e["tv"] = " · ".join(m["tv"]); found += 1
        print(f"  {key} broadcasters: {found}/{len(matches)} matches")


# ---------------------------------------------------------------- badge tone
def png_pixels(data):
    """Minimal PNG decoder (8-bit RGBA / RGB / palette / gray[+alpha]) -> list of (r,g,b,a)."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return []
    pos, idat, plte, trns = 8, b"", b"", b""
    while pos < len(data):
        n, typ = struct.unpack(">I4s", data[pos:pos + 8])
        chunk = data[pos + 8:pos + 8 + n]
        if typ == b"IHDR":
            w, h, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", chunk)
        elif typ == b"PLTE":
            plte = chunk
        elif typ == b"tRNS":
            trns = chunk
        elif typ == b"IDAT":
            idat += chunk
        pos += 12 + n
    if depth != 8 or interlace:
        return []
    bpp = {6: 4, 2: 3, 3: 1, 0: 1, 4: 2}[ctype]
    raw, stride, prev, px = zlib.decompress(idat), w * bpp, bytearray(w * bpp), []
    i = 0
    for _ in range(h):
        f, line = raw[i], bytearray(raw[i + 1:i + 1 + stride]); i += 1 + stride
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b = prev[x]
            c = prev[x - bpp] if x >= bpp else 0
            if f == 1: line[x] = (line[x] + a) & 255
            elif f == 2: line[x] = (line[x] + b) & 255
            elif f == 3: line[x] = (line[x] + (a + b) // 2) & 255
            elif f == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        prev = line
        for x in range(0, stride, bpp):
            if ctype == 6: px.append(tuple(line[x:x + 4]))
            elif ctype == 2: px.append((*line[x:x + 3], 255))
            elif ctype == 3:
                k = line[x]; px.append((*plte[k * 3:k * 3 + 3], trns[k] if k < len(trns) else 255))
            elif ctype == 0: px.append((line[x],) * 3 + (255,))
            elif ctype == 4: px.append((line[x],) * 3 + (line[x + 1],))
    return px


def badge_tone(url):
    """'w' if the visible part of the badge is almost all white, 'k' if almost all black."""
    try:
        req = urllib.request.Request(url + "/tiny", headers={"User-Agent": "rugby-schedule/1.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            px = png_pixels(r.read())
    except Exception as e:
        print(f"  badge {url}: {e}", file=sys.stderr)
        return ""
    vis = [(0.2126 * r + 0.7152 * g + 0.0722 * b) / 255 for r, g, b, a in px if a > 128]
    if not vis or len(vis) == len(px):
        return ""  # nothing visible, or a fully opaque image that carries its own background
    light = sum(v > 0.85 for v in vis) / len(vis)
    dark = sum(v < 0.15 for v in vis) / len(vis)
    return "w" if light > 0.9 else "k" if dark > 0.9 else ""


def add_badge_tones(out):
    for t in out["teams"].values():
        tone = badge_tone(t["b"]) if t.get("b") else ""
        t.pop("tone", None)
        if tone:
            t["tone"] = tone
            print(f"  badge tone {tone}: {t['n']}")


# ---------------------------------------------------------------- self-hosted WebP badges
ROOT = Path(__file__).resolve().parent.parent
BADGE_DIR = ROOT / "badges"
BADGE_SIZES = (96, 192)  # list rows (<=32px @3x) and hero/summary (<=60px @3x)


def add_local_badges(out):
    """Download each club's original badge once and encode it to WebP in badges/.

    File names contain a hash of the source URL, so a changed badge gets a new name
    (safe to cache forever). If cwebp is missing, teams keep their remote PNG.
    """
    cwebp = shutil.which("cwebp")
    if not cwebp:
        print("  badges: cwebp not found (brew install webp / apt install webp) - keeping remote PNGs", file=sys.stderr)
        return
    BADGE_DIR.mkdir(exist_ok=True)
    keep, made = set(), 0
    for tid, t in out["teams"].items():
        t.pop("w", None)
        if not t.get("b"):
            continue
        base = f"{tid}-{hashlib.sha1(t['b'].encode()).hexdigest()[:8]}"
        files = [BADGE_DIR / f"{base}-{w}.webp" for w in BADGE_SIZES]
        if not all(f.exists() for f in files):
            try:
                req = urllib.request.Request(t["b"], headers={"User-Agent": "rugby-schedule/1.0"})
                with urllib.request.urlopen(req, timeout=30) as r, tempfile.NamedTemporaryFile(suffix=".png") as src:
                    src.write(r.read()); src.flush()
                    for w, f in zip(BADGE_SIZES, files):
                        subprocess.run([cwebp, "-quiet", "-q", "80", "-alpha_q", "90", "-m", "6", "-resize", str(w), "0", src.name, "-o", str(f)], check=True)
                made += 1
            except Exception as e:
                print(f"  badge {t['n']}: {e} - keeping remote PNG", file=sys.stderr)
                continue
        t["w"] = f"badges/{base}"
        keep.update(f.name for f in files)
    for f in BADGE_DIR.glob("*.webp"):
        if f.name not in keep:
            f.unlink()
    total = sum(f.stat().st_size for f in BADGE_DIR.glob("*.webp"))
    print(f"  badges: {len(keep)} WebP files ({made} newly encoded), {total / 1024:.0f} KiB total")


# ---------------------------------------------------------------- iOS home-screen icons
ICON_DIR = ROOT / "icons"
ICON_SIZE = 180          # apple-touch-icon size for iPhone @3x
ICON_CONTENT = 0.72      # badge edge relative to the icon edge (safe area inside iOS mask)
ICON_BG_LIGHT = (255, 255, 255)
ICON_BG_DARK = (28, 28, 30)   # used for all-white badges (tone "w")


def png_encode_rgb(w, h, rgb):
    """Encode an RGB bytearray (row-major, 3 bytes/pixel) as an 8-bit PNG."""
    def chunk(typ, data):
        return struct.pack(">I", len(data)) + typ + data + struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes(rgb[y * w * 3:(y + 1) * w * 3]) for y in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def _area_weights(src, dst):
    """For each destination index, the (source index, weight) pairs of an area-average resample."""
    scale, out = src / dst, []
    for i in range(dst):
        a, b, ws = i * scale, (i + 1) * scale, []
        for j in range(int(a), min(src, int(b) + 1)):
            cov = min(b, j + 1) - max(a, j)
            if cov > 0:
                ws.append((j, cov / scale))
        out.append(ws)
    return out


def resample_premultiplied(px, w, h, dw, dh):
    """Area-average resample of RGBA pixels in premultiplied space -> list of (r, g, b, a) floats 0..1."""
    pre = [(r * a / 65025, g * a / 65025, b * a / 65025, a / 255) for r, g, b, a in px]
    wx, wy = _area_weights(w, dw), _area_weights(h, dh)
    rows = []
    for y in range(h):  # horizontal pass
        line = pre[y * w:(y + 1) * w]
        rows.append([tuple(sum(line[j][c] * k for j, k in ws) for c in range(4)) for ws in wx])
    out = []
    for ws in wy:  # vertical pass
        for x in range(dw):
            out.append(tuple(sum(rows[j][x][c] * k for j, k in ws) for c in range(4)))
    return out


def render_icon(px, w, h, bg):
    """Composite a badge (RGBA pixels) centered on an opaque square background."""
    n = round(ICON_SIZE * ICON_CONTENT)
    badge = resample_premultiplied(px, w, h, n, n)
    off = (ICON_SIZE - n) // 2
    rgb = bytearray(bytes(bg) * ICON_SIZE * ICON_SIZE)
    for y in range(n):
        for x in range(n):
            r, g, b, a = badge[y * n + x]
            if a <= 0:
                continue
            i = ((y + off) * ICON_SIZE + x + off) * 3
            rgb[i:i + 3] = bytes(min(255, round((c + bc / 255 * (1 - a)) * 255)) for c, bc in zip((r, g, b), bg))
    return png_encode_rgb(ICON_SIZE, ICON_SIZE, rgb)


def render_default_icon():
    """Generic icon (rugby ball) used before a favorite club is chosen. 4x4 supersampled."""
    import math
    S, ss, bg = ICON_SIZE, 4, (242, 242, 247)
    ball, seam = (181, 84, 28), (255, 255, 255)
    cx = cy = S / 2
    rx, ry, ang = S * 0.40, S * 0.25, math.radians(-45)
    ca, sa = math.cos(ang), math.sin(ang)
    rgb = bytearray()
    for y in range(S):
        for x in range(S):
            acc = [0, 0, 0]
            for sy in range(ss):
                for sx in range(ss):
                    px_, py_ = x + (sx + .5) / ss - cx, y + (sy + .5) / ss - cy
                    u, v = px_ * ca + py_ * sa, -px_ * sa + py_ * ca   # rotate into ball frame
                    col = bg
                    if (u / rx) ** 2 + (v / ry) ** 2 <= 1:
                        col = ball
                        on_seam = abs(v) < S * 0.012 and abs(u) < rx * 0.5
                        on_stitch = any(abs(u - k) < S * 0.011 for k in (-rx * .3, -rx * .1, rx * .1, rx * .3)) and abs(v) < ry * 0.22
                        if on_seam or on_stitch:
                            col = seam
                    for c in range(3):
                        acc[c] += col[c]
            rgb += bytes(round(a / (ss * ss)) for a in acc)
    return png_encode_rgb(S, S, rgb)


def add_home_icons(out):
    """Write icons/<team>-<hash>.png (180x180, opaque) per club, plus icons/default.png.

    The client points <link rel="apple-touch-icon"> at the favorite club's icon, which
    iOS captures when the page is added to the Home Screen. File names share the badge
    hash, so an icon is regenerated only when the source badge URL changes.
    """
    ICON_DIR.mkdir(exist_ok=True)
    default = ICON_DIR / "default.png"
    if not default.exists():
        default.write_bytes(render_default_icon())
    keep, made = {default.name}, 0
    for tid, t in out["teams"].items():
        t.pop("i", None)
        if not t.get("b"):
            continue
        name = f"{tid}-{hashlib.sha1(t['b'].encode()).hexdigest()[:8]}.png"
        f = ICON_DIR / name
        if not f.exists():
            try:
                req = urllib.request.Request(t["b"], headers={"User-Agent": "rugby-schedule/1.0"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = r.read()
                w, h = struct.unpack(">II", data[16:24])
                px = png_pixels(data)
                if len(px) != w * h:
                    raise ValueError("unsupported PNG encoding")
                f.write_bytes(render_icon(px, w, h, ICON_BG_DARK if t.get("tone") == "w" else ICON_BG_LIGHT))
                made += 1
            except Exception as e:
                print(f"  icon {t['n']}: {e} - skipped", file=sys.stderr)
                continue
        t["i"] = f"icons/{name}"
        keep.add(name)
    for f in ICON_DIR.glob("*.png"):
        if f.name not in keep:
            f.unlink()
    print(f"  icons: {len(keep)} home-screen icons ({made} newly rendered)")


def keep_broadcasters(out):
    """Carry broadcasters collected by earlier runs over to the rebuilt events (same season)."""
    dest = Path(__file__).resolve().parent.parent / "data.json"
    try:
        prev = json.loads(dest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if prev.get("season") != out["season"]:
        return
    tv = {e["id"]: e["tv"] for e in prev.get("events", []) if e.get("tv")}
    for e in out["events"]:
        if not e["tv"] and e["id"] in tv:
            e["tv"] = tv[e["id"]]


def write(out):
    dest = Path(__file__).resolve().parent.parent / "data.json"
    dest.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return dest


def main():
    if "--standings-only" in sys.argv:
        dest = Path(__file__).resolve().parent.parent / "data.json"
        out = json.loads(dest.read_text(encoding="utf-8"))
        add_standings(out)
        add_broadcasters(out)
        add_badge_tones(out)
        add_local_badges(out)
        add_home_icons(out)
        print(f"wrote {write(out)} — standings, broadcasters, badges, icons")
        return
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    season = args[0] if args else current_season()
    out = {"season": season, "updated": int(time.time()), "leagues": {}, "teams": {}, "events": []}
    for key, (lid, name) in LEAGUES.items():
        out["leagues"][key] = {"id": lid, "name": name}
        empty_streak = 0
        for r in ROUNDS:
            if r <= 30 and empty_streak >= 2:
                continue  # season has fewer rounds; jump to playoffs
            data = get(f"{API}/eventsround.php?id={lid}&r={r}&s={season}")
            evs = data.get("events") or []
            print(f"{name} round {r}: {len(evs)}")
            empty_streak = 0 if evs else empty_streak + 1
            for e in evs:
                out["events"].append(slim(e, key))
                for side in ("Home", "Away"):
                    tid = e[f"id{side}Team"]
                    t = out["teams"].setdefault(tid, {"n": e[f"str{side}Team"], "b": e.get(f"str{side}TeamBadge") or "", "l": key})
                    if r <= 30:
                        t["l"] = key  # league membership from regular season
            time.sleep(DELAY)
    out["events"].sort(key=lambda x: x["t"])
    keep_broadcasters(out)
    add_standings(out)
    add_broadcasters(out)
    add_badge_tones(out)
    add_local_badges(out)
    add_home_icons(out)
    dest = write(out)
    print(f"wrote {dest} — {len(out['events'])} events, {len(out['teams'])} teams")


if __name__ == "__main__":
    main()
