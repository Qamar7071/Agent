"""Critic Agent: verifies every draft plan against a fixed checklist.

The checks are code, not model opinions, so they are repeatable and every failure names
the agent that must fix it and how. The pipeline sends that feedback back and regenerates
(at most twice); whatever still fails is shown to the traveller with a warning.

Checklist (ids are used by the UI and the evals):
  roads          no closed / high-risk road on the travel date, for the chosen route and every excursion
  budget         total cost within the budget
  altitude       altitude and health rules respected for small children and elders
  travel_time    each day's travel + visits fit the day; the trip isn't mostly driving
  culture        local do's and don'ts included
  trip_type      the pace and places match a family / couple / friends trip
"""
from __future__ import annotations

from group_planner import kb
from group_planner.executor import Context

LABELS = {
    "roads": "Roads open and safe on the travel dates",
    "budget": "Total cost within the budget",
    "altitude": "Altitude & health safe for kids and elders",
    "travel_time": "Realistic travel time each day",
    "culture": "Local do's and don'ts included",
    "trip_type": "Matches the trip type",
}
CHECK_ORDER = list(LABELS)
TRAVEL_DAY_MAX_H = 12


def _check(cid: str, passed: bool, detail: str, *, agent: str | None = None, fix: dict | None = None,
           severity: str = "critical") -> dict:
    return {"id": cid, "label": LABELS[cid], "passed": passed, "detail": detail,
            "agent": None if passed else agent, "fix": None if passed else (fix or {}),
            "severity": "ok" if passed else severity}


def _stops(ctx: Context) -> list[dict]:
    sched = ctx.agent("budget").get("schedule") or {"days": []}
    return [s for d in sched["days"] for s in d["stops"]]


def check_roads(ctx: Context) -> dict:
    trip, safety = ctx.trip, ctx.agent("safety")
    level = safety.get("chosen_route_level", "unknown")
    problems, drop, notes = [], [], []
    flying = ctx.agent("budget").get("mode") == "flight"
    if flying and level in ("high", "moderate"):
        notes.append(f"flights have a {level} chance of weather delays this month, so a buffer day is advised")
    elif level == "closed":
        problems.append("the chosen route to Skardu is usually closed in this month")
    elif level == "high":
        problems.append("the chosen route to Skardu is high risk in this month")
    for s in _stops(ctx):
        r = kb.route_to(s["place_id"])
        if r and trip.month in r.closed_months:
            problems.append(f"the road to {s['name']} is usually closed in this month")
            drop.append({"id": s["place_id"], "why": "road usually closed in this month (Critic)"})
        elif r and trip.month in r.risk_by_month.get("high", []):
            problems.append(f"the road to {s['name']} is high risk in this month ({r.risk_kind or 'landslides'})")
            drop.append({"id": s["place_id"], "why": f"road high risk in this month: {r.risk_kind or 'landslides'} (Critic)"})
    if not problems:
        return _check("roads", True, (f"Route risk: {level}" + (f" ({'; '.join(notes)})" if notes else "")
                                      + "; no closed or high-risk excursion roads."))
    if drop:
        return _check("roads", False, "; ".join(problems), agent="places", fix={"drop_places": drop})
    alt_ok = level in ("high", "closed") and ctx.agent("budget").get("mode") == "road" \
        and trip.origin.strip().lower() != "gilgit"
    if alt_ok and trip.transport != "road":
        return _check("roads", False, "; ".join(problems), agent="budget", fix={"prefer_flight": True})
    if alt_ok:       # the traveller chose the road: no loop can change that, so explain instead
        safer = ctx.agent("budget").get("safer_option")
        extra = (f" Flying instead would cost about PKR {safer['total']:,}"
                 f"{' and fits your budget' if safer['fits'] else ''}." if safer else " Flying is safer this month.")
        return _check("roads", False, "; ".join(problems) + "." + extra + " You chose the road, so Raahi kept it.")
    # Nothing left to switch to (e.g. flights are the risky option too): keep as a visible warning.
    return _check("roads", False, "; ".join(problems) + ". No safer alternative: keep a buffer day and check "
                  "NHMP 130 before travelling.", agent=None, severity="warning")


def check_budget(ctx: Context) -> dict:
    b = ctx.agent("budget")
    est = b.get("estimate")
    if not est:
        return _check("budget", False, "The budget could not be calculated.", agent="budget", fix={"retry": True})
    if est["total"] <= ctx.trip.budget_pkr:
        return _check("budget", True, f"PKR {est['total']:,} of PKR {ctx.trip.budget_pkr:,} "
                      f"({est['percent_of_budget']}%).")
    over = est["total"] - ctx.trip.budget_pkr
    detail = f"PKR {est['total']:,} is PKR {over:,} over the budget of PKR {ctx.trip.budget_pkr:,}."
    same_days = [a for a in b.get("alternatives", []) if a["days"] == ctx.trip.days]
    if b.get("override_applied") or not same_days:
        cheapest = min(b.get("alternatives", []), key=lambda a: a["total"], default=None)
        hint = (f" Cheapest option found: {cheapest['label'].lower()} for about PKR {cheapest['total']:,}."
                if cheapest else " No cheaper option found in the knowledge base.")
        done = " Cheaper choices were already applied." if b.get("override_applied") else ""
        return _check("budget", False, detail + done + hint, agent=None, severity="critical")
    return _check("budget", False, detail, agent="budget", fix={"cut_costs": True})


