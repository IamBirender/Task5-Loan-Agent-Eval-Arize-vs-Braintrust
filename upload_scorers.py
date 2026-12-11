"""Upload the local scorers, or grade a dataset that is already on Arize or Braintrust.

  python upload_scorers.py export
  python upload_scorers.py upload [--arize] [--braintrust]
  python upload_scorers.py experiment --dataset NAME [--arize] [--braintrust] [--hosted] [--judge sol|luna|terra]

export   writes the Arize code evaluators and both judge prompts to scoring/export/.
         The Braintrust source is scoring/braintrust_scorers.py.
upload   sends loan_tool_check, loan_facts_check, loan_policy_check, loan_verdict, and the checklist judge.
         The judge is uploaded three times, on gpt-6-sol, gpt-6-luna, and gpt-6-terra.
         Arize custom code needs an Enterprise space. Map output, expected, and
         metadata. The Arize judge uses ARIZE_AI_INTEGRATION_ID, or the space
         default LLM integration if that id is unset.
         Braintrust runs `braintrust push` on scoring/braintrust_scorers.py.
experiment
         grades the saved step 3 answers against that dataset and leaves its rows as they are.
         Missing datasets are created with case fields only. Missing local answers are reused
         from the latest Braintrust experiment for that case set.
         The local case is loaded by case_id, so policy and the judge see forbidden values and limits.
         --judge sol, luna, or terra uses that GPT-6 model. Without --hosted the judge runs here
         (Bedrock Chat Completions when JUDGE_PROVIDER=bedrock, else the Braintrust gateway),
         with the same S0-S10 checklist the platform judge uses. --hosted runs the uploaded
         platform scorers: Braintrust ai-judge-luna (or sol/terra) and Arize loan_ai_judge_luna
         plus the four code checks. --hosted needs --judge.
         Local files are braintrust_scores.json / arize_scores.json.
         Hosted files are braintrust_hosted_scores.json / arize_hosted_scores.json.

With no platform flag, upload and experiment do both. A dataset named loan-agent-test-cases-set07
selects that case set for this process. loan-agent-test-cases-v1 or a numeric suffix uses the spreadsheet cases.
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from dotenv import load_dotenv

from scoring.arize_source import IMPORTS, write_export
from scoring.judge_text import JUDGES, arize_prompt, braintrust_prompt

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env", override=True)
load_dotenv(ROOT.parent / ".env")
EXPORT = ROOT / "scoring" / "export"
PREFIX = "loan-agent-test-cases-"


def _need(*names: str) -> None:
    missing = [name for name in names if not os.getenv(name)]
    if missing:
        raise SystemExit("Add " + ", ".join(missing) + " to .env in this folder, with no spaces around =.")


def _platforms(args) -> tuple[bool, bool]:
    if args.arize or args.braintrust:
        return args.arize, args.braintrust
    return True, True


def _pin_case_set(dataset: str) -> None:
    """Set CASE_SET before loan_agents.data is imported. load_dotenv will not override it."""
    if not dataset.startswith(PREFIX):
        return
    suffix = dataset[len(PREFIX):]
    if suffix == "v1" or suffix.isdigit():
        os.environ["CASE_SET"] = ""
        os.environ["ONLY_SENIOR_CASES"] = "1" if suffix in ("v1", "60") else "0"
        return
    os.environ["CASE_SET"] = suffix


def export() -> None:
    written = write_export(EXPORT)
    (EXPORT / "judge_prompt_braintrust.txt").write_text(braintrust_prompt(), encoding="utf-8")
    (EXPORT / "judge_prompt_arize.txt").write_text(arize_prompt(), encoding="utf-8")
    (EXPORT / "manifest.json").write_text(json.dumps({
        "arize_imports": "scoring/export/arize_imports.py",
        "arize": written,
        "arize_judges": [f"loan_ai_judge_{key} ({model})" for key, model in JUDGES.items()],
        "braintrust": "scoring/braintrust_scorers.py",
        "braintrust_judges": [f"ai-judge-{key} (braintrust/{model})" for key, model in JUDGES.items()],
    }, indent=1), encoding="utf-8")
    print(f"wrote {len(written)} Arize evaluators to {EXPORT.relative_to(ROOT)}")
    print(f"Arize imports ({len(IMPORTS.splitlines())} lines) -> scoring/export/arize_imports.py")
    print("Judge prompts -> scoring/export/judge_prompt_arize.txt and judge_prompt_braintrust.txt")
    print("Braintrust scorers -> scoring/braintrust_scorers.py")


def _push_braintrust() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "scoring.push_braintrust"],
        cwd=ROOT,
    )
    if completed.returncode != 0:
        raise SystemExit(completed.returncode)
    print("pushed Braintrust scorers tool-check, facts-check, policy-check, verdict, ai-judge-sol, ai-judge-luna, ai-judge-terra")


def upload(args) -> None:
    export()
    arize, braintrust_on = _platforms(args)
    if arize:
        _need("ARIZE_SPACE_ID", "ARIZE_API_KEY")
        from scoring.arize_publish import publish  # the Arize SDK is not needed for export

        publish()
    if braintrust_on:
        _need("BRAINTRUST_API_KEY")
        _push_braintrust()


def experiment(args) -> None:
    if args.hosted and not args.judge:
        raise SystemExit("Add --judge sol, luna, or terra with --hosted.")
    if args.judge:
        os.environ["JUDGE_MODEL"] = args.judge
        if os.getenv("JUDGE_PROVIDER", "").lower() not in ("bedrock", "braintrust"):
            os.environ["JUDGE_PROVIDER"] = "braintrust"
    _pin_case_set(args.dataset)
    arize, braintrust_on = _platforms(args)
    if arize:
        _need("ARIZE_SPACE_ID", "ARIZE_API_KEY")
    if braintrust_on:
        _need("BRAINTRUST_API_KEY")
    from scoring.remote_experiment import run  # after CASE_SET and the judge model are set; both are read at import

    run(args.dataset, arize, braintrust_on, args.hosted)


def main() -> None:
    parser = argparse.ArgumentParser(description="Upload local scorers, or grade a dataset already on Arize or Braintrust.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("export", help="write the Arize evaluator source to scoring/export/")
    up = sub.add_parser("upload", help="send the code scorers to Arize and Braintrust")
    up.add_argument("--arize", action="store_true")
    up.add_argument("--braintrust", action="store_true")
    ex = sub.add_parser("experiment", help="grade saved answers against a dataset that already exists")
    ex.add_argument("--dataset", required=True)
    ex.add_argument("--arize", action="store_true")
    ex.add_argument("--braintrust", action="store_true")
    ex.add_argument("--hosted", action="store_true", help="run the uploaded Arize/Braintrust scorers, not the local ones")
    ex.add_argument("--judge", choices=sorted(JUDGES), help="grade with this GPT-6 model (Bedrock locally, or the Braintrust gateway)")
    args = parser.parse_args()
    if args.command == "export":
        export()
    elif args.command == "upload":
        upload(args)
    elif args.command == "experiment":
        experiment(args)
    else:
        raise SystemExit(f"unknown command {args.command}")


if __name__ == "__main__":
    main()
