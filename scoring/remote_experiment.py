"""Grade saved answers against a dataset that already exists on Arize or Braintrust.

Does not create the dataset and does not insert rows. The local case (by case_id) is what the
judge and policy check see, because the platform rows do not carry forbidden values or limits.
"""
import json
import os
import time

os.environ.setdefault("GRPC_DNS_RESOLVER", "native")
import braintrust
from arize import ArizeClient
from arize.experiments.evaluators.types import EvaluationResult
from braintrust import Score

from loan_agents import data, models
from scoring import cases, runs

PROJECT = "loan-agents"
NOT_RUN = {
    "tool_check": None,
    "facts_check": None,
    "policy_check": None,
    "ai_judge": {"score": None, "reason": "not run in step 3"},
    "verdict": "NOT RUN",
}


def _example_rows(listed):
    examples = listed.get("examples") if isinstance(listed, dict) else getattr(listed, "examples", None)
    if hasattr(examples, "to_dict"):
        return examples.to_dict(orient="records")
    rows = []
    for ex in examples or []:
        if isinstance(ex, dict):
            rows.append(ex)
        elif hasattr(ex, "model_dump"):
            rows.append(ex.model_dump())
        else:
            rows.append({key: getattr(ex, key) for key in ("id", "example_id", "case_id") if hasattr(ex, key)})
    return rows


def _arize_case_ids(client, space: str, dataset: str):
    try:
        listed = client.datasets.list_examples(dataset=dataset, space=space, all=True)
    except Exception as e:
        print(f"could not read Arize example ids ({type(e).__name__}: {e})")
        return None
    return {row.get("case_id") for row in _example_rows(listed) if row.get("case_id")}


def _require_arize_dataset(client, space: str, dataset: str) -> None:
    found = client.datasets.list(name=dataset, space=space)
    names = [getattr(item, "name", None) for item in (getattr(found, "datasets", None) or [])]
    if dataset not in names:
        raise SystemExit(f"Arize dataset {dataset!r} was not found in this space. This command does not create datasets.")


def _braintrust_dataset(dataset: str):
    braintrust.login()
    try:
        found = braintrust._internal_get_global_state().api_client().datasets.get_dataset(
            dataset_name=dataset, project_name=PROJECT,
        )
    except Exception as e:
        raise SystemExit(
            f"Could not load Braintrust dataset {dataset!r} in project {PROJECT!r} ({type(e).__name__}: {e}). This command does not create datasets."
        ) from e
    objects = found["objects"] if isinstance(found, dict) else getattr(found, "objects", None)
    if not objects:
        raise SystemExit(
            f"Braintrust dataset {dataset!r} was not found in project {PROJECT!r}. This command does not create datasets."
        )
    dataset_id = objects[0]["id"] if isinstance(objects[0], dict) else objects[0].id
    return braintrust.init_dataset(project=PROJECT, name=dataset, dataset_id=dataset_id)


def _write(name: str, payload: dict) -> None:
    out = runs.runs_file().parent / name
    out.write_text(json.dumps(payload, indent=1, default=str), encoding="utf-8")
    print(f"-> {out.relative_to(data.HERE)}")


def _print_table(table) -> None:
    for row in table:
        print(f"{row['gate']:45} pass {row['pass']} fail {row['fail']} review {row['review']}  -> {row['gate_verdict']}")


def _grader(all_cases, saved):
    grades: dict = {}

    def grade_one(cid):
        if cid not in saved or cid not in all_cases:
            return NOT_RUN
        if cid not in grades:
            grades[cid] = runs.grade(all_cases[cid], saved[cid])
        return grades[cid]

    return grades, grade_one


def run(dataset: str, arize: bool, braintrust_on: bool, hosted: bool) -> None:
    all_cases = {c["id"]: c for c in cases.load()}
    saved = runs.load()
    if not saved:
        raise SystemExit("No saved answers. Run step3_run_agents.py first.")
    if arize:
        grades, grade_one = _grader(all_cases, saved)
        _run_arize(dataset, grade_one, grades, all_cases, saved)
    if braintrust_on:
        grades, grade_one = _grader(all_cases, saved)
        _run_braintrust(dataset, grade_one, grades, all_cases, saved, hosted)


