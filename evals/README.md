# Group planner evals

13 group-trip scenarios run through the whole multi-agent pipeline. For each one the runner
reports every Critic check, extra checks every plan must meet, the scenario's own expectations, and
**which step failed**: `plan` (the Manager's plan), `tool` (a tool call) or `output` (the plan the
traveller sees).

```bash
python evals/run_evals.py                 # rules mode: offline, no API key, no cost (default)
python evals/run_evals.py --mode llm      # with the AI provider in backend/.env (costs tokens)
python evals/run_evals.py --only kid-under-5-high-altitude -v    # one scenario, log every step
```

Run it from the repository root with the backend's virtualenv active (`npm run eval:group` does
the same). Reports go to `evals/results/latest-<mode>.md` and `.json` (not committed). The exit
code is 0 only when every scenario passes, so it can run in CI. The same scenarios also run in
the backend tests (`backend/tests/test_evals.py`).

## Reading the table

| Cell | Meaning |
|---|---|
| `pass` | The check passed, as expected. |
| `fail*` | The check failed, and that is the correct answer (e.g. PKR 30,000 cannot pay for any trip: the plan must say so and offer the cheapest option). |
| `FAIL` | Unexpected failure. |
| `PASS!` | It passed, but the scenario expects an honest failure. |

`other` counts the universal checks plus the scenario's expectations.

## Scenarios

| id | Group | What must happen |
|---|---|---|
| `friends-60k-december` | 4 friends, PKR 60,000, December | Budget fails honestly with the cheapest option; nothing closed in winter. |
| `family-elders-week-august` | 6 with 2 elders, 7 days, August | Fly (monsoon), no high-risk roads, no steep forts, at most 2 stops a day. |
| `couple-30k-october` | Couple, PKR 30,000, October | Honest budget failure with the cheapest option. |
| `large-group-very-low-budget` | 20 friends, PKR 150,000, July | Honest failure, no coach over the monsoon KKH, no fake savings. |
| `kid-under-5-high-altitude` | Family with a child under 5 who wants Deosai, July | Deosai vetoed with the reason; nothing above 3,499 m. |
| `friends-by-road-june` | 5 friends by road, 8 days | Keeps the road, a coach makes it fit, 2 travel days each way. |
| `road-chosen-in-monsoon` | 4 friends insist on the road in July | Roads check fails, badge not Safe, flying priced as the safer option. |
| `winter-high-altitude-wish` | Friends want high altitude in January | Deosai and Basho never appear (closed). |
| `elder-couple-april` | Elderly couple | Gentle pace, steep fort vetoed, budget fixed by cheaper rooms. |
| `family-big-budget-september` | Family with 2 children, PKR 1.2 million | Flies, because it fits the budget and spares the children 4 days of driving. |
| `solo-traveller-may` | 1 person | A complete plan for a group of one. |
| `start-from-gilgit` | From Gilgit | Road, one travel day each way. |
| `biggest-group-short-trip` | 30 people, 3 days | Honest failure; the option that fits changes the days, so it is only suggested. |

## Universal checks (every scenario)

A card for every day · day costs add up to the budget · no places closed that month · safe for a
child under 5 · safe for elders · no excursions on high-risk roads · honest budget (over budget is
always flagged) · no fake savings (every cheaper option really is cheaper) · the badge is never
"Safe" when a safety check failed · the Manager's plan covers every required step.

## Expectation keys (`scenarios.json`)

`checks` (Critic checks whose correct result is `fail` or `any`), `budget_status` (`over`, `ok`,
`tight` or `within`), `mode`, `by_bus`, `places_not`, `places_any`, `vetoed`, `veto_reason_contains`,
`badge_not`, `detail_contains`, `has_alternatives`, `alternative_fits`, `safer_option`,
`max_altitude_m`, `travel_days`, `max_stops_per_day`.

## What these evals found

The first run, on 1 Dec 2026, passed 6 of 13. All 7 failures were in the output step:

- a trip by road never got the coach option, so it stayed over budget;
- an "option" that cost the same as the plan was listed as a saving;
- places left out for a small child or elders (Deosai, Kharpocho Fort) were not explained;
- choosing the road in the monsoon didn't show what flying would cost;
- a family with a big budget got 4 of 7 days in the car.

All of these were fixed. Now 13 of 13 pass in rules mode. The `llm` mode hasn't been run yet,
because no AI key was available.
