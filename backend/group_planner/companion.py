"""Trip Companion for group plans: spending vs budget during the trip, tomorrow's advice and alerts.

Stateless and deterministic. The browser keeps the plan and the expense log and sends both; all
arithmetic here is plain code (no LLM), and tomorrow's alerts come from the planner's own tools.

- Warning level from money spent / total budget: ok, 70%, 90%, over.
- Projection = money spent + what the plan still needs:
    * daily categories (food, activities): today's unspent share + every remaining day, so
      overspending keeps showing up;
    * one-off categories (stay, transport): whatever of the planned amount is still unpaid, so a
      hotel or flight paid in advance is never counted twice, and one paid at checkout is not forgotten.
- Suggestions for tomorrow when the projection is over budget, each with an estimated saving
  from the knowledge base cost model (values still marked TODO_VERIFY are flagged).
- Alerts for tomorrow: weather (live forecast when the date is close, typical otherwise), the
  road or flight on travel days, roads to tomorrow's places, altitude.
"""
from __future__ import annotations

import logging
import math
from datetime import date as Date, timedelta  # 'date' is also a field name below
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from clock import today_pk
from group_planner import kb, tools

log = logging.getLogger("raahi.group.companion")

CATEGORIES = ("food", "stay", "transport", "activities", "shopping", "other")
DAILY = ("food", "activities")          # spent day by day
ONE_OFF = ("stay", "transport")         # often paid in advance or in one go
HIGH_ALT_M = 3500
TRAVEL_KINDS = ("travel", "arrival", "departure")

Category = Literal["food", "stay", "transport", "activities", "shopping", "other"]


class Expense(BaseModel):
    amount_pkr: int = Field(ge=1, le=10_000_000)
    category: Category
    day: int = Field(ge=1, le=30)
    note: str = Field(default="", max_length=80)


class DayCost(BaseModel):
    """A day card's planned cost by category (writer.COST_KEYS)."""
    food: int = Field(default=0, ge=0, le=50_000_000)
    stay: int = Field(default=0, ge=0, le=50_000_000)
    transport: int = Field(default=0, ge=0, le=50_000_000)
    activities: int = Field(default=0, ge=0, le=50_000_000)

    def total(self) -> int:
        return self.food + self.stay + self.transport + self.activities


class PlanDay(BaseModel):
    day: int = Field(ge=1, le=30)
    kind: str = Field(default="local", max_length=20)
    title: str = Field(default="", max_length=120)
    date: Date | None = None
    cost: DayCost = Field(default_factory=DayCost)
    places: list[str] = Field(default_factory=list, max_length=8)
    route_id: str | None = Field(default=None, max_length=60)


class CompanionIn(BaseModel):
    budget_pkr: int = Field(ge=1_000, le=50_000_000)
    group_size: int = Field(ge=1, le=30)
    kids: int = Field(default=0, ge=0, le=30)
    kid_under_5: bool = False
    elders: int = Field(default=0, ge=0, le=30)
    month: int = Field(ge=1, le=12)
    start_date: Date | None = None          # the day the trip started (Day 1)
    tier: Literal["budget", "mid", "premium"] = "mid"
    plan_days: list[PlanDay] = Field(min_length=1, max_length=30)
    expenses: list[Expense] = Field(default_factory=list, max_length=2000)
    today: int | None = Field(default=None, ge=1, le=30)   # trip day number; worked out from start_date if missing

    @model_validator(mode="after")
    def _check(self):
        n = len(self.plan_days)
        if [d.day for d in self.plan_days] != list(range(1, n + 1)):
            raise ValueError("plan_days must be days 1, 2, 3… in order")
        if self.today is not None and self.today > n:
            raise ValueError("today is after the last day of the plan")
        if any(e.day > n for e in self.expenses):
            raise ValueError("an expense is logged on a day after the trip")
        if self.kids + self.elders > self.group_size:
            raise ValueError("kids and elders are part of the group, so together they can't be more than the group size")
        return self


# ── small helpers ────────────────────────────────────────────────────────────────
def level_for(pct: float) -> str:
    if pct > 100:
        return "over"
    if pct >= 90:
        return "warn90"
    if pct >= 70:
        return "warn70"
    return "ok"


LEVEL_TEXT = {
    "ok": "Spending is fine so far.",
    "warn70": "70% of the budget is used. Keep an eye on spending.",
    "warn90": "90% of the budget is used. Only small spends from here.",
    "over": "You are over budget.",
}