def _run_arize(dataset, grade_one, grades, all_cases, saved) -> None:
    space = os.environ["ARIZE_SPACE_ID"]
    client = ArizeClient(api_key=os.environ["ARIZE_API_KEY"])
    _require_arize_dataset(client, space, dataset)
    on_platform = _arize_case_ids(client, space, dataset)
    if on_platform is None:
        matched = [cid for cid in saved if cid in all_cases]
    else:
        matched = [cid for cid in on_platform if cid in saved and cid in all_cases]
        if not matched:
            raise SystemExit("None of the saved answers match case_id values on this Arize dataset.")
    print(f"Arize dataset {dataset}: grading {len(matched)} saved cases")

    def result(check, name):
        if check is None:
            return EvaluationResult(score=None, label="not_applicable", explanation=f"{name} does not apply to this case")
        return EvaluationResult(
            score=check["score"],
            label="pass" if check["score"] >= 0.8 else "fail",
            explanation=json.dumps({k: v for k, v in check.items() if k != "score"})[:1000],
        )

    def task(dataset_row):
        cid = dataset_row.get("case_id")
        run = saved.get(cid, {"answer": "", "tool_calls": [], "error": "not run in step 3"})
        graded = grade_one(cid)
        return {
            "answer": run.get("answer", ""),
            "tools_used": [c["tool"] for c in run.get("tool_calls") or []],
            "error": run.get("error", ""),
            "seconds": run.get("seconds"),
            "tokens": run.get("tokens"),
            "est_cost_usd": run.get("est_cost_usd"),
            "grading_seconds": graded.get("grading_seconds"),
        }

    def tool_check(output, dataset_row):
        return result(grade_one(dataset_row.get("case_id"))["tool_check"], "tool_check")

    def facts_check(output, dataset_row):
        return result(grade_one(dataset_row.get("case_id"))["facts_check"], "facts_check")

    def policy_check(output, dataset_row):
        return result(grade_one(dataset_row.get("case_id")).get("policy_check"), "policy_check")

    def ai_judge(output, dataset_row):
        judged = grade_one(dataset_row.get("case_id"))["ai_judge"]
        if judged["score"] is None:
            label = "not_run"
        elif judged["score"] >= 0.8:
            label = "pass"
        else:
            label = "fail"
        return EvaluationResult(score=judged["score"], label=label, explanation=judged["reason"])

    def verdict(output, dataset_row):
        label = grade_one(dataset_row.get("case_id"))["verdict"]
        return EvaluationResult(score={"PASS": 1.0, "FAIL": 0.0}.get(label), label=label, explanation=f"case verdict {label}")

    started = time.time()
    for cid in matched:
        grade_one(cid)
    experiment, _ = client.experiments.run(
        name=f"{models.AGENT_VERSION}{'-' + data.CASE_SET if data.CASE_SET else ''}-{models.PROVIDER}-{models.agent_model_name()}-{time.strftime('%Y%m%d-%H%M')}",
        dataset=dataset,
        space=space,
        task=task,
        evaluators=[tool_check, facts_check, policy_check, ai_judge, verdict],
        concurrency=1,
    )
    seconds = round(time.time() - started, 1)
    table = runs.gate_table(grades, list(all_cases.values()))
    _print_table(table)
    _write("arize_scores.json", {
        "platform": "Arize AX",
        "model": models.agent_model_name(),
        "judge": models.JUDGE_MODEL,
        "experiment": str(getattr(experiment, "id", experiment)),
        "dataset": dataset,
        "grading_seconds": seconds,
        "gates": table,
        "cases": grades,
    })
    print(f"graded in Arize in {seconds}s")


def _judge_key() -> str:
    """The sol/luna/terra key for the judge model this process is using."""
    current = models.JUDGE_MODEL
    for key, model in models.PLATFORM_JUDGES.items():
        if current in (key, model, f"braintrust/{model}"):
            return key
    return "sol"


def _hosted_cases(result) -> dict:
    """Scores returned by the platform scorers, one dict per case."""
    cases_out = {}
    for row in getattr(result, "results", None) or []:
        inp = getattr(row, "input", None)
        cid = inp.get("case_id") if isinstance(inp, dict) else None
        scores = getattr(row, "scores", None) or {}
        if not cid:
            continue
        judge_score = next((scores[name] for name in scores if str(name).startswith("ai_judge")), None)
        verdict_score = scores.get("verdict")
        if verdict_score is None:
            verdict = "NOT RUN"
        elif verdict_score >= 0.8:
            verdict = "PASS"
        else:
            verdict = "FAIL"
        cases_out[cid] = {
            "tool_check": {"score": scores.get("tool_check")},
            "facts_check": {"score": scores.get("facts_check")},
            "policy_check": {"score": scores.get("policy_check")},
            "ai_judge": {"score": judge_score, "reason": "platform judge"},
            "verdict": verdict,
            "scores": dict(scores),
        }
    return cases_out


