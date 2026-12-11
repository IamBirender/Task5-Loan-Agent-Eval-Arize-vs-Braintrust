"""Grade saved answers against a dataset that already exists on Arize or Braintrust.

Creates the dataset if it is missing, with case fields only (no grading_seconds, tags, or init_dataset
bookkeeping). The local case (by case_id) is what the local judge and policy check see, because the
platform rows do not carry forbidden values or limits. When the local jsonl is empty, answers are
reused from the latest Braintrust experiment for this case set.
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

os.environ.setdefault("GRPC_DNS_RESOLVER", "native")
import braintrust
from arize import ArizeClient
from arize.annotation_configs.types import OptimizationDirection
from arize.experiments.evaluators.types import EvaluationResult
from arize.tasks.types import SpanEvaluatorInput, TaskEvaluatorInput, TaskType
from braintrust import Score

from loan_agents import data, models
from scoring import cases, datasets, runs
from scoring.arize_source import EVALUATORS

PROJECT = "loan-agents"
NOT_RUN = {
    "tool_check": None,
    "facts_check": None,
    "policy_check": None,
    "ai_judge": {"score": None, "reason": "not run in step 3"},
    "verdict": "NOT RUN",
}


def _flatten_example(ex) -> dict:
    if isinstance(ex, dict):
        row = dict(ex)
    elif hasattr(ex, "model_dump"):
        row = ex.model_dump()
    else:
        row = {key: getattr(ex, key) for key in ("id", "example_id", "case_id") if hasattr(ex, key)}
    extra = row.pop("additional_properties", None)
    if not isinstance(extra, dict):
        extra = getattr(ex, "additional_properties", None)
    if isinstance(extra, dict):
        row = {**extra, **row}
    return row


def _example_rows(listed):
    examples = listed.get("examples") if isinstance(listed, dict) else getattr(listed, "examples", None)
    if hasattr(examples, "to_dict"):
        return examples.to_dict(orient="records")
    return [_flatten_example(ex) for ex in examples or []]


def _arize_case_ids(client, space: str, dataset: str):
    try:
        listed = client.datasets.list_examples(dataset=dataset, space=space, all=True)
    except Exception as e:
        print(f"could not read Arize example ids ({type(e).__name__}: {e})")
        return None
    return {row.get("case_id") for row in _example_rows(listed) if row.get("case_id")}


def _braintrust_dataset(name: str, cases_list: list[dict]):
    braintrust.login()
    try:
        found = braintrust._internal_get_global_state().api_client().datasets.get_dataset(
            dataset_name=name, project_name=PROJECT,
        )
    except Exception:
        found = {}
    objects = found.get("objects") if isinstance(found, dict) else getattr(found, "objects", None)
    if not objects:
        return datasets.ensure_braintrust(name, cases_list)
    dataset_id = objects[0]["id"] if isinstance(objects[0], dict) else objects[0].id
    return braintrust.init_dataset(project=PROJECT, name=name, dataset_id=dataset_id, use_output=False)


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


def _bt_get(path: str) -> dict:
    key = os.environ.get("BRAINTRUST_API_KEY") or ""
    if not key:
        return {}
    request = urllib.request.Request(
        "https://api.braintrust.dev" + path,
        headers={"Authorization": "Bearer " + key, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read().decode("utf-8") or "{}")
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError):
        return {}


def _run_from_output(cid: str, output: dict) -> dict:
    calls = output.get("tool_calls")
    if not isinstance(calls, list):
        calls = [{"tool": name} for name in output.get("tools_used") or [] if isinstance(name, str)]
    return {
        "id": cid,
        "answer": output.get("answer") or "",
        "tool_calls": calls,
        "error": output.get("error") or "",
        "seconds": output.get("seconds"),
        "tokens": output.get("tokens"),
        "input_tokens": output.get("input_tokens"),
        "output_tokens": output.get("output_tokens"),
        "est_cost_usd": output.get("est_cost_usd"),
        "tables_intact": output.get("tables_intact", True),
        "model": output.get("model"),
    }


def _experiment_task_runs(experiment_id: str) -> dict:
    saved = {}
    cursor = None
    for _ in range(40):
        path = f"/v1/experiment/{experiment_id}/fetch?limit=200"
        if cursor:
            path += "&cursor=" + urllib.parse.quote(cursor)
        payload = _bt_get(path)
        events = payload.get("events") or []
        if not events:
            break
        for event in events:
            attrs = event.get("span_attributes") or {}
            if attrs.get("type") != "task":
                continue
            output = event.get("output") if isinstance(event.get("output"), dict) else {}
            if not output.get("answer"):
                continue
            inp = event.get("input") if isinstance(event.get("input"), dict) else {}
            cid = inp.get("case_id")
            if not cid and isinstance(inp.get("input"), dict):
                cid = inp["input"].get("case_id")
            if cid:
                saved[cid] = _run_from_output(cid, output)
        cursor = payload.get("cursor")
        if not cursor:
            break
    return saved


def _pull_braintrust_answers(dataset: str) -> dict:
    listed = _bt_get("/v1/experiment?project_name=loan-agents&limit=50")
    marker = data.CASE_SET or dataset
    for item in listed.get("objects") or []:
        name = item.get("name") or ""
        if marker not in name:
            continue
        experiment_id = item.get("id")
        if not experiment_id:
            continue
        pulled = _experiment_task_runs(experiment_id)
        if pulled:
            print(f"reusing {len(pulled)} answers from Braintrust experiment {name}")
            return pulled
    return {}


def _saved_runs(dataset: str) -> dict:
    saved = runs.load()
    if saved:
        return saved
    pulled = _pull_braintrust_answers(dataset)
    if not pulled:
        raise SystemExit(
            f"No saved answers at {runs.runs_file()}. "
            "Run step3_run_agents.py first for this provider and case set."
        )
    path = runs.runs_file()
    with path.open("w", encoding="utf-8") as handle:
        for row in pulled.values():
            handle.write(json.dumps(row) + "\n")
    print(f"wrote {path.relative_to(data.HERE)}")
    return pulled


def run(dataset: str, arize: bool, braintrust_on: bool, hosted: bool) -> None:
    all_cases = {c["id"]: c for c in cases.load()}
    saved = _saved_runs(dataset)
    if arize:
        grades, grade_one = _grader(all_cases, saved)
        _run_arize(dataset, grade_one, grades, all_cases, saved, hosted)
    if braintrust_on:
        grades, grade_one = _grader(all_cases, saved)
        _run_braintrust(dataset, grade_one, grades, all_cases, saved, hosted)


def _run_arize(dataset, grade_one, grades, all_cases, saved, hosted: bool) -> None:
    space = os.environ["ARIZE_SPACE_ID"]
    client = ArizeClient(api_key=os.environ["ARIZE_API_KEY"])
    datasets.ensure_arize(client, space, dataset, list(all_cases.values()))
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
        row = _flatten_example(dataset_row)
        cid = row.get("case_id")
        run = saved.get(cid, {"answer": "", "tool_calls": [], "error": "not run in step 3"})
        graded = {} if hosted else grade_one(cid)
        payload = {
            "answer": run.get("answer", ""),
            "tools_used": [c["tool"] for c in run.get("tool_calls") or []],
            "tool_calls": run.get("tool_calls") or [],
            "error": run.get("error", ""),
            "seconds": run.get("seconds"),
            "tokens": run.get("tokens"),
            "est_cost_usd": run.get("est_cost_usd"),
            "metadata": {
                "quality_gate": row.get("quality_gate"),
                "method": row.get("method"),
                "guidelines": row.get("guidelines"),
                "expected_tools": row.get("expected_tools"),
                "expected": row.get("expected"),
            },
        }
        if not hosted:
            payload["grading_seconds"] = graded.get("grading_seconds")
        return payload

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

    judge_key = _judge_key()
    judge_name = f"loan_ai_judge_{judge_key}"
    started = time.time()
    if hosted:
        print(f"Arize is grading with uploaded evaluators and {judge_name}")
        evaluators = None
    else:
        for cid in matched:
            grade_one(cid)
        evaluators = [tool_check, facts_check, policy_check, ai_judge, verdict]
    experiment_name = (
        f"{models.AGENT_VERSION}{'-' + data.CASE_SET if data.CASE_SET else ''}-{models.PROVIDER}"
        f"-{time.strftime('%Y%m%d-%H%M')}{'-platform' if hosted else ''}"
    )
    try:
        experiment, _ = client.experiments.run(
            name=experiment_name,
            dataset=dataset,
            space=space,
            task=task,
            evaluators=evaluators,
            concurrency=1,
        )
    except Exception as e:
        raise SystemExit(f"Arize experiments.run failed ({type(e).__name__}: {e})") from e
    hosted_runs = []
    if hosted:
        hosted_runs = _arize_hosted(client, space, dataset, experiment, judge_name)
        _arize_write_grading_seconds(
            client, space, dataset, getattr(experiment, "id", None) or experiment, hosted_runs
        )
    seconds = round(time.time() - started, 1)
    table = [] if hosted else runs.gate_table(grades, list(all_cases.values()))
    _print_table(table)
    _write("arize_hosted_scores.json" if hosted else "arize_scores.json", {
        "platform": "Arize AX",
        "graded_by": "platform" if hosted else "local",
        "model": models.agent_model_name(),
        "judge": judge_name if hosted else models.JUDGE_MODEL,
        "experiment": str(getattr(experiment, "id", experiment)),
        "dataset": dataset,
        "grading_seconds": seconds,
        "hosted_runs": hosted_runs,
        "gates": table,
        "cases": {} if hosted else grades,
    })
    print(f"graded in Arize in {seconds}s")


def _arize_evaluator_id(client, space: str, name: str) -> str:
    try:
        found = client.evaluators.get(evaluator=name, space=space)
    except Exception as e:
        raise SystemExit(
            f"Arize evaluator {name!r} was not found. Run python upload_scorers.py upload --arize first "
            f"({type(e).__name__}: {e})."
        ) from e
    evaluator_id = getattr(found, "id", None)
    if not evaluator_id:
        raise SystemExit(f"Arize evaluator {name!r} has no id. Run python upload_scorers.py upload --arize first.")
    return evaluator_id


def _arize_hosted(client, space: str, dataset: str, experiment, judge_name: str) -> list[dict]:
    experiment_id = getattr(experiment, "id", None)
    if not experiment_id:
        raise SystemExit("Arize did not return an experiment id, so the uploaded evaluators cannot run.")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    code_maps = {
        "output": "output",
        "expected": "expected",
        "metadata": "output",
    }
    judge_maps = {
        "case_id": "case_id",
        "quality_gate": "quality_gate",
        "input": "input",
        "expected": "expected",
        "guidelines": "guidelines",
        "expected_tools": "expected_tools",
        "output": "output",
    }
    jobs = [
        (
            TaskType.CODE_EVALUATION,
            f"loan-code-{stamp}",
            [
                TaskEvaluatorInput(SpanEvaluatorInput(
                    evaluator_id=_arize_evaluator_id(client, space, name), column_mappings=code_maps,
                ))
                for name, *_ in EVALUATORS
            ],
        ),
        (
            TaskType.TEMPLATE_EVALUATION,
            f"loan-judge-{stamp}",
            [TaskEvaluatorInput(SpanEvaluatorInput(
                evaluator_id=_arize_evaluator_id(client, space, judge_name), column_mappings=judge_maps,
            ))],
        ),
    ]
    runs_out = []
    for task_type, name, evaluators in jobs:
        started = time.perf_counter()
        task = client.tasks.create_evaluation_task(
            name=name,
            task_type=task_type,
            evaluators=evaluators,
            dataset=dataset,
            space=space,
            experiment_ids=[experiment_id],
        )
        task_id = getattr(task, "id", None) or name
        run = client.tasks.trigger_run(task=task_id, space=space, experiment_ids=[experiment_id], override_evaluations=True)
        finished = client.tasks.wait_for_run(run_id=run.id, timeout=3600)
        elapsed = round(time.perf_counter() - started, 3)
        status = str(getattr(finished, "status", ""))
        reason = getattr(finished, "failure_reason", None)
        print(
            f"Arize hosted {name} {status} in {elapsed}s "
            f"ok={getattr(finished, 'num_successes', None)} "
            f"err={getattr(finished, 'num_errors', None)} "
            f"skip={getattr(finished, 'num_skipped', None)}"
            + (f" reason={reason}" if reason else "")
        )
        if "FAIL" in status.upper():
            raise SystemExit(f"Arize hosted evaluator task {name} failed ({status}). {reason or ''}".strip())
        runs_out.append({
            "task": name,
            "task_id": task_id,
            "run_id": getattr(finished, "id", None),
            "status": status,
            "type": str(task_type),
            "grading_seconds": elapsed,
        })
    return runs_out


def _arize_run_seconds(run) -> float | None:
    row = _flatten_example(run)
    output = row.get("output")
    if isinstance(output, str):
        try:
            output = json.loads(output)
        except (TypeError, ValueError):
            output = None
    secs = runs.grading_seconds_of(output)
    if secs is not None:
        return secs
    total = 0.0
    found = False
    for key, value in row.items():
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            continue
        name = str(key).lower()
        if name in {"latency", "token_count", "total_cost"}:
            continue
        if "grading_seconds" in name:
            return float(value)
        if name.startswith("eval.") and (
            name.endswith(".latency") or "latency_ms" in name or name.endswith(".duration")
        ):
            found = True
            number = float(value)
            total += number / 1000.0 if number > 50 else number
    if found:
        return round(total, 3)
    return None


def _ensure_arize_grading_seconds_config(client, space: str) -> bool:
    try:
        found = client.annotation_configs.list(name="grading_seconds", space=space, limit=50)
        for cfg in getattr(found, "annotation_configs", None) or []:
            if getattr(cfg, "name", None) == "grading_seconds":
                return True
    except Exception as e:
        print(f"could not list Arize annotation configs ({type(e).__name__}: {e})")
    try:
        client.annotation_configs.create_continuous(
            name="grading_seconds",
            space=space,
            minimum_score=0,
            maximum_score=10000,
            optimization_direction=OptimizationDirection.MINIMIZE,
        )
        print("created Arize annotation config grading_seconds")
        return True
    except Exception as e:
        print(f"could not create Arize annotation config grading_seconds ({type(e).__name__}: {e})")
        return False


def _arize_experiment_runs(listed) -> list:
    raw = listed.get("experiment_runs") if isinstance(listed, dict) else getattr(listed, "experiment_runs", None)
    if raw is None:
        return []
    if hasattr(raw, "to_dict"):
        return raw.to_dict(orient="records")
    return list(raw)


def _arize_write_grading_seconds(client, space: str, dataset: str, experiment, hosted_runs: list[dict]) -> None:
    """Write per-row grading_seconds onto the experiment after hosted CODE+TEMPLATE evals finish."""
    if not _ensure_arize_grading_seconds_config(client, space):
        print("Arize experiment grading_seconds was not written (annotation config grading_seconds is missing).")
        return
    try:
        listed = client.experiments.list_runs(experiment=experiment, dataset=dataset, space=space, all=True)
        runs_listed = _arize_experiment_runs(listed)
    except Exception:
        runs_listed = []
        cursor = None
        try:
            for _ in range(40):
                listed = client.experiments.list_runs(
                    experiment=experiment, dataset=dataset, space=space, limit=500, cursor=cursor,
                )
                runs_listed.extend(_arize_experiment_runs(listed))
                pagination = getattr(listed, "pagination", None)
                cursor = getattr(pagination, "next_cursor", None) if pagination is not None else None
                if not cursor:
                    break
        except Exception as e:
            print(f"could not list Arize experiment runs ({type(e).__name__}: {e})")
            return
    n = len(runs_listed)
    fallback = None
    total = sum(job.get("grading_seconds") or 0 for job in hosted_runs)
    if n and total > 0:
        fallback = round(total / n, 3)
    annotations = []
    used_fallback = 0
    for run in runs_listed:
        run_id = getattr(run, "id", None)
        if not run_id:
            row = _flatten_example(run)
            run_id = row.get("id")
        if not run_id:
            continue
        secs = _arize_run_seconds(run)
        if secs is None:
            secs = fallback
            used_fallback += 1
        if secs is None:
            continue
        annotations.append({"record_id": run_id, "values": [{"name": "grading_seconds", "score": secs}]})
    if not annotations:
        print("Arize experiment grading_seconds was not written (no run ids).")
        return
    try:
        client.experiments.annotate_runs(experiment=experiment, dataset=dataset, space=space, annotations=annotations)
    except Exception as e:
        print(f"could not write Arize grading_seconds onto the experiment ({type(e).__name__}: {e})")
        return
    if used_fallback:
        print(
            f"wrote grading_seconds on {len(annotations)} Arize experiment rows "
            f"({used_fallback} used hosted batch time {total}s / {n} cases = {fallback}s)"
        )
    else:
        print(f"wrote grading_seconds on {len(annotations)} Arize experiment rows")


def _judge_key() -> str:
    """The sol/luna/terra key for the judge model this process is using."""
    return models.gpt6_judge_key() or "luna"


def _hosted_cases(result) -> dict:
    """Scores returned by the platform scorers, one dict per case."""
    cases_out = {}
    for row in getattr(result, "results", None) or []:
        inp = getattr(row, "input", None)
        cid = inp.get("case_id") if isinstance(inp, dict) else None
        scores = getattr(row, "scores", None) or {}
        output = getattr(row, "output", None)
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
        grading = None
        if isinstance(output, dict):
            grading = output.get("grading_seconds")
        if grading is None and isinstance(inp, dict):
            grading = inp.get("grading_seconds")
        cases_out[cid] = {
            "tool_check": {"score": scores.get("tool_check")},
            "facts_check": {"score": scores.get("facts_check")},
            "policy_check": {"score": scores.get("policy_check")},
            "ai_judge": {"score": judge_score, "reason": "platform judge"},
            "verdict": verdict,
            "grading_seconds": grading,
            "scores": dict(scores),
        }
    return cases_out


def _hosted_score(name: str, payload):
    if payload is None:
        return None
    if isinstance(payload, Score):
        return payload
    if isinstance(payload, (int, float)):
        return Score(name=name, score=float(payload))
    if isinstance(payload, dict):
        score = payload.get("score")
        if score is None:
            return None
        return Score(name=payload.get("name") or name, score=score, metadata=payload.get("metadata") or {})
    return None


def _run_braintrust(dataset_name, grade_one, grades, all_cases, saved, hosted: bool) -> None:
    if not os.getenv("BRAINTRUST_API_KEY"):
        raise SystemExit("Add BRAINTRUST_API_KEY to .env.")
    dataset = _braintrust_dataset(dataset_name, list(all_cases.values()))
    rows = []
    for record in dataset:
        row = datasets.braintrust_eval_row(record if isinstance(record, dict) else {})
        if row and row["input"]["case_id"] in saved and row["input"]["case_id"] in all_cases:
            rows.append(row)
    if not rows:
        raise SystemExit("No rows in that Braintrust dataset have a case_id that was saved in step 3.")
    print(f"Braintrust dataset {dataset_name}: grading {len(rows)} saved cases")
    by_id = {row["input"]["case_id"]: row for row in rows}
    hosted_results: dict = {}
    judge_key = _judge_key()
    hosted_slugs = {
        "tool_check": "tool-check",
        "facts_check": "facts-check",
        "policy_check": "policy-check",
        "ai_judge": f"ai-judge-{judge_key}",
        "verdict": "verdict",
    }
    hosted_fns = {name: braintrust.init_function(PROJECT, slug) for name, slug in hosted_slugs.items()} if hosted else {}

    def task(inp, hooks=None):
        cid = inp["case_id"]
        run = saved.get(cid, {"answer": "", "tool_calls": [], "error": "not run in step 3"})
        output = {
            "answer": run.get("answer", ""),
            "tools_used": [c["tool"] for c in run.get("tool_calls") or []],
            "tool_calls": run.get("tool_calls") or [],
            "error": run.get("error", ""),
            "seconds": run.get("seconds"),
            "tokens": run.get("tokens"),
            "est_cost_usd": run.get("est_cost_usd"),
            "tables_intact": run.get("tables_intact", True),
        }
        if hosted:
            record = by_id[cid]
            started = time.perf_counter()
            hosted_results[cid] = {
                name: fn(input=inp, output=output, expected=record.get("expected"), metadata=record.get("metadata"))
                for name, fn in hosted_fns.items()
            }
            secs = round(time.perf_counter() - started, 3)
        else:
            secs = grade_one(cid).get("grading_seconds")
        output["grading_seconds"] = secs
        sent_input = {"case_id": cid, "question": inp.get("question"), "grading_seconds": secs}
        if hooks is not None and getattr(hooks, "span", None) is not None:
            try:
                metrics = {"grading_seconds": secs}
                if run.get("tokens") is not None:
                    metrics.update({
                        "prompt_tokens": run["input_tokens"],
                        "completion_tokens": run["output_tokens"],
                        "tokens": run["tokens"],
                        "agent_seconds": run["seconds"],
                    })
                hooks.span.log(
                    input=sent_input,
                    output=output,
                    metrics=metrics,
                    metadata={"est_cost_usd": run.get("est_cost_usd"), "model": run.get("model"), "grading_seconds": secs},
                )
            except Exception:
                pass
        return output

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

    def from_hosted(name):
        def inner(input, output, expected, **_):
            return _hosted_score(name, (hosted_results.get(input["case_id"]) or {}).get(name))
        inner.__name__ = name
        return inner

    judge_model = f"braintrust/{models.PLATFORM_JUDGES[judge_key]}"
    if hosted:
        print(f"Braintrust is grading with its own scorers and {judge_model}")
        scores = [from_hosted("tool_check"), from_hosted("facts_check"), from_hosted("policy_check"),
                  from_hosted("ai_judge"), from_hosted("verdict")]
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