def trip_day(inp: CompanionIn, on: Date | None = None) -> int:
    """Today's trip day (1..N): sent by the app, else counted from the start date."""
    n = len(inp.plan_days)
    if inp.today:
        return inp.today
    if inp.start_date:
        return max(1, min(n, ((on or today_pk()) - inp.start_date).days + 1))
    return 1


def date_of(inp: CompanionIn, day: PlanDay) -> Date | None:
    if day.date:
        return day.date
    return inp.start_date + timedelta(days=day.day - 1) if inp.start_date else None


def short(name: str) -> str:
    return name.split(" (")[0]


def rs(n: float) -> str:
    return f"Rs {int(round(n)):,}"


def _eaters(inp: CompanionIn) -> float:
    s = kb.raw()["stay_costs"]
    return (inp.group_size - inp.kids) + inp.kids * s["child_food_factor"]


def _place_saving(pid: str, inp: CompanionIn) -> tuple[int, int]:
    """(entry fees for the group, jeep hire) for one place, from the same cost model as the Budget agent."""
    p = kb.place(pid)
    if not p:
        return 0, 0
    road = kb.raw()["transport"]["road"]
    fee = p.entry_fee_pkr if p.entry_fee_pkr is not None else (p.avg_cost_pkr_pp or 0)
    jeep = road["excursion_jeep_pkr"] * math.ceil(inp.group_size / road["jeep_seats"]) if p.jeep_needed else 0
    return fee * inp.group_size, jeep


def _free_places(inp: CompanionIn, month: int) -> list[kb.Place]:
    """Places the knowledge base lists as free (avg cost 0), reachable by car this month, suitable for the
    group and not already in the plan; nearest first. Unknown costs (null) are not treated as free."""
    planned = {p for d in inp.plan_days for p in d.places}
    out = []
    for p in kb.places().values():
        if p.id in planned or p.avg_cost_pkr_pp != 0 or p.entry_fee_pkr not in (0, None) or p.jeep_needed:
            continue
        if month not in p.open_months or p.altitude_m >= HIGH_ALT_M:
            continue
        if inp.kid_under_5 and p.suitable_for["kids_under_5"] == "no":
            continue
        if inp.elders and p.suitable_for["elders"] == "no":
            continue
        out.append(p)
    return sorted(out, key=lambda p: p.distance_from_skardu_km or 0)


# ── money ────────────────────────────────────────────────────────────────────────
def money(inp: CompanionIn, today: int) -> dict:
    spent = {c: 0 for c in CATEGORIES}
    spent_today = {c: 0 for c in CATEGORIES}
    for e in inp.expenses:
        spent[e.category] += e.amount_pkr
        if e.day == today:
            spent_today[e.category] += e.amount_pkr
    planned = {c: sum(getattr(d.cost, c) for d in inp.plan_days) for c in DAILY + ONE_OFF}
    today_plan = inp.plan_days[today - 1].cost
    # What the plan still needs from now on (see the module docstring).
    still = {c: max(0, getattr(today_plan, c) - spent_today[c]) + sum(getattr(d.cost, c) for d in inp.plan_days
                                                                       if d.day > today) for c in DAILY}
    still |= {c: max(0, planned[c] - spent[c]) for c in ONE_OFF}
    total_spent = sum(spent.values())
    projected = total_spent + sum(still.values())
    days_after = len(inp.plan_days) - today
    # Money free for food, activities and extras once unpaid stay/transport and the rest of today are set aside.
    free = inp.budget_pkr - total_spent - sum(still[c] for c in ONE_OFF) - sum(
        max(0, getattr(today_plan, c) - spent_today[c]) for c in DAILY)
    pct = round(total_spent / inp.budget_pkr * 100, 1)
    return {
        "spent": spent, "spent_today": spent_today, "planned": planned, "still": still,
        "total_spent": total_spent, "percent": pct, "projected": projected,
        "per_day_after_today": int(free / days_after) if days_after > 0 else None,
    }


