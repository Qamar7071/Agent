"""Stage 1: local knowledge base, tools and the code sandbox (all offline)."""
import json
import time
from datetime import timedelta

import pytest

import data
from clock import today_pk
from group_planner import kb, sandbox, tools


# ── knowledge base ───────────────────────────────────────────────────────────────
def test_knowledge_base_loads_and_flags_unverified_fields():
    k = kb.load()
    assert len(k["places"]) >= 10 and len(k["routes"]) >= 8
    assert kb.todo_verify_count() > 20          # unverified values are marked, not hidden


def test_knowledge_base_agrees_with_the_curated_dataset():
    dd = data.destinations()
    assert kb.place("deosai").altitude_m == dd["deosai"]["altitude_m"]
    assert kb.place("skardu-town").altitude_m == dd["skardu"]["altitude_m"]
    kkh = kb.route("islamabad-skardu-kkh")
    legs = data.leg("islamabad", "chilas")["km"] + data.leg("chilas", "skardu")["km"]
    assert kkh.distance_km == legs
    seasonal = {r["id"]: r["typical_open_months"] for r in data.seasonal_routes()}
    assert set(kb.route("skardu-deosai").closed_months).isdisjoint(seasonal["deosai-road"])
    cm = data.cost_model()
    assert kb.raw()["transport"]["flight"]["fare_pp_oneway_pkr"] == cm["flight_pp_oneway"]
    assert kb.raw()["stay_costs"]["room_per_night_by_tier_pkr"] == cm["room_per_night_by_tier"]


def test_resolve_place_by_name_fragment():
    assert kb.resolve_place("Shigar").id == "shigar-fort"
    assert kb.resolve_place("upper kachura").id == "upper-kachura"
    assert kb.resolve_place("nowhere") is None


# ── get_weather ──────────────────────────────────────────────────────────────────
def test_weather_for_a_month_is_typical_and_altitude_adjusted():
    sk = tools.call("get_weather", {"place": "skardu-town", "month_or_date": "July"})
    de = tools.call("get_weather", {"place": "deosai", "month_or_date": 7})
    assert sk["ok"] and sk["data"]["kind"] == "typical" and not sk["verified"]
    assert de["data"]["high_c"] < sk["data"]["high_c"] - 8          # ~1,900 m higher
    assert sk["todo_verify"]                                        # climate table still to verify


def test_winter_weather_warns_about_freezing():
    w = tools.call("get_weather", {"place": "skardu", "month_or_date": "December"})
    assert any("Freezing" in r for r in w["data"]["risks"])


def test_weather_for_a_near_date_falls_back_when_live_weather_is_off():
    soon = (today_pk() + timedelta(days=3)).isoformat()
    w = tools.call("get_weather", {"place": "shangrila", "month_or_date": soon})
    assert w["ok"] and w["fallback"] and w["data"]["kind"] == "typical"
    assert "switched off" in w["error"]


def test_weather_unknown_place_fails_cleanly():
    w = tools.call("get_weather", {"place": "Atlantis", "month_or_date": 5})
    assert not w["ok"] and "not in the knowledge base" in w["error"]


# ── get_road_status ──────────────────────────────────────────────────────────────
def test_deosai_road_is_closed_in_winter():
    r = tools.call("get_road_status", {"route": "deosai", "month_or_date": "December"})
    assert r["ok"] and r["data"]["closed"] and r["data"]["level"] == "closed"
    assert r["data"]["status"] == "not_verified"           # never claims a road is open


def test_kkh_monsoon_is_high_risk_and_babusar_closed_in_january():
    kkh = tools.call("get_road_status", {"route": "islamabad-skardu", "month_or_date": 8})
    bab = tools.call("get_road_status", {"route": "babusar", "month_or_date": "January"})
    assert kkh["data"]["level"] == "high" and kkh["fallback"]      # seasonal only: no live source in tests
    assert bab["data"]["closed"]


def test_a_plugged_in_road_provider_can_raise_the_risk():
    class Feed:
        name = "official_feed"

        def assess(self, route, month, when):
            return {"level": "closed", "live": True, "source": "Test feed", "detail": "Blocked at Shatial"}

    tools.register_road_provider(Feed())
    try:
        r = tools.call("get_road_status", {"route": "islamabad-skardu-kkh", "month_or_date": 10})
        assert r["data"]["closed"] and "official_feed" in r["data"]["live_sources"] and not r["fallback"]
    finally:
        tools.ROAD_PROVIDERS.pop()


def test_a_failing_road_provider_does_not_hide_the_others():
    class Broken:
        name = "broken"

        def assess(self, route, month, when):
            raise RuntimeError("feed down")

    tools.register_road_provider(Broken())
    try:
        r = tools.call("get_road_status", {"route": "deosai", "month_or_date": 1})
        assert r["ok"] and r["data"]["closed"] and "broken" in r["error"]
    finally:
        tools.ROAD_PROVIDERS.pop()


def test_unknown_route_is_an_error():
    assert not tools.call("get_road_status", {"route": "moon-road", "month_or_date": 5})["ok"]


# ── search_places ────────────────────────────────────────────────────────────────
def _ids(res, key="recommended"):
    return {p["id"] for p in res["data"][key]}


def test_december_excludes_deosai_and_basho():
    r = tools.call("search_places", {"filters": {"month": 12}})
    assert {"deosai", "basho"} <= _ids(r, "excluded")
    assert "shigar-fort" in _ids(r)


