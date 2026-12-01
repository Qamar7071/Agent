# Group trip planner (Skardu / Gilgit-Baltistan)

A multi-agent planner for **groups** going to Skardu. The traveller gives five things (group size,
total budget, month, trip type, and whether there are children under 5 or elders) and gets day cards
with places, timings, costs and a safety badge, a safety score and a budget summary on top. During the
trip, the **Trip Companion** tracks spending and checks tomorrow's weather and roads.

- Page: `/group` (React, `src/pages/GroupPlan.jsx`)
- API: `POST /api/group/plan` (add `?stream=1` to receive each agent step as it happens) and
  `POST /api/group/companion`

## How it works

```
form ──► Manager agent ── JSON plan: [{agent, tool, args}, …]   (prompts/manager.md, validated,
                                                                  retried once, repaired by code)
     ──► executor runs each step in order (code runs the tools, never the model):
           Places      search_places
           Safety      get_road_status, get_weather, query_local_knowledge   ← vetoes are binding
           Activities  query_local_knowledge
           Trip type   pace rules (family / couple / friends, kids, elders)
           Budget      estimate_costs  ← Python in a sandbox; cheaper options
     ──► Critic: roads · budget · altitude · travel time · do's and don'ts · trip type
           a fixable failure goes back to the agent that can fix it (at most 2 revisions)
     ──► Writer: day cards (timeline, cost by category, safety badge)
```

**Rules decide, the AI only refines.** Every number, veto and check is plain code. With an AI key the
model writes the Manager's plan, re-ranks places inside the allowed list, adds tips and polishes the
day titles; any invalid answer is retried once and then ignored. Without a key everything still works.

## Files

| File | What it does |
|---|---|
| `data/skardu_knowledge.json` | Places, routes, seasons, food, culture, emergency numbers, packing, costs. Unverified values are listed in `TODO_VERIFY`; `null` means unknown and is never filled in by code. |
| `kb.py` | Loads and validates the knowledge base. |
| `tools.py` | The 5 tools: `get_weather`, `get_road_status` (pluggable providers: seasonal pattern, your KKH road-risk model via `KKH_RISK_API_URL`, PMD alerts), `search_places`, `estimate_costs`, `query_local_knowledge`. Validated inputs, timeouts, fallbacks, one envelope. |
| `sandbox.py` | Runs the generated cost program: AST allow-list, separate process, time and memory limits. |
| `schemas.py` | Trip input and the Manager's plan (pydantic). |
| `manager.py` · `executor.py` | The Manager's plan and the step-by-step executor (with a log line per step). |
| `specialists.py` · `schedule.py` · `budget.py` | The specialist agents, the day schedule and the Budget agent. |
| `critic.py` · `pipeline.py` | The Critic's checklist and the reflection loop; `pipeline.run()` is the entry point. |
| `writer.py` · `ai.py` · `llm_json.py` · `prompts.py` | Day cards, the AI layer, JSON with validation and retry, prompt files. |
| `companion.py` | Trip Companion: 70% / 90% / over warnings, a projection that never counts prepaid flights or hotels twice, tomorrow's tips and alerts. |
| `prompts/*.md` (repo root) | Every prompt: `manager`, `places`, `safety`, `activities`, `trip_type`, `writer`. |
| `evals/` (repo root) | 13 scenarios and the runner, see `evals/README.md`. |

## Run it

```bash
cd backend
python -m group_planner --size 4 --budget 60000 --month 12 --type friends --days 5 -v
```

Tests (offline, no key needed): `npm run test:api`. Evals: `npm run eval:group`.

## Settings (in `backend/.env`, never committed)

| Variable | Use |
|---|---|
| `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` | Optional AI provider (OpenAI-compatible). |
| `WEATHER_ENABLED`, `PMD_ALERTS_ENABLED` | Live forecast (when the date is within 15 days) and official alerts. |
| `KKH_RISK_API_URL` | Optional: your KKH road-status model; used for travel dates within a day. |

## Honesty rules

- Costs are Raahi's estimates, calculated by Python, not quotes.
- Raahi cannot confirm road status: the plan says so and points to NHMP 130.
- Health advice is general precautions only, with a reminder to see a doctor.
- A failed check is shown, not hidden: an impossible budget fails and offers the cheapest option.
