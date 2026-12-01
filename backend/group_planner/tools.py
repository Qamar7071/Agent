"""The group planner's tools. Each tool does ONE thing and returns the same envelope:

    {"tool", "ok", "data", "source", "fallback", "error", "ms", "verified", "todo_verify"}

- Inputs are validated with pydantic before anything runs.
- Every call has a timeout; a slow or failed live source falls back to the knowledge base
  and says so (`fallback: true`, plus the reason in `error`). Nothing is invented.
- `verified` is false whenever the data is an estimate or a seasonal pattern; `todo_verify`
  lists knowledge-base fields the owner still has to check.

Tools: get_weather, get_road_status, search_places, estimate_costs, query_local_knowledge.
"""
from __future__ import annotations

import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import date, timedelta
from typing import Any, Callable, Literal, Protocol

from pydantic import BaseModel, Field, ValidationError

import config
from clock import today_pk
from group_planner import kb, sandbox

log = logging.getLogger("raahi.group.tools")
_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="group-tool")

MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]
LEVELS = ["low", "moderate", "high", "closed"]
DIFFICULTY = ["easy", "moderate", "hard"]


# ── helpers ──────────────────────────────────────────────────────────────────────
def parse_when(value: Any) -> tuple[int | None, date | None]:
    """'2026-12-14' -> (12, date); 12 / '12' / 'December' / 'dec' -> (12, None)."""
    if value is None or value == "":
        return None, None
    if isinstance(value, int):
        return (value, None) if 1 <= value <= 12 else (None, None)
    s = str(value).strip().lower()
    try:
        d = date.fromisoformat(s[:10])
        return d.month, d
    except ValueError:
        pass
    if s.isdigit() and 1 <= int(s) <= 12:
        return int(s), None
    for i, m in enumerate(MONTHS):
        if s.startswith(m[:3]):
            return i + 1, None
    return None, None


def _envelope(tool: str, ok: bool, data: Any = None, *, source: str = "", fallback: bool = False,
              error: str | None = None, verified: bool = False, todo: list[str] | None = None) -> dict:
    return {"tool": tool, "ok": ok, "data": data, "source": source, "fallback": fallback, "error": error,
            "verified": verified, "todo_verify": list(todo or []), "ms": 0}


def call(tool: str, args: dict | None = None, timeout: float | None = None) -> dict:
    """Run a tool by name with validated args, a timeout and logging. Never raises."""
    spec = TOOLS.get(tool)
    if spec is None:
        return _envelope(tool, False, error=f"Unknown tool '{tool}'.")
    started = time.monotonic()
    try:
        parsed = spec["args"].model_validate(args or {})
    except ValidationError as exc:
        msg = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())[:300]
        out = _envelope(tool, False, error=f"Invalid arguments: {msg}")
        out["ms"] = int((time.monotonic() - started) * 1000)
        log.warning("tool=%s invalid args: %s", tool, msg)
        return out
    fut = _POOL.submit(spec["fn"], parsed)
    try:
        out = fut.result(timeout=timeout or spec["timeout"])
    except FutureTimeout:
        out = spec["on_timeout"](parsed) if spec.get("on_timeout") else _envelope(tool, False, error="Timed out.")
        out["error"] = (out.get("error") or "") + " (the live source timed out)"
    except Exception as exc:  # a tool bug must never break a plan
        log.exception("tool %s crashed", tool)
        out = _envelope(tool, False, error=f"{type(exc).__name__}: {exc}"[:300])
    out["ms"] = int((time.monotonic() - started) * 1000)
    log.info("tool=%s ok=%s fallback=%s ms=%s", tool, out["ok"], out["fallback"], out["ms"])
    return out


# ── 1. get_weather ───────────────────────────────────────────────────────────────
class WeatherArgs(BaseModel):
    place: str = Field(min_length=2, max_length=60)
    month_or_date: int | str