def test_child_under_5_excludes_deosai_even_in_summer():
    r = tools.call("search_places", {"filters": {"month": 8, "kids_under_5": True}})
    why = {p["id"]: p["why"] for p in r["data"]["excluded"]}
    assert "children under 5" in why["deosai"]


def test_elders_exclude_steep_kharpocho():
    r = tools.call("search_places", {"filters": {"month": 6, "elders": True}})
    assert "kharpocho-fort" in _ids(r, "excluded")


def test_friends_who_like_adventure_get_adventure_first():
    r = tools.call("search_places", {"filters": {"month": 7, "trip_type": "friends", "interests": ["adventure"],
                                                 "max_difficulty": "moderate"}})
    top = r["data"]["recommended"][:4]
    assert any("adventure" in p["tags"] for p in top)


def test_altitude_limit_is_respected():
    r = tools.call("search_places", {"filters": {"month": 7, "max_altitude_m": 3000}})
    assert all(p["altitude_m"] <= 3000 for p in r["data"]["recommended"])


# ── estimate_costs (sandbox) ─────────────────────────────────────────────────────
def test_costs_are_computed_by_sandboxed_code():
    items = [{"label": "Flights", "category": "transport", "unit_cost_pkr": 30000, "qty": 8},
             {"label": "Rooms", "category": "stay", "unit_cost_pkr": 10000, "qty": 8},
             {"label": "Food", "category": "food", "unit_cost_pkr": 2500, "qty": 20}]
    r = tools.call("estimate_costs", {"items": items, "people": 4, "days": 5, "budget_pkr": 300000})
    d = r["data"]
    assert r["ok"] and d["subtotal"] == 240000 + 80000 + 50000
    assert d["buffer"] == 37000 and d["total"] == 407000
    assert d["per_person"] == round(407000 / 4) and d["status"] == "over" and d["difference"] == -107000
    assert "items.append(['Flights'" in d["code"] and d["sandbox"]["mode"] in ("subprocess", "in_process")


def test_costs_reject_bad_input():
    r = tools.call("estimate_costs", {"items": [{"label": "x", "category": "bribes", "unit_cost_pkr": 1, "qty": 1}],
                                      "people": 2, "days": 2})
    assert not r["ok"] and "Invalid arguments" in r["error"]


@pytest.mark.parametrize("code", [
    "import os\nresult = 1",
    "result = open('/etc/passwd').read()",
    "result = ().__class__.__bases__",
    "while True:\n    pass",
    "result = 10 ** 10 ** 10",
    "result = eval('1+1')",
    "f = lambda: 1\nresult = f()",
    "result = __import__('os')",
    "x = 1\nresult = x.real",
])
def test_sandbox_refuses_dangerous_code(code):
    with pytest.raises(sandbox.SandboxError):
        sandbox.run(code)


def test_sandbox_stops_huge_loops():
    out = sandbox.run("total = 0\nfor i in range(10 ** 9):\n    total = total + 1\nresult = total".replace("10 ** 9", "1000000000"))
    assert not out["ok"] and "too long" in out["error"].lower()


def test_sandbox_runs_safe_code():
    out = sandbox.run("xs = [1, 2, 3]\nresult = {'sum': sum(xs), 'max': max(xs), 'avg': round(sum(xs) / len(xs), 2)}")
    assert out["ok"] and out["result"] == {"sum": 6, "max": 3, "avg": 2.0}


# ── query_local_knowledge ────────────────────────────────────────────────────────
def test_knowledge_topics():
    food = tools.call("query_local_knowledge", {"topic": "food"})
    culture = tools.call("query_local_knowledge", {"topic": "dos and donts"})
    em = tools.call("query_local_knowledge", {"topic": "emergency"})
    assert any(d["name"] == "Balay" for d in food["data"]["content"]["dishes"])
    assert culture["data"]["content"]["dos"] and culture["data"]["content"]["donts"]
    assert any(n["number"] == "1122" for n in em["data"]["content"]["numbers"])
    assert tools.call("query_local_knowledge", {"topic": "Shigar"})["data"]["topic"] == "place"
    assert tools.call("query_local_knowledge", {"topic": "babusar"})["data"]["topic"] == "route"
    assert not tools.call("query_local_knowledge", {"topic": "quantum physics"})["ok"]


# ── call(): timeouts and validation ──────────────────────────────────────────────
def test_slow_tool_times_out_and_falls_back(monkeypatch):
    def slow(_args):
        time.sleep(2)
        return tools._envelope("get_weather", True, {"kind": "forecast"})

    monkeypatch.setitem(tools.TOOLS["get_weather"], "fn", slow)
    r = tools.call("get_weather", {"place": "deosai", "month_or_date": "2026-07-01"}, timeout=0.2)
    assert r["ok"] and r["fallback"] and r["data"]["kind"] == "typical" and "timed out" in r["error"]


def test_invalid_args_and_unknown_tool():
    assert "Invalid arguments" in tools.call("get_weather", {"place": "x"})["error"]
    assert not tools.call("teleport", {})["ok"]


def test_tool_descriptions_are_json_schema():
    desc = tools.describe()
    assert {d["name"] for d in desc} == set(tools.TOOLS)
    json.dumps(desc)
