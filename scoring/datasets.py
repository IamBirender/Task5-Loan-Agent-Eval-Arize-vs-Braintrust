"""The dataset rows Arize and Braintrust store. Only case fields, no run-time metrics.

grading_seconds belongs on the experiment (task output / span metrics), not on the dataset.
"""
import json

PROJECT = "loan-agents"
ARIZE_COLUMNS = (
    "case_id",
    "quality_gate",
    "method",
    "input",
    "expected",
    "guidelines",
    "expected_tools",
)
_META = ("quality_gate", "method", "guidelines", "expected_tools")


def arize_example(case: dict) -> dict:
    return {
        "case_id": case["id"],
        "quality_gate": case["gate"],
        "method": case["method"],
        "input": case["input"],
        "expected": case["expected"],
        "guidelines": json.dumps(case["guidelines"]),
        "expected_tools": json.dumps(case["expected_tools"]),
    }


def braintrust_record(case: dict) -> dict:
    return {
        "id": case["id"],
        "input": {"case_id": case["id"], "question": case["input"]},
        "expected": case["expected"],
        "metadata": {
            "quality_gate": case["gate"],
            "method": case["method"],
            "guidelines": case["guidelines"],
            "expected_tools": case["expected_tools"],
        },
    }


def braintrust_eval_row(record: dict) -> dict | None:
    """Drop init_dataset bookkeeping (origin, tags, created, _xact_id, output) before Eval."""
    inp = record.get("input") if isinstance(record, dict) else None
    if not isinstance(inp, dict):
        return None
    cid = inp.get("case_id")
    if not cid:
        return None
    meta = record.get("metadata") if isinstance(record.get("metadata"), dict) else {}
    question = inp.get("question") or inp.get("input") or ""
    return {
        "id": cid,
        "input": {"case_id": cid, "question": question},
        "expected": record.get("expected"),
        "metadata": {key: meta.get(key) for key in _META},
    }


def ensure_arize(client, space: str, name: str, cases: list[dict]) -> None:
    try:
        found = client.datasets.list(name=name, space=space)
        names = [getattr(item, "name", None) for item in (getattr(found, "datasets", None) or [])]
        if name in names:
            print(f"using existing Arize dataset {name}")
            return
    except Exception as e:
        print(f"could not list Arize datasets ({type(e).__name__}: {e})")
    try:
        client.datasets.create(name=name, space=space, examples=[arize_example(case) for case in cases])
        print(f"created Arize dataset {name} ({len(cases)} cases)")
    except Exception as e:
        text = f"{type(e).__name__}: {e}".lower()
        if "exist" in text or "duplicate" in text or "409" in text or "already" in text:
            print(f"using existing Arize dataset {name}")
            return
        raise


def ensure_braintrust(name: str, cases: list[dict]):
    import braintrust

    braintrust.login()
    dataset = braintrust.init_dataset(project=PROJECT, name=name, use_output=False)
    for case in cases:
        row = braintrust_record(case)
        dataset.insert(id=row["id"], input=row["input"], expected=row["expected"], metadata=row["metadata"])
    dataset.flush()
    print(f"Braintrust dataset {name}: {len(cases)} cases")
    return dataset
