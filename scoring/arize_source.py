"""Build the Arize custom-code evaluator source from the local code checks.

Arize keeps imports in a separate box from the class. The class calls the same
functions as scoring.rules, pasted in so the platform sandbox does not need this repo.
"""
import inspect
from pathlib import Path

from . import platform

HERE = Path(__file__).resolve().parent
IMPORTS = "\n".join([
    "import json",
    "import re",
    "from collections.abc import Mapping",
    "from arize.experimental.datasets.experiments.evaluators.base import CodeEvaluator, EvaluationResult",
    "",
])
EVALUATORS = (
    ("tool_check", "ToolCheck", "score_tool", "Did the agent call the tools the case expects?"),
    ("facts_check", "FactsCheck", "score_facts", "Are the exact figures from the expected answer in the reply?"),
    ("policy_check", "PolicyCheck", "score_policy", "Forbidden values, unchanged data tables, and the case time, token, and cost limits."),
    ("verdict", "Verdict", "score_verdict", "PASS, FAIL, or REVIEW from the code checks. Cases that need the AI judge are left unscored."),
)
_HELPERS = (
    "_as_dict", "_loads", "_pick", "_text", "_list", "_dict", "_tools", "_calls", "_as_output",
    "bind", "_pack", "score_tool", "score_facts", "score_policy", "score_verdict",
)


def rules_body() -> str:
    lines = []
    for line in (HERE / "rules.py").read_text(encoding="utf-8").splitlines():
        if line.startswith("import ") or line.startswith("from "):
            continue
        lines.append(line)
    return "\n".join(lines).strip() + "\n"


def helpers_body() -> str:
    parts = [inspect.getsource(getattr(platform, name)).rstrip() for name in _HELPERS]
    return "\n\n".join(parts) + "\n"


def class_body(class_name: str, function_name: str) -> str:
    return (
        f"class {class_name}(CodeEvaluator):\n"
        f"    def evaluate(self, *, output=None, dataset_row=None, **kwargs):\n"
        f"        result = {function_name}(dataset_row, output)\n"
        f"        return EvaluationResult(score=result['score'], label=result['label'], explanation=result['explanation'])\n"
    )


def code_for(class_name: str, function_name: str) -> str:
    return rules_body() + "\n" + helpers_body() + "\n" + class_body(class_name, function_name)


def write_export(folder: Path) -> list[dict]:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "arize_imports.py").write_text(IMPORTS, encoding="utf-8")
    written = []
    for name, class_name, function_name, description in EVALUATORS:
        path = folder / f"arize_{name}.py"
        path.write_text(code_for(class_name, function_name), encoding="utf-8")
        written.append({
            "name": name,
            "class_name": class_name,
            "description": description,
            "variables": ["output"],
            "file": path.relative_to(HERE.parent).as_posix(),
        })
    return written
