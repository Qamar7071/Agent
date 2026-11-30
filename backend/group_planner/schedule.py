"""Deterministic day-by-day scheduler used by the Budget agent (to price what fits) and the
Writer (to present it). Realistic by construction:

- travel days come from the knowledge-base route (road from Islamabad = 2 days each way with an
  overnight in Chilas; Gilgit = 1 day; flight = arrival/departure half days),
- one full-day excursion (>= 6 h, e.g. Deosai, Khaplu, Manthokha) per day at most,
- short stops are packed only while visit + local travel time stays within the pace's hours,
- high-altitude places (>= 3,500 m) are never on the arrival day (acclimatise first),
- places that don't fit are listed as "if you have more time", never squeezed in.
"""
from __future__ import annotations

import math
from datetime import timedelta

from group_planner import kb

FULL_DAY_H = 6.0
HIGH_ALT_M = 3500
ROAD_KMH = 30          # average local driving speed when the knowledge base has no route time


def logistics(trip, mode: str) -> dict:
    """Travel days each way and the route used. mode: 'flight' or 'road'."""
    if trip.origin.strip().lower() == "gilgit":
        r = kb.route("gilgit-skardu")
        return {"mode": "road", "route_id": r.id, "route": r.name, "travel_days_each_way": 1,
                "hours_each_way": r.travel_time_h, "overnight_stop": None}
    if mode == "flight":
        r = kb.route("islamabad-skardu-air")
        return {"mode": "flight", "route_id": r.id, "route": r.name, "travel_days_each_way": 0,
                "hours_each_way": r.travel_time_h, "overnight_stop": None}
    r = kb.route("islamabad-skardu-kkh")
    return {"mode": "road", "route_id": r.id, "route": r.name, "travel_days_each_way": 2,
            "hours_each_way": r.travel_time_h, "overnight_stop": r.overnight_stop or "chilas"}


def local_hours(place_id: str, distance_km: float | None) -> float:
    """One-way local travel time from Skardu town to a place."""
    r = kb.route_to(place_id)
    if r and r.travel_time_h:
        return float(sum(r.travel_time_h) / 2)
    if distance_km:
        return round(float(distance_km) / ROAD_KMH, 2)
    return 0.0


def _stop(p: dict, mods: dict[str, str]) -> dict:
    lo, hi = p["time_needed_h"]
    travel = local_hours(p["id"], p.get("distance_from_skardu_km"))
    full_day = hi >= FULL_DAY_H
    visit = hi if full_day else (lo + hi) / 2
    return {"place_id": p["id"], "name": p["name"], "visit_h": round(visit, 2),
            "travel_h_each_way": 0.0 if full_day else round(travel, 2),   # full-day times already include travel
            "best_time": p.get("best_time_of_day", ""), "jeep_needed": bool(p.get("jeep_needed")),
            "altitude_m": p.get("altitude_m"), "full_day": full_day, "entry_fee_pkr": p.get("entry_fee_pkr"),
            "avg_cost_pkr_pp": p.get("avg_cost_pkr_pp"), "note": mods.get(p["id"], ""),
            "tags": p.get("tags", [])}


def _hours(stops: list[dict]) -> float:
    return round(sum(s["visit_h"] + 2 * s["travel_h_each_way"] for s in stops), 2)


