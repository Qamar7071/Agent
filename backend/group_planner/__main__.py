"""Run the group planner from the command line (handy for testing each stage).

    cd backend
    python -m group_planner --size 4 --budget 60000 --month 12 --type friends --days 5
    python -m group_planner --size 6 --budget 900000 --month 8 --type family --days 7 --elders 2 --json
"""
from __future__ import annotations

import argparse
import json
import logging

from group_planner import pipeline


def main() -> None:
    ap = argparse.ArgumentParser(description="Raahi group trip planner (Skardu / Gilgit-Baltistan)")
    ap.add_argument("--size", type=int, required=True, help="group size")
    ap.add_argument("--budget", type=int, required=True, help="total budget in PKR")
    ap.add_argument("--month", type=int, help="travel month 1-12")
    ap.add_argument("--date", help="start date YYYY-MM-DD (instead of --month)")
    ap.add_argument("--type", default="friends", choices=["family", "couple", "friends"])
    ap.add_argument("--days", type=int, default=5)
    ap.add_argument("--kids", type=int, default=0)
    ap.add_argument("--kid-under-5", action="store_true")
    ap.add_argument("--elders", type=int, default=0)
    ap.add_argument("--origin", default="Islamabad")
    ap.add_argument("--transport", default="auto", choices=["auto", "flight", "road"])
    ap.add_argument("--json", action="store_true", help="print the full result as JSON")
    ap.add_argument("-v", "--verbose", action="store_true", help="log every agent step")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO if a.verbose else logging.WARNING, format="%(name)s: %(message)s")
    trip = {"group_size": a.size, "budget_pkr": a.budget, "month": a.month, "start_date": a.date,
            "trip_type": a.type, "days": a.days, "kids": a.kids, "kid_under_5": a.kid_under_5,
            "elders": a.elders, "origin": a.origin, "transport": a.transport}
    r = pipeline.run({k: v for k, v in trip.items() if v is not None})
    if a.json:
        print(json.dumps(r, indent=2, ensure_ascii=False, default=str))
        return
    s, b = r["safety"], r["budget"]
    print(f"\nSafety {s['score']}/100 — {s['badge']['label']}   |   Budget PKR {b['total']:,} "
          f"({b['percent_of_budget']}% of {b['budget']:,}) — {b['status']}   |   {b['mode']}, {b['tier']} rooms")
    print(f"Plan by: {r['plan']['source']}   Critic: {'passed' if r['critic']['passed'] else 'issues'} "
          f"after {r['critic']['iterations']} revision(s)\n")
    for d in r["itinerary"]["days"]:
        stops = ", ".join(f"{t['start']} {t['name'].split(' (')[0]}" for t in d["timeline"]) or "—"
        print(f"Day {d['day']:>2} [{d['safety']['label']:<10}] {d['title']:<45} PKR {d['cost']['group_pkr']:>8,}  {stops}")
    print("\nCritic checklist:")
    for c in r["critic"]["checks"]:
        print(f"  {'PASS' if c['passed'] else 'FAIL'}  {c['label']}: {c['detail']}")
    if b["alternatives"]:
        print("\nCheaper options:")
        for o in b["alternatives"]:
            print(f"  - {o['label']}: PKR {o['total']:,}{' (fits)' if o['fits'] else ''}")


if __name__ == "__main__":
    main()