def _typical(p: kb.Place, month: int) -> dict:
    clim = kb.raw()["climate"]
    m = clim["months"][str(month)]
    shift = round((p.altitude_m - clim["altitude_m"]) / 1000 * clim["lapse_rate_c_per_1000m"])
    high, low = m["high_c"] - shift, m["low_c"] - shift
    risks = []
    if low <= 0:
        risks.append(f"Freezing nights (about {low} °C)")
    if month in (12, 1, 2, 3) and p.altitude_m >= 2000:
        risks.append("Snow and ice are possible")
    if month in kb.raw()["seasons"]["monsoon_months"]:
        risks.append("Monsoon: landslide risk on the roads to Skardu")
    if high >= 30:
        risks.append(f"Hot middle of the day (about {high} °C); plan outings for morning and evening")
    return {"place": p.name, "place_id": p.id, "altitude_m": p.altitude_m, "kind": "typical", "month": month,
            "high_c": high, "low_c": low, "conditions": m["conditions"], "risks": risks,
            "note": ("Typical conditions from long-term averages for Skardu, adjusted for altitude. Not a forecast."
                     if shift == 0 else
                     f"Typical conditions for Skardu adjusted by {shift} °C for the altitude ({p.altitude_m} m). Not a forecast.")}


def get_weather(a: WeatherArgs) -> dict:
    p = kb.resolve_place(a.place)
    if p is None:
        return _envelope("get_weather", False, error=f"'{a.place}' is not in the knowledge base.")
    month, when = parse_when(a.month_or_date)
    if month is None:
        return _envelope("get_weather", False, error="month_or_date must be a month (1-12 or a name) or YYYY-MM-DD.")
    todo = list(kb.raw()["climate"].get("TODO_VERIFY", []))
    reason = None
    if when is not None:
        lead = (when - today_pk()).days
        if 0 <= lead <= 15 and config.WEATHER_ENABLED:
            from services import weather
            fc = weather.forecast(p.weather_proxy, start=when.isoformat(), days=1)
            if fc.get("available") and fc.get("days"):
                d = fc["days"][0]
                return _envelope("get_weather", True, {
                    "place": p.name, "place_id": p.id, "altitude_m": p.altitude_m, "kind": "forecast", "month": month,
                    "date": d["date"], "high_c": d["max_c"], "low_c": d["min_c"], "conditions": d["summary"],
                    "rain_mm": d.get("rain_mm"), "snow_cm": d.get("snow_cm"), "risks": d.get("risks", []),
                    "confidence": d.get("confidence"), "note": fc.get("note", "")},
                    source=f"Open-Meteo forecast ({p.weather_proxy} grid)", verified=False)
            reason = fc.get("reason") or "Forecast unavailable."
        elif lead > 15:
            reason = "The date is more than 15 days away, so only typical conditions are known."
        elif lead < 0:
            reason = "That date is in the past."
        else:
            reason = "Live weather is switched off on this server."
    out = _envelope("get_weather", True, _typical(p, month), source="Knowledge base climate table (approximate)",
                    fallback=when is not None, error=reason, todo=todo)
    return out


def _weather_timeout(a: WeatherArgs) -> dict:
    p = kb.resolve_place(a.place)
    month, _ = parse_when(a.month_or_date)
    if p and month:
        return _envelope("get_weather", True, _typical(p, month), source="Knowledge base climate table (approximate)",
                         fallback=True, error="Live forecast timed out.")
    return _envelope("get_weather", False, error="Timed out.")


# ── 2. get_road_status ───────────────────────────────────────────────────────────
class RoadArgs(BaseModel):
    route: str = Field(min_length=2, max_length=60)
    month_or_date: int | str


class RoadStatusProvider(Protocol):
    """Plug-in interface. A provider looks at one route on one month/date and returns
    {"level": low|moderate|high|closed, "detail": str, "source": str, "live": bool} or None."""
    name: str

    def assess(self, route: kb.Route, month: int, when: date | None) -> dict | None: ...


class SeasonalProvider:
    """Typical seasonal pattern from the knowledge base (always available, never 'live')."""
    name = "seasonal"

    def assess(self, route, month, when):
        if month in route.closed_months:
            return {"level": "closed", "live": False, "source": "Knowledge base (typical seasonal closure)",
                    "detail": f"{route.name} is usually closed in {MONTHS[month - 1].title()}."}
        for level in ("high", "moderate", "low"):
            if month in route.risk_by_month.get(level, []):
                kind = f" ({route.risk_kind})" if route.risk_kind and level != "low" else ""
                return {"level": level, "live": False, "source": "Knowledge base (typical seasonal risk)",
                        "detail": f"Typical {level} risk in {MONTHS[month - 1].title()}{kind}."}
        return None