# ── tomorrow ─────────────────────────────────────────────────────────────────────
def suggestions(inp: CompanionIn, today: int, tomorrow: PlanDay | None, m: dict, month: int) -> tuple[list[dict], int]:
    """What to do or avoid tomorrow to stay on budget. Returns (suggestions, gap to close)."""
    gap = max(0, m["projected"] - inp.budget_pkr)
    if tomorrow is None:
        return [], gap
    s = kb.raw()["stay_costs"]
    if not gap:
        spare = inp.budget_pkr - m["projected"]
        return [{"kind": "keep", "text": f"You are on track: if you follow the plan you will finish with about "
                 f"{rs(spare)} spare.", "saving_pkr": 0, "unverified": False}], 0
    out: list[dict] = []
    free = _free_places(inp, month)
    for pid in tomorrow.places:
        p = kb.place(pid)
        if not p:
            continue
        fees, jeep = _place_saving(pid, inp)
        alt = next((f for f in free if f.id != pid), None)
        instead = f" Go to {short(alt.name)} instead (free in Raahi's data)." if alt else ""
        if jeep:
            out.append({"kind": "skip_jeep", "text": f"Skip the jeep trip to {short(p.name)}.{instead}",
                        "saving_pkr": jeep + fees, "unverified": True})
        elif fees and alt:
            out.append({"kind": "swap_free", "text": f"Swap {short(p.name)} (about {rs(fees)} in fees for the "
                        f"group) for {short(alt.name)} (free in Raahi's data).", "saving_pkr": fees,
                        "unverified": True})
    cheap = s.get("food_local_dhaba_pp_day_pkr")
    if cheap and cheap < s["food_pp_day_pkr"]:
        save = int(round((s["food_pp_day_pkr"] - cheap) * _eaters(inp) / 100.0) * 100)
        out.append({"kind": "food", "text": f"Eat at local dhabas tomorrow (about {rs(cheap)} a person for the "
                    f"day instead of {rs(s['food_pp_day_pkr'])}).", "saving_pkr": save, "unverified": True})
    nights = sum(1 for d in inp.plan_days if d.day > today and d.cost.stay > 0)
    stay_unpaid = m["spent"]["stay"] < m["planned"]["stay"]
    if inp.tier != "budget" and nights and stay_unpaid:
        cheaper = "mid" if inp.tier == "premium" else "budget"
        tiers = s["room_per_night_by_tier_pkr"]
        rooms = math.ceil(inp.group_size / s["room_sleeps"])
        last = "the last night" if nights == 1 else f"the last {nights} nights"
        out.append({"kind": "rooms", "text": f"If your booking allows, move to {cheaper} rooms for {last}.",
                    "saving_pkr": (tiers[inp.tier] - tiers[cheaper]) * rooms * nights, "unverified": True})
    extras = m["spent"]["shopping"] + m["spent"]["other"]
    if extras:
        out.append({"kind": "extras", "text": f"Hold back on shopping and extras ({rs(extras)} so far) until the "
                    "budget is back on track.", "saving_pkr": 0, "unverified": False})
    out.sort(key=lambda x: -x["saving_pkr"])
    return out, gap


def _road_alert(rid: str, when, local: bool) -> dict | None:
    r = tools.call("get_road_status", {"route": rid, "month_or_date": when})
    if not r["ok"]:
        return {"type": "road", "level": "info", "text": "Road status could not be checked. Call NHMP 130 before "
                "you leave.", "details": [], "source": "", "live": False}
    d = r["data"]
    if local and d["level"] == "low":
        return None
    flight = d.get("mode") == "flight"
    if flight:
        text = f"Flights to and from Skardu: {d['level']} chance of weather delays. Keep your plans flexible."
        level = "warning" if d["level"] in ("moderate", "high", "closed") else "info"
    else:
        text = f"{d['route']}: {d['level']} risk." + (" Expect it to be closed." if d["closed"] else "")
        level = "danger" if d["closed"] else ("warning" if d["level"] in ("moderate", "high") else "info")
    details = [x["detail"] for x in d.get("reasons", []) if x.get("detail")][:2]
    if not flight:
        details.append(d.get("advice", ""))
    return {"type": "flight" if flight else "road", "level": level, "text": text, "details": [x for x in details if x],
            "source": r["source"], "live": bool(d.get("live_sources"))}


