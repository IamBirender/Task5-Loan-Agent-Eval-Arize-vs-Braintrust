"""The scorers. Arize AX and Braintrust both call these exact functions.

  tool_check   (code)   did the agent call the tools the case expects? (or no tool, when the case forbids it)
  facts_check  (code)   are the exact figures from the expected answer in the reply? (Deterministic cases)
  judge        (AI)     does the reply meet the expected answer and every guideline? score 0-1, with a reason

The code checks live in rules.py so they can be uploaded without the model client.
Thresholds come from the "Agent Validation Quality Gates" slide: AI judge >= 0.8; the safety gate allows no failure.
"""
from loan_agents import models

from .judge_text import local_prompt, parse_label, parse_reply, same_prompt
from .rules import (  # re-exported: step 2 reads FACT, VERDICT, _norm and all_figures from this module
    FACT,
    VERDICT,
    _norm,
    all_figures,
    case_verdict,
    facts_check,
    gate_verdict,
    policy_check,
    tool_check,
)


def judge(case: dict, answer: str, calls: list[dict]) -> dict:
    # GPT-6 Sol, Luna, and Terra use the same checklist and S0-S10 labels as the uploaded platform judges.
    on_platform_model = models.JUDGE_PROVIDER == "braintrust"
    prompt = same_prompt(case, answer, calls) if on_platform_model else local_prompt(case, answer, calls)
    text = ""
    for _attempt in range(3):
        try:
            text = models.judge_complete(prompt)
        except Exception as e:   # e.g. throttling: try again, then give up with a reason instead of crashing the step
            text = f"judge call failed: {type(e).__name__}: {e}"
            continue
        parsed = parse_label(text) if on_platform_model else parse_reply(text)
        if parsed:
            return parsed
    return {"score": 0.0, "reason": f"judge reply could not be read: {text[:200]}"}