class KKHModelProvider:
    """Your KKH Road Status Predictor, reached through the existing services/roads.py hook
    (KKH_RISK_API_URL). The model forecasts tomorrow only, so it is used for dates within a day."""
    name = "kkh_model"

    def assess(self, route, month, when):
        if not route.uses_kkh or not config.KKH_RISK_API_URL or when is None:
            return None
        if not (0 <= (when - today_pk()).days <= 1):
            return None
        from services import roads
        m = roads._kkh_model(["skardu"])
        if not m.get("available") or m.get("experimental"):
            return None
        worst = 0.0
        names = []
        for s in m.get("segments", []):
            p = s.get("probability") or 0
            if p >= worst:
                worst = p
            if p >= 0.2:
                names.append(f"{s.get('segment')} {round(p * 100)}%")
        level = "high" if worst >= 0.4 else "moderate" if worst >= 0.2 else "low"
        return {"level": level, "live": True, "source": "KKH Road Status Predictor (model estimate)",
                "detail": ("Blockage chance tomorrow: " + ", ".join(names)) if names else
                          f"Highest blockage chance tomorrow about {round(worst * 100)}%."}


class PMDAlertProvider:
    """Official PMD weather alerts that mention Gilgit-Baltistan / the KKH corridor."""
    name = "pmd_alerts"

    def assess(self, route, month, when):
        if not config.PMD_ALERTS_ENABLED or when is None or (when - today_pk()).days > 3:
            return None
        from services import weather
        al = weather.pmd_alerts()   # already filtered to GB / KKH-corridor wording
        items = [x for x in (al.get("alerts") or []) if x.get("active")]
        if not al.get("available") or not items:
            return None
        first = items[0]
        return {"level": "high", "live": True, "source": "Pakistan Meteorological Department alert",
                "detail": f"Official weather alert: {(first.get('title') or 'see PMD')[:140]}"}


ROAD_PROVIDERS: list[RoadStatusProvider] = [SeasonalProvider(), KKHModelProvider(), PMDAlertProvider()]


def register_road_provider(provider: RoadStatusProvider, first: bool = False) -> None:
    """Plug in a real road-status source later (e.g. an official feed)."""
    if first:
        ROAD_PROVIDERS.insert(0, provider)
    else:
        ROAD_PROVIDERS.append(provider)


def _resolve_route(text: str) -> kb.Route | None:
    t = (text or "").strip().lower()
    r = kb.route(t)
    if r:
        return r
    shorthand = {"islamabad-skardu": "islamabad-skardu-kkh", "kkh": "islamabad-skardu-kkh",
                 "babusar": "islamabad-skardu-babusar", "flight": "islamabad-skardu-air"}
    if t in shorthand:
        return kb.route(shorthand[t])
    p = kb.resolve_place(t)
    return kb.route_to(p.id) if p else None


def get_road_status(a: RoadArgs) -> dict:
    r = _resolve_route(a.route)
    if r is None:
        return _envelope("get_road_status", False, error=f"Unknown route '{a.route}'.")
    month, when = parse_when(a.month_or_date)
    if month is None:
        return _envelope("get_road_status", False, error="month_or_date must be a month or YYYY-MM-DD.")
    reasons, level, live, failures = [], "low", [], []
    for prov in ROAD_PROVIDERS:
        try:
            res = prov.assess(r, month, when)
        except Exception as exc:  # one provider failing must not hide the others
            failures.append(f"{prov.name}: {type(exc).__name__}")
            continue
        if not res:
            continue
        reasons.append({"source": res["source"], "detail": res["detail"], "level": res["level"]})
        if LEVELS.index(res["level"]) > LEVELS.index(level):
            level = res["level"]
        if res.get("live"):
            live.append(prov.name)
    data = {"route_id": r.id, "route": r.name, "mode": r.mode, "level": level, "closed": level == "closed",
            "distance_km": r.distance_km, "travel_time_h": r.travel_time_h, "reasons": reasons,
            "live_sources": live, "status": "not_verified",
            "advice": "Current road status cannot be confirmed by Raahi. Call NHMP 130 on the morning you travel.",
            "notes": r.notes}
    return _envelope("get_road_status", True, data,
                     source="Knowledge base seasonal pattern" + (" + live: " + ", ".join(live) if live else ""),
                     fallback=not live, error=("; ".join(failures) or None), todo=r.TODO_VERIFY)


