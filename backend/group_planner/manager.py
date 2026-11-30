"""Manager / Planner agent: turns the group's input into a validated JSON step plan.

- With an AI provider: the model writes the plan from prompts/manager.md (JSON only), which is
  validated against schemas.ManagerPlan and retried once if invalid.
- Without one (or if the model fails): a rule-based plan with the same schema.
- Either way the plan is then *repaired* by code: required steps are added if missing, steps
  are put in dependency order, and month/date arguments are filled in. The Manager never
  executes anything itself.
"""
from __future__ import annotations

import json
import logging
import time

import config
from group_planner import llm_json, prompts, tools
from group_planner.schemas import AGENT_ORDER, AGENT_TOOLS, REQUIRED, GroupTripIn, ManagerPlan, PlanStep

log = logging.getLogger("raahi.group.manager")

AGENT_DESCRIPTIONS = {
    "places": "Recommends places by month, weather, road status and the group's needs (search_places).",
    "safety": "Altitude, road-closure, landslide and weather risk; kids/elders; emergency info. Can veto places.",
    "activities": "Local food, cultural do's and don'ts, best timings and realistic durations.",
    "trip_type": "Adjusts pace and choices for family, couple or friends (no tool needed).",
    "budget": "Prices everything with sandboxed Python (estimate_costs); warns if over budget.",
}
WINTER = {12, 1, 2, 3}
MONSOON = {7, 8}


def main_route(trip: GroupTripIn) -> str:
    if trip.origin.strip().lower() == "gilgit":
        return "gilgit-skardu"
    return "islamabad-skardu-air" if trip.transport == "flight" else "islamabad-skardu-kkh"


def alternative_route(trip: GroupTripIn) -> str | None:
    main = main_route(trip)
    if main == "gilgit-skardu":
        return None
    if main == "islamabad-skardu-air":
        return "islamabad-skardu-kkh"
    return "islamabad-skardu-babusar" if trip.month in (6, 9, 10) else "islamabad-skardu-air"


def _filters(trip: GroupTripIn) -> dict:
    gentle = trip.kid_under_5 or trip.elders > 0
    return {"month": trip.month, "kids_under_5": trip.kid_under_5, "elders": trip.elders > 0,
            "trip_type": trip.trip_type, "interests": trip.interests,
            "max_difficulty": "easy" if gentle and trip.trip_type == "family" else "moderate"}


def default_plan(trip: GroupTripIn) -> ManagerPlan:
    """Rule-based plan with the same schema as the model's (used without AI, or as a fallback)."""
    steps = [
        {"agent": "places", "tool": "search_places", "args": {"filters": _filters(trip)},
         "purpose": "Find places that fit the month and the group"},
        {"agent": "safety", "tool": "get_road_status", "args": {"route": main_route(trip), "month_or_date": trip.when},
         "purpose": "Check the main route to Skardu"},
    ]
    alt = alternative_route(trip)
    if alt and (trip.month in WINTER or trip.month in MONSOON or trip.transport == "flight"):
        steps.append({"agent": "safety", "tool": "get_road_status", "args": {"route": alt, "month_or_date": trip.when},
                      "purpose": "Check the alternative route"})
    steps.append({"agent": "safety", "tool": "get_weather", "args": {"place": "skardu-town", "month_or_date": trip.when},
                  "purpose": "Weather in Skardu for the trip"})
    if trip.kid_under_5 or trip.elders:
        steps.append({"agent": "safety", "tool": "query_local_knowledge", "args": {"topic": "altitude"},
                      "purpose": "Altitude rules for children and elders"})
    steps += [
        {"agent": "activities", "tool": "query_local_knowledge", "args": {"topic": "culture"},
         "purpose": "Cultural do's and don'ts"},
        {"agent": "activities", "tool": "query_local_knowledge", "args": {"topic": "food"},
         "purpose": "Local food to try"},
        {"agent": "trip_type", "tool": None, "args": {}, "purpose": f"Set the pace for a {trip.trip_type} trip"},
        {"agent": "budget", "tool": "estimate_costs", "args": {"buffer_pct": 10},
         "purpose": "Price the plan and compare with the budget"},
    ]
    return ManagerPlan(steps=[PlanStep(id=f"s{i + 1}", **s) for i, s in enumerate(steps)],
                       summary=f"Rule-based plan for a {trip.days}-day {trip.trip_type} trip in month {trip.month}.")


