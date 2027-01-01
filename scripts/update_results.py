#!/usr/bin/env python3
"""Add missing final scores and standings of recently finished matches to data.json.

Complements the full refresh (update_data.py). The script first compares data.json with
the clock and exits without any network request when nothing is missing. The check relies
on missing data, not on time slots, so a run that GitHub starts hours late still catches up.

Usage:
    python3 scripts/update_results.py           fetch what is missing, if anything
    python3 scripts/update_results.py --check   list what is missing and exit

Sources: LNR calendar and standings pages; TheSportsDB for a round that the LNR calendar,
which shows only the current round, no longer exposes.
"""
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

import update_data as ud

DONE = {"FT", "AET", "AP", "FT_PEN", "Match Finished"}  # same set as index.html
SKIPPED = {"CANC", "PST", "ABD"}
MIN_LENGTH = timedelta(minutes=95)  # no match is over earlier: 2 x 40 min and half-time
WINDOW = timedelta(days=3)  # older gaps are left to the full refresh
REGULAR_ROUNDS = 30  # later round codes are playoffs, which do not count in the standings


def recent(out, now):
    """Return the matches that should be over and kicked off within WINDOW."""
    def age(e):
        return now - datetime.fromisoformat(e["t"][:19]).replace(tzinfo=timezone.utc)
    return [e for e in out["events"] if e["st"] not in SKIPPED and MIN_LENGTH <= age(e) <= WINDOW]


def missing_scores(out, now):
    return [e for e in recent(out, now) if e["st"] not in DONE]


def stale_standings(out, now):
    """Return the leagues whose table counts fewer matches than a recent participant has finished."""
    finished = Counter()
    for e in out["events"]:
        if e["st"] in DONE and e["r"] <= REGULAR_ROUNDS:
            finished.update((e["h"], e["a"]))
    played = {r["id"]: r["p"] for table in out["standings"].values() for r in table}
    return {e["l"] for e in recent(out, now) if e["st"] in DONE and e["r"] <= REGULAR_ROUNDS
            and any(played.get(t, 0) < finished[t] for t in (e["h"], e["a"]))}


def set_final(e, home, away):
    e.update(hs=int(home), st="FT", **{"as": int(away)})
    print(f"  final score {e['l']} round {e['r']}: {e['h']} {home}-{away} {e['a']}")


def add_scores(out, missing):
    """Set the final scores that LNR, or TheSportsDB for past rounds, has published."""
    for key in sorted({e["l"] for e in missing}):
        try:
            matches = ud.parse_lnr_calendar(ud.fetch_text(ud.LNR_CALENDAR[key]))
        except Exception as e:
            print(f"scores {key}: failed ({e})", file=sys.stderr)
            matches = []
        listed = set()
        for m, e in ud.match_events(out, key, matches):
            if e is None:
                continue
            listed.add(e["id"])
            if m["status"] == "finished" and m["score"] and any(e is x for x in missing):
                set_final(e, *m["score"])
        absent = {e["id"]: e for e in missing if e["l"] == key and e["id"] not in listed}
        for r in sorted({e["r"] for e in absent.values()}):
            url = f"{ud.API}/eventsround.php?id={out['leagues'][key]['id']}&r={r}&s={out['season']}"
            try:
                found = ud.get(url, tries=2).get("events") or []
            except RuntimeError as e:
                print(f"scores {key}: {e}", file=sys.stderr)
                continue
            for x in found:
                e = absent.get(x["idEvent"])
                if e and x.get("strStatus") in DONE and x.get("intHomeScore") and x.get("intAwayScore"):
                    set_final(e, x["intHomeScore"], x["intAwayScore"])


def refresh_standings(out):
    """Fetch the standings; keep the previous table of a league if the new one is incomplete."""
    before, stamp = out["standings"], out.get("standingsUpdated")
    ud.add_standings(out)
    for key, table in before.items():
        new = out["standings"].get(key, [])
        if len(new) < len(table) or not all(r["id"] for r in new):
            out["standings"][key] = table
    if out["standings"] == before:
        out["standingsUpdated"] = stamp


def main():
    source = (ud.ROOT / "data.json").read_text(encoding="utf-8")
    out, now = json.loads(source), datetime.now(timezone.utc)
    missing, stale = missing_scores(out, now), stale_standings(out, now)
    print(f"missing: {len(missing)} final scores; stale standings: {', '.join(sorted(stale)) or 'none'}")
    if "--check" in sys.argv or not (missing or stale):
        return
    if missing:
        add_scores(out, missing)
    if stale_standings(out, now):  # recomputed: new final scores make a table stale
        refresh_standings(out)
    if out == json.loads(source):
        print("nothing new published yet")
        return
    print(f"wrote {ud.write(out)}")


if __name__ == "__main__":
    main()