def _road_timeout(a: RoadArgs) -> dict:
    """Live providers too slow: answer from the seasonal pattern only."""
    r = _resolve_route(a.route)
    month, when = parse_when(a.month_or_date)
    if not r or not month:
        return _envelope("get_road_status", False, error="Timed out.")
    res = SeasonalProvider().assess(r, month, when) or {"level": "low", "source": "Knowledge base", "detail": ""}
    data = {"route_id": r.id, "route": r.name, "mode": r.mode, "level": res["level"], "closed": res["level"] == "closed",
            "distance_km": r.distance_km, "travel_time_h": r.travel_time_h,
            "reasons": [{"source": res["source"], "detail": res["detail"], "level": res["level"]}], "live_sources": [],
            "status": "not_verified", "advice": "Call NHMP 130 on the morning you travel.", "notes": r.notes}
    return _envelope("get_road_status", True, data, source="Knowledge base seasonal pattern", fallback=True,
                     error="Live road sources timed out.", todo=r.TODO_VERIFY)


# ── 3. search_places ─────────────────────────────────────────────────────────────
class PlaceFilters(BaseModel):
    month: int = Field(ge=1, le=12)
    kids_under_5: bool = False
    elders: bool = False
    max_altitude_m: int | None = Field(default=None, ge=0, le=9000)
    max_difficulty: Literal["easy", "moderate", "hard"] = "moderate"
    interests: list[str] = Field(default_factory=list, max_length=10)
    trip_type: Literal["family", "couple", "friends"] | None = None
    exclude: list[str] = Field(default_factory=list, max_length=20)
    limit: int = Field(default=12, ge=1, le=20)


class SearchArgs(BaseModel):
    filters: PlaceFilters


TRIP_TYPE_TAGS = {"family": {"family", "lakes", "history", "culture"},
                  "couple": {"lakes", "photography", "sunset", "history"},
                  "friends": {"adventure", "camping", "desert", "high_altitude", "hiking", "meadows"}}


def search_places(a: SearchArgs) -> dict:
    f = a.filters
    recommended, excluded = [], []
    for p in kb.places().values():
        why, codes, cautions = [], [], []
        if p.id in f.exclude:
            excluded.append({"id": p.id, "name": p.name, "why": "Excluded by the planner.", "codes": ["planner"]})
            continue
        if f.month not in p.open_months:
            why.append(f"usually not reachable in {MONTHS[f.month - 1].title()}")
            codes.append("closed")
        rt = kb.route_to(p.id)
        if rt and f.month in rt.closed_months:
            why.append(f"the road is usually closed in {MONTHS[f.month - 1].title()}")
            codes.append("road_closed")
        if f.kids_under_5 and p.suitable_for["kids_under_5"] == "no":
            why.append(f"not suitable for children under 5 (about {p.altitude_m:,} m)")
            codes.append("kids_under_5")
        if f.elders and p.suitable_for["elders"] == "no":
            why.append("not suitable for elders (steep climb or altitude)")
            codes.append("elders")
        if f.max_altitude_m is not None and p.altitude_m > f.max_altitude_m:
            why.append(f"above the altitude limit ({p.altitude_m:,} m > {f.max_altitude_m:,} m)")
            codes.append("altitude")
        if DIFFICULTY.index(p.difficulty) > DIFFICULTY.index(f.max_difficulty):
            why.append(f"too demanding ({p.difficulty})")
            codes.append("difficulty")
        if why:
            excluded.append({"id": p.id, "name": p.name, "why": "; ".join(why), "codes": codes})
            continue
        score = 50
        reasons = []
        hits = [t for t in p.tags if t in {i.lower() for i in f.interests}]
        if hits:
            score += 10 * len(hits)
            reasons.append("matches " + ", ".join(hits))
        if f.trip_type and TRIP_TYPE_TAGS[f.trip_type] & set(p.tags):
            score += 8
            reasons.append(f"good for {f.trip_type} trips")
        if p.rating is not None:
            score += round(p.rating * 2)
            reasons.append(f"rated {p.rating}")
        if f.kids_under_5 and p.suitable_for["kids_under_5"] == "caution":
            score -= 6
            cautions.append("take care with small children")
        if f.elders and p.suitable_for["elders"] == "caution":
            score -= 6
            cautions.append("take care with elders")
        if rt and f.month in rt.risk_by_month.get("high", []):
            score -= 10
            cautions.append(f"road risk is usually high in {MONTHS[f.month - 1].title()}")
        if f.month not in p.best_months:
            score -= 10
            cautions.append(f"outside its best season ({MONTHS[f.month - 1].title()}): expect cold or closed facilities")
        if p.altitude_m >= 3500:
            cautions.append(f"high altitude ({p.altitude_m:,} m): day visit only")
        recommended.append({
            "id": p.id, "name": p.name, "area": p.area, "score": score, "reasons": reasons, "cautions": cautions,
            "altitude_m": p.altitude_m, "difficulty": p.difficulty, "time_needed_h": p.time_needed_h,
            "distance_from_skardu_km": p.distance_from_skardu_km, "jeep_needed": p.jeep_needed,
            "best_time_of_day": p.best_time_of_day, "avg_cost_pkr_pp": p.avg_cost_pkr_pp,
            "entry_fee_pkr": p.entry_fee_pkr, "tags": p.tags, "description": p.description,
            "rating": p.rating, "todo_verify": p.TODO_VERIFY})
    recommended.sort(key=lambda x: (-x["score"], x["distance_from_skardu_km"] or 0))
    return _envelope("search_places", True, {"recommended": recommended[:f.limit], "excluded": excluded,
                                              "filters": f.model_dump()},
                     source="Knowledge base (places)", verified=False)