def repair(plan: ManagerPlan, trip: GroupTripIn) -> tuple[ManagerPlan, list[str]]:
    """Make any plan safe to run: required steps present, dependency order, arguments filled."""
    notes: list[str] = []
    steps = [s.model_copy(deep=True) for s in plan.steps]
    have = {(s.agent, s.tool) for s in steps}
    defaults = default_plan(trip).steps
    for agent, tool in REQUIRED:
        if (agent, tool) not in have:
            add = next(d for d in defaults if d.agent == agent and d.tool == tool)
            steps.append(add.model_copy(deep=True))
            notes.append(f"Added a missing required step: {agent}/{tool or 'no tool'}.")
    if (trip.kid_under_5 or trip.elders) and not any(s.agent == "safety" and s.tool == "query_local_knowledge"
                                                     for s in steps):
        steps.append(next(d for d in defaults if d.agent == "safety" and d.tool == "query_local_knowledge"))
        notes.append("Added the altitude check because the group has a small child or elders.")
    order = sorted(range(len(steps)), key=lambda i: (AGENT_ORDER.index(steps[i].agent), i))
    if order != list(range(len(steps))):
        notes.append("Reordered steps so every agent runs after the agents it depends on.")
    steps = [steps[i] for i in order]
    for i, s in enumerate(steps):
        s.id = f"s{i + 1}"
        if s.tool in ("get_weather", "get_road_status") and not s.args.get("month_or_date"):
            s.args["month_or_date"] = trip.when
        if s.tool == "search_places":
            f = dict(s.args.get("filters") or {})
            f.setdefault("month", trip.month)
            if trip.kid_under_5:
                f["kids_under_5"] = True        # never let a plan drop the child-safety filter
            if trip.elders:
                f["elders"] = True
            s.args = {"filters": f}
        if s.tool == "estimate_costs":
            s.args = {"buffer_pct": s.args.get("buffer_pct", 10)}   # items always come from the Budget agent
    return ManagerPlan(steps=steps[:12], summary=plan.summary), notes


def build_plan(trip: GroupTripIn, *, deadline: float, on_call=None) -> tuple[ManagerPlan, dict]:
    """Returns (plan, meta). meta: source ("ai" or "rules"), notes, error, model."""
    meta: dict = {"source": "rules", "notes": [], "error": None, "model": None}
    plan = None
    if config.llm_enabled():
        agents = "\n".join(f"- {a}: {AGENT_DESCRIPTIONS[a]} Tools: "
                           f"{', '.join(sorted(t or 'none' for t in AGENT_TOOLS[a]))}" for a in AGENT_ORDER)
        system = prompts.render("manager", agents=agents, tools=json.dumps(tools.describe(), ensure_ascii=False))
        user = json.dumps({**trip.model_dump(mode="json"), "adults": trip.adults}, ensure_ascii=False)
        try:
            plan, info = llm_json.ask(system, user, ManagerPlan, deadline=min(deadline, time.monotonic() + 25),
                                      on_call=on_call)
            meta.update(source="ai", model=info["model"], attempts=info["attempts"])
        except Exception as exc:   # invalid JSON twice, provider down, out of time
            meta["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
            log.warning("manager fell back to the rule-based plan: %s", meta["error"])
    if plan is None:
        plan = default_plan(trip)
    plan, notes = repair(plan, trip)
    meta["notes"] = notes
    return plan, meta
