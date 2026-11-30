"""Executes the Manager's JSON step plan, one step at a time.

For every step {agent, tool, args}:
  1. the agent's `prepare` may complete the args from earlier results
     (e.g. the Budget agent turns the chosen places into cost items),
  2. the tool runs through tools.call (validated args, timeout, fallbacks — never raises),
  3. the agent's `digest` stores what it learned in the shared context.
When the plan moves on to the next agent, the finished agent's `finalize` runs once: that is
where it reasons over all of its results (and, from Stage 5, asks the model).

Every step is logged and traced. A failed step never stops the plan: it is recorded with its
error so later agents and the Critic can see it. Nothing here decides *what* to do — that
was the Manager's job; this module only does it.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from group_planner import tools
from group_planner.schemas import GroupTripIn, ManagerPlan, PlanStep

log = logging.getLogger("raahi.group.exec")

# What the traveller sees while a step runs ("Checking roads...").
TOOL_LABELS = {
    "search_places": "Finding places for your group",
    "get_road_status": "Checking roads",
    "get_weather": "Checking the weather",
    "query_local_knowledge": "Reading local knowledge",
    "estimate_costs": "Calculating budget",
    None: "Setting the pace for your trip",
}


@dataclass
class StepRecord:
    """What happened in one step (kept for the trace, the Critic and error analysis)."""
    id: str
    agent: str
    tool: str | None
    args: dict
    purpose: str
    label: str
    ok: bool = False
    output: dict | None = None          # the tool envelope
    error: str | None = None
    fallback: bool = False
    ms: int = 0

    def public(self) -> dict:
        out = self.output or {}
        return {"id": self.id, "agent": self.agent, "tool": self.tool, "label": self.label,
                "purpose": self.purpose, "ok": self.ok, "error": self.error, "fallback": self.fallback,
                "ms": self.ms, "source": out.get("source"), "verified": out.get("verified", False)}


@dataclass
class Context:
    """Everything the agents know so far. Later agents read what earlier agents wrote."""
    trip: GroupTripIn
    steps: list[StepRecord] = field(default_factory=list)
    state: dict[str, dict] = field(default_factory=dict)       # agent -> its findings / decisions
    feedback: dict[str, list[str]] = field(default_factory=dict)  # agent -> Critic feedback to apply
    notes: list[str] = field(default_factory=list)
    deadline: float = 0.0

    def agent(self, name: str) -> dict:
        return self.state.setdefault(name, {})

    def outputs(self, tool: str, agent: str | None = None) -> list[dict]:
        """Successful outputs of a tool (optionally only from one agent), in plan order."""
        return [s.output["data"] for s in self.steps
                if s.tool == tool and s.ok and s.output and (agent is None or s.agent == agent)]

    def failures(self) -> list[StepRecord]:
        return [s for s in self.steps if not s.ok]


class AgentHandler:
    """Default behaviour of a specialist agent. Subclasses override what they need."""
    name = "agent"
    title = "Agent"

    def label(self, step: PlanStep) -> str:
        return TOOL_LABELS.get(step.tool, step.purpose or self.title)

    def prepare(self, step: PlanStep, ctx: Context) -> dict:
        """Complete the step's args from earlier results. Default: use them as planned."""
        return dict(step.args)

    def digest(self, step: PlanStep, rec: StepRecord, ctx: Context) -> None:
        """Store what the tool returned. Default: keep raw outputs under state[agent][tool]."""
        if rec.ok and rec.output:
            ctx.agent(self.name).setdefault(step.tool or "notes", []).append(rec.output["data"])

    def finalize(self, ctx: Context) -> None:
        """Reason over everything this agent gathered (runs once, after its last step)."""


# Filled in by specialists.py / budget.py; the executor only needs the interface.
HANDLERS: dict[str, AgentHandler] = {}


def register(handler: AgentHandler) -> AgentHandler:
    HANDLERS[handler.name] = handler
    return handler


def handler_for(agent: str) -> AgentHandler:
    return HANDLERS.get(agent) or AgentHandler()


def run_step(step: PlanStep, ctx: Context, emit: Callable[[dict], None] | None = None) -> StepRecord:
    h = handler_for(step.agent)
    rec = StepRecord(id=step.id, agent=step.agent, tool=step.tool, args={}, purpose=step.purpose, label=h.label(step))
    started = time.monotonic()
    if emit:
        emit({"type": "step", "status": "running", "step": rec.public()})
    try:
        rec.args = h.prepare(step, ctx)
        if step.tool is None:
            rec.ok = True                        # a reasoning-only step (e.g. trip_type)
        else:
            remaining = ctx.deadline - time.monotonic() if ctx.deadline else None
            if remaining is not None and remaining < 1:
                raise TimeoutError("out of time for this plan")
            out = tools.call(step.tool, rec.args, timeout=min(remaining, 15) if remaining else None)
            rec.output = out
            rec.ok = bool(out.get("ok"))
            rec.fallback = bool(out.get("fallback"))
            rec.error = out.get("error")
    except Exception as exc:   # a broken step is recorded, the plan goes on
        rec.ok, rec.error = False, f"{type(exc).__name__}: {exc}"[:300]
        log.exception("step %s (%s/%s) crashed", step.id, step.agent, step.tool)
    rec.ms = int((time.monotonic() - started) * 1000)
    ctx.steps.append(rec)
    try:
        h.digest(step, rec, ctx)
    except Exception as exc:
        log.exception("digest failed for %s", step.id)
        ctx.notes.append(f"{step.agent} could not use the result of {step.id}: {exc}")
    log.info("step=%s agent=%s tool=%s ok=%s fallback=%s ms=%s err=%s", rec.id, rec.agent, rec.tool, rec.ok,
             rec.fallback, rec.ms, (rec.error or "")[:120])
    if emit:
        emit({"type": "step", "status": "done" if rec.ok else "failed", "step": rec.public()})
    return rec


def finalize_agent(agent: str, ctx: Context, emit: Callable[[dict], None] | None = None) -> None:
    h = handler_for(agent)
    started = time.monotonic()
    try:
        h.finalize(ctx)
        ok, err = True, None
    except Exception as exc:
        ok, err = False, f"{type(exc).__name__}: {exc}"[:300]
        log.exception("finalize failed for %s", agent)
        ctx.notes.append(f"The {agent} agent hit an error and used safe defaults: {err}")
    ms = int((time.monotonic() - started) * 1000)
    log.info("finalize agent=%s ok=%s ms=%s", agent, ok, ms)
    if emit:
        emit({"type": "agent", "agent": agent, "title": h.title, "ok": ok, "error": err, "ms": ms,
              "summary": ctx.agent(agent).get("summary")})


def execute(plan: ManagerPlan, trip: GroupTripIn, *, deadline: float = 0.0,
            emit: Callable[[dict], None] | None = None, ctx: Context | None = None) -> Context:
    """Run every step in order; finalize each agent after its last step."""
    ctx = ctx or Context(trip=trip, deadline=deadline)
    current: str | None = None
    for step in plan.steps:
        if current and step.agent != current:
            finalize_agent(current, ctx, emit)
        current = step.agent
        run_step(step, ctx, emit)
    if current:
        finalize_agent(current, ctx, emit)
    return ctx


def failure_report(ctx: Context) -> list[dict[str, Any]]:
    """Which steps failed and why — used by the evals for error analysis (plan / tool / output)."""
    return [{"step": s.id, "agent": s.agent, "tool": s.tool, "stage": "tool", "error": s.error,
             "fallback": s.fallback} for s in ctx.failures()]