def build(trip, places: list[dict], pace: dict, mode: str, mods: dict[str, str] | None = None) -> dict:
    """Returns {"logistics", "days": [...], "unscheduled": [...], "local_days": n}."""
    mods = mods or {}
    lg = logistics(trip, mode)
    n = trip.days
    tw = lg["travel_days_each_way"]
    days: list[dict] = []
    start = trip.start_date

    def add(kind: str, title: str, stops=None, travel=None, overnight="Skardu", warnings=None):
        idx = len(days) + 1
        days.append({"day": idx, "date": (start + timedelta(days=idx - 1)).isoformat() if start else None,
                     "kind": kind, "title": title, "stops": stops or [], "travel": travel,
                     "overnight": overnight, "warnings": warnings or []})

    # Outbound travel.
    if tw == 2:
        add("travel", f"Drive to {lg['overnight_stop'].title()}", travel={"route_id": lg["route_id"], "leg": 1,
            "hours": [10, 12]}, overnight=lg["overnight_stop"].title())
        add("travel", "Drive on to Skardu", travel={"route_id": lg["route_id"], "leg": 2, "hours": [6, 7]})
    elif tw == 1:
        add("travel", "Drive to Skardu", travel={"route_id": lg["route_id"], "leg": 1, "hours": lg["hours_each_way"]})

    local_slots = n - 2 * tw
    if lg["mode"] == "flight":
        local_slots = n                       # arrival and departure days are partly usable
    pool = [_stop(p, mods) for p in places if p["id"] != "skardu-town"]
    full = [s for s in pool if s["full_day"]]
    gentle = pace["active_h"] <= 6           # small children or elders: at most one long day trip, <= 8 h
    if gentle:
        full = [s for s in full if s["visit_h"] <= pace["active_h"] + 2][:1]
    short = [s for s in pool if not s["full_day"]]
    town = next((p for p in places if p["id"] == "skardu-town"), None)
    max_stops, active_h = pace["max_stops"], pace["active_h"]

    for i in range(max(local_slots, 0)):
        first = i == 0
        last = i == local_slots - 1
        if lg["mode"] == "flight" and first:
            # Arrival: fly in, rest, one easy stop close to town (no high altitude on day 1).
            near = [s for s in short if (s["altitude_m"] or 0) < HIGH_ALT_M and s["travel_h_each_way"] <= 0.5]
            stops = near[:1]
            for s in stops:
                short.remove(s)
            add("arrival", "Fly to Skardu and settle in", stops=stops,
                travel={"route_id": lg["route_id"], "leg": 1, "hours": lg["hours_each_way"]},
                warnings=["Rest after arriving at altitude; drink water and keep the first day easy."])
            continue
        if lg["mode"] == "flight" and last and local_slots > 1:
            add("departure", "Bazaar morning and fly home",
                stops=[_stop(town, mods)] if town else [],
                travel={"route_id": lg["route_id"], "leg": 2, "hours": lg["hours_each_way"]}, overnight=None,
                warnings=["Morning flights are often delayed by weather; keep the afternoon free."])
            continue
        # A full local day: one full-day excursion (never on the first day at altitude), else short stops.
        can_go_high = i >= 1 or lg["mode"] == "road"
        pick = next((s for s in full if can_go_high or (s["altitude_m"] or 0) < HIGH_ALT_M), None)
        if pick:
            full.remove(pick)
            add("excursion", f"Day trip: {pick['name']}", stops=[pick])
            continue
        stops: list[dict] = []
        for s in list(short):
            if len(stops) >= max_stops:
                break
            if _hours(stops + [s]) <= active_h:
                stops.append(s)
                short.remove(s)
        town_used = any(d["stops"] and d["stops"][0]["place_id"] == "skardu-town" for d in days)
        if not stops and town and not town_used and lg["mode"] != "flight":   # flights end with a bazaar morning
            stops = [_stop(town, mods)]
        add("local", " · ".join(s["name"].split(" (")[0] for s in stops) or "Free day in Skardu", stops=stops)

    # Return travel.
    if tw == 2:
        add("travel", f"Drive back to {lg['overnight_stop'].title()}", travel={"route_id": lg["route_id"], "leg": 3,
            "hours": [6, 7]}, overnight=lg["overnight_stop"].title())
        add("travel", f"Drive home to {trip.origin}", travel={"route_id": lg["route_id"], "leg": 4,
            "hours": [10, 12]}, overnight=None)
    elif tw == 1:
        add("travel", f"Drive back to {trip.origin}", travel={"route_id": lg["route_id"], "leg": 2,
            "hours": lg["hours_each_way"]}, overnight=None)

    for d in days:
        d["active_h"] = _hours(d["stops"])
    unscheduled = [{"place_id": s["place_id"], "name": s["name"]} for s in full + short]
    return {"logistics": lg, "days": days[:n], "unscheduled": unscheduled, "local_days": max(local_slots, 0)}


def vehicles(people: int, seats: int) -> int:
    return max(1, math.ceil(people / max(1, seats)))
