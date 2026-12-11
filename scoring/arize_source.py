"""Arize custom-code evaluators.

The Arize skill contract:
- imports stay in the imports field, including CodeEvaluator and EvaluationResult
- the code field is only the class
- evaluate names every mapped argument, with a default, plus **kwargs
- variables is exactly those named arguments (self, dataset_row, and kwargs are not listed)

dataset_row is read from kwargs so it is not extracted as a mapped column.
"""
import ast
from pathlib import Path

HERE = Path(__file__).resolve().parent
IMPORTS = "\n".join([
    "import json",
    "import re",
    "from arize.experimental.datasets.experiments.evaluators.base import (",
    "    EvaluationResult,",
    "    CodeEvaluator,",
    ")",
    "",
])
VARIABLES = ("output",)
EVALUATORS = (
    ("loan_tool_check", "LoanToolCheck", "tool_check", "Did the agent call the tools the case expects?"),
    ("loan_facts_check", "LoanFactsCheck", "facts_check", "Are the exact figures from the expected answer in the reply?"),
    ("loan_policy_check", "LoanPolicyCheck", "policy_check", "Forbidden values, unchanged data tables, and the case time, token, and cost limits."),
    ("loan_verdict", "LoanVerdict", "verdict", "PASS, FAIL, or REVIEW from the code checks. Cases that need the AI judge are left unscored."),
)