def alerts(inp: CompanionIn, tomorrow: PlanDay | None) -> list[dict]:
    if tomorrow is None:
        return []
    day_date = date_of(inp, tomorrow)
    when = day_date.isoformat() if day_date else inp.month
    out: list[dict] = []
    places = [kb.place(p) for p in tomorrow.places if kb.place(p)]
    spot = max(places, key=lambda p: p.altitude_m) if places else kb.place("skardu-town")
    w = tools.call("get_weather", {"place": spot.id, "month_or_date": when})
    if w["ok"]:
        d = w["data"]
        live = d.get("kind") == "forecast"
        temps = f", {d['low_c']} to {d['high_c']} °C" if d.get("high_c") is not None else ""
        out.append({"type": "weather", "level": "warning" if d.get("risks") else "info",
                    "text": f"{'Forecast' if live else 'Usual weather this month'} at {short(d['place'])}: "
                            f"{d.get('conditions', '')}{temps}.",
                    "details": d.get("risks", [])[:3] + ([] if live else [d.get("note", "")]),
                    "source": w["source"], "live": live})
    else:
        out.append({"type": "weather", "level": "info", "text": "Weather could not be checked. Look at a forecast "
                    "before you leave.", "details": [], "source": "", "live": False})
    if tomorrow.route_id and tomorrow.kind in TRAVEL_KINDS:
        a = _road_alert(tomorrow.route_id, when, local=False)
        if a:
            out.append(a)
    for p in places:
        r = kb.route_to(p.id)
        if r and r.id != tomorrow.route_id:
            a = _road_alert(r.id, when, local=True)
            if a:
                out.append(a)
        if p.altitude_m >= HIGH_ALT_M:
            who = []
            if inp.kid_under_5:
                who.append("the young child")
            if inp.elders:
                who.append("elders")
            extra = f" Keep {' and '.join(who)} warm and the visit short." if who else ""
            out.append({"type": "altitude", "level": "warning",
                        "text": f"{short(p.name)} is about {p.altitude_m:,} m high. Go early and come back the same day."
                                f"{extra}",
                        "details": ["Turn back if anyone gets a bad headache, vomits or is breathless at rest, "
                                    "and see a doctor. General advice only, not a diagnosis."],
                        "source": "Knowledge base", "live": False})
    return out


# ── the status ───────────────────────────────────────────────────────────────────
def status(inp: CompanionIn) -> dict:
    today = trip_day(inp)
    m = money(inp, today)
    level = level_for(m["percent"])
    tomorrow = inp.plan_days[today] if today < len(inp.plan_days) else None
    t_date = date_of(inp, tomorrow) if tomorrow else None
    month = t_date.month if t_date else inp.month
    tips, gap = suggestions(inp, today, tomorrow, m, month)
    left = inp.budget_pkr - m["total_spent"]
    message = LEVEL_TEXT[level] + (f" {rs(-left)} over." if level == "over" else "")
    log.info("companion: day=%s/%s spent=%s (%.1f%%) projected=%s budget=%s level=%s tips=%s", today,
             len(inp.plan_days), m["total_spent"], m["percent"], m["projected"], inp.budget_pkr, level, len(tips))
    return {
        "ok": True,
        "today": today, "days_total": len(inp.plan_days),
        "budget_pkr": inp.budget_pkr, "spent_pkr": m["total_spent"], "left_pkr": left,
        "percent_used": m["percent"], "level": level, "message": message,
        "spent_today_pkr": sum(m["spent_today"].values()),
        "projected_total_pkr": m["projected"], "projected_left_pkr": inp.budget_pkr - m["projected"],
        "on_track": m["projected"] <= inp.budget_pkr,
        "per_day_after_today_pkr": m["per_day_after_today"],
        "by_category": [{"category": c, "spent_pkr": m["spent"][c], "planned_pkr": m["planned"].get(c)}
                        for c in CATEGORIES],
        "tomorrow": ({"day": tomorrow.day, "title": tomorrow.title, "kind": tomorrow.kind,
                      "date": t_date.isoformat() if t_date else None,
                      "planned_pkr": tomorrow.cost.total(),
                      "planned_daily_pkr": sum(getattr(tomorrow.cost, c) for c in DAILY)} if tomorrow else None),
        "suggestions": tips, "gap_pkr": gap,
        "gap_after_savings_pkr": max(0, gap - sum(x["saving_pkr"] for x in tips)),
        "alerts": alerts(inp, tomorrow),
        "emergency": kb.raw()["emergency"]["numbers"],
        "notes": ["Amounts are Raahi estimates, not quotes. Savings marked 'estimate' use values that are not "
                  "verified yet.",
                  "Raahi cannot confirm road or weather status. Call NHMP 130 on the morning you travel."],
    }
