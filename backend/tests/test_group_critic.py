"""Stage 4: Critic checklist and the reflection loop."""
import json
from group_planner import critic, executor, pipeline, specialists
from group_planner.schemas import GroupTripIn

IDS = ["roads", "budget", "altitude", "travel_time", "culture", "trip_type"]


def plan(**kw):
    base = dict(group_size=4, budget_pkr=500_000, month=10, trip_type="friends", days=6)
    base.update(kw)
    return pipeline.run(base)


def test_result_has_scores_cards_and_every_check():
    r = plan()
    assert [c["id"] for c in r["critic"]["checks"]] == IDS
    assert 0 <= r["safety"]["score"] <= 100 and r["safety"]["badge"]["level"] in ("safe", "caution", "high_risk")
    assert r["budget"]["total"] and r["budget"]["per_person"] and r["budget"]["daily_limit"]
    assert len(r["itinerary"]["days"]) == 6
    day = r["itinerary"]["days"][1]
    assert {"title", "summary", "timeline", "cost", "safety", "meals", "tip"} <= day.keys()
    assert sum(d["cost"]["group_pkr"] for d in r["itinerary"]["days"]) == r["budget"]["subtotal"]
    assert r["plan"]["steps"] and all("label" in s for s in r["plan"]["steps"])


def test_monsoon_high_risk_excursion_is_removed_by_the_loop():
    r = plan(month=8, days=7, trip_type="family", elders=2, group_size=6, budget_pkr=900_000)
    first, last = r["critic"]["history"][0], r["critic"]["history"][-1]
    assert "roads" in first["failed"] and "roads" not in last["failed"]
    visited = {t["place_id"] for d in r["itinerary"]["days"] for t in d["timeline"]}
    assert "manthokha" not in visited
    assert any("Critic -> places" in n for n in r["notes"])


def test_over_budget_applies_same_day_savings_then_stops():
    r = plan(group_size=3, budget_pkr=400_000, month=7, trip_type="family", days=6, kids=1, kid_under_5=True)
    assert r["budget"]["changed_to_fit"]                         # e.g. "Stay in budget rooms"
    assert r["critic"]["iterations"] <= pipeline.MAX_ITERATIONS
    assert r["budget"]["total"] <= 400_000 or not r["critic"]["passed"]


def test_impossible_budget_is_reported_not_looped():
    r = plan(group_size=4, budget_pkr=60_000, month=12, days=5)
    budget_check = next(c for c in r["critic"]["checks"] if c["id"] == "budget")
    assert not budget_check["passed"] and "Cheapest option" in budget_check["detail"]
    assert r["critic"]["iterations"] == 0                        # no fix could help: no wasted rounds
    assert r["budget"]["alternatives"]


def test_altitude_check_catches_deosai_for_a_small_child():
    t = GroupTripIn(group_size=3, budget_pkr=500_000, month=7, trip_type="family", days=6, kids=1, kid_under_5=True)
    ctx = executor.Context(trip=t)
    ctx.state["budget"] = {"schedule": {"days": [
        {"day": 3, "kind": "excursion", "stops": [{"place_id": "deosai", "name": "Deosai", "full_day": True,
                                                    "visit_h": 10, "travel_h_each_way": 0, "tags": []}]}]}}
    c = critic.check_altitude(ctx)
    assert not c["passed"] and c["agent"] == "safety" and c["fix"]["drop_places"][0]["id"] == "deosai"


def test_unresolved_altitude_failure_forces_a_high_risk_badge():
    review = {"checks": [{"id": "altitude", "passed": False, "severity": "critical"}]}
    badge = pipeline.final_badge({"score": 95, "badge": specialists.badge_for(95)}, review)
    assert badge["level"] == "high_risk"


def test_critic_events_are_streamed():
    events = []
    pipeline.run(dict(group_size=2, budget_pkr=300_000, month=6, trip_type="couple", days=5), emit=events.append)
    kinds = [e["type"] for e in events]
    assert kinds[0] == "stage" and "plan" in kinds and "critic" in kinds
    assert any(e.get("stage") == "writer" for e in events if e["type"] == "stage")


# ── API ──────────────────────────────────────────────────────────────────────────
def test_group_plan_api_returns_a_full_plan(client):
    r = client.post("/api/group/plan", json={"group_size": 4, "budget_pkr": 300000, "month": 10, "trip_type": "friends"})
    assert r.status_code == 200
    data = r.get_json()
    assert data["safety"]["badge"] and data["budget"]["total"] and data["itinerary"]["days"]


def test_group_plan_api_streams_agent_events(client):
    r = client.post("/api/group/plan?stream=1", json={"group_size": 2, "budget_pkr": 250000, "month": 6,
                                                        "trip_type": "couple"})
    lines = [json.loads(x) for x in r.get_data(as_text=True).splitlines() if x.strip()]
    events = [x["event"] for x in lines if x["type"] == "event"]
    assert any(e["type"] == "step" and e["step"]["label"] == "Checking roads" for e in events)
    assert lines[-1]["type"] == "result" and lines[-1]["data"]["critic"]["checks"]


def test_group_plan_api_rejects_bad_input(client):
    r = client.post("/api/group/plan", json={"group_size": 2, "budget_pkr": 100000, "kids": 2, "elders": 1, "month": 5})
    assert r.status_code == 400 and "group size" in r.get_json()["error"]["message"].lower()
    assert client.post("/api/group/plan", json={"group_size": 2, "budget_pkr": 100000}).status_code == 400
