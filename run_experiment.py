"""Run a whole experiment: every case set through steps 1-6, one set after the other.

  Experiment 1 = our 50 case sets (set01 ... set50): 50 x 73 = 3,650 test cases, each set with its own 8-loan pool
  Experiment 2 = the senior's unique test cases (senior_unique): 1,173 cases on the original 8-loan sample

For each set it sets CASE_SET for the steps (you do NOT edit .env per set), runs
  step1 (check data) -> step2 (check answer key) -> step3 (agents) -> step4 (Arize AX) -> step5 (Braintrust) -> step6 (results)
and stops at the first step that fails, so nothing is half-graded. Run the same command again to continue: finished sets are
skipped, and step 3 skips the cases it already answered. At the end it writes results/experiment<N>_summary.md.

Usage:  python run_experiment.py 1                      # experiment 1, all 50 sets
        python run_experiment.py 2                      # experiment 2
        python run_experiment.py 1 --sets set01 set02   # only some sets
        python run_experiment.py 1 --jobs 3             # run up to 3 sets at once
        python run_experiment.py 1 --dry                # free wiring check: no AI model is called (steps 1-3 only)
        python run_experiment.py 1 --skip-arize         # run Braintrust only
        python run_experiment.py 1 --skip-braintrust    # run Arize only
        python run_experiment.py 1 --skip-agents        # reuse saved agent answers
        python run_experiment.py 1 --summary            # only rebuild the combined summary
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import subprocess
import sys
from threading import Event
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from loan_agents import models  # noqa: E402  (reads .env: MODEL_PROVIDER, AGENT_VERSION)

EXPERIMENTS = {"1": [f"set{n:02d}" for n in range(1, 51)], "2": ["senior_unique"]}

ap = argparse.ArgumentParser()
ap.add_argument("experiment", choices=sorted(EXPERIMENTS))
ap.add_argument("--sets", nargs="*", help="only these sets (default: all sets of the experiment)")
ap.add_argument("--jobs", type=int, default=1, help="maximum sets to run concurrently (default: 1)")
ap.add_argument("--dry", action="store_true", help="MODEL_PROVIDER=dryrun, steps 1-3 only: checks the wiring for free")
ap.add_argument("--summary", action="store_true", help="only rebuild the combined summary from finished sets")
ap.add_argument("--redo", action="store_true", help="run sets again even if they already have results")
ap.add_argument("--skip-agents", action="store_true", help="reuse saved agent answers; requires existing agent_runs.jsonl when grading")
ap.add_argument("--skip-arize", action="store_true", help="skip Arize scoring; ARIZE_SPACE_ID and ARIZE_API_KEY are not needed")
ap.add_argument("--skip-braintrust", action="store_true", help="skip Braintrust scoring; BRAINTRUST_API_KEY is not needed")
args = ap.parse_args()
if args.jobs < 1:
    ap.error("--jobs must be at least 1")
sets = list(dict.fromkeys(args.sets or EXPERIMENTS[args.experiment]))
provider = "dryrun" if args.dry else models.PROVIDER


def folder(s):
    return HERE / "results" / f"{provider}-{models.AGENT_VERSION}-{s}"


def steps_for_set():
    steps = ["step1_get_data.py", "step2_check_answer_key.py"]
    if not args.skip_agents:
        steps.append("step3_run_agents.py")
    if not args.dry:
        if not args.skip_arize:
            steps.append("step4_score_arize.py")
        if not args.skip_braintrust:
            steps.append("step5_score_braintrust.py")
        if not args.skip_arize or not args.skip_braintrust:
            steps.append("step6_build_results.py")
    return steps


def run_steps(s, steps, stop_event):
    env = {**os.environ, "CASE_SET": s, "PYTHONIOENCODING": "utf-8"}
    if args.dry:
        env["MODEL_PROVIDER"] = "dryrun"
    for step in steps:
        if stop_event.is_set():
            return False
        t0 = time.time()
        log = folder(s) / f"{step.split('_')[0]}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("w", encoding="utf-8") as out:
            code = subprocess.run([sys.executable, step], cwd=HERE, env=env, stdout=out, stderr=subprocess.STDOUT).returncode
        print(f"  {s} {step:30} {'ok' if code == 0 else 'FAILED'} ({time.time() - t0:.0f} s)", flush=True)
        if code != 0:
            stop_event.set()
            print(f"\nStopped: {step} failed for {s}. Read {log.relative_to(HERE)}, fix the cause, then run the same command again.")
            return False
    return True


def summary():
    rows, totals = [], {"cases": 0, "Arize AX": 0, "Braintrust": 0, "cost": 0.0, "minutes": 0.0}
    for s in sets:
        f = folder(s)
        sc = {n: json.loads((f / fn).read_text(encoding="utf-8")) for n, fn in [("Arize AX", "arize_scores.json"), ("Braintrust", "braintrust_scores.json")]
              if (f / fn).exists()}
        if len(sc) < 2:
            rows.append(f"| {s} | not finished | | | | |")
            continue
        runs = [json.loads(line) for line in (f / "agent_runs.jsonl").open(encoding="utf-8")]
        n = len(sc["Arize AX"]["cases"])
        p = {k: sum(1 for v in sc[k]["cases"].values() if v["verdict"] == "PASS") for k in sc}
        fails = sorted({g["gate"].split()[0] for g in sc["Arize AX"]["gates"] if g["gate_verdict"] == "FAIL"}, key=lambda g: int(g[1:]))
        cost = sum(r.get("est_cost_usd") or 0 for r in runs)
        mins = sum(r["seconds"] for r in runs) / 60
        totals.update({"cases": totals["cases"] + n, "Arize AX": totals["Arize AX"] + p["Arize AX"], "Braintrust": totals["Braintrust"] + p["Braintrust"],
                       "cost": totals["cost"] + cost, "minutes": totals["minutes"] + mins})
        rows.append(f"| {s} | {n} | {p['Arize AX']} | {p['Braintrust']} | {', '.join(fails) or '-'} | ${cost:.2f} |")
    out = HERE / "results" / f"experiment{args.experiment}_summary.md"
    out.write_text("\n".join([f"# Experiment {args.experiment} - agent model {models.agent_model_name()}, judge {models.JUDGE_MODEL}", "",
                              f"Cases graded: {totals['cases']}. Passed: Arize AX {totals['Arize AX']}, Braintrust {totals['Braintrust']}. "
                              f"Agent time {totals['minutes']:.0f} min, estimated agent cost ${totals['cost']:.2f}.", "",
                              "| Set | Cases | Arize AX pass | Braintrust pass | Gates that FAIL (Arize AX) | Agent cost |", "|---|---|---|---|---|---|"]
                             + rows) + "\n", encoding="utf-8")
    print(f"-> {out.relative_to(HERE)}")


if not args.summary:
    print(f"Experiment {args.experiment}: {len(sets)} set(s), model {'none (dry run)' if args.dry else models.agent_model_name()}"
          + (f", up to {args.jobs} sets at once" if args.jobs > 1 else ""))
    todo = []
    for s in sets:
        if not args.redo and not args.dry and (folder(s) / "summary.md").exists():
            print(f"  {s} already finished (results in {folder(s).relative_to(HERE)}) - skipped")
            continue
        todo.append(s)

    has_graders = not args.dry and not (args.skip_arize and args.skip_braintrust)
    if args.skip_agents and has_graders:
        missing = [s for s in todo if not (folder(s) / "agent_runs.jsonl").is_file()
                   or not (folder(s) / "agent_runs.jsonl").stat().st_size]
        if missing:
            print(f"\nCannot skip agents: missing saved answers for {', '.join(missing)}. "
                  "Run without --skip-agents first.")
            sys.exit(1)

    stop_event = Event()
    steps = steps_for_set()
    if args.jobs == 1:
        for s in todo:
            if not run_steps(s, steps, stop_event):
                sys.exit(1)
    elif todo:
        # step 1 may clone or check out the shared vendor repository, so do setup before workers start.
        for s in todo:
            if not run_steps(s, steps[:1], stop_event):
                sys.exit(1)

        failed = False
        with ThreadPoolExecutor(max_workers=args.jobs) as executor:
            futures = {executor.submit(run_steps, s, steps[1:], stop_event): s for s in todo}
            for future in as_completed(futures):
                if future.cancelled():
                    continue
                s = futures[future]
                try:
                    ok = future.result()
                except Exception as exc:
                    stop_event.set()
                    print(f"\nWorker failed for {s}: {exc}")
                    ok = False
                if not ok:
                    failed = True
                    stop_event.set()
                    for pending in futures:
                        pending.cancel()
        if failed:
            sys.exit(1)
if not args.dry:
    summary()
