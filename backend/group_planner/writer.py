"""Writer Agent: turns the agents' decisions into day-by-day cards (no long paragraphs).

The structure, times and costs are built by code from the schedule and the budget, so the
cards always agree with what the Critic checked. With an AI provider the Writer may also
polish each day's title and one-line summary (validated JSON, never numbers or places);
without one, clear template text is used.
"""
from __future__ import annotations

import json
import logging
import time

import config
from group_planner import kb, llm_json, prompts, schedule
from group_planner.executor import Context

log = logging.getLogger("raahi.group.writer")
LEVEL_ORDER = ["low", "moderate", "high", "closed"]


def _hhmm(h: float) -> str:
    minutes = int(round(max(0.0, min(h, 23.9)) * 60 / 5.0) * 5)       # nearest 5 minutes
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _start_hour(pace: dict) -> float:
    hh, mm = pace.get("start", "09:00").split(":")
    return int(hh) + int(mm) / 60


# Spending categories of a day card; the Trip Companion's expense log uses the same names.
COST_KEYS = ("transport", "stay", "food", "activities")


def _day_cost(ctx: Context, day: dict, lines_by_label: dict, sched_days: list[dict]) -> dict[str, float]:
    """Indicative cost of one day for the whole group, by category: its share of the budget subtotal
    (no buffer). Jeeps and the local car count as transport; entry fees as activities."""
    trip, b = ctx.trip, ctx.agent("budget")
    by_cat = (b.get("estimate") or {}).get("by_category") or {}
    days, nights = max(1, trip.days), max(1, trip.days - 1)
    travel_days = max(1, sum(1 for d in sched_days if d["kind"] == "travel"))
    other_days = max(1, sum(1 for d in sched_days if d["kind"] != "travel"))
    c = dict.fromkeys(COST_KEYS, 0.0)
    c["food"] = by_cat.get("food", 0) / days
    if day.get("overnight"):
        c["stay"] = by_cat.get("stay", 0) / nights
    if day["kind"] != "travel":            # activities and the local car are used on days in Skardu
        c["activities"] += by_cat.get("activities", 0) / other_days
        c["transport"] += lines_by_label.get("Local car with driver in Skardu", 0) / other_days
    transport = by_cat.get("transport", 0)
    if b.get("mode") == "flight":
        c["transport"] += transport / 2 if day["kind"] in ("arrival", "departure") else 0
    elif b.get("road_by_bus"):
        c["transport"] += transport / travel_days if day["kind"] == "travel" else 0
    else:
        c["transport"] += transport / days           # a car with driver for the whole trip
    for st in day["stops"]:
        name = st["name"].split(" (")[0]
        c["transport"] += lines_by_label.get(f"Jeep to {name}", 0)
        c["activities"] += lines_by_label.get(f"Entry / fees: {name}", 0)
    return c


def _round_costs(raw: list[dict[str, float]], subtotal: int | None) -> list[dict[str, int]]:
    """Round every category to Rs 100, then put the rounding difference on the most expensive day so
    the day cards add up exactly to the budget subtotal."""
    out = [{k: int(round(v / 100.0) * 100) for k, v in c.items()} for c in raw]
    if out and subtotal is not None:
        diff = int(subtotal) - sum(sum(c.values()) for c in out)
        if abs(diff) > 100 * len(out):
            log.warning("day costs differ from the budget subtotal by %s (more than rounding)", diff)
        if diff:
            biggest = max(out, key=lambda c: sum(c.values()))
            key = max(biggest, key=biggest.get)
            biggest[key] = max(0, biggest[key] + diff)
    return out