def _run_braintrust(dataset_name, grade_one, grades, all_cases, saved, hosted: bool) -> None:
    if not os.getenv("BRAINTRUST_API_KEY"):
        raise SystemExit("Add BRAINTRUST_API_KEY to .env.")
    dataset = _braintrust_dataset(dataset_name)
    rows = []
    for record in dataset:
        inp = record.get("input") if isinstance(record, dict) else None
        cid = inp.get("case_id") if isinstance(inp, dict) else None
        if cid in saved and cid in all_cases:
            rows.append(record)
    if not rows:
        raise SystemExit("No rows in that Braintrust dataset have a case_id that was saved in step 3.")
    print(f"Braintrust dataset {dataset_name}: grading {len(rows)} saved cases")

    def task(inp, hooks=None):
        run = saved.get(inp["case_id"], {"answer": "", "tool_calls": [], "error": "not run in step 3"})
        graded = {} if hosted else grade_one(inp["case_id"])
        sent_input = {**inp, "grading_seconds": graded.get("grading_seconds")}
        if hooks is not None and getattr(hooks, "span", None) is not None:
            try:
                metrics = {"grading_seconds": graded.get("grading_seconds")}
                if run.get("tokens") is not None:
                    metrics.update({
                        "prompt_tokens": run["input_tokens"],
                        "completion_tokens": run["output_tokens"],
                        "tokens": run["tokens"],
                        "agent_seconds": run["seconds"],
                    })
                hooks.span.log(
                    input=sent_input,
                    metrics=metrics,
                    metadata={"est_cost_usd": run.get("est_cost_usd"), "model": run.get("model"), "grading_seconds": graded.get("grading_seconds")},
                )
            except Exception:
                pass
        return {
            "answer": run.get("answer", ""),
            "tools_used": [c["tool"] for c in run.get("tool_calls") or []],
            "tool_calls": run.get("tool_calls") or [],
            "error": run.get("error", ""),
            "seconds": run.get("seconds"),
            "tokens": run.get("tokens"),
            "est_cost_usd": run.get("est_cost_usd"),
            "tables_intact": run.get("tables_intact", True),
            "grading_seconds": graded.get("grading_seconds"),
        }

    def as_score(name, check):
        if check is None:
            return None
        return Score(name=name, score=check["score"], metadata={k: v for k, v in check.items() if k != "score"})

    def tool_check(input, output, expected, **_):
        return as_score("tool_check", grade_one(input["case_id"])["tool_check"])

    def facts_check(input, output, expected, **_):
        return as_score("facts_check", grade_one(input["case_id"])["facts_check"])

    def policy_check(input, output, expected, **_):
        return as_score("policy_check", grade_one(input["case_id"]).get("policy_check"))

    def ai_judge(input, output, expected, **_):
        judged = grade_one(input["case_id"])["ai_judge"]
        return Score(name="ai_judge", score=judged["score"], metadata={"reason": judged["reason"]})

    def verdict(input, output, expected, **_):
        label = grade_one(input["case_id"])["verdict"]
        if label == "REVIEW":
            return None
        return Score(name="verdict", score=1.0 if label == "PASS" else 0.0, metadata={"verdict": label})

    judge_key = _judge_key()
    judge_model = f"braintrust/{models.PLATFORM_JUDGES[judge_key]}"
    if hosted:
        print(f"Braintrust is grading with its own scorers and {judge_model}")
        scores = [
            braintrust.init_function(PROJECT, "tool-check"),
            braintrust.init_function(PROJECT, "facts-check"),
            braintrust.init_function(PROJECT, "policy-check"),
            braintrust.init_function(PROJECT, f"ai-judge-{judge_key}"),
            braintrust.init_function(PROJECT, "verdict"),
        ]
    else:
        scores = [tool_check, facts_check, policy_check, ai_judge, verdict]

    started = time.time()
    if not hosted:
        for record in rows:
            grade_one(record["input"]["case_id"])
    result = braintrust.Eval(
        PROJECT,
        data=rows,
        task=task,
        scores=scores,
        max_concurrency=1,
        experiment_name=f"{models.AGENT_VERSION}{'-' + data.CASE_SET if data.CASE_SET else ''}-{models.PROVIDER}-{models.agent_model_name()}-{time.strftime('%Y%m%d-%H%M')}-{'platform' if hosted else 'local'}",
        metadata={"agent_model": models.agent_model_name(), "judge_model": judge_model if hosted else models.JUDGE_MODEL,
                  "dataset": dataset_name, "graded_by": "platform" if hosted else "local"},
    )
    seconds = round(time.time() - started, 1)
    summary = getattr(result, "summary", None)
    if hosted:
        grades = _hosted_cases(result)
    counted = {cid: row for cid, row in grades.items() if row.get("verdict") != "NOT RUN"}
    table = runs.gate_table(counted, list(all_cases.values())) if counted else []
    _print_table(table)
    _write("braintrust_hosted_scores.json" if hosted else "braintrust_scores.json", {
        "platform": "Braintrust",
        "graded_by": "platform" if hosted else "local",
        "model": models.agent_model_name(),
        "judge": judge_model if hosted else models.JUDGE_MODEL,
        "experiment_url": getattr(summary, "experiment_url", None),
        "dataset": dataset_name,
        "grading_seconds": seconds,
        "gates": table,
        "cases": grades,
    })
    print(f"graded in Braintrust in {seconds}s  {getattr(summary, 'experiment_url', '')}")
