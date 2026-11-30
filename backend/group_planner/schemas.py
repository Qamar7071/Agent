"""Validated shapes for the group planner: the traveller's input and the Manager's JSON plan."""
from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

TripType = Literal["family", "couple", "friends"]

# Which tools each specialist agent may use (the Manager's plan is checked against this).
AGENT_TOOLS: dict[str, set[str | None]] = {
    "places": {"search_places", "get_weather", "query_local_knowledge"},
    "safety": {"get_road_status", "get_weather", "query_local_knowledge"},
    "activities": {"query_local_knowledge", "get_weather"},
    "trip_type": {None, "query_local_knowledge"},
    "budget": {"estimate_costs"},
}
AGENT_ORDER = ["places", "safety", "activities", "trip_type", "budget"]   # data dependencies, earliest first
REQUIRED = [("places", "search_places"), ("safety", "get_road_status"), ("safety", "get_weather"),
            ("activities", "query_local_knowledge"), ("trip_type", None), ("budget", "estimate_costs")]


class GroupTripIn(BaseModel):
    """What the traveller enters: 4-5 simple inputs, the rest has sensible defaults."""
    group_size: int = Field(ge=1, le=30)
    budget_pkr: int = Field(ge=5_000, le=20_000_000)          # total for the whole group
    month: int | None = Field(default=None, ge=1, le=12)
    start_date: date | None = None
    trip_type: TripType = "friends"
    kids: int = Field(default=0, ge=0, le=20)                 # children under 12 (included in group_size)
    kid_under_5: bool = False
    elders: int = Field(default=0, ge=0, le=20)               # 60+ (included in group_size)
    days: int = Field(default=5, ge=2, le=14)
    origin: str = Field(default="Islamabad", max_length=40)
    transport: Literal["auto", "flight", "road"] = "auto"
    stay_level: Literal["auto", "budget", "mid", "premium"] = "auto"
    interests: list[str] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def _check(self):
        if self.month is None and self.start_date is None:
            raise ValueError("Give a month or a start date.")
        if self.start_date is not None:
            self.month = self.start_date.month
        if self.kids + self.elders > self.group_size:
            raise ValueError("Kids and elders are part of the group, so together they can't exceed the group size.")
        if self.kid_under_5 and self.kids == 0:
            self.kids = 1
        self.interests = [i.strip().lower()[:30] for i in self.interests if i.strip()]
        return self

    @property
    def adults(self) -> int:
        return self.group_size - self.kids

    @property
    def when(self) -> str | int:
        """What tools take as month_or_date."""
        return self.start_date.isoformat() if self.start_date else self.month


class PlanStep(BaseModel):
    id: str = Field(pattern=r"^s\d{1,2}$")
    agent: Literal["places", "safety", "activities", "trip_type", "budget"]
    tool: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)
    purpose: str = Field(default="", max_length=200)

    @model_validator(mode="after")
    def _tool_allowed(self):
        if self.tool not in AGENT_TOOLS[self.agent]:
            raise ValueError(f"agent '{self.agent}' may not use tool '{self.tool}'")
        return self


class ManagerPlan(BaseModel):
    steps: list[PlanStep] = Field(min_length=3, max_length=12)
    summary: str = Field(default="", max_length=300)

    @model_validator(mode="after")
    def _unique(self):
        ids = [s.id for s in self.steps]
        if len(ids) != len(set(ids)):
            raise ValueError("step ids must be unique")
        return self
