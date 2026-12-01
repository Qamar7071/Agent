"""Stage 8: the eval suite (evals/run_evals.py) — every scenario passes, and failures are pinned to the right step."""
import importlib.util
from pathlib import Path

import pytest

from group_planner import manager, tools

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("run_evals", ROOT / "evals" / "run_evals.py")
run_evals = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run_evals)

REQUIRED = {"friends-60k-december", "family-elders-week-august", "couple-30k-october", "large-group-very-low-budget",
            "kid-under-5-high-altitude"}


def scenario(sid):
    return next(s for s in run_evals.load_scenarios() if s["id"] == sid)


def test_scenarios_cover_the_required_cases():
    ids = {s["id"] for s in run_evals.load_scenarios()}
    assert len(ids) >= 10 and REQUIRED <= ids


def test_every_scenario_passes_in_rules_mode():
    rep = run_evals.run_all("rules")
    failed = {r["id"]: r["failures"] for r in rep["scenarios"] if not r["passed"]}
    assert not failed, failed
    assert rep["checks_as_expected"] == {c: rep["total"] for c in run_evals.CHECK_IDS}
    text = run_evals.text_report(rep)
    assert f"{rep['total']}/{rep['total']} scenarios passed" in text and "fail*" in text
    assert "| Scenario |" in run_evals.md_report(rep)


def test_a_failing_tool_is_reported_as_the_tool_step(monkeypatch):
    real = tools.call

    def broken(tool, args=None, timeout=None):
        if tool == "get_weather":
            return tools._envelope("get_weather", False, error="weather service down")
        return real(tool, args, timeout)
    monkeypatch.setattr(tools, "call", broken)
    r = run_evals.run_scenario(scenario("solo-traveller-may"), "rules")
    assert not r["passed"] and r["failing_steps"][0] == "tool"
    assert any("weather service down" in f["detail"] for f in r["failures"])


def test_a_manager_crash_is_reported_as_the_plan_step(monkeypatch):
    def boom(trip):
        raise RuntimeError("no plan")
    monkeypatch.setattr(manager, "default_plan", boom)
    r = run_evals.run_scenario(scenario("solo-traveller-may"), "rules")
    assert r["failing_steps"] == ["plan"] and "no plan" in r["failures"][0]["detail"]


def test_a_wrong_plan_is_reported_as_the_output_step():
    sc = scenario("solo-traveller-may")
    sc = {**sc, "expect": {**sc["expect"], "mode": "road", "checks": {"budget": "fail"}}}
    r = run_evals.run_scenario(sc, "rules")
    assert r["failing_steps"] == ["output"]
    whats = " | ".join(f["what"] for f in r["failures"])
    assert "travels by road" in whats and "critic check 'budget' passed, expected fail" in whats


def test_llm_mode_flags_a_rule_based_fallback_plan():
    r = run_evals.run_scenario(scenario("solo-traveller-may"), "llm")    # no AI configured in tests
    assert r["failing_steps"] == ["plan"] and "fell back" in r["failures"][0]["what"]


def test_unknown_scenario_ids_are_refused():
    with pytest.raises(SystemExit):
        run_evals.load_scenarios(["no-such-scenario"])
