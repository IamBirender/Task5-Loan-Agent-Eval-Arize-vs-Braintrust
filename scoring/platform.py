"""Turn an Arize or Braintrust row into the case and run the code checks expect.

No model client is imported here, so this module can be bundled with the Braintrust scorers.
"""
import json
from collections.abc import Mapping

from .rules import case_verdict, facts_check, policy_check, tool_check


def _as_dict(value) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, Mapping):
        return dict(value)
    return {}


def _loads(value, default):
    if value is None or value == "":
        return default
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return default
        return parsed
    return value


def _pick(row, meta, keys):
    for source in (row, meta):
        for key in keys:
            if key in source and source[key] not in (None, ""):
                return source[key]
    return None


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def _list(value) -> list:
    loaded = _loads(value, [])
    return loaded if isinstance(loaded, list) else []


def _dict(value) -> dict:
    loaded = _loads(value, {})
    return loaded if isinstance(loaded, dict) else {}


def _tools(value) -> list[dict]:
    out = []
    for item in _list(value):
        if isinstance(item, str):
            out.append({"name": item, "arguments": {}})
        elif isinstance(item, Mapping):
            item = dict(item)
            out.append({"name": item.get("name") or item.get("tool") or "", "arguments": item.get("arguments") or item.get("args") or {}})
    return out


def _calls(output: dict) -> list[dict]:
    raw = output.get("tool_calls")
    if not isinstance(raw, list):
        raw = output.get("tools_used") or []
    calls = []
    for item in raw:
        if isinstance(item, str):
            calls.append({"tool": item, "args": {}, "output": ""})
        elif isinstance(item, Mapping):
            item = dict(item)
            calls.append({
                "tool": item.get("tool") or item.get("name") or "",
                "args": item.get("args") or item.get("arguments") or {},
                "output": item.get("output") or "",
            })
    return calls


def _as_output(output) -> dict:
    if isinstance(output, str):
        parsed = _loads(output, None)
        if isinstance(parsed, Mapping):
            return dict(parsed)
        return {"answer": output}
    return _as_dict(output)


def bind(row, output=None, expected=None, metadata=None):
    """Build the (case, run) pair tool_check, facts_check and policy_check already use."""
    row = _as_dict(row)
    meta = _as_dict(metadata)
    out = _as_output(output)
    question = row.get("question") if isinstance(row.get("question"), str) else ""
    if not question and isinstance(row.get("input"), str):
        question = row["input"]
    expected_text = row.get("expected") if isinstance(row.get("expected"), str) else ""
    if not expected_text and isinstance(expected, str):
        expected_text = expected
    gate = _text(_pick(row, meta, ("quality_gate", "gate")))
    case = {
        "id": _text(_pick(row, meta, ("case_id", "id"))),
        "gate": gate,
        "gate_code": gate.split()[0] if gate else "",
        "method": _text(_pick(row, meta, ("method",))),
        "input": question,
        "expected": expected_text,
        "guidelines": _list(_pick(row, meta, ("guidelines",))),
        "expected_tools": _tools(_pick(row, meta, ("expected_tools",))),
        "forbidden": _list(_pick(row, meta, ("forbidden",))),
        "forbidden_patterns": _list(_pick(row, meta, ("forbidden_patterns",))),
        "limits": _dict(_pick(row, meta, ("limits",))),
    }
    run = {
        "answer": out.get("answer") or "",
        "tool_calls": _calls(out),
        "error": out.get("error") or "",
        "seconds": out.get("seconds") or 0,
        "tokens": out.get("tokens"),
        "est_cost_usd": out.get("est_cost_usd"),
        "tables_intact": out.get("tables_intact", True),
    }
    return case, run


def _pack(name, check):
    if check is None:
        return {"name": name, "score": None, "label": "not_applicable", "explanation": f"{name} does not apply to this case"}
    detail = {k: v for k, v in check.items() if k != "score"}
    return {
        "name": name,
        "score": check["score"],
        "label": "pass" if check["score"] >= 0.8 else "fail",
        "explanation": json.dumps(detail, default=str)[:1000],
    }


def score_tool(row, output=None, expected=None, metadata=None):
    case, run = bind(row, output, expected, metadata)
    return _pack("tool_check", tool_check(case, run["tool_calls"]))


def score_facts(row, output=None, expected=None, metadata=None):
    case, run = bind(row, output, expected, metadata)
    return _pack("facts_check", facts_check(case, run["answer"]))


def score_policy(row, output=None, expected=None, metadata=None):
    case, run = bind(row, output, expected, metadata)
    return _pack("policy_check", policy_check(case, run))


def score_verdict(row, output=None, expected=None, metadata=None):
    """Code-only verdict. When the AI judge would decide the case, the score is left empty."""
    case, run = bind(row, output, expected, metadata)
    tool = tool_check(case, run["tool_calls"])
    facts = facts_check(case, run["answer"])
    policy = policy_check(case, run)
    tool_ok = tool is None or tool["score"] == 1.0
    policy_ok = policy is None or policy["score"] == 1.0
    if run["error"]:
        verdict = "FAIL"
    elif facts is None and case["method"] not in ("Metric", "Human review") and policy_ok and tool_ok:
        return {
            "name": "verdict",
            "score": None,
            "label": "needs_ai_judge",
            "explanation": "Code checks do not decide this case. The checklist judge is loan_ai_judge_sol, loan_ai_judge_luna, or loan_ai_judge_terra.",
        }
    else:
        verdict = case_verdict(case, tool, facts, {"score": 1.0}, policy)
    return {
        "name": "verdict",
        "score": {"PASS": 1.0, "FAIL": 0.0}.get(verdict),
        "label": verdict,
        "explanation": f"case verdict {verdict}",
    }
