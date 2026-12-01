"""Specialist agents: Places, Safety & Health, Activities & Food, Trip-Type.

Each agent gathers results from its plan steps (`digest`) and then decides (`finalize`).
The decisions here are deterministic rules over the knowledge base and tool outputs, so the
planner works without any AI provider and every decision has a stated reason. From Stage 5
an AI layer may rewrite wording or re-rank inside these limits, never outside them: the
Safety agent's vetoes and the Budget agent's numbers always come from code.
"""
from __future__ import annotations

import logging

from group_planner import ai, kb
from group_planner.executor import AgentHandler, Context, StepRecord, register
from group_planner.schemas import PlanStep

log = logging.getLogger("raahi.group.agents")

RISK_PENALTY = {"low": 0, "moderate": 10, "high": 25, "closed": 40}
# For flights the knowledge base rates disruption (weather cancellations), not danger.
FLIGHT_PENALTY = {"low": 0, "moderate": 3, "high": 8, "closed": 40}


def route_penalty(road: dict) -> int:
    table = FLIGHT_PENALTY if road.get("mode") == "flight" else RISK_PENALTY
    return table.get(road.get("level"), 10)


def route_risk_text(road: dict) -> str:
    if road.get("mode") == "flight":
        return (f"Flights to Skardu: {road['level']} chance of weather delays or cancellations this month — "
                "keep a buffer day and a flexible ticket.")
    return f"{road['route']}: {road['level']} risk this month. {road.get('advice', '')}".strip()
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
               "October", "November", "December"]
MAX_PLACES = 8
SAFETY_CODES = {"kids_under_5", "elders", "altitude"}   # search_places exclusions that count as safety vetoes


def badge_for(score: int) -> dict:
    if score >= 80:
        return {"level": "safe", "label": "Safe to plan", "color": "green"}
    if score >= 60:
        return {"level": "caution", "label": "Plan with care", "color": "amber"}
    return {"level": "high_risk", "label": "High risk — see warnings", "color": "red"}


# ── Places ───────────────────────────────────────────────────────────────────────
class PlacesAgent(AgentHandler):
    name, title = "places", "Places Agent"

    def label(self, step: PlanStep) -> str:
        return "Finding places for your group" if step.tool == "search_places" else super().label(step)

    def digest(self, step: PlanStep, rec: StepRecord, ctx: Context) -> None:
        st = ctx.agent(self.name)
        if step.tool == "search_places" and rec.ok:
            st["candidates"] = rec.output["data"]["recommended"]
            st["excluded"] = rec.output["data"]["excluded"]
        else:
            super().digest(step, rec, ctx)

    def finalize(self, ctx: Context) -> None:
        st = ctx.agent(self.name)
        dropped = {d["id"] for d in ctx.feedback.get("drop_places", [])}
        cands = [c for c in st.get("candidates", []) if c["id"] not in dropped]
        if not cands:
            # search failed: fall back to the base town only, and say so
            base = kb.place("skardu-town")
            cands = [{"id": base.id, "name": base.name, "score": 0, "reasons": ["fallback: place search failed"],
                      "cautions": [], "altitude_m": base.altitude_m, "difficulty": base.difficulty,
                      "time_needed_h": base.time_needed_h, "distance_from_skardu_km": base.distance_from_skardu_km,
                      "jeep_needed": base.jeep_needed, "best_time_of_day": base.best_time_of_day,
                      "avg_cost_pkr_pp": base.avg_cost_pkr_pp, "entry_fee_pkr": base.entry_fee_pkr,
                      "tags": base.tags, "description": base.description, "rating": base.rating,
                      "todo_verify": base.TODO_VERIFY}]
            ctx.notes.append("Place search failed, so only Skardu town is planned.")
        selected = sorted(cands, key=lambda c: -c["score"])[:MAX_PLACES]
        st["selected"] = selected
        st["summary"] = (f"{len(selected)} places fit {MONTH_NAMES[ctx.trip.month - 1]} and this group"
                         + (f"; {len(st.get('excluded', []))} left out (closed or unsuitable)" if st.get("excluded") else ""))
        # Optional AI re-ranking inside these candidates (asked once; a Critic re-run reuses it).
        if st.get("ai_order"):
            rank = {pid: i for i, pid in enumerate(st["ai_order"])}
            st["selected"] = sorted(selected, key=lambda c: rank.get(c["id"], len(rank)))
        elif "ai" not in st:
            ai.refine_places(ctx)
            if st.get("ai", {}).get("used"):
                st["ai_order"] = [p["id"] for p in st["selected"]]
                st["summary"] += " (ranked with AI)"


