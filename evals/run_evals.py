#!/usr/bin/env python3
"""Evals for Raahi's group planner (Skardu / Gilgit-Baltistan).

Every scenario in evals/scenarios.json runs through the full multi-agent pipeline
(Manager -> Places, Safety, Activities, Trip type, Budget -> Critic loop -> Writer).
For each scenario the report shows:

  * every Critic check (roads, budget, altitude, travel_time, culture, trip_type): passed or
    failed, and whether that is what the scenario expects. For an impossible budget the
    correct behaviour is an honest *failed* budget check with cheaper options, so the
    scenario says so in "expect.checks";
  * universal checks every plan must meet (cards for every day, costs that add up, no closed
    places, child and elder safety, no excursions on high-risk roads, an honest budget, no
    fake savings, a badge that matches the failed safety checks, a valid Manager plan);
  * the scenario's own expectations (travel mode, places that must not appear, vetoes, ...);
  * which STEP failed: "plan" (the Manager's plan), "tool" (a tool call) or "output" (the
    final plan the traveller sees).

Usage (from the repository root, with the backend's virtualenv):
    python evals/run_evals.py                      # rules mode: offline, no API key, no cost
    python evals/run_evals.py --mode llm           # use the AI provider in backend/.env (costs tokens)
    python evals/run_evals.py --only kid-under-5-high-altitude -v
    python evals/run_evals.py --json report.json   # also write the full report somewhere else

Reports are written to evals/results/latest-<mode>.json and .md. Exit code 0 = all passed.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
SCENARIOS = Path(__file__).with_name("scenarios.json")
RESULTS = Path(__file__).with_name("results")
CHECK_IDS = ["roads", "budget", "altitude", "travel_time", "culture", "trip_type"]

if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def prepare(mode: str, live: bool) -> None:
    """Set up the environment BEFORE the backend is imported (config reads it at import time)."""
    if not live:     # live weather / alerts / routing make results depend on today's conditions
        os.environ.update(WEATHER_ENABLED="false", PMD_ALERTS_ENABLED="false", ROUTING_ENABLED="false",
                          PLACES_ENABLED="false")
    import config
    if mode == "rules":
        config.LLM_API_KEY = ""          # never call the AI in rules mode, even if backend/.env has a key
        config.LLM2_API_KEY = ""
    elif not config.llm_enabled():
        sys.exit("llm mode needs an AI provider: set LLM_API_KEY (and LLM_BASE_URL / LLM_MODEL) in backend/.env.")


def load_scenarios(only: list[str] | None = None) -> list[dict]:
    data = json.loads(SCENARIOS.read_text(encoding="utf-8"))
    items = data["scenarios"]
    ids = [s["id"] for s in items]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate scenario ids in scenarios.json")
    if only:
        unknown = set(only) - set(ids)
        if unknown:
            raise SystemExit(f"Unknown scenario id(s): {', '.join(sorted(unknown))}")
        items = [s for s in items if s["id"] in only]
    return items


# ── helpers over a plan result ───────────────────────────────────────────────────
def visited(result: dict) -> list[str]:
    return [t["place_id"] for d in result["itinerary"]["days"] for t in d["timeline"] if t.get("place_id")]


def checks_by_id(result: dict) -> dict:
    return {c["id"]: c for c in result["critic"]["checks"]}


def _ok(name: str, passed: bool, detail: str = "") -> dict:
    return {"name": name, "passed": bool(passed), "detail": detail}


# ── universal checks: every plan, every scenario ─────────────────────────────────
def universal(result: dict) -> list[dict]:
    from group_planner import kb
    trip, b = result["trip"], result["budget"]
    month, places = trip["month"], visited(result)
    checks = checks_by_id(result)
    out = []

    days = result["itinerary"]["days"]
    out.append(_ok("a card for every day", len(days) == trip["days"], f"{len(days)} cards for {trip['days']} days"))

    total_days = sum(d["cost"]["group_pkr"] for d in days)
    out.append(_ok("day costs add up to the budget", b.get("subtotal") is not None and total_days == b["subtotal"],
                   f"cards PKR {total_days:,} vs subtotal PKR {b.get('subtotal') or 0:,}"))

    closed = sorted({p for p in places if kb.place(p) and (month not in kb.place(p).open_months or (
        kb.route_to(p) and month in kb.route_to(p).closed_months))})
    out.append(_ok("no places closed this month", not closed, ", ".join(closed)))

    if trip.get("kid_under_5"):
        bad = sorted({p for p in places if kb.place(p) and kb.place(p).suitable_for["kids_under_5"] == "no"})
        out.append(_ok("safe for a child under 5", not bad, ", ".join(bad)))
    if trip.get("elders"):
        bad = sorted({p for p in places if kb.place(p) and kb.place(p).suitable_for["elders"] == "no"})
        out.append(_ok("safe for elders", not bad, ", ".join(bad)))

    risky = sorted({p for p in places if kb.route_to(p) and month in kb.route_to(p).risk_by_month.get("high", [])})
    out.append(_ok("no excursions on high-risk roads", not risky, ", ".join(risky)))

    total, budget = b.get("total"), trip["budget_pkr"]
    if total is None:
        out.append(_ok("honest budget", False, "no budget was calculated"))
    else:
        over = total > budget
        honest = (b.get("status") == "over") == over and (not checks["budget"]["passed"]) == over
        out.append(_ok("honest budget", honest, f"total PKR {total:,}, budget PKR {budget:,}, status {b.get('status')}, "
                                                f"budget check {'passed' if checks['budget']['passed'] else 'failed'}"))
        fake = [a["label"] for a in b.get("alternatives", []) if a["total"] >= total]
        out.append(_ok("no fake savings", not fake, ", ".join(fake)))

    failed_safety = [c for c in ("roads", "altitude") if not checks[c]["passed"] and checks[c]["severity"] == "critical"]
    badge = result["safety"]["badge"]["level"]
    out.append(_ok("badge matches failed safety checks", not (failed_safety and badge == "safe"),
                   f"badge {badge}; failed: {', '.join(failed_safety) or 'none'}"))

    has = {(s["agent"], s["tool"]) for s in result["plan"]["steps"]}
    has_agents = {s["agent"] for s in result["plan"]["steps"]}
    from group_planner.schemas import REQUIRED
    missing = [f"{a}.{t or 'reasoning'}" for a, t in REQUIRED if ((a, t) not in has if t else a not in has_agents)]
    out.append(_ok("plan covers every required step", not missing, ", ".join(missing)))
    return out


# ── scenario expectations ────────────────────────────────────────────────────────
def expected(result: dict, expect: dict) -> list[dict]:
    from group_planner import kb
    b, places = result["budget"], visited(result)
    checks = checks_by_id(result)
    vetoes = {v["id"]: v for v in result["safety"].get("vetoes", []) if v.get("id")}
    out = []
    for key, want in expect.items():
        if key == "checks":
            continue          # compared check by check in critic_rows()
        if key == "budget_status":
            got = b.get("status")
            ok = got in ("ok", "tight") if want == "within" else got == want
            out.append(_ok(f"budget is {want}", ok, f"status {got}"))
        elif key == "mode":
            out.append(_ok(f"travels by {want}", b.get("mode") == want, f"mode {b.get('mode')} ({b.get('mode_reason')})"))
        elif key == "by_bus":
            out.append(_ok(f"by coach: {want}", bool(b.get("by_bus")) == want, f"by_bus {b.get('by_bus')}"))
        elif key == "places_not":
            bad = sorted(set(want) & set(places))
            out.append(_ok(f"leaves out {', '.join(want)}", not bad, ", ".join(bad)))
        elif key == "places_any":
            out.append(_ok(f"visits one of {', '.join(want)}", bool(set(want) & set(places)), ", ".join(sorted(set(places)))))
        elif key == "vetoed":
            miss = [p for p in want if p not in vetoes]
            out.append(_ok(f"Safety agent vetoes {', '.join(want)}", not miss, f"vetoes: {', '.join(vetoes) or 'none'}"))
        elif key == "veto_reason_contains":
            for pid, text in want.items():
                why = (vetoes.get(pid) or {}).get("why", "")
                out.append(_ok(f"veto of {pid} explains '{text}'", text.lower() in why.lower(), why))
        elif key == "badge_not":
            lvl = result["safety"]["badge"]["level"]
            out.append(_ok(f"badge is not {', '.join(want)}", lvl not in want, f"badge {lvl}"))
        elif key == "detail_contains":
            for cid, text in want.items():
                det = checks[cid]["detail"]
                out.append(_ok(f"{cid} check mentions '{text}'", text.lower() in det.lower(), det))
        elif key == "has_alternatives":
            n = len(b.get("alternatives", []))
            out.append(_ok("offers cheaper options" if want else "no cheaper options", (n > 0) == want, f"{n} option(s)"))
        elif key == "alternative_fits":
            fits = [a["label"] for a in b.get("alternatives", []) if a["fits"]]
            out.append(_ok("an option fits the budget", bool(fits) == want, ", ".join(fits) or "none fits"))
        elif key == "safer_option":
            s = b.get("safer_option")
            out.append(_ok("prices a safer option", bool(s) == want, f"{s['label']}: PKR {s['total']:,}" if s else "none"))
        elif key == "max_altitude_m":
            high = sorted({f"{p} ({kb.place(p).altitude_m} m)" for p in places if kb.place(p) and kb.place(p).altitude_m > want})
            out.append(_ok(f"nothing above {want:,} m", not high, ", ".join(high)))
        elif key == "travel_days":
            n = sum(1 for d in result["itinerary"]["days"] if d["kind"] == "travel")
            out.append(_ok(f"{want} travel day(s)", n == want, f"{n} travel day(s)"))
        elif key == "max_stops_per_day":
            worst = max((len([t for t in d["timeline"] if t.get("place_id")]) for d in result["itinerary"]["days"]), default=0)
            out.append(_ok(f"at most {want} stops a day", worst <= want, f"busiest day has {worst}"))
        else:
            out.append(_ok(f"unknown expectation '{key}'", False, "fix scenarios.json"))
    return out


def critic_rows(result: dict, expect: dict) -> list[dict]:
    want = expect.get("checks", {})
    rows = []
    for cid in CHECK_IDS:
        c = checks_by_id(result).get(cid)
        exp = want.get(cid, "pass")
        got = "pass" if c and c["passed"] else "fail"
        rows.append({"id": cid, "result": got, "expected": exp, "matches": exp in ("any", got),
                     "severity": c["severity"] if c else "missing", "detail": c["detail"] if c else "check missing"})
    return rows


# ── one scenario ─────────────────────────────────────────────────────────────────
def run_scenario(sc: dict, mode: str) -> dict:
    from group_planner import pipeline
    started = time.monotonic()
    out = {"id": sc["id"], "title": sc["title"], "why": sc.get("why", ""), "failing_steps": [], "failures": []}
    try:
        result = pipeline.run(sc["input"])
    except Exception as exc:     # a crash is attributed to the step where it happened
        files = " ".join(f.filename for f in traceback.extract_tb(exc.__traceback__))
        step = "plan" if "manager.py" in files or "schemas.py" in files else "tool" if "tools.py" in files else "output"
        out.update(passed=False, ms=int((time.monotonic() - started) * 1000), critic=[], universal=[], expected=[])
        out["failing_steps"] = [step]
        out["failures"] = [{"step": step, "what": "crash", "detail": f"{type(exc).__name__}: {exc}"}]
        return out

    expect = sc.get("expect", {})
    rows, uni, exp = critic_rows(result, expect), universal(result), expected(result, expect)
    fails = []
    # plan: the Manager's plan must be valid and complete (in llm mode it must also come from the AI).
    plan = result["plan"]
    if mode == "llm" and plan.get("source") != "ai":
        fails.append({"step": "plan", "what": "Manager fell back to the rule-based plan", "detail": plan.get("error") or ""})
    for u in uni:
        if u["name"] == "plan covers every required step" and not u["passed"]:
            fails.append({"step": "plan", "what": u["name"], "detail": u["detail"]})
    # tool: any tool call that failed (fallbacks that still answered are not failures).
    for f in result.get("failures", []):
        fails.append({"step": "tool", "what": f"{f['agent']}.{f['tool']} failed ({f['step']})", "detail": f.get("error") or ""})
    # output: what the traveller sees.
    for r in rows:
        if not r["matches"]:
            fails.append({"step": "output", "what": f"critic check '{r['id']}' {r['result']}ed, expected {r['expected']}",
                          "detail": r["detail"]})
    for u in uni + exp:
        if not u["passed"] and u["name"] != "plan covers every required step":
            fails.append({"step": "output", "what": u["name"], "detail": u["detail"]})

    out.update(passed=not fails, ms=int((time.monotonic() - started) * 1000), critic=rows, universal=uni, expected=exp,
               failures=fails, failing_steps=sorted({f["step"] for f in fails}, key=["plan", "tool", "output"].index),
               summary={"mode": result["budget"].get("mode"), "total": result["budget"].get("total"),
                        "budget": result["trip"]["budget_pkr"], "status": result["budget"].get("status"),
                        "safety_score": result["safety"]["score"], "badge": result["safety"]["badge"]["level"],
                        "iterations": result["critic"]["iterations"], "plan_source": plan.get("source"),
                        "ai_used": [k for k, v in result.get("ai_used", {}).items() if v]})
    return out


def run_all(mode: str = "rules", only: list[str] | None = None) -> dict:
    scenarios = load_scenarios(only)
    results = [run_scenario(sc, mode) for sc in scenarios]
    steps = {}
    for r in results:
        for s in r["failing_steps"]:
            steps[s] = steps.get(s, 0) + 1
    per_check = {cid: sum(1 for r in results for row in r["critic"] if row["id"] == cid and row["matches"])
                 for cid in CHECK_IDS}
    return {"mode": mode, "when": datetime.now().isoformat(timespec="seconds"), "total": len(results),
            "passed": sum(r["passed"] for r in results), "failing_steps": steps, "checks_as_expected": per_check,
            "scenarios": results}


# ── reports ──────────────────────────────────────────────────────────────────────
def _cell(row: dict) -> str:
    if row["matches"]:
        return "pass" if row["result"] == "pass" else "fail*"     # * = an expected, honest failure
    return "FAIL" if row["result"] == "fail" else "PASS!"         # ! = passed although a failure was expected


def text_report(rep: dict) -> str:
    w = max(len(r["id"]) for r in rep["scenarios"]) + 2
    head = ["roads", "budget", "altitude", "travel", "culture", "type"]
    lines = [f"Raahi group planner evals | mode: {rep['mode']} | {rep['when']}", "",
             "scenario".ljust(w) + "".join(h.ljust(9) for h in head) + "other".ljust(9) + "result  failing step",
             "-" * (w + 9 * 7 + 22)]
    for r in rep["scenarios"]:
        other = r["universal"] + r["expected"]
        ok_other = f"{sum(o['passed'] for o in other)}/{len(other)}"
        cells = "".join(_cell(x).ljust(9) for x in r["critic"]) if r["critic"] else "crash".ljust(9 * 6)
        lines.append(r["id"].ljust(w) + cells + ok_other.ljust(9) + ("PASS" if r["passed"] else "FAIL").ljust(8)
                     + ", ".join(r["failing_steps"]))
    lines += ["", f"{rep['passed']}/{rep['total']} scenarios passed.  "
                  f"Failing steps: {', '.join(f'{k} x{v}' for k, v in rep['failing_steps'].items()) or 'none'}.",
              "fail* = honest failure the scenario expects (e.g. an impossible budget).  "
              "FAIL = unexpected failure.  PASS! = passed but a failure was expected."]
    for r in rep["scenarios"]:
        for f in r["failures"]:
            lines.append(f"  [{f['step']}] {r['id']}: {f['what']} -- {f['detail'][:160]}")
    return "\n".join(lines)


def md_report(rep: dict) -> str:
    lines = [f"# Group planner evals ({rep['mode']} mode)", "", f"Run: {rep['when']}. "
             f"**{rep['passed']}/{rep['total']} scenarios passed.**", "",
             "| Scenario | roads | budget | altitude | travel time | culture | trip type | other checks | result | failing step |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rep["scenarios"]:
        other = r["universal"] + r["expected"]
        cells = " | ".join(_cell(x) for x in r["critic"]) if r["critic"] else " | ".join(["crash"] * 6)
        lines.append(f"| {r['title']} | {cells} | {sum(o['passed'] for o in other)}/{len(other)} | "
                     f"{'PASS' if r['passed'] else 'FAIL'} | {', '.join(r['failing_steps']) or '—'} |")
    lines += ["", "`fail*` = an honest failure the scenario expects (e.g. an impossible budget must fail and offer the "
              "cheapest option).", ""]
    for r in rep["scenarios"]:
        lines += [f"## {r['title']}", "", r["why"], ""]
        if r.get("summary"):
            s = r["summary"]
            lines.append(f"Mode {s['mode']}, total PKR {s['total'] or 0:,} for a budget of PKR {s['budget']:,} ({s['status']}), "
                         f"safety {s['safety_score']}/100 ({s['badge']}), {s['iterations']} Critic revision(s), "
                         f"plan by {s['plan_source']}.")
            lines.append("")
        for row in r["critic"]:
            lines.append(f"- {_cell(row)} **{row['id']}**: {row['detail']}")
        for o in r["universal"] + r["expected"]:
            lines.append(f"- {'ok' if o['passed'] else 'FAIL'} {o['name']}" + (f" ({o['detail']})" if o["detail"] else ""))
        for f in r["failures"]:
            lines.append(f"- **[{f['step']}]** {f['what']}: {f['detail']}")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run the group planner evals.")
    ap.add_argument("--mode", choices=["rules", "llm"], default="rules",
                    help="rules = offline and free (default); llm = use the AI provider configured in backend/.env")
    ap.add_argument("--only", nargs="+", metavar="ID", help="run only these scenario ids")
    ap.add_argument("--live", action="store_true", help="allow live weather and alerts (results then depend on today)")
    ap.add_argument("--json", metavar="PATH", help="also write the JSON report here")
    ap.add_argument("-v", "--verbose", action="store_true", help="log every agent step and tool call")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    prepare(args.mode, args.live)
    rep = run_all(args.mode, args.only)
    print(text_report(rep))

    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"latest-{args.mode}.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
    (RESULTS / f"latest-{args.mode}.md").write_text(md_report(rep), encoding="utf-8")
    if args.json:
        Path(args.json).write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nReports: {RESULTS / f'latest-{args.mode}.md'} and .json")
    return 0 if rep["passed"] == rep["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
