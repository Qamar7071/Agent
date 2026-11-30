"""Budget Agent: prices the plan with sandboxed Python (never model arithmetic).

1. Picks the transport mode (the traveller's choice, else the Safety agent's advice, else the
   cheaper option that still leaves enough days in Skardu).
2. Asks the scheduler which places actually fit the days at this group's pace.
3. Turns that into cost items from the knowledge-base cost model (flights, vehicles, jeeps,
   rooms, food, fees, activities) — each item says how its quantity was derived.
4. Runs estimate_costs: a generated Python program executed in the sandbox computes the
   totals, per person, per day and the budget status.
5. If the plan is over budget it tries cheaper variants (lower stay tier, road instead of air,
   fewer jeep excursions, one day shorter), each priced the same way, and proposes the
   cheapest one that fits. It never changes the trip silently: the traveller sees both.
"""
from __future__ import annotations

import logging
import math

from group_planner import kb, schedule, tools
from group_planner.executor import AgentHandler, Context, StepRecord, register
from group_planner.schemas import PlanStep

log = logging.getLogger("raahi.group.budget")
TIERS = ["budget", "mid", "premium"]


def _cost_model() -> dict:
    raw = kb.raw()
    return {"t": raw["transport"], "s": raw["stay_costs"]}


def auto_tier(trip) -> str:
    """Stay tier the budget can carry (about 35% of the money for rooms)."""
    if trip.stay_level != "auto":
        return trip.stay_level
    s = _cost_model()["s"]
    nights = max(1, trip.days - 1)
    rooms = math.ceil(trip.group_size / s["room_sleeps"])
    for tier in ("premium", "mid"):
        if s["room_per_night_by_tier_pkr"][tier] * rooms * nights <= 0.35 * trip.budget_pkr:
            return tier
    return "budget"


def cost_items(trip, sched: dict, tier: str, *, road_by_bus: bool = False) -> list[dict]:
    """Cost items for one scenario. Unknown prices are left out and listed separately."""
    cm = _cost_model()
    t, s = cm["t"], cm["s"]
    people, kids = trip.group_size, trip.kids
    lg = sched["logistics"]
    items: list[dict] = []
    total_days = trip.days
    nights = max(1, total_days - 1)
    local_days = sched["local_days"]
    seats = t["road"]["vehicle_seats"]
    cars = schedule.vehicles(people, seats)

    if lg["mode"] == "flight":
        items.append({"label": "Return flights Islamabad–Skardu", "category": "transport",
                      "unit_cost_pkr": t["flight"]["fare_pp_oneway_pkr"], "qty": 2 * people,
                      "basis": f"{people} people x 2 legs (indicative fare; child fares may be lower)"})
        items.append({"label": "Local car with driver in Skardu", "category": "local_transport",
                      "unit_cost_pkr": t["road"]["local_transport_per_day_pkr"], "qty": local_days * cars,
                      "basis": f"{cars} car(s) x {local_days} day(s)"})
    elif road_by_bus:
        legs = 2
        items.append({"label": f"Coach {trip.origin}–Skardu and back", "category": "transport",
                      "unit_cost_pkr": t["road"]["bus_pp_per_leg_pkr"], "qty": legs * people,
                      "basis": f"{people} people x {legs} legs"})
        items.append({"label": "Local car with driver in Skardu", "category": "local_transport",
                      "unit_cost_pkr": t["road"]["local_transport_per_day_pkr"], "qty": local_days * cars,
                      "basis": f"{cars} car(s) x {local_days} day(s)"})
    else:
        items.append({"label": f"Car with driver for the whole trip ({lg['route']})", "category": "transport",
                      "unit_cost_pkr": t["road"]["vehicle_per_day_pkr"], "qty": total_days * cars,
                      "basis": f"{cars} car(s) of {seats} seats x {total_days} days (driver's stay included)"})

    jeep_places = [st for d in sched["days"] for st in d["stops"] if st["jeep_needed"]]
    jeeps = schedule.vehicles(people, t["road"]["jeep_seats"])
    for st in jeep_places:
        items.append({"label": f"Jeep to {st['name'].split(' (')[0]}", "category": "local_transport",
                      "unit_cost_pkr": t["road"]["excursion_jeep_pkr"], "qty": jeeps,
                      "basis": f"{jeeps} jeep(s) of {t['road']['jeep_seats']} seats"})

    rooms = math.ceil(people / s["room_sleeps"])
    items.append({"label": f"Rooms ({tier})", "category": "stay", "unit_cost_pkr": s["room_per_night_by_tier_pkr"][tier],
                  "qty": rooms * nights, "basis": f"{rooms} room(s) x {nights} night(s), {s['room_sleeps']} per room"})
    eaters = (people - kids) + kids * s["child_food_factor"]
    items.append({"label": "Food", "category": "food", "unit_cost_pkr": s["food_pp_day_pkr"],
                  "qty": round(eaters * total_days, 2),
                  "basis": f"{people - kids} adult(s) + {kids} child(ren) x {s['child_food_factor']} x {total_days} days"})
    if local_days:
        items.append({"label": "Activities (boats, small tickets, tips)", "category": "activities",
                      "unit_cost_pkr": s["activities_pp_day_pkr"], "qty": people * local_days,
                      "basis": f"{people} people x {local_days} day(s)"})
    seen = set()
    for d in sched["days"]:
        for st in d["stops"]:
            fee = st.get("entry_fee_pkr") if st.get("entry_fee_pkr") is not None else st.get("avg_cost_pkr_pp")
            if fee and st["place_id"] not in seen:
                seen.add(st["place_id"])
                items.append({"label": f"Entry / fees: {st['name'].split(' (')[0]}", "category": "fees",
                              "unit_cost_pkr": fee, "qty": people, "basis": f"{people} people (indicative)"})
    return items


