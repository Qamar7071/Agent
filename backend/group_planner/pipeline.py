"""The group trip planner, end to end.

    traveller input -> Manager (JSON step plan) -> executor runs the steps through the
    specialist agents -> Critic checklist -> feedback to the named agents and regenerate
    (max 2 times) -> Writer (day cards) -> final plan with a Safety Score and budget summary.

`run()` is what the API calls. Pass `emit` to receive progress events as they happen
(the UI shows "Checking roads...", "Calculating budget..." from them).
"""
from __future__ import annotations

import logging
import time
from typing import Callable

import config
from group_planner import budget, critic, executor, kb, manager, specialists  # noqa: F401 (registers agents)
from group_planner.schemas import AGENT_ORDER, GroupTripIn, PlanStep

log = logging.getLogger("raahi.group.pipeline")

MAX_ITERATIONS = 2
DEADLINE_S = 90
# When an agent changes its output, everything after it in AGENT_ORDER runs again.
FIX_KEYS = ("drop_places", "cut_costs", "prefer_flight", "slower_pace", "use_knowledge_base", "retry")


def _emit(emit: Callable | None, event: dict) -> None:
    if emit:
        try:
            emit(event)
        except Exception:      # a closed connection must not stop the plan
            log.debug("emit failed", exc_info=True)


def apply_feedback(ctx: executor.Context, fixable: list[dict]) -> str | None:
    """Merge the Critic's fixes into ctx.feedback. Returns the earliest agent that must re-run."""
    earliest = None
    for check in fixable:
        fix = check.get("fix") or {}
        for key in FIX_KEYS:
            if key not in fix:
                continue
            if key == "drop_places":
                have = {d["id"] for d in ctx.feedback.get("drop_places", [])}
                ctx.feedback.setdefault("drop_places", []).extend(d for d in fix[key] if d["id"] not in have)
            else:
                ctx.feedback[key] = fix[key]
        agent = check["agent"]
        if "drop_places" in fix:
            agent = "places"            # re-select from the candidates, then everything after it
        if agent in AGENT_ORDER and (earliest is None or AGENT_ORDER.index(agent) < AGENT_ORDER.index(earliest)):
            earliest = agent
        ctx.notes.append(f"Critic -> {agent}: {check['detail']}")
    return earliest


def rerun_from(ctx: executor.Context, agent: str, emit: Callable | None = None) -> None:
    """Re-run `agent` and every agent after it, reusing tool results already fetched.
    Only the Budget agent calls a tool again (it re-prices the new plan in the sandbox)."""
    for name in AGENT_ORDER[AGENT_ORDER.index(agent):]:
        if name == "budget":
            step = PlanStep(id=f"s{min(len(ctx.steps) + 1, 99)}", agent="budget", tool="estimate_costs",
                            args={"buffer_pct": ctx.agent("budget").get("buffer_pct", 10)},
                            purpose="Re-price the revised plan")
            executor.run_step(step, ctx, emit)
        executor.finalize_agent(name, ctx, emit)


def _rescore(ctx: executor.Context) -> None:
    sched = ctx.agent("budget").get("schedule")
    if sched:
        specialists.rescore(ctx, sched["logistics"]["route_id"])


def final_badge(safety: dict, review: dict) -> dict:
    """Safety badge after the Critic: unresolved critical failures make it high risk."""
    badge = dict(safety.get("badge") or specialists.badge_for(0))
    failing = {c["id"]: c for c in review["checks"] if not c["passed"]}
    if any(c["severity"] == "critical" for c in failing.values()) and failing.keys() & {"roads", "altitude"}:
        return specialists.badge_for(min(safety.get("score", 0), 59))
    if (failing.keys() & {"roads", "altitude"}) and badge["level"] == "safe":
        return specialists.badge_for(79)
    return badge


def _slim_alternative(a: dict) -> dict:
    return {k: a[k] for k in ("label", "changes", "total", "per_person", "days", "fits", "mode", "tier", "by_bus",
                              "skip_jeeps")}


