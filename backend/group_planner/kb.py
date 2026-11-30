"""Local knowledge base: data/skardu_knowledge.json.

The file is validated when it is loaded, so a typo fails loudly instead of producing a
silently wrong plan. Records keep their "TODO_VERIFY" lists: tools pass them on, so every
answer can say which values are still unverified. null values mean "unknown" and are never
filled in by code.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

import config

KB_PATH = config.ROOT_DIR / "data" / "skardu_knowledge.json"
Suitability = Literal["yes", "caution", "no"]


class Place(BaseModel):
    id: str
    name: str
    area: str
    altitude_m: int = Field(ge=0, le=9000)
    coords: dict
    best_months: list[int]
    open_months: list[int] = Field(default_factory=lambda: list(range(1, 13)))   # reachable at all
    difficulty: Literal["easy", "moderate", "hard"]
    time_needed_h: list[float] = Field(min_length=2, max_length=2)
    distance_from_skardu_km: float | None
    access: Literal["car", "jeep", "walk"]
    jeep_needed: bool
    avg_cost_pkr_pp: int | None
    entry_fee_pkr: int | None
    suitable_for: dict[Literal["kids_under_5", "elders"], Suitability]
    tags: list[str]
    best_time_of_day: str
    description: str
    rating: float | None = None
    weather_proxy: str
    TODO_VERIFY: list[str] = Field(default_factory=list)

    @field_validator("best_months", "open_months")
    @classmethod
    def _months(cls, v):
        if not v or any(m < 1 or m > 12 for m in v):
            raise ValueError("months must be 1..12")
        return v


class Route(BaseModel):
    id: str
    name: str
    mode: Literal["flight", "road", "jeep"]
    distance_km: float | None
    travel_time_h: list[float] | None
    closed_months: list[int]
    risk_by_month: dict[Literal["high", "moderate", "low"], list[int]]
    risk_kind: str = ""
    notes: str = ""
    uses_kkh: bool = False
    TODO_VERIFY: list[str] = Field(default_factory=list)
    from_: str = Field(alias="from")
    to: str
    overnight_stop: str | None = None
    kkh_segments: list[str] = Field(default_factory=list)

    model_config = {"populate_by_name": True}


@lru_cache(maxsize=1)
def load() -> dict:
    """Read and validate the knowledge base once per process."""
    raw = json.loads(KB_PATH.read_text(encoding="utf-8"))
    places = [Place.model_validate(p) for p in raw["places"]]
    routes = [Route.model_validate(r) for r in raw["routes"]]
    ids = [p.id for p in places] + [r.id for r in routes]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate ids in the knowledge base")
    for p in places:
        if p.suitable_for.keys() != {"kids_under_5", "elders"}:
            raise ValueError(f"{p.id}: suitable_for needs kids_under_5 and elders")
    return {"raw": raw, "places": {p.id: p for p in places}, "routes": {r.id: r for r in routes}}


def raw() -> dict:
    return load()["raw"]


def places() -> dict[str, Place]:
    return load()["places"]


def place(pid: str) -> Place | None:
    return load()["places"].get(pid)


def routes() -> dict[str, Route]:
    return load()["routes"]


def route(rid: str) -> Route | None:
    return load()["routes"].get(rid)


def route_to(place_id: str) -> Route | None:
    """The local route from Skardu to a place, if the knowledge base has one."""
    for r in routes().values():
        if r.from_ == "skardu" and r.to == place_id:
            return r
    # Some places share a road (Upper Kachura uses the Kachura road).
    aliases = {"upper-kachura": "skardu-kachura", "shangrila": "skardu-kachura"}
    return route(aliases.get(place_id, ""))


def resolve_place(text: str) -> Place | None:
    """Match an id or a name fragment ("Shigar", "upper kachura") to a place."""
    t = (text or "").strip().lower()
    if not t:
        return None
    if t in places():
        return places()[t]
    slug = re.sub(r"[^a-z0-9]+", "-", t).strip("-")
    if slug in places():
        return places()[slug]
    for p in places().values():
        if t in p.name.lower() or slug in p.id:
            return p
    return None


def season(month: int) -> str:
    s = raw()["seasons"]
    for name in ("winter", "spring", "summer", "autumn"):
        if month in s[name]:
            return name
    return "summer"


def todo_verify_count() -> int:
    """How many fields across the knowledge base still need checking (shown in the README/evals)."""
    def walk(node) -> int:
        n = 0
        if isinstance(node, dict):
            n += len(node.get("TODO_VERIFY", []) or [])
            n += sum(walk(v) for k, v in node.items() if k != "TODO_VERIFY")
        elif isinstance(node, list):
            n += sum(walk(v) for v in node)
        return n
    return walk(raw())
