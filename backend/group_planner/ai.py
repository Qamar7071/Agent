"""Optional AI layer for the specialist agents.

Rules decide; the model may only refine inside the limits code gives it:
- Places may re-order the candidate places and explain them (it cannot add a place),
- Safety may write advice (it cannot remove a veto or a modification),
- Activities may write per-place tips and pick dishes from the knowledge base,
- Trip-Type may write pace notes.
Every reply is validated JSON (pydantic) checked against the allowed ids; anything else is
dropped. Any failure (no provider, invalid JSON twice, timeout) leaves the rule-based result.
"""
from __future__ import annotations

import json
import logging
import time

from pydantic import BaseModel, Field

import config
from group_planner import llm_json, prompts

log = logging.getLogger("raahi.group.ai")
CALL_BUDGET_S = 15


class PlacePick(BaseModel):
    id: str = Field(max_length=40)
    why: str = Field(min_length=3, max_length=160)


class PlacesOut(BaseModel):
    ranked: list[PlacePick] = Field(min_length=1, max_length=12)


class SafetyOut(BaseModel):
    advice: list[str] = Field(min_length=1, max_length=5)


class PlaceTip(BaseModel):
    id: str = Field(max_length=40)
    tip: str = Field(min_length=5, max_length=160)


class ActivitiesOut(BaseModel):
    tips: list[PlaceTip] = Field(default_factory=list, max_length=12)
    dishes: list[str] = Field(default_factory=list, max_length=6)


class TripTypeOut(BaseModel):
    notes: list[str] = Field(min_length=1, max_length=4)


def ask(agent: str, payload: dict, schema, ctx) -> BaseModel | None:
    """Ask the model for this agent's refinement. Returns None (and records why) on any failure."""
    st = ctx.agent(agent)
    if not config.llm_enabled():
        return None
    remaining = (ctx.deadline - time.monotonic()) if ctx.deadline else CALL_BUDGET_S
    if remaining < 6:
        st["ai"] = {"used": False, "error": "skipped: out of time"}
        return None
    try:
        system = prompts.render(agent)
        out, info = llm_json.ask(system, json.dumps(payload, ensure_ascii=False, default=str), schema,
                                 deadline=time.monotonic() + min(CALL_BUDGET_S, remaining - 3))
        st["ai"] = {"used": True, "model": info["model"], "attempts": info["attempts"]}
        return out
    except Exception as exc:
        st["ai"] = {"used": False, "error": f"{type(exc).__name__}: {str(exc)[:160]}"}
        log.warning("%s agent kept its rule-based result: %s", agent, st["ai"]["error"])
        return None


def _trip(ctx) -> dict:
    t = ctx.trip
    return {"group_size": t.group_size, "kids": t.kids, "kid_under_5": t.kid_under_5, "elders": t.elders,
            "trip_type": t.trip_type, "month": t.month, "days": t.days, "interests": t.interests}


def refine_places(ctx) -> None:
    st = ctx.agent("places")
    selected = st.get("selected", [])
    if len(selected) < 2:
        return
    payload = {"trip": _trip(ctx), "candidates": [
        {k: p.get(k) for k in ("id", "name", "altitude_m", "difficulty", "time_needed_h", "tags", "reasons",
                               "cautions", "description")} for p in selected]}
    out = ask("places", payload, PlacesOut, ctx)
    if not out:
        return
    allowed = {p["id"]: p for p in selected}
    order, seen = [], set()
    for pick in out.ranked:
        if pick.id in allowed and pick.id not in seen:            # unknown ids are ignored
            seen.add(pick.id)
            allowed[pick.id]["ai_why"] = pick.why.strip()
            order.append(allowed[pick.id])
    if not order:
        st["ai"]["error"] = "no valid place ids in the reply"
        return
    st["selected"] = order + [p for p in selected if p["id"] not in seen]    # nothing is dropped by the model


def refine_safety(ctx) -> None:
    st = ctx.agent("safety")
    payload = {"trip": _trip(ctx), "risks": st.get("risks", []), "vetoes": st.get("vetoes", []),
               "modifications": st.get("modifications", []), "altitude_rules": st.get("altitude_rules", []),
               "places": [p["name"] for p in ctx.agent("places").get("selected", [])]}
    out = ask("safety", payload, SafetyOut, ctx)
    if out:
        st["advice"] = [a.strip()[:160] for a in out.advice if a.strip()]


def refine_activities(ctx) -> None:
    st = ctx.agent("activities")
    places = ctx.agent("places").get("selected", [])
    dishes = st.get("food", [])
    payload = {"trip": _trip(ctx), "places": [{"id": p["id"], "name": p["name"], "best_time": p.get("best_time_of_day"),
                                              "hours": p.get("time_needed_h")} for p in places],
               "dishes": [d["name"] for d in dishes], "dos": st.get("dos", []), "donts": st.get("donts", [])}
    out = ask("activities", payload, ActivitiesOut, ctx)
    if not out:
        return
    ids = {p["id"] for p in places}
    st["place_tips"] = {t.id: t.tip.strip() for t in out.tips if t.id in ids}
    names = {d["name"].lower(): d for d in dishes}
    picked = [names[n.lower()] for n in out.dishes if n.lower() in names]    # only knowledge-base dishes
    if picked:
        st["food"] = picked + [d for d in dishes if d not in picked]


def refine_trip_type(ctx) -> None:
    st = ctx.agent("trip_type")
    payload = {"trip": _trip(ctx), "pace": st.get("pace"), "reasons": st.get("reasons", [])}
    out = ask("trip_type", payload, TripTypeOut, ctx)
    if out:
        st["notes"] = [n.strip()[:160] for n in out.notes if n.strip()]
