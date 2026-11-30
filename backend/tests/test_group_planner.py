"""Stages 2-3: Manager JSON plan, step executor, specialist rules, scheduler and Budget agent."""
import json
import time

from conftest import say

from group_planner import budget, executor, manager, schedule, specialists, tools  # noqa: F401 (registers agents)
from group_planner.schemas import GroupTripIn, ManagerPlan, PlanStep


def trip(**kw):
    base = dict(group_size=4, budget_pkr=400_000, month=7, trip_type="friends", days=6)
    base.update(kw)
    return GroupTripIn(**base)


def run(t):
    plan, meta = manager.build_plan(t, deadline=time.monotonic() + 30)
    events = []
    ctx = executor.execute(plan, t, deadline=time.monotonic() + 60, emit=events.append)
    return plan, meta, ctx, events


# ── Manager ──────────────────────────────────────────────────────────────────────
def test_rule_plan_has_required_steps_in_dependency_order():
    plan, meta = manager.build_plan(trip(month=12), deadline=time.monotonic() + 5)
    assert meta["source"] == "rules"
    pairs = [(s.agent, s.tool) for s in plan.steps]
    for need in [("places", "search_places"), ("safety", "get_road_status"), ("safety", "get_weather"),
                 ("trip_type", None), ("budget", "estimate_costs")]:
        assert need in pairs
    assert pairs.count(("safety", "get_road_status")) == 2          # winter: alternative route checked too
    order = ["places", "safety", "activities", "trip_type", "budget"]
    assert [order.index(s.agent) for s in plan.steps] == sorted(order.index(s.agent) for s in plan.steps)
    assert [s.id for s in plan.steps] == [f"s{i + 1}" for i in range(len(plan.steps))]


def test_model_plan_is_validated_repaired_and_retried(ai):
    bad = say("Sure! Here is the plan: {\"steps\": [{\"id\": \"s1\", \"agent\": \"budget\", \"tool\": \"get_weather\"}]}")
    good = {"steps": [{"id": "s1", "agent": "budget", "tool": "estimate_costs", "args": {"buffer_pct": 15}},
                      {"id": "s2", "agent": "places", "tool": "search_places", "args": {"filters": {"month": 7}}},
                      {"id": "s3", "agent": "activities", "tool": "query_local_knowledge", "args": {"topic": "culture"}}],
            "summary": "test"}
    llm = ai.script([bad, say("```json\n" + json.dumps(good) + "\n```")])
    t = trip(kid_under_5=True, kids=1)
    plan, meta = manager.build_plan(t, deadline=time.monotonic() + 30)
    assert meta["source"] == "ai" and meta["attempts"] == 2          # first reply broke the schema
    assert "not valid for the required JSON schema" in llm.requests[1]["json"]["messages"][-1]["content"]
    agents = [s.agent for s in plan.steps]
    assert agents[0] == "places" and agents[-1] == "budget"          # reordered by code
    assert any("missing required step" in n for n in meta["notes"])
    places_step = next(s for s in plan.steps if s.tool == "search_places")
    assert places_step.args["filters"]["kids_under_5"] is True       # child-safety filter enforced
    assert next(s for s in plan.steps if s.tool == "estimate_costs").args == {"buffer_pct": 15}
    assert any(s.agent == "safety" and s.tool == "query_local_knowledge" for s in plan.steps)


def test_model_failing_twice_falls_back_to_rules(ai):
    ai.script([say("no json here"), say("still nothing")])
    plan, meta = manager.build_plan(trip(), deadline=time.monotonic() + 30)
    assert meta["source"] == "rules" and "JSONOutputError" in meta["error"]
    assert ManagerPlan.model_validate(plan.model_dump())


def test_plan_step_rejects_tools_an_agent_may_not_use():
    import pytest
    with pytest.raises(ValueError):
        PlanStep(id="s1", agent="budget", tool="get_road_status")


# ── Executor ─────────────────────────────────────────────────────────────────────
def test_executor_runs_every_step_and_passes_results_forward():
    plan, meta, ctx, events = run(trip())
    assert len(ctx.steps) == len(plan.steps) and all(s.ok for s in ctx.steps)
    assert ctx.agent("budget")["estimate"]["total"] > 0               # Budget used earlier agents' output
    running = [e for e in events if e["type"] == "step" and e["status"] == "running"]
    assert {e["step"]["label"] for e in running} >= {"Checking roads", "Calculating budget"}
    assert {e["agent"] for e in events if e["type"] == "agent"} == {"places", "safety", "activities", "trip_type", "budget"}