# ── Safety & Health ──────────────────────────────────────────────────────────────
class SafetyAgent(AgentHandler):
    """Assesses roads, weather and altitude; can VETO places or modify how they are visited."""
    name, title = "safety", "Safety & Health Agent"

    def label(self, step: PlanStep) -> str:
        return {"get_road_status": "Checking roads", "get_weather": "Checking the weather",
                "query_local_knowledge": "Checking altitude and health rules"}.get(step.tool, super().label(step))

    def digest(self, step: PlanStep, rec: StepRecord, ctx: Context) -> None:
        st = ctx.agent(self.name)
        if not rec.ok:
            st.setdefault("unknown", []).append(f"{step.tool} failed: {rec.error}")
            return
        data = rec.output["data"]
        if step.tool == "get_road_status":
            st.setdefault("roads", []).append(data)
        elif step.tool == "get_weather":
            st.setdefault("weather", []).append(data)
        elif step.tool == "query_local_knowledge":
            st.setdefault("knowledge", []).append(data)

    def finalize(self, ctx: Context) -> None:
        trip, st = ctx.trip, ctx.agent(self.name)
        places = ctx.agent("places").get("selected", [])
        score, risks, vetoes, mods = 100, [], [], []

        # Roads: the worst risk on the routes that were checked.
        roads = st.get("roads", [])
        main = roads[0] if roads else None
        for r in roads:
            pen = route_penalty(r)
            if r is main or r["level"] in ("high", "closed"):
                score -= pen if r is main else pen // 2
            if r["level"] in ("high", "closed"):
                risks.append(route_risk_text(r))
        if not roads:
            score -= 15
            risks.append("Road status could not be checked; call NHMP 130 before travelling.")
        main_bad = bool(main and main["level"] in ("high", "closed"))
        flight_route = next((r for r in roads if r.get("mode") == "flight"), None)
        st["recommend_flight"] = main_bad and main.get("mode") != "flight"
        st["main_route"] = main
        if main_bad and main.get("mode") == "flight" and flight_route:
            risks.append("Flights to Skardu are often cancelled in this season; keep a buffer day.")

        # Weather.
        for w in st.get("weather", []):
            for risk in w.get("risks", [])[:3]:
                risks.append(f"{w['place']}: {risk}")
                score -= 4

        # Altitude & group: veto or modify places.
        vulnerable_kid = trip.kid_under_5
        elders = trip.elders > 0
        dropped_by_critic = {d["id"]: d["why"] for d in ctx.feedback.get("drop_places", [])}
        keep = []
        for p in places:
            kp = kb.place(p["id"])
            if kp is None:
                keep.append(p)
                continue
            if p["id"] in dropped_by_critic:
                vetoes.append({"id": p["id"], "name": p["name"], "why": dropped_by_critic[p["id"]]})
                continue
            fit_kid, fit_elder = kp.suitable_for["kids_under_5"], kp.suitable_for["elders"]
            if vulnerable_kid and fit_kid == "no":
                vetoes.append({"id": p["id"], "name": p["name"],
                               "why": f"Not for a child under 5 (about {kp.altitude_m:,} m, altitude sickness risk)."})
                continue
            if elders and fit_elder == "no":
                vetoes.append({"id": p["id"], "name": p["name"],
                               "why": f"Not advised for elders ({kp.difficulty} access, about {kp.altitude_m:,} m)."})
                continue
            if kp.altitude_m >= 3500:
                mods.append({"id": p["id"], "name": p["name"],
                             "note": "Day visit only: go up early and return to Skardu the same day; turn back if anyone "
                                     "has a headache, nausea or breathlessness."})
                score -= 5
            elif (vulnerable_kid and fit_kid == "caution") or (elders and fit_elder == "caution"):
                mods.append({"id": p["id"], "name": p["name"],
                             "note": "Go slowly, keep the visit short and skip the steep parts."})
                score -= 2
            keep.append(p)
        ctx.agent("places")["selected"] = keep        # the veto is binding
        # Places the search already left out for this group's safety (child under 5, elders, altitude
        # limit) are vetoes too, so the traveller sees why e.g. Deosai is missing.
        seen = {v["id"] for v in vetoes}
        for x in ctx.agent("places").get("excluded", []):
            if SAFETY_CODES & set(x.get("codes", [])) and x["id"] not in seen:
                vetoes.append({"id": x["id"], "name": x["name"], "why": x["why"][:1].upper() + x["why"][1:] + ".",
                               "stage": "search"})
                seen.add(x["id"])
        if vetoes:
            ctx.agent("places")["vetoed"] = vetoes

        raw = kb.raw()
        season = kb.season(trip.month)
        packing = list(raw["packing"]["always"]) + list(raw["packing"].get(
            {"summer": "summer", "winter": "winter"}.get(season, "spring_autumn"), []))
        if trip.kids:
            packing += raw["packing"]["kids"]
        if elders:
            packing += raw["packing"]["elders"]

        score = max(0, min(100, score))
        st["base_score"] = score + (route_penalty(main) if main else 15)   # without the route
        route_texts = {route_risk_text(x) for x in roads}
        st["base_risks"] = [r for r in risks if r not in route_texts]
        st.update(score=score, badge=badge_for(score), risks=risks[:8], vetoes=vetoes, modifications=mods,
                  emergency={"numbers": raw["emergency"]["numbers"], "hospitals": raw["emergency"]["hospitals"]},
                  altitude_rules=raw["emergency"]["altitude_rules"], packing=list(dict.fromkeys(packing)))
        st["summary"] = (f"Safety score {score}/100 ({st['badge']['label']}); "
                         f"{len(vetoes)} place(s) vetoed, {len(mods)} adjusted, {len(risks)} risk(s) noted")
        if "advice" not in st and "ai" not in st:
            ai.refine_safety(ctx)


