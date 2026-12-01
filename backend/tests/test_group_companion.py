"""Stage 7: Trip Companion for group plans (spending vs budget, tomorrow's advice and alerts)."""
from datetime import timedelta

import pytest

from clock import today_pk
from group_planner import companion, pipeline
from group_planner.companion import CompanionIn, level_for


def day(n, kind="local", places=(), route=None, food=10_000, stay=10_000, transport=0, activities=4_000, title=""):
    return {"day": n, "kind": kind, "title": title or f"Day {n}", "places": list(places), "route_id": route,
            "cost": {"food": food, "stay": stay, "transport": transport, "activities": activities}}


# A 4-day flight trip for 4 people: flights are split over the arrival and departure days.
DAYS = [day(1, "arrival", ["skardu-town"], "islamabad-skardu-air", transport=120_000),
        day(2, "local", ["shangrila", "upper-kachura"], transport=6_000, activities=8_000),
        day(3, "excursion", ["deosai"], transport=24_000, activities=6_000),
        day(4, "departure", ["skardu-town"], "islamabad-skardu-air", stay=0, transport=120_000)]
PLANNED = sum(sum(d["cost"].values()) for d in DAYS)          # 384,000


def make(expenses=(), today=1, budget=420_000, days=DAYS, **kw):
    base = dict(budget_pkr=budget, group_size=4, month=7, tier="mid", plan_days=days, today=today,
                expenses=[{"amount_pkr": a, "category": c, "day": d} for a, c, d in expenses])
    base.update(kw)
    return CompanionIn.model_validate(base)


def test_warning_levels_at_70_90_and_over():
    assert [level_for(p) for p in (0, 69.9, 70, 89.9, 90, 100, 100.1)] == \
        ["ok", "ok", "warn70", "warn70", "warn90", "warn90", "over"]
    s = companion.status(make([(300_000, "transport", 1)]))           # 71%
    assert s["level"] == "warn70" and "70%" in s["message"]
    s = companion.status(make([(380_000, "transport", 1)]))           # 90.5%
    assert s["level"] == "warn90"
    s = companion.status(make([(430_000, "transport", 1)]))
    assert s["level"] == "over" and "Rs 10,000 over" in s["message"] and s["left_pkr"] == -10_000


def test_flights_paid_in_advance_are_not_counted_twice():
    s = companion.status(make([(240_000, "transport", 1)], today=1))   # both flights bought before the trip
    assert s["projected_total_pkr"] == PLANNED                          # exactly the plan, not plan + flights
    assert s["on_track"] and s["projected_left_pkr"] == 420_000 - PLANNED


def test_hotel_paid_at_checkout_is_still_expected():
    spent = [(240_000, "transport", 1), (10_000, "food", 1), (10_000, "food", 2), (4_000, "activities", 2)]
    s = companion.status(make(spent, today=3))
    stay = next(c for c in s["by_category"] if c["category"] == "stay")
    assert stay["spent_pkr"] == 0 and stay["planned_pkr"] == 30_000
    # Nothing paid for rooms yet, so all three nights are still in the projection.
    assert s["projected_total_pkr"] >= 30_000 + sum(a for a, _, _ in spent)


def test_overspending_on_food_shows_up_and_suggests_savings():
    spent = [(240_000, "transport", 1), (60_000, "food", 1), (60_000, "food", 2), (20_000, "shopping", 2)]
    s = companion.status(make(spent, today=2))
    assert not s["on_track"] and s["gap_pkr"] > 0
    kinds = [x["kind"] for x in s["suggestions"]]
    assert "skip_jeep" in kinds and "food" in kinds and "extras" in kinds
    jeep = next(x for x in s["suggestions"] if x["kind"] == "skip_jeep")
    assert "Deosai" in jeep["text"] and jeep["saving_pkr"] >= 12_000 and jeep["unverified"]
    assert s["suggestions"] == sorted(s["suggestions"], key=lambda x: -x["saving_pkr"])
    assert s["gap_after_savings_pkr"] == max(0, s["gap_pkr"] - sum(x["saving_pkr"] for x in s["suggestions"]))
    rooms = next(x for x in s["suggestions"] if x["kind"] == "rooms")   # mid -> budget for the night after tomorrow
    assert rooms["saving_pkr"] == (10_000 - 5_000) * 2 * 1 and "the last night" in rooms["text"]