def _day_safety(ctx: Context, day: dict) -> dict:
    s = ctx.agent("safety")
    level, notes = "low", []
    flight_day = False
    if day["kind"] in ("travel", "arrival", "departure") and day.get("travel"):
        road = next((r for r in s.get("roads", []) if r.get("route_id") == day["travel"]["route_id"]), None)
        if road and road.get("mode") == "flight":
            flight_day = road["level"] in ("moderate", "high")
            if flight_day:
                level = "moderate"
                notes.append("Flights to Skardu are often delayed by weather this month; keep a buffer day and "
                             "a flexible ticket.")
        elif road:
            level = road["level"]
            if road["level"] != "low":
                notes.append(road.get("advice") or f"{road['level']} risk on this route")
    for st in day["stops"]:
        if (st.get("altitude_m") or 0) >= 3500:
            level = max(level, "moderate", key=LEVEL_ORDER.index)
            notes.append(f"{st['name'].split(' (')[0]} is about {st['altitude_m']:,} m: day visit only, watch for "
                         "headache or breathlessness")
        if st.get("note"):
            notes.append(st["note"])
    labels = {"low": "Low risk", "moderate": "Take care", "high": "High risk", "closed": "Route closed"}
    label = "Flight delays likely" if flight_day and level == "moderate" else labels[level]
    return {"level": level, "label": label, "notes": list(dict.fromkeys(notes))[:3]}


ARRIVAL_START_H = 15.5     # after landing, check-in and rest
DEPARTURE_START_H = 8.5
# Approximate sunset in Skardu (hours, PKT) by month — used only to place "sunset" stops.
SUNSET_H = [17.3, 17.8, 18.3, 18.8, 19.3, 19.6, 19.6, 19.2, 18.5, 17.8, 17.2, 17.0]


def _time_pref(best: str) -> int:
    """0 = morning first ... 3 = sunset/evening last."""
    b = (best or "").lower()
    if "sunrise" in b or b.startswith("early morning") or b.startswith("morning"):
        return 0
    if "sunset" in b or "evening" in b:
        return 3
    if "afternoon" in b:
        return 2
    return 1


def _timeline(ctx: Context, day: dict, pace: dict) -> list[dict]:
    t = {"arrival": ARRIVAL_START_H, "departure": DEPARTURE_START_H}.get(day["kind"], _start_hour(pace))
    items = []
    stops = sorted(day["stops"], key=lambda s: _time_pref(s.get("best_time", "")))
    sunset = SUNSET_H[ctx.trip.month - 1]
    for st in stops:
        if day["kind"] in ("local", "arrival") and not st["full_day"] and _time_pref(st.get("best_time", "")) == 3:
            t = max(t, sunset - st["visit_h"] - st["travel_h_each_way"])     # be there for the sunset
        if st["full_day"]:
            t = min(t, 7.0) if (st.get("altitude_m") or 0) >= 3500 else t   # high places: leave early
            start, end = t, t + st["visit_h"]
            what = f"Full-day trip to {st['name']} (travel included)"
        else:
            t += st["travel_h_each_way"]
            start, end = t, t + st["visit_h"]
            what = f"Visit {st['name']}"
        items.append({"start": _hhmm(start), "end": _hhmm(end), "place_id": st["place_id"],
                      "name": st["name"], "what": what, "duration_h": st["visit_h"],
                      "travel_h": st["travel_h_each_way"], "best_time": st.get("best_time", ""),
                      "jeep": st["jeep_needed"], "altitude_m": st.get("altitude_m"), "note": st.get("note", ""),
                      "tip": ctx.agent("activities").get("place_tips", {}).get(st["place_id"], "")})
        t = end + (0 if st["full_day"] else st["travel_h_each_way"]) + 0.5      # back toward town + a break
    return items


def _template(day: dict, trip) -> tuple[str, str]:
    kind = day["kind"]
    names = [s["name"].split(" (")[0] for s in day["stops"]]
    if kind == "travel":
        hrs = day["travel"]["hours"] if day.get("travel") else None
        return day["title"], (f"About {hrs[0]}–{hrs[1]} hours on the road; start early and stop for meals."
                              if hrs else "A long road day; start early.")
    if kind == "arrival":
        return day["title"], ("Land, check in and rest" + (f", then an easy visit to {names[0]}." if names else "."))
    if kind == "departure":
        return day["title"], "Pack, a last walk in the bazaar and the flight home."
    if kind == "excursion":
        return day["title"], f"A full day out to {names[0]}; take warm layers, snacks and water."
    if names:
        return day["title"], f"{' and '.join(names)} at an easy {trip.trip_type} pace."
    return "Free day in Skardu", "Rest, the bazaar, or a short walk to Kharpocho Fort."