def assemble(ctx: executor.Context, plan, meta: dict, history: list[dict], itinerary: dict, started: float) -> dict:
    s, b, a = ctx.agent("safety"), ctx.agent("budget"), ctx.agent("activities")
    est = b.get("estimate") or {}
    final = history[-1]
    badge = final_badge(s, final)
    return {
        "ok": True,
        "trip": ctx.trip.model_dump(mode="json"),
        "safety": {"score": s.get("score"), "badge": badge, "risks": s.get("risks", []),
                   "vetoes": s.get("vetoes", []), "modifications": s.get("modifications", []),
                   "route": s.get("chosen_route"), "route_level": s.get("chosen_route_level"),
                   "emergency": s.get("emergency"), "altitude_rules": s.get("altitude_rules", []),
                   "packing": s.get("packing", []), "advice": s.get("advice", [])},
        "pace": {**(ctx.agent("trip_type").get("pace") or {}), "reasons": ctx.agent("trip_type").get("reasons", []),
                 "notes": ctx.agent("trip_type").get("notes", [])},
        "budget": {**{k: est.get(k) for k in ("total", "subtotal", "buffer", "buffer_pct", "per_person", "per_day",
                                              "per_person_per_day", "budget", "difference", "percent_of_budget",
                                              "status", "daily_limit", "daily_limit_per_person", "by_category",
                                              "lines", "code")},
                   "mode": b.get("mode"), "mode_reason": b.get("mode_reason"), "tier": b.get("tier"),
                   "by_bus": b.get("road_by_bus", False), "changed_to_fit": b.get("override_applied"),
                   "alternatives": [_slim_alternative(x) for x in b.get("alternatives", [])],
                   "safer_option": b.get("safer_option"),
                   "unknown_costs": b.get("unknown_costs", [])},
        "itinerary": itinerary,
        "culture": {"dos": a.get("dos", []), "donts": a.get("donts", []), "events": a.get("religious_events", [])},
        "food": a.get("food", []), "food_tips": a.get("food_tips", []),
        "critic": {"passed": final["passed"], "iterations": len(history) - 1, "checks": final["checks"],
                   "history": [{"passed": h["passed"], "failed": [c["id"] for c in h["checks"] if not c["passed"]]}
                               for h in history]},
        "plan": {"source": meta.get("source"), "model": meta.get("model"), "summary": plan.summary,
                 "notes": meta.get("notes", []), "error": meta.get("error"),
                 "steps": [r.public() for r in ctx.steps]},
        "agents": {name: ctx.agent(name).get("summary") for name in AGENT_ORDER},
        "ai_used": {name: bool(ctx.agent(name).get("ai", {}).get("used")) for name in AGENT_ORDER
                    if name != "budget"} | {"manager": meta.get("source") == "ai",
                                             "writer": str(itinerary.get("source", "")).startswith("ai")},
        "notes": ctx.notes,
        "failures": executor.failure_report(ctx),
        "meta": {"ms": int((time.monotonic() - started) * 1000), "ai": config.llm_enabled(),
                 "kb_version": kb.raw()["meta"].get("version"), "todo_verify_fields": kb.todo_verify_count()},
    }


def run(trip: GroupTripIn | dict, *, emit: Callable | None = None, max_iterations: int = MAX_ITERATIONS,
        deadline_s: float = DEADLINE_S) -> dict:
    started = time.monotonic()
    trip = trip if isinstance(trip, GroupTripIn) else GroupTripIn.model_validate(trip)
    deadline = started + deadline_s
    log.info("group plan: size=%s budget=%s month=%s days=%s type=%s kids<5=%s elders=%s", trip.group_size,
             trip.budget_pkr, trip.month, trip.days, trip.trip_type, trip.kid_under_5, trip.elders)

    _emit(emit, {"type": "stage", "stage": "manager", "label": "Planning the steps"})
    plan, meta = manager.build_plan(trip, deadline=deadline)
    _emit(emit, {"type": "plan", "source": meta["source"], "summary": plan.summary, "notes": meta["notes"],
                 "steps": [s.model_dump() for s in plan.steps]})

    ctx = executor.execute(plan, trip, deadline=deadline, emit=emit)
    _rescore(ctx)

    history: list[dict] = []
    for i in range(max_iterations + 1):
        _emit(emit, {"type": "stage", "stage": "critic", "label": "Critic is checking the plan"})
        review = critic.review(ctx)
        history.append(review)
        _emit(emit, {"type": "critic", "iteration": i, "passed": review["passed"],
                     "checks": [{k: c[k] for k in ("id", "label", "passed", "severity", "detail")}
                                for c in review["checks"]]})
        log.info("critic iteration=%s passed=%s failed=%s", i, review["passed"],
                 [c["id"] for c in review["checks"] if not c["passed"]])
        if review["passed"] or i == max_iterations or not review["fixable"]:
            break
        before = repr(sorted(ctx.feedback.items(), key=lambda kv: kv[0]))
        start = apply_feedback(ctx, review["fixable"])
        if start is None or repr(sorted(ctx.feedback.items(), key=lambda kv: kv[0])) == before:
            log.info("critic feedback would not change the plan; stopping")
            break
        _emit(emit, {"type": "stage", "stage": "revise", "label": f"Fixing the plan ({start} agent)",
                     "agents": AGENT_ORDER[AGENT_ORDER.index(start):]})
        rerun_from(ctx, start, emit)
        _rescore(ctx)

    _emit(emit, {"type": "stage", "stage": "writer", "label": "Writing your day-by-day plan"})
    from group_planner import writer     # imported late: the Writer is optional for the core pipeline
    itinerary = writer.write(ctx, deadline=deadline, emit=emit)
    result = assemble(ctx, plan, meta, history, itinerary, started)
    log.info("group plan done in %sms: total=%s status=%s safety=%s critic_passed=%s", result["meta"]["ms"],
             result["budget"]["total"], result["budget"]["status"], result["safety"]["score"],
             result["critic"]["passed"])
    return result