def test_paid_places_are_swapped_for_free_ones():
    days = [day(1, "arrival", ["skardu-town"]), day(2, "local", ["shigar-fort"]), day(3, "departure", stay=0)]
    s = companion.status(make([(200_000, "food", 1)], today=1, budget=150_000, days=days))
    swap = next(x for x in s["suggestions"] if x["kind"] == "swap_free")
    assert "Shigar Fort" in swap["text"] and swap["saving_pkr"] == 1_000 * 4
    assert "free in Raahi's data" in swap["text"]


def test_free_places_respect_elders_and_unknown_costs():
    free = {p.id for p in companion._free_places(make(elders=1), 7)}
    assert "kharpocho-fort" not in free                  # steep climb: not for elders
    assert "sarfaranga" not in free and "manthokha" not in free   # unknown cost is not "free"
    assert {"katpana", "satpara-lake"} <= free


def test_on_track_trip_gets_a_calm_message():
    s = companion.status(make([(240_000, "transport", 1), (8_000, "food", 1)], today=1))
    assert s["level"] == "warn70" or s["level"] == "ok"
    assert s["suggestions"][0]["kind"] == "keep" and "spare" in s["suggestions"][0]["text"]
    assert s["per_day_after_today_pkr"] > 0


def test_tomorrow_alerts_cover_weather_altitude_and_flights():
    s = companion.status(make(today=2))                  # tomorrow: Deosai in July
    types = {a["type"] for a in s["alerts"]}
    assert {"weather", "altitude"} <= types
    alt = next(a for a in s["alerts"] if a["type"] == "altitude")
    assert "4,114 m" in alt["text"] and "doctor" in alt["details"][0]
    weather = next(a for a in s["alerts"] if a["type"] == "weather")
    assert weather["text"].startswith("Usual weather") and not weather["live"]

    s = companion.status(make(today=3, month=1))         # tomorrow: fly home in January
    flight = next(a for a in s["alerts"] if a["type"] == "flight")
    assert flight["level"] == "warning" and "delays" in flight["text"]


def test_road_travel_day_in_the_monsoon_warns():
    days = [day(1, "travel", [], "islamabad-skardu-kkh"), day(2, "travel", [], "islamabad-skardu-kkh"),
            day(3, "local", ["katpana"])]
    s = companion.status(make(today=1, days=days, month=7))
    road = next(a for a in s["alerts"] if a["type"] == "road")
    assert road["level"] in ("warning", "danger") and "130" in " ".join(road["details"])


def test_last_day_has_no_tomorrow():
    s = companion.status(make(today=4))
    assert s["tomorrow"] is None and s["suggestions"] == [] and s["alerts"] == []
    assert s["per_day_after_today_pkr"] is None


def test_trip_day_is_counted_from_the_start_date():
    start = today_pk() - timedelta(days=2)
    inp = make(today=None, start_date=start.isoformat())
    assert companion.trip_day(inp) == 3
    s = companion.status(inp)
    assert s["today"] == 3 and s["tomorrow"]["date"] == (start + timedelta(days=3)).isoformat()


def test_bad_input_is_rejected():
    with pytest.raises(ValueError):
        make(today=9)
    with pytest.raises(ValueError):
        make([(1_000, "food", 7)])
    with pytest.raises(ValueError):
        make(days=[DAYS[0], DAYS[2]])                    # days must be 1, 2, 3…
    with pytest.raises(ValueError):
        make([(1_000, "fuel", 1)])                       # unknown category


def test_day_cards_carry_costs_by_category():
    r = pipeline.run(dict(group_size=4, budget_pkr=500_000, month=10, trip_type="friends", days=6))
    cards = r["itinerary"]["days"]
    assert all(sum(c["cost"]["by_category"].values()) == c["cost"]["group_pkr"] for c in cards)
    assert sum(c["cost"]["group_pkr"] for c in cards) == r["budget"]["subtotal"]


# ── API ──────────────────────────────────────────────────────────────────────────
def test_companion_api(client):
    body = {"budget_pkr": 420_000, "group_size": 4, "month": 7, "plan_days": DAYS, "today": 2,
            "expenses": [{"amount_pkr": 250_000, "category": "transport", "day": 1}]}
    r = client.post("/api/group/companion", json=body)
    assert r.status_code == 200
    data = r.get_json()
    assert data["spent_pkr"] == 250_000 and data["tomorrow"]["day"] == 3 and data["alerts"]
    bad = client.post("/api/group/companion", json={**body, "today": 9})
    assert bad.status_code == 400 and "after the last day" in bad.get_json()["error"]["message"]