def rescore(ctx: Context, route_id: str) -> dict:
    """Final safety score for the route the Budget agent actually chose (flight or road)."""
    st = ctx.agent("safety")
    if "base_score" not in st:
        return {"score": st.get("score", 0), "badge": st.get("badge", badge_for(0))}
    road = next((r for r in st.get("roads", []) if r.get("route_id") == route_id), None)
    risks = list(st.get("base_risks", []))
    if road is None:
        penalty = 15
        risks.insert(0, "The chosen route was not checked; confirm conditions before travelling (NHMP 130).")
    else:
        penalty = route_penalty(road)
        if road["level"] != "low":
            risks.insert(0, route_risk_text(road))
    score = max(0, min(100, st["base_score"] - penalty))
    st.update(score=score, badge=badge_for(score), risks=risks[:8], chosen_route=route_id,
              chosen_route_level=road["level"] if road else "unknown")
    st["summary"] = (f"Safety score {score}/100 ({st['badge']['label']}) for {road['route'] if road else route_id}; "
                     f"{len(st.get('vetoes', []))} place(s) vetoed, {len(st.get('modifications', []))} adjusted")
    return {"score": score, "badge": st["badge"]}


# ── Activities & Food ────────────────────────────────────────────────────────────
class ActivitiesAgent(AgentHandler):
    name, title = "activities", "Activities & Food Agent"

    def label(self, step: PlanStep) -> str:
        topic = (step.args or {}).get("topic", "")
        if "food" in topic:
            return "Picking local food"
        if "culture" in topic:
            return "Checking local do's and don'ts"
        return super().label(step)

    def digest(self, step: PlanStep, rec: StepRecord, ctx: Context) -> None:
        st = ctx.agent(self.name)
        if rec.ok and step.tool == "query_local_knowledge":
            data = rec.output["data"]
            st[f"kb_{data['topic']}"] = data["content"]      # raw knowledge, kept apart from decisions
        elif not rec.ok:
            st.setdefault("unknown", []).append(f"{step.tool} failed: {rec.error}")

    def finalize(self, ctx: Context) -> None:
        st, raw = ctx.agent(self.name), kb.raw()
        culture = st.get("kb_culture") or raw["culture"]    # the knowledge base is always there
        food = st.get("kb_food") or raw["food"]
        st["dos"], st["donts"] = culture["dos"][:6], culture["donts"][:6]
        st["religious_events"] = culture.get("religious_events", [])
        dishes = food["dishes"]
        if any("veg" in i for i in ctx.trip.interests):
            dishes = [d for d in dishes if d.get("vegetarian")] or dishes
        st["food"] = dishes[:6]
        st["food_tips"] = food.get("tips", [])[:3]
        st["timings"] = {p["id"]: {"best_time": p["best_time_of_day"], "hours": p["time_needed_h"]}
                         for p in ctx.agent("places").get("selected", [])}
        st["summary"] = f"{len(st['dos'])} do's, {len(st['donts'])} don'ts, {len(st['food'])} dishes and visit timings"
        if st.get("ai_dishes"):
            order = {n: i for i, n in enumerate(st["ai_dishes"])}
            st["food"] = sorted(st["food"], key=lambda d: order.get(d["name"], 99))
        elif "ai" not in st:
            ai.refine_activities(ctx)
            if st.get("ai", {}).get("used"):
                st["ai_dishes"] = [d["name"] for d in st["food"]]