def build_cards(ctx: Context) -> dict:
    trip, b = ctx.trip, ctx.agent("budget")
    sched = b.get("schedule") or {"days": [], "unscheduled": [], "logistics": {}}
    pace = ctx.agent("trip_type").get("pace") or {"start": "09:00"}
    est = b.get("estimate") or {}
    lines_by_label = {l["label"]: l["amount"] for l in est.get("lines", [])}
    food = ctx.agent("activities").get("food", [])
    dos = ctx.agent("activities").get("dos", [])
    cards = []
    costs = _round_costs([_day_cost(ctx, d, lines_by_label, sched["days"]) for d in sched["days"]], est.get("subtotal"))
    for i, d in enumerate(sched["days"]):
        title, summary = _template(d, trip)
        meals = [f"Try {food[(2 * i) % len(food)]['name']} — {food[(2 * i) % len(food)]['about']}"] if food else []
        cost = sum(costs[i].values())
        cards.append({
            "day": d["day"], "date": d["date"], "kind": d["kind"], "title": title, "summary": summary,
            "timeline": _timeline(ctx, d, pace), "travel": d.get("travel"), "overnight": d.get("overnight"),
            "meals": meals, "tip": dos[i % len(dos)] if dos else "",
            "cost": {"group_pkr": cost, "per_person_pkr": int(round(cost / max(1, trip.group_size) / 100.0) * 100),
                     "by_category": costs[i]},
            "safety": _day_safety(ctx, d), "warnings": d.get("warnings", []), "active_h": d.get("active_h", 0),
        })
    return {"days": cards, "unscheduled": sched.get("unscheduled", []), "logistics": sched.get("logistics", {}),
            "source": "template"}


def polish(cards: dict, ctx: Context, deadline: float) -> dict:
    """Let the model rewrite titles/summaries only. Any failure keeps the template text."""
    from pydantic import BaseModel, Field

    class DayText(BaseModel):
        day: int
        title: str = Field(min_length=3, max_length=60)
        summary: str = Field(min_length=10, max_length=160)

    class WriterOut(BaseModel):
        days: list[DayText]

    brief = [{"day": c["day"], "kind": c["kind"], "places": [t["name"] for t in c["timeline"]],
              "title": c["title"], "summary": c["summary"], "safety": c["safety"]["label"]} for c in cards["days"]]
    system = prompts.render("writer")
    user = json.dumps({"trip_type": ctx.trip.trip_type, "group_size": ctx.trip.group_size, "days": brief},
                      ensure_ascii=False)
    out, info = llm_json.ask(system, user, WriterOut, deadline=min(deadline, time.monotonic() + 20))
    by_day = {d.day: d for d in out.days}
    for c in cards["days"]:
        text = by_day.get(c["day"])
        if text:
            c["title"], c["summary"] = text.title.strip(), text.summary.strip()
    cards["source"] = f"ai ({info['model']})"
    return cards


def write(ctx: Context, *, deadline: float = 0.0, emit=None) -> dict:
    cards = build_cards(ctx)
    if config.llm_enabled() and cards["days"] and (not deadline or deadline - time.monotonic() > 8):
        try:
            cards = polish(cards, ctx, deadline or time.monotonic() + 20)
        except Exception as exc:     # wording only: the template text is already correct
            log.warning("writer kept the template text: %s", exc)
            ctx.notes.append("The Writer used template wording (AI wording unavailable).")
    if emit:
        emit({"type": "agent", "agent": "writer", "title": "Writer Agent", "ok": True,
              "summary": f"{len(cards['days'])} day cards ({cards['source']})"})
    return cards
