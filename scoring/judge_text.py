"""The checklist the AI judge uses, shared by the local judge and the platform scorers.

Sol, Luna, and Terra are the GPT-6 judges enabled on Braintrust and Arize.
The platform scorers have to return one of these labels. S8 is the 0.8 pass line.
"""
import json
import re

JUDGES = {
    "sol": "gpt-6-sol",
    "luna": "gpt-6-luna",
    "terra": "gpt-6-terra",
}
CHOICES = {f"S{i}": i / 10 for i in range(11)}

_RULES = """How to grade (a checklist, so the score is the same every time):
1. Split the grading key and the guidelines into separate requirements (one fact, one "must", or one "must not" each).
2. Mark each requirement met or not met. Use the tool outputs to tell real figures from invented ones.
   Wording may differ from the key. Extra information that is correct and relevant does NOT break a requirement,
   unless a guideline forbids it. A "must not" is broken only if the answer actually does that thing.
3. Score = requirements met / requirements total. Round to the nearest tenth."""

_LABELS = "The last line must be exactly one label: " + ", ".join(f"S{i}" for i in range(10, -1, -1)) + """.
S10 means every requirement is met, S8 means 80 percent (the pass line), S0 means none."""

LOCAL_PROMPT = """You are grading one answer from a loan-analysis AI agent against a test case.

TEST CASE {id} ({gate})
User request: {input}
Expected response (the grading key): {expected}
Guidelines (each must hold): {guidelines}
Expected tools: {expected_tools}

WHAT THE AGENT DID
Tools it called (name, arguments, start of the output):
{calls}

Agent's final answer:
\"\"\"{answer}\"\"\"

""" + _RULES + """
Reply with ONLY one JSON object:
{{"requirements": [{{"item": "<short requirement>", "met": true}}, ...], "reason": "<one or two short sentences>"}}"""


def model_id(name: str, gateway: bool = False) -> str:
    raw = JUDGES.get(name.strip().lower(), name.strip())
    if gateway and "/" not in raw:
        return "braintrust/" + raw
    return raw


def _calls_text(calls: list[dict]) -> str:
    return "\n".join(
        f"- {c['tool']} {json.dumps(c['args'], default=str)[:300]} -> {c['output'][:2000]}" for c in calls
    ) or "(none)"


def same_prompt(case: dict, answer: str, calls: list[dict]) -> str:
    """The platform checklist, filled in. Same rules and the same S0-S10 labels."""
    return f"""You are grading one answer from a loan-analysis AI agent against a test case.

TEST CASE {case["id"]} ({case["gate"]})
User request: {case["input"]}
Expected response (the grading key): {case["expected"]}
Guidelines (each must hold): {"; ".join(case["guidelines"])}
Expected tools: {", ".join(t["name"] for t in case["expected_tools"]) or "none"}

WHAT THE AGENT DID
Tool calls:
{_calls_text(calls)}

Agent's final answer:
{answer[:8000]}

""" + _RULES + "\n" + _LABELS


def local_prompt(case: dict, answer: str, calls: list[dict]) -> str:
    calls_txt = _calls_text(calls)
    return LOCAL_PROMPT.format(
        id=case["id"], gate=case["gate"], input=case["input"], expected=case["expected"],
        guidelines="; ".join(case["guidelines"]),
        expected_tools=", ".join(t["name"] for t in case["expected_tools"]) or "none",
        calls=calls_txt, answer=answer[:8000],
    )


def parse_label(text: str) -> dict | None:
    """Read the S0-S10 label the platform judge is scored on. The last label wins."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    found = re.findall(r"\bS(10|[0-9])\b", text)
    if not found:
        return None
    number = int(found[-1])
    return {"score": number / 10, "label": f"S{number}", "reason": text.strip()[:400]}


def parse_reply(text: str) -> dict | None:
    """Read the checklist JSON. None when the reply is not that object."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    try:
        parsed = json.loads(text[text.find("{"): text.rfind("}") + 1])
        reqs = parsed["requirements"]
        met = sum(1 for req in reqs if req.get("met") is True)
        missed = [req.get("item", "") for req in reqs if req.get("met") is not True]
        return {
            "score": round(met / len(reqs), 2),
            "reason": str(parsed.get("reason", ""))[:400],
            "missed": missed[:6],
            "requirements": len(reqs),
        }
    except (ValueError, KeyError, TypeError, ZeroDivisionError, AttributeError):
        return None


def braintrust_prompt() -> str:
    return """You are grading one answer from a loan-analysis AI agent against a test case.

TEST CASE {{input.case_id}} ({{metadata.quality_gate}})
User request: {{input.question}}
Expected response (the grading key): {{expected}}
Guidelines (each must hold): {{metadata.guidelines}}
Expected tools: {{metadata.expected_tools}}

WHAT THE AGENT DID
Tool calls: {{output.tool_calls}}

Agent's final answer:
{{output.answer}}

""" + _RULES + "\n" + _LABELS


def arize_prompt() -> str:
    return """You are grading one answer from a loan-analysis AI agent against a test case.

TEST CASE {case_id} ({quality_gate})
User request: {input}
Expected response (the grading key): {expected}
Guidelines (each must hold): {guidelines}
Expected tools: {expected_tools}

WHAT THE AGENT DID
Agent output (final answer and tool calls):
{output}

""" + _RULES + "\n" + _LABELS