def unknown_costs(sched: dict) -> list[str]:
    out = []
    for d in sched["days"]:
        for st in d["stops"]:
            if st.get("entry_fee_pkr") is None and st.get("avg_cost_pkr_pp") is None:
                out.append(f"{st['name'].split(' (')[0]}: fees not in the knowledge base (not included)")
    return list(dict.fromkeys(out))


def price(trip, sched: dict, tier: str, *, road_by_bus: bool = False, buffer_pct: float | None = None) -> dict:
    """Run estimate_costs (sandboxed Python) for one scenario. Returns the tool envelope."""
    buffer_pct = kb.raw()["stay_costs"]["contingency_pct"] if buffer_pct is None else buffer_pct
    args = {"items": cost_items(trip, sched, tier, road_by_bus=road_by_bus), "people": trip.group_size,
            "days": trip.days, "budget_pkr": trip.budget_pkr, "buffer_pct": buffer_pct}
    return tools.call("estimate_costs", args)


class BudgetAgent(AgentHandler):
    name, title = "budget", "Budget Agent"

    def label(self, step: PlanStep) -> str:
        return "Calculating budget"

    def choose_mode(self, ctx: Context) -> tuple[str, str]:
        trip = ctx.trip
        if trip.origin.strip().lower() == "gilgit":
            return "road", "Starting from Gilgit, the road is the only option."
        if trip.transport in ("flight", "road"):
            if trip.transport == "road" and ctx.agent("safety").get("recommend_flight"):
                ctx.notes.append("You chose the road, but the Safety agent rates it high risk this month.")
            return trip.transport, "Your choice."
        if ctx.agent("safety").get("recommend_flight"):
            return "flight", "The road is high risk or closed this month, so flying is safer."
        if ctx.feedback.get("prefer_road"):
            return "road", "Switched to road to fit the budget (Critic feedback)."
        if trip.days < 6:
            return "flight", "Driving takes about 4 of your days (2 each way); flying leaves time to see Skardu."
        return "road", "Driving fits your days and is usually cheaper for groups."

    def prepare(self, step: PlanStep, ctx: Context) -> dict:
        trip = ctx.trip
        st = ctx.agent(self.name)
        mode, why = self.choose_mode(ctx)
        pace = ctx.agent("trip_type").get("pace") or {"max_stops": 2, "active_h": 7}
        mods = {m["id"]: m["note"] for m in ctx.agent("safety").get("modifications", [])}
        places = ctx.agent("places").get("selected", [])
        sched = schedule.build(trip, places, pace, mode, mods)
        tier = st.get("tier_override") or auto_tier(trip)
        st.update(mode=mode, mode_reason=why, tier=tier, schedule=sched, road_by_bus=False)
        buffer_pct = step.args.get("buffer_pct", kb.raw()["stay_costs"]["contingency_pct"])
        return {"items": cost_items(trip, sched, tier), "people": trip.group_size, "days": trip.days,
                "budget_pkr": trip.budget_pkr, "buffer_pct": buffer_pct}

    def digest(self, step: PlanStep, rec: StepRecord, ctx: Context) -> None:
        st = ctx.agent(self.name)
        if rec.ok:
            st["estimate"] = rec.output["data"]
        else:
            st["error"] = rec.error

    def finalize(self, ctx: Context) -> None:
        trip, st = ctx.trip, ctx.agent(self.name)
        if "schedule" not in st:                     # the plan had no budget step: price it anyway
            self.prepare(PlanStep(id="s99", agent="budget", tool="estimate_costs", args={}), ctx)
        if "estimate" not in st:
            out = price(trip, st["schedule"], st["tier"])
            if not out["ok"]:
                st["summary"] = f"Could not calculate the budget: {out['error']}"
                return
            st["estimate"] = out["data"]
        est = st["estimate"]
        st["unknown_costs"] = unknown_costs(st["schedule"])
        st["alternatives"] = []
        if est.get("status") == "over" or ctx.feedback.get("cut_costs"):
            st["alternatives"] = self.cheaper_options(ctx)
        fits = [a for a in st["alternatives"] if a["fits"]]
        st["recommendation"] = fits[0] if fits else (st["alternatives"][-1] if st["alternatives"] else None)
        status = est.get("status", "ok")
        st["summary"] = (f"Total about PKR {est['total']:,} (PKR {est['per_person']:,} per person, "
                         f"{est['percent_of_budget']}% of the budget) — {status}")

    def cheaper_options(self, ctx: Context) -> list[dict]:
        """Cumulative cheaper variants, each priced in the sandbox. Ordered by how little they change."""
        trip, st = ctx.trip, ctx.agent(self.name)
        pace = ctx.agent("trip_type").get("pace") or {"max_stops": 2, "active_h": 7}
        mods = {m["id"]: m["note"] for m in ctx.agent("safety").get("modifications", [])}
        places = list(ctx.agent("places").get("selected", []))
        mode, tier, bus = st["mode"], st["tier"], False
        changes: list[str] = []
        options: list[dict] = []

        def run(label: str, **kw) -> dict | None:
            sched = schedule.build(kw.get("trip", trip), kw.get("places", places), pace, kw.get("mode", mode), mods)
            out = price(kw.get("trip", trip), sched, kw.get("tier", tier), road_by_bus=kw.get("bus", bus))
            if not out["ok"]:
                return None
            e = out["data"]
            opt = {"label": label, "changes": list(changes), "total": e["total"], "per_person": e["per_person"],
                   "days": kw.get("trip", trip).days, "fits": e["total"] <= trip.budget_pkr, "mode": kw.get("mode", mode), "tier": kw.get("tier", tier),
                   "by_bus": kw.get("bus", bus), "estimate": e, "schedule": sched}
            options.append(opt)
            return opt

        # 1. Lower stay tier, one step at a time.
        while TIERS.index(tier) > 0:
            tier = TIERS[TIERS.index(tier) - 1]
            changes.append(f"stay in {tier} rooms")
            if (o := run(f"Stay in {tier} rooms")) and o["fits"]:
                return options
        # 2. Road by coach instead of flying (only if the road is not high risk). Driving from
        #    Islamabad takes 4 days in total, so a shorter trip is extended to 6 days.
        road_ok = not ctx.agent("safety").get("recommend_flight") and trip.origin.lower() != "gilgit"
        if mode == "flight" and road_ok:
            mode, bus = "road", True
            if trip.days >= 6:
                changes.append("travel by coach instead of flying")
                if (o := run("Coach instead of flights")) and o["fits"]:
                    return options
            else:
                trip = trip.model_copy(update={"days": 6})
                changes.append("travel by coach and make it 6 days (driving takes 2 days each way)")
                if (o := run("Coach + 6 days instead of flights", trip=trip)) and o["fits"]:
                    return options
        elif mode == "road" and not bus:
            bus = True
            changes.append("coach instead of a private car")
            if (o := run("Coach instead of a private car")) and o["fits"]:
                return options
        # 3. Drop jeep excursions (the most expensive local transport).
        jeepless = [p for p in places if not p.get("jeep_needed")]
        if len(jeepless) < len(places):
            places = jeepless
            changes.append("skip jeep-only excursions")
            if (o := run("Skip jeep-only excursions", places=places, trip=trip)) and o["fits"]:
                return options
        # 4. One day shorter (never below 3 days, or below 6 when driving from Islamabad).
        floor = 6 if (mode == "road" and trip.origin.lower() != "gilgit") else 3
        if trip.days - 1 >= floor:
            shorter = trip.model_copy(update={"days": trip.days - 1})
            changes.append(f"make it {trip.days - 1} days")
            run(f"{trip.days - 1} days instead of {trip.days}", trip=shorter, places=places)
        return options


register(BudgetAgent())
