"""Stage 5: the optional AI layer for specialists and the Writer — it refines, it never overrides."""
import json

from conftest import say

from group_planner import pipeline

TRIP = dict(group_size=2, budget_pkr=600_000, month=6, trip_type="couple", days=5)
MANAGER = {"steps": [{"id": "s1", "agent": "places", "tool": "search_places", "args": {"filters": {"month": 6}}},
                     {"id": "s2", "agent": "safety", "tool": "get_road_status",
                      "args": {"route": "islamabad-skardu-air", "month_or_date": 6}},
                     {"id": "s3", "agent": "budget", "tool": "estimate_costs", "args": {"buffer_pct": 10}}],
           "summary": "couple trip"}


def script(ai, days=5):
    return ai.script([
        say(json.dumps(MANAGER)),
        say(json.dumps({"ranked": [{"id": "k2-base-camp", "why": "invented place"},
                                   {"id": "upper-kachura", "why": "Quiet lake, lovely at sunrise for two."},
                                   {"id": "shangrila", "why": "Scenic lakeside walk."}]})),
        say(json.dumps({"advice": ["Rest on the first afternoon; drink plenty of water."]})),
        say(json.dumps({"tips": [{"id": "shangrila", "tip": "Go before 9 am for still water and soft light."},
                                 {"id": "made-up-place", "tip": "should be dropped"}],
                        "dishes": ["Mamtu", "Pizza"]})),
        say(json.dumps({"notes": ["Unhurried mornings and sunset viewpoints."]})),
        say(json.dumps({"days": [{"day": i + 1, "title": f"Day {i + 1} for two",
                                  "summary": "An easy, scenic day with time to slow down."} for i in range(days)]})),
    ])


def test_ai_refines_inside_the_limits(ai):
    llm = script(ai)
    r = pipeline.run(TRIP)
    assert r["plan"]["source"] == "ai"
    assert r["ai_used"] == {"places": True, "safety": True, "activities": True, "trip_type": True,
                            "manager": True, "writer": True}
    visited = [t["place_id"] for d in r["itinerary"]["days"] for t in d["timeline"]]
    assert "k2-base-camp" not in visited                                   # the model cannot add a place
    assert r["safety"]["advice"] == ["Rest on the first afternoon; drink plenty of water."]
    assert r["food"][0]["name"] == "Mamtu" and all(d["name"] != "Pizza" for d in r["food"])
    tips = {t["place_id"]: t["tip"] for d in r["itinerary"]["days"] for t in d["timeline"]}
    assert tips.get("shangrila", "").startswith("Go before 9 am") or "shangrila" not in tips
    assert r["pace"]["notes"] == ["Unhurried mornings and sunset viewpoints."]
    assert r["itinerary"]["days"][0]["title"] == "Day 1 for two" and r["itinerary"]["source"].startswith("ai")
    assert r["budget"]["total"] > 0 and all(c["id"] for c in r["critic"]["checks"])   # numbers still from code
    assert len(llm.requests) == 6


def test_ai_failures_fall_back_to_rules(ai):
    ai.script([say("not json")] * 12)
    r = pipeline.run(TRIP)
    assert r["plan"]["source"] == "rules"
    assert not any(r["ai_used"].values())
    assert r["itinerary"]["days"] and r["itinerary"]["source"] == "template"
    assert r["safety"]["score"] is not None and r["budget"]["total"] > 0
