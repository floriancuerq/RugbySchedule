#!/usr/bin/env python3
"""Build data.json for the Top 14 / Pro D2 schedule site.

Sources:
    TheSportsDB v1 API (free key)   fixtures, results, venues, broadcasters, badge URLs
    LNR websites (server-rendered)  official standings (top14.lnr.fr, prod2.lnr.fr)

Usage:
    python3 scripts/update_data.py [SEASON]          full refresh, e.g. 2026-2027 (~3 min)
    python3 scripts/update_data.py --standings-only  standings, badge tones and badges only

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


def write(out):
    dest = Path(__file__).resolve().parent.parent / "data.json"
    dest.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return dest


def main():
    if "--standings-only" in sys.argv:
        dest = Path(__file__).resolve().parent.parent / "data.json"
        out = json.loads(dest.read_text(encoding="utf-8"))
        add_standings(out)
        add_badge_tones(out)
        add_local_badges(out)
        print(f"wrote {write(out)} — standings + badges")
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
    add_standings(out)
    add_badge_tones(out)
    add_local_badges(out)
    dest = write(out)
    print(f"wrote {dest} — {len(out['events'])} events, {len(out['teams'])} teams")


if __name__ == "__main__":
    main()