# ── Trip type ────────────────────────────────────────────────────────────────────
PACE = {
    # max_stops: main places per full day; active_h: hours of sightseeing+local travel per day
    "family": {"max_stops": 2, "start": "09:00", "end": "18:00", "active_h": 7, "style": "relaxed",
               "prefer": ["lakes", "history", "culture", "family"], "avoid": ["hard"]},
    "couple": {"max_stops": 2, "start": "08:00", "end": "19:00", "active_h": 8, "style": "scenic",
               "prefer": ["lakes", "viewpoint", "sunset", "history"], "avoid": []},
    "friends": {"max_stops": 3, "start": "07:00", "end": "19:30", "active_h": 10, "style": "adventurous",
                "prefer": ["adventure", "hiking", "desert", "jeep", "camping"], "avoid": []},
}


class TripTypeAgent(AgentHandler):
    name, title = "trip_type", "Trip-Type Agent"

    def label(self, step: PlanStep) -> str:
        return "Matching the pace to your trip type" if step.tool is None else super().label(step)

    def finalize(self, ctx: Context) -> None:
        trip, st = ctx.trip, ctx.agent(self.name)
        pace = dict(PACE[trip.trip_type])
        reasons = [f"{trip.trip_type} trip: {pace['style']} pace"]
        if trip.elders or trip.kid_under_5:
            pace.update(max_stops=min(pace["max_stops"], 2), active_h=min(pace["active_h"], 6), start="09:00")
            reasons.append("slower days with rest breaks because of " + ("elders" if trip.elders else "a small child"))
        if ctx.feedback.get("slower_pace"):
            pace.update(max_stops=max(1, pace["max_stops"] - 1), active_h=max(5, pace["active_h"] - 2))
            reasons.append("pace reduced after the Critic's review")
        # Re-rank the chosen places for this trip type (keeps the Safety agent's decisions).
        places = ctx.agent("places").get("selected", [])
        prefer = set(pace["prefer"])

        def fit(p: dict) -> float:
            bonus = 8 * len(prefer & set(p.get("tags", [])))
            if "hard" in pace["avoid"] and p.get("difficulty") == "hard":
                bonus -= 30
            return p.get("score", 0) + bonus
        if not ctx.agent("places").get("ai_order"):         # the AI already ranked for this trip type
            ctx.agent("places")["selected"] = sorted(places, key=lambda p: -fit(p))
        st.update(pace=pace, reasons=reasons, summary="; ".join(reasons))
        if "notes" not in st and "ai" not in st:
            ai.refine_trip_type(ctx)


for _h in (PlacesAgent(), SafetyAgent(), ActivitiesAgent(), TripTypeAgent()):
    register(_h)
