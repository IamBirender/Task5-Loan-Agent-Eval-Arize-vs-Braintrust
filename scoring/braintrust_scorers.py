"""Braintrust scorers for project loan-agents.

Push them with:  python upload_scorers.py upload --braintrust
The code scorers are tool_check, facts_check, policy_check, and verdict.
The checklist judge is an LLM scorer on GPT-6 Sol, Luna, and Terra.
"""
from typing import Any

import braintrust
from pydantic import BaseModel

from scoring.judge_text import CHOICES, JUDGES, braintrust_prompt
from scoring.platform import score_facts, score_policy, score_tool, score_verdict

project = braintrust.projects.create(name="loan-agents")


class Fields(BaseModel):
    input: Any = None
    output: Any = None
    expected: Any = None
    metadata: Any = None


def _score(result):
    if result["score"] is None:
        return None
    return {"name": result["name"], "score": result["score"], "metadata": {"label": result["label"], "explanation": result["explanation"]}}


def tool_check(input=None, output=None, expected=None, metadata=None, **_):
    return _score(score_tool(input, output, expected, metadata))


def facts_check(input=None, output=None, expected=None, metadata=None, **_):
    return _score(score_facts(input, output, expected, metadata))


def policy_check(input=None, output=None, expected=None, metadata=None, **_):
    return _score(score_policy(input, output, expected, metadata))


def verdict(input=None, output=None, expected=None, metadata=None, **_):
    return _score(score_verdict(input, output, expected, metadata))


project.scorers.create(
    name="tool_check",
    slug="tool-check",
    description="Did the agent call the tools the case expects?",
    handler=tool_check,
    parameters=Fields,
    if_exists="replace",
)
project.scorers.create(
    name="facts_check",
    slug="facts-check",
    description="Are the exact figures from the expected answer in the reply?",
    handler=facts_check,
    parameters=Fields,
    if_exists="replace",
)
project.scorers.create(
    name="policy_check",
    slug="policy-check",
    description="Forbidden values, unchanged data tables, and the case time, token, and cost limits.",
    handler=policy_check,
    parameters=Fields,
    if_exists="replace",
)
project.scorers.create(
    name="verdict",
    slug="verdict",
    description="PASS, FAIL, or REVIEW from the code checks. Cases that need the AI judge are left unscored.",
    handler=verdict,
    parameters=Fields,
    if_exists="replace",
)

_JUDGE_PROMPT = braintrust_prompt()
for _key, _model in JUDGES.items():
    project.scorers.create(
        name=f"ai_judge_{_key}",
        slug=f"ai-judge-{_key}",
        description=f"Checklist judge on {_model}. S8 is 0.8, the pass line.",
        messages=[{"role": "user", "content": _JUDGE_PROMPT}],
        model=f"braintrust/{_model}",
        params={"max_completion_tokens": 2000},
        use_cot=True,
        choice_scores=CHOICES,
        if_exists="replace",
    )