def test_failed_tool_is_recorded_and_the_plan_continues(monkeypatch):
    real = tools.call

    def flaky(name, args=None, timeout=None):
        if name == "get_weather":
            return {"tool": name, "ok": False, "data": None, "source": "", "fallback": False,
                    "error": "service down", "verified": False, "todo_verify": [], "ms": 1}
        return real(name, args, timeout)
    monkeypatch.setattr(tools, "call", flaky)
    plan, meta, ctx, events = run(trip())
    failed = executor.failure_report(ctx)
    assert failed and failed[0]["tool"] == "get_weather" and failed[0]["stage"] == "tool"
    assert "estimate" in ctx.agent("budget")                           # later steps still ran
    assert any("get_weather failed" in u for u in ctx.agent("safety").get("unknown", []))


# ── Safety veto ──────────────────────────────────────────────────────────────────
def test_safety_vetoes_deosai_for_a_child_under_five():
    t = trip(month=7, kids=1, kid_under_5=True, trip_type="family", days=7)
    plan, meta, ctx, events = run(t)
    chosen = {p["id"] for p in ctx.agent("places")["selected"]}
    assert "deosai" not in chosen
    excluded = {e["id"] for e in ctx.agent("places").get("excluded", [])} | {v["id"] for v in ctx.agent("safety")["vetoes"]}
    assert "deosai" in excluded
    assert ctx.agent("trip_type")["pace"]["max_stops"] <= 2


def test_safety_adjusts_high_altitude_day_trips_for_adults():
    plan, meta, ctx, events = run(trip(month=7, days=7))
    mods = {m["id"]: m["note"] for m in ctx.agent("safety")["modifications"]}
    assert "deosai" in mods and "same day" in mods["deosai"]


def test_rescore_uses_the_route_actually_chosen():
    plan, meta, ctx, events = run(trip(month=12, days=5))
    before = ctx.agent("safety")["score"]
    after = specialists.rescore(ctx, "islamabad-skardu-air")
    assert ctx.agent("safety")["chosen_route"] == "islamabad-skardu-air"
    assert isinstance(after["score"], int) and after["score"] != before or after["score"] == before


# ── Scheduler ────────────────────────────────────────────────────────────────────
def test_road_trip_from_islamabad_spends_two_days_each_way():
    t = trip(days=6, transport="road")
    plan, meta, ctx, events = run(t)
    days = ctx.agent("budget")["schedule"]["days"]
    assert [d["kind"] for d in days][:2] == ["travel", "travel"] and [d["kind"] for d in days][-2:] == ["travel", "travel"]
    assert days[0]["overnight"] == "Chilas" and len(days) == 6


def test_no_high_altitude_on_arrival_day_and_one_full_day_trip_per_day():
    t = trip(days=7, transport="flight")
    sched = schedule.build(t, run(t)[2].agent("places")["selected"], {"max_stops": 3, "active_h": 10}, "flight")
    assert sched["days"][0]["kind"] == "arrival"
    assert all((s["altitude_m"] or 0) < 3500 for s in sched["days"][0]["stops"])
    for d in sched["days"]:
        assert sum(1 for s in d["stops"] if s["full_day"]) <= 1
        assert d["active_h"] <= 10 or any(s["full_day"] for s in d["stops"])


# ── Budget (sandboxed Python) ────────────────────────────────────────────────────
def test_budget_is_computed_by_sandboxed_python_and_matches_the_items():
    plan, meta, ctx, events = run(trip())
    est = ctx.agent("budget")["estimate"]
    assert "people = 4" in est["code"] and est["sandbox"]["mode"]
    subtotal = sum(round(line["unit_cost"] * line["qty"]) for line in est["lines"])
    assert est["subtotal"] == subtotal and est["total"] == subtotal + est["buffer"]
    assert est["per_person"] == round(est["total"] / 4)


def test_over_budget_plans_get_cheaper_priced_alternatives():
    plan, meta, ctx, events = run(trip(group_size=4, budget_pkr=60_000, month=12, days=5))
    b = ctx.agent("budget")
    assert b["estimate"]["status"] == "over"
    labels = [a["label"] for a in b["alternatives"]]
    assert any("Coach" in label for label in labels)                  # road by coach offered (extended to 6 days)
    assert all(a["total"] > 0 and "estimate" in a for a in b["alternatives"])
    totals = [a["total"] for a in b["alternatives"]]
    assert min(totals) < b["estimate"]["total"]


def test_short_trips_fly_and_road_needs_enough_days():
    _, _, ctx, _ = run(trip(days=4))
    assert ctx.agent("budget")["mode"] == "flight"
    _, _, ctx, _ = run(trip(days=8, budget_pkr=200_000, month=10))
    assert ctx.agent("budget")["mode"] == "road"
    _, _, ctx, _ = run(trip(days=8, budget_pkr=200_000, month=7))      # monsoon: KKH high risk -> fly
    assert ctx.agent("budget")["mode"] == "flight" and ctx.agent("safety")["recommend_flight"]