# ── 4. estimate_costs (sandboxed Python) ─────────────────────────────────────────
class CostItem(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    category: Literal["transport", "stay", "food", "activities", "local_transport", "fees", "other"]
    unit_cost_pkr: float = Field(ge=0, le=5_000_000)
    qty: float = Field(ge=0, le=10_000)
    basis: str = Field(default="", max_length=120)     # how qty was derived, for the "show calculation" view


class CostArgs(BaseModel):
    items: list[CostItem] = Field(min_length=1, max_length=60)
    people: int = Field(ge=1, le=60)
    days: int = Field(ge=1, le=30)
    budget_pkr: int | None = Field(default=None, ge=0, le=50_000_000)
    buffer_pct: float = Field(default=10, ge=0, le=50)


def build_cost_program(a: CostArgs) -> str:
    """Generate a readable Python program for the calculation. Every number is a validated
    input; labels are embedded with repr(). The program runs in the sandbox."""
    lines = ["# Generated by Raahi's Budget agent. Numbers come from the knowledge-base cost model.",
             f"people = {a.people}", f"days = {a.days}", f"budget = {a.budget_pkr if a.budget_pkr is not None else 'None'}",
             f"buffer_pct = {a.buffer_pct}", "items = []"]
    for it in a.items:
        lines.append(f"items.append([{it.label!r}, {it.category!r}, {it.unit_cost_pkr}, {it.qty}])"
                     + (f"  # {it.basis}" if it.basis and "\n" not in it.basis else ""))
    lines += [
        "lines = []",
        "by_category = {}",
        "subtotal = 0",
        "for label, category, unit_cost, qty in items:",
        "    amount = round(unit_cost * qty)",
        "    subtotal = subtotal + amount",
        "    by_category[category] = by_category.get(category, 0) + amount",
        "    lines.append({'label': label, 'category': category, 'unit_cost': unit_cost, 'qty': qty, 'amount': amount})",
        "buffer = round(subtotal * buffer_pct / 100)",
        "total = subtotal + buffer",
        "result = {'lines': lines, 'by_category': by_category, 'subtotal': subtotal, 'buffer': buffer,",
        "          'buffer_pct': buffer_pct, 'total': total, 'per_person': round(total / people),",
        "          'per_day': round(total / days), 'per_person_per_day': round(total / people / days)}",
        "if budget is not None:",
        "    used = total / budget * 100 if budget > 0 else 999",
        "    result['budget'] = budget",
        "    result['difference'] = budget - total",
        "    result['percent_of_budget'] = round(used, 1)",
        "    result['status'] = 'over' if total > budget else ('tight' if used >= 90 else 'ok')",
        "    result['daily_limit'] = round(budget / days)",
        "    result['daily_limit_per_person'] = round(budget / days / people)",
    ]
    return "\n".join(lines) + "\n"


def estimate_costs(a: CostArgs) -> dict:
    code = build_cost_program(a)
    try:
        out = sandbox.run(code)
    except sandbox.SandboxError as exc:
        return _envelope("estimate_costs", False, {"code": code}, error=f"Sandbox refused the program: {exc}")
    if not out.get("ok"):
        return _envelope("estimate_costs", False, {"code": code}, error=out.get("error"), source="Python sandbox")
    data = dict(out["result"])
    data["code"] = code
    data["sandbox"] = {"mode": out["mode"], "ms": out["ms"]}
    return _envelope("estimate_costs", True, data, source=f"Python sandbox ({out['mode']})", verified=False,
                     todo=kb.raw()["stay_costs"].get("TODO_VERIFY", []) + kb.raw()["transport"].get("TODO_VERIFY", []))


# ── 5. query_local_knowledge ─────────────────────────────────────────────────────
class KnowledgeArgs(BaseModel):
    topic: str = Field(min_length=2, max_length=80)


TOPIC_SECTIONS = {
    "food": "food", "dishes": "food", "eat": "food", "khana": "food",
    "culture": "culture", "etiquette": "culture", "dos": "culture", "donts": "culture", "dress": "culture",
    "emergency": "emergency", "hospital": "emergency", "hospitals": "emergency", "health": "emergency",
    "altitude": "emergency", "packing": "packing", "pack": "packing", "climate": "climate",
    "transport": "transport", "flight": "transport", "fares": "transport", "costs": "stay_costs",
    "stay": "stay_costs", "hotels": "stay_costs", "seasons": "seasons",
}


def query_local_knowledge(a: KnowledgeArgs) -> dict:
    raw = kb.raw()
    t = a.topic.strip().lower()
    words = re.findall(r"[a-z']+", t)
    for w in [t] + words:
        sec = TOPIC_SECTIONS.get(w)
        if sec:
            body = raw[sec]
            return _envelope("query_local_knowledge", True, {"topic": sec, "content": body},
                             source=f"Knowledge base: {sec}", todo=body.get("TODO_VERIFY", []) if isinstance(body, dict) else [])
    p = kb.resolve_place(t)
    if p:
        return _envelope("query_local_knowledge", True, {"topic": "place", "content": p.model_dump()},
                         source="Knowledge base: places", todo=p.TODO_VERIFY)
    r = _resolve_route(t)
    if r:
        return _envelope("query_local_knowledge", True, {"topic": "route", "content": r.model_dump(by_alias=True)},
                         source="Knowledge base: routes", todo=r.TODO_VERIFY)
    # Keyword search over place and route descriptions.
    hits = []
    for p in kb.places().values():
        text = f"{p.name} {p.description} {' '.join(p.tags)}".lower()
        score = sum(1 for w in words if len(w) > 2 and w in text)
        if score:
            hits.append((score, {"type": "place", "id": p.id, "name": p.name, "description": p.description}))
    hits.sort(key=lambda x: -x[0])
    if hits:
        return _envelope("query_local_knowledge", True, {"topic": "search", "content": [h[1] for h in hits[:5]]},
                         source="Knowledge base search")
    return _envelope("query_local_knowledge", False, error=f"Nothing about '{a.topic}' in the knowledge base.")


# ── registry ─────────────────────────────────────────────────────────────────────
TOOLS: dict[str, dict] = {
    "get_weather": {"fn": get_weather, "args": WeatherArgs, "timeout": 10, "on_timeout": _weather_timeout,
                    "description": "Weather for a place on a date (live forecast up to 15 days ahead) or a month "
                                   "(typical conditions from the knowledge base)."},
    "get_road_status": {"fn": get_road_status, "args": RoadArgs, "timeout": 12, "on_timeout": _road_timeout,
                        "description": "Risk level (low/moderate/high/closed) of one route on a month or date, from the "
                                       "seasonal pattern plus live sources when available. Never confirms a road is open."},
    "search_places": {"fn": search_places, "args": SearchArgs, "timeout": 3,
                      "description": "Places from the knowledge base that fit the month, group (kids/elders), altitude, "
                                     "difficulty and interests, with reasons; lists excluded places and why."},
    "estimate_costs": {"fn": estimate_costs, "args": CostArgs, "timeout": 8,
                       "description": "Totals, per person, per day and budget status for cost items, computed by "
                                      "generated Python in a sandbox (no model arithmetic)."},
    "query_local_knowledge": {"fn": query_local_knowledge, "args": KnowledgeArgs, "timeout": 3,
                              "description": "Read a topic from the local knowledge base: food, culture (dos and "
                                             "don'ts), emergency, packing, climate, transport, a place or a route."},
}


def describe() -> list[dict]:
    """Tool list for the Manager prompt: name, description and argument schema."""
    return [{"name": n, "description": t["description"], "args": t["args"].model_json_schema()} for n, t in TOOLS.items()]
