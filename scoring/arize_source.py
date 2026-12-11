"""Build the Arize custom-code evaluator source from the local code checks.

Arize keeps imports in a separate box from the class. The class calls the same
functions as scoring.rules, pasted in so the platform sandbox does not need this repo.
"""
import ast
import inspect
import re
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


def _without_compile(src: str) -> str:
    """Arize rejects source that calls compile(). Keep the same patterns as plain strings."""
    lines = []
    for line in src.splitlines():
        if "re.compile(" not in line:
            lines.append(line)
            continue
        left, right = line.split("re.compile(", 1)
        expr = right[:-1] if right.endswith(")") else right
        if expr.endswith(", re.I"):
            expr = expr[: -len(", re.I")]
        lines.append(f"{left}{expr}")
    src = "\n".join(lines)
    src = src.replace("FACT.findall(", "re.findall(FACT, ")
    src = src.replace("VERDICT.findall(", "re.findall(VERDICT, ")
    src = src.replace("NOT_REQUIRED.search(", "re.search(NOT_REQUIRED, ")
    src = src.replace("NEGATION.search(", "re.search(NEGATION, ")
    src = src.replace("if not re.search(NOT_REQUIRED, s)", "if not re.search(NOT_REQUIRED, s, re.I)")
    src = src.replace(
        'if not re.search(NEGATION, run["answer"][max(0, m.start() - 25): m.start()])',
        'if not re.search(NEGATION, run["answer"][max(0, m.start() - 25): m.start()], re.I)',
    )
    return src


def rules_body() -> str:
    lines = []
    for line in (HERE / "rules.py").read_text(encoding="utf-8").splitlines():
        if line.startswith("import ") or line.startswith("from "):
            continue
        lines.append(line)
    return _without_compile("\n".join(lines)).strip() + "\n"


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


def _rename_restricted(src: str) -> str:
    """Arize rejects the variable names run and calls."""
    src = re.sub(r"\bcalls\b", "tool_calls", src)
    src = re.sub(r"\brun\b", "agent_run", src)
    return src


def _only_output_variable(src: str) -> str:
    """Arize maps every function argument. evaluate(output) is the only one that stays."""
    tree = ast.parse(src)
    helpers = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name != "evaluate":
            if node.args.vararg or node.args.kwonlyargs or node.args.posonlyargs:
                raise RuntimeError(f"{node.name} has arguments Arize would treat as columns")
            helpers[node.name] = [arg.arg for arg in node.args.args if arg.arg != "self"]

    class HideArgs(ast.NodeTransformer):
        def visit_FunctionDef(self, node):
            self.generic_visit(node)
            names = helpers.get(node.name)
            if names is None:
                return node
            node.args = ast.arguments(posonlyargs=[], args=[], kwonlyargs=[], kw_defaults=[], defaults=[])
            lines = ["_count = slot.pop()", "_vals = []", "while len(_vals) < _count:", "    _vals.append(slot.pop())", "_vals.reverse()"]
            for index, name in enumerate(names):
                lines.append(f"{name} = _vals[{index}] if len(_vals) > {index} else None")
            node.body = ast.parse("\n".join(lines)).body + node.body
            return node

        def visit_Call(self, node):
            self.generic_visit(node)
            if not isinstance(node.func, ast.Name) or node.func.id not in helpers:
                return node
            if node.keywords or any(isinstance(arg, ast.Starred) for arg in node.args):
                raise RuntimeError(f"unsupported call to {node.func.id}")
            pushed = [
                ast.Call(
                    func=ast.Attribute(value=ast.Name(id="slot", ctx=ast.Load()), attr="append", ctx=ast.Load()),
                    args=[arg], keywords=[],
                )
                for arg in node.args
            ]
            pushed.append(ast.Call(
                func=ast.Attribute(value=ast.Name(id="slot", ctx=ast.Load()), attr="append", ctx=ast.Load()),
                args=[ast.Constant(value=len(node.args))], keywords=[],
            ))
            call = ast.Call(func=ast.Name(id=node.func.id, ctx=ast.Load()), args=[], keywords=[])
            return ast.Subscript(
                value=ast.Tuple(elts=pushed + [call], ctx=ast.Load()),
                slice=ast.Constant(value=-1),
                ctx=ast.Load(),
            )

    tree = HideArgs().visit(tree)
    kept = []
    evaluator = None
    for stmt in tree.body:
        if isinstance(stmt, ast.ClassDef):
            evaluator = stmt
        else:
            kept.append(stmt)
    evaluate = evaluator.body[0]
    evaluate.body = [ast.parse("slot = []").body[0], *kept, *evaluate.body]
    tree.body = [evaluator]
    ast.fix_missing_locations(tree)
    return ast.unparse(tree)


def code_for(class_name: str, function_name: str) -> str:
    code = _only_output_variable(_rename_restricted(_without_compile(
        rules_body() + "\n" + helpers_body() + "\n" + class_body(class_name, function_name)
    )))
    if "compile(" in code:
        raise RuntimeError("Arize code still calls compile()")
    return code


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