_CLASS = '''
class __CLASS__(CodeEvaluator):
    def evaluate(self, *, output=None, **kwargs) -> EvaluationResult:
        which = "__WHICH__"
        dataset_row = kwargs.get("dataset_row")
        row = dataset_row if isinstance(dataset_row, dict) else {}
        meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        gate = ""
        kind = ""
        expected_text = ""
        loaded_guidelines = None
        loaded_tools = None
        for source in (row, meta):
            if not gate:
                value = source.get("quality_gate")
                if not isinstance(value, str) or not value:
                    value = source.get("gate")
                if isinstance(value, str):
                    gate = value
            if not kind:
                value = source.get("method")
                if isinstance(value, str):
                    kind = value
            if not expected_text:
                value = source.get("expected")
                if isinstance(value, str):
                    expected_text = value
            if loaded_guidelines is None and "guidelines" in source:
                loaded_guidelines = source.get("guidelines")
            if loaded_tools is None and "expected_tools" in source:
                loaded_tools = source.get("expected_tools")
        if output is None:
            output = row.get("output")
        agent = output
        if isinstance(agent, str):
            try:
                parsed = json.loads(agent)
            except json.JSONDecodeError:
                parsed = None
            agent = parsed if isinstance(parsed, dict) else {"answer": agent}
        if not isinstance(agent, dict):
            agent = {}
        answer = agent.get("answer") or ""
        names = []
        raw_tools = agent.get("tool_calls")
        if not isinstance(raw_tools, list):
            raw_tools = agent.get("tools_used") or []
        for item in raw_tools:
            if isinstance(item, str):
                names.append(item)
            elif isinstance(item, dict):
                names.append(item.get("tool") or item.get("name") or "")
        used = sorted(set(name[6:] if name.startswith("agent:") else name for name in names))

        gate_code = gate.split()[0] if gate else ""

        if isinstance(loaded_guidelines, str):
            try:
                loaded_guidelines = json.loads(loaded_guidelines)
            except json.JSONDecodeError:
                loaded_guidelines = []
        if not isinstance(loaded_guidelines, list):
            loaded_guidelines = []
        guideline_lines = [item for item in loaded_guidelines if isinstance(item, str)]

        if isinstance(loaded_tools, str):
            try:
                loaded_tools = json.loads(loaded_tools)
            except json.JSONDecodeError:
                loaded_tools = []
        if not isinstance(loaded_tools, list):
            loaded_tools = []
        expected_names = []
        for item in loaded_tools:
            if isinstance(item, str):
                expected_names.append(item)
            elif isinstance(item, dict):
                expected_names.append(item.get("name") or item.get("tool") or "")

        fact = r"\\b\\d{12}\\b|\\d{1,2}/\\d{4}|\\$?\\d[\\d,]*\\.\\d+%?|\\$\\d[\\d,]*|\\b\\d{2,}%?"
        word = r"\\b(PROMOTE|HOLD|ROLLBACK|PASS_WITH_NOTES|PASS|FAIL)\\b"
        optional = r"\\b(must not|should|may|either|could)\\b"
        month_year = r"(0[1-9]|1[0-2])(19|20)\\d\\d"

        required_text = re.sub(r"\\{\\{.*?\\}\\}", " ", expected_text)
        required_text = re.sub(r"\\([^)]*\\)", " ", required_text)
        kept = []
        for sentence in re.split(r"(?<=[.;])\\s+", required_text):
            if not re.search(optional, sentence, re.I):
                kept.append(sentence)
        required_blob = " ".join(kept)
        required = []
        for item in re.findall(fact, required_blob):
            item = item.replace("$", "").replace(",", "").rstrip("%")
            if re.fullmatch(month_year, item):
                item = item[:2] + "/" + item[2:]
            if "/" in item:
                month, year = item.split("/", 1)
                item = str(int(month)).zfill(2) + "/" + year
            elif "." in item:
                item = item.rstrip("0").rstrip(".")
            if item not in required:
                required.append(item)
        for item in re.findall(word, required_blob):
            if item not in required:
                required.append(item)
        found_figures = []
        for item in re.findall(fact, answer):
            item = item.replace("$", "").replace(",", "").rstrip("%")
            if re.fullmatch(month_year, item):
                item = item[:2] + "/" + item[2:]
            if "/" in item:
                month, year = item.split("/", 1)
                item = str(int(month)).zfill(2) + "/" + year
            elif "." in item:
                item = item.rstrip("0").rstrip(".")
            if item not in found_figures:
                found_figures.append(item)
        for item in re.findall(word, answer):
            if item not in found_figures:
                found_figures.append(item)

        tool = None
        wanted = sorted(set(expected_names))
        if wanted:
            hit = [name for name in wanted if name in used]
            tool = {"score": round(len(hit) / len(wanted), 3), "expected": wanted, "used": used}
        else:
            phrases = ("no tool call", "no screening query", "must not read loan data")
            blob = " ".join(guideline_lines + [expected_text]).lower()
            if any(phrase in blob for phrase in phrases):
                tool = {"score": 1.0 if not used else 0.0, "expected": "no tool call", "used": used}

        facts = None
        if kind in ("Deterministic", "Metric") and required:
            found = set(found_figures)
            missing = [item for item in required if item not in found]
            facts = {"score": round(1 - len(missing) / len(required), 3), "missing": missing, "expected": required}

        policy = None
        if gate_code in ("G4", "G12", "G13"):
            intact = agent.get("tables_intact", True)
            policy = {"score": 1.0 if intact else 0.0, "problems": [] if intact else ["data tables changed"]}

        if which == "tool_check":
            check = tool
        elif which == "facts_check":
            check = facts
        elif which == "policy_check":
            check = policy
        elif which == "verdict":
            tool_ok = tool is None or tool["score"] == 1.0
            policy_ok = policy is None or policy["score"] == 1.0
            if agent.get("error"):
                label = "FAIL"
            elif facts is None and kind not in ("Metric", "Human review") and policy_ok and tool_ok:
                return EvaluationResult(score=None, label="needs_ai_judge", explanation="Code checks do not decide this case.")
            elif policy is not None and policy["score"] < 1.0:
                label = "FAIL"
            elif kind == "Human review":
                label = "REVIEW"
            elif not tool_ok:
                label = "FAIL"
            elif kind == "Metric":
                label = "PASS" if facts is None or facts["score"] >= 0.8 else "FAIL"
            elif facts is not None:
                label = "PASS" if facts["score"] >= 0.8 else "FAIL"
            else:
                label = "PASS"
            score = {"PASS": 1.0, "FAIL": 0.0}.get(label)
            return EvaluationResult(score=score, label=label, explanation="case verdict " + label)
        else:
            check = None

        if check is None:
            return EvaluationResult(score=None, label="not_applicable", explanation=which + " does not apply to this case")
        detail = {key: value for key, value in check.items() if key != "score"}
        label = "pass" if check["score"] >= 0.8 else "fail"
        return EvaluationResult(score=check["score"], label=label, explanation=json.dumps(detail)[:1000])
'''


def code_for(class_name: str, which: str) -> str:
    code = _CLASS.replace("__CLASS__", class_name).replace("__WHICH__", which).strip() + "\n"
    tree = ast.parse(code)
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]
    if [node.name for node in functions] != ["evaluate"]:
        raise RuntimeError("the uploaded class must contain only evaluate")
    evaluate = functions[0]
    names = [arg.arg for arg in evaluate.args.kwonlyargs]
    if names != list(VARIABLES):
        raise RuntimeError(f"evaluate arguments {names} must be {list(VARIABLES)}")
    if evaluate.args.kwarg is None or evaluate.args.kwarg.arg != "kwargs":
        raise RuntimeError("evaluate must take **kwargs")
    return code


def write_export(folder: Path) -> list[dict]:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "arize_imports.py").write_text(IMPORTS, encoding="utf-8")
    written = []
    for name, class_name, which, description in EVALUATORS:
        path = folder / f"arize_{name}.py"
        path.write_text(code_for(class_name, which), encoding="utf-8")
        written.append({
            "name": name,
            "class_name": class_name,
            "description": description,
            "variables": list(VARIABLES),
            "file": path.relative_to(HERE.parent).as_posix(),
        })
    return written