def check_altitude(ctx: Context) -> dict:
    trip = ctx.trip
    bad, drop = [], []
    sched = ctx.agent("budget").get("schedule") or {"days": []}
    for d in sched["days"]:
        for s in d["stops"]:
            p = kb.place(s["place_id"])
            if not p:
                continue
            if trip.kid_under_5 and p.suitable_for["kids_under_5"] == "no":
                bad.append(f"{p.name} is not suitable for a child under 5")
                drop.append({"id": p.id, "why": "not suitable for a child under 5 (Critic)"})
            elif trip.elders and p.suitable_for["elders"] == "no":
                bad.append(f"{p.name} is not suitable for elders")
                drop.append({"id": p.id, "why": "not suitable for elders (Critic)"})
            if d["kind"] == "arrival" and p.altitude_m >= 3500:
                bad.append(f"{p.name} is on the arrival day (no time to acclimatise)")
    if not bad:
        who = [w for w, on in (("a child under 5", trip.kid_under_5), ("elders", trip.elders)) if on]
        return _check("altitude", True, "Altitude rules respected" + (f" for {' and '.join(who)}." if who else "."))
    return _check("altitude", False, "; ".join(bad), agent="safety", fix={"drop_places": drop})


def check_travel_time(ctx: Context) -> dict:
    sched = ctx.agent("budget").get("schedule")
    pace = ctx.agent("trip_type").get("pace") or {"active_h": 8}
    if not sched:
        return _check("travel_time", False, "No schedule to check.", agent="budget", fix={"retry": True})
    long_days = [d for d in sched["days"]
                 if not any(s["full_day"] for s in d["stops"]) and d.get("active_h", 0) > pace["active_h"] + 0.5]
    travel_days = [d for d in sched["days"] if d["kind"] == "travel"]
    too_long_drive = [d for d in travel_days if d["travel"] and max(d["travel"]["hours"] or [0]) > TRAVEL_DAY_MAX_H]
    mostly_driving = sched["local_days"] < 1 or (travel_days and len(travel_days) > sched["local_days"] + 2)
    if long_days:
        return _check("travel_time", False, f"Day {long_days[0]['day']} has {long_days[0]['active_h']} h of visits and "
                      f"local travel (limit {pace['active_h']} h).", agent="trip_type", fix={"slower_pace": True})
    if too_long_drive:
        return _check("travel_time", False, f"Day {too_long_drive[0]['day']} has more than {TRAVEL_DAY_MAX_H} h of driving.",
                      agent=None, severity="warning")
    if mostly_driving:
        if ctx.agent("budget").get("mode") == "road" and ctx.trip.origin.strip().lower() != "gilgit" \
                and ctx.trip.transport != "road":
            return _check("travel_time", False, f"{len(travel_days)} of {ctx.trip.days} days are driving; "
                          "flying would leave time for Skardu.", agent="budget", fix={"prefer_flight": True},
                          severity="warning")
        return _check("travel_time", False, f"{len(travel_days)} of {ctx.trip.days} days are spent driving. "
                      "Add days or fly.", agent=None, severity="warning")
    return _check("travel_time", True, f"Every day fits within {pace['active_h']} h; "
                  f"{len(travel_days)} travel day(s), {sched['local_days']} day(s) in Skardu.")


def check_culture(ctx: Context) -> dict:
    a = ctx.agent("activities")
    dos, donts = a.get("dos") or [], a.get("donts") or []
    if len(dos) >= 3 and len(donts) >= 3:
        return _check("culture", True, f"{len(dos)} do's and {len(donts)} don'ts included.")
    return _check("culture", False, "Fewer than 3 do's or don'ts in the plan.", agent="activities",
                  fix={"use_knowledge_base": True})


def check_trip_type(ctx: Context) -> dict:
    trip = ctx.trip
    pace = ctx.agent("trip_type").get("pace")
    sched = ctx.agent("budget").get("schedule") or {"days": []}
    if not pace:
        return _check("trip_type", False, "The pace was not set.", agent="trip_type", fix={"retry": True})
    crowded = [d for d in sched["days"] if len([s for s in d["stops"] if not s["full_day"]]) > pace["max_stops"]]
    if crowded:
        return _check("trip_type", False, f"Day {crowded[0]['day']} has more stops than a {trip.trip_type} "
                      f"trip should ({pace['max_stops']}).", agent="trip_type", fix={"slower_pace": True})
    tags = {t for s in _stops(ctx) for t in s.get("tags", [])}
    hard = [s["name"] for s in _stops(ctx) if (kb.place(s["place_id"]) or None) and
            kb.place(s["place_id"]).difficulty == "hard"]
    if (trip.trip_type == "family" or trip.elders) and hard:
        return _check("trip_type", False, f"{hard[0]} is a hard visit for a family trip.", agent="places",
                      fix={"drop_places": [{"id": kb.resolve_place(hard[0]).id,
                                            "why": "too hard for this group (Critic)"}]})
    wants = {"friends": {"adventure", "hiking", "desert", "jeep", "camping"},
             "couple": {"lakes", "viewpoint", "sunset", "history"}}.get(trip.trip_type)
    if wants and not (tags & wants) and sched["local_days"] >= 2:
        return _check("trip_type", False, f"No {trip.trip_type}-style places ({', '.join(sorted(wants))}) in the plan.",
                      agent=None, severity="warning")
    return _check("trip_type", True, f"{trip.trip_type.title()} pace: up to {pace['max_stops']} stops and "
                  f"{pace['active_h']} h a day.")


def review(ctx: Context) -> dict:
    """Run every check. `fixable` are failures with an agent and a fix the pipeline can apply."""
    checks = [check_roads(ctx), check_budget(ctx), check_altitude(ctx), check_travel_time(ctx),
              check_culture(ctx), check_trip_type(ctx)]
    fixable = [c for c in checks if not c["passed"] and c["agent"]]
    return {"passed": all(c["passed"] for c in checks), "checks": checks, "fixable": fixable,
            "critical_failures": [c["id"] for c in checks if not c["passed"] and c["severity"] == "critical"]}
