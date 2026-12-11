"""Create or update the Arize custom-code evaluators from the local code checks."""
import json
import os

os.environ.setdefault("GRPC_DNS_RESOLVER", "native")
from arize import ArizeClient
from arize.evaluators.types import CustomCodeConfigRequest

from .arize_source import EVALUATORS, IMPORTS, VARIABLES, code_for
from .judge_text import CHOICES, JUDGES, _LABELS, _RULES


def _get(client, space: str, name: str):
    try:
        return client.evaluators.get(evaluator=name, space=space)
    except Exception:
        return None


def _config(name: str, code: str) -> CustomCodeConfigRequest:
    return CustomCodeConfigRequest(
        type="CUSTOM", name=name, code=code, imports=IMPORTS, variables=list(VARIABLES),
    )


def _payload(config) -> dict:
    if hasattr(config, "to_dict"):
        data = config.to_dict()
    elif hasattr(config, "model_dump"):
        data = config.model_dump(exclude_none=True)
    else:
        data = dict(config)
    if isinstance(data.get("code"), str) and len(data["code"]) > 80:
        data = dict(data)
        data["code"] = data["code"][:80] + f"... ({len(config.code)} chars)"
    return data


def _api_error(e: Exception) -> str:
    parts = [type(e).__name__]
    status = getattr(e, "status", None)
    if status is not None:
        parts.append(str(status))
    body = getattr(e, "body", None) or getattr(e, "data", None)
    if body is None:
        parts.append(str(e))
    elif isinstance(body, (dict, list)):
        parts.append(json.dumps(body)[:2000])
    else:
        parts.append(str(body)[:2000])
    return " ".join(parts)


def _kind(evaluator) -> str:
    value = getattr(evaluator, "type", None) or getattr(evaluator, "evaluator_type", None)
    return str(value or "").upper()


def publish() -> None:
    space = os.environ["ARIZE_SPACE_ID"]
    client = ArizeClient(api_key=os.environ["ARIZE_API_KEY"])
    for name, class_name, function_name, description in EVALUATORS:
        code = code_for(class_name, function_name)
        config = _config(name, code)
        print(f"Arize code evaluator {name} payload: {json.dumps(_payload(config))}")
        existing = _get(client, space, name)
        try:
            if existing is not None:
                if "CODE" not in _kind(existing) and _kind(existing):
                    print(f"Arize evaluator {name} already exists as {_kind(existing)}. Delete it in Evaluators, then upload again.")
                    continue
                client.evaluators.create_code_version(
                    evaluator=name, space=space, commit_message="Update local loan-agent code checks", code_config=config,
                )
                print(f"updated Arize evaluator {name}")
                continue
            client.evaluators.create_code_evaluator(
                name=name, space=space, commit_message="Add local loan-agent code checks",
                code_config=config, description=description,
            )
            print(f"created Arize evaluator {name}")
        except Exception as e:
            text = str(e).lower()
            if existing is None and any(word in text for word in ("exist", "conflict", "unique", "already")):
                try:
                    client.evaluators.create_code_version(
                        evaluator=name, space=space, commit_message="Update local loan-agent code checks", code_config=config,
                    )
                    print(f"updated Arize evaluator {name}")
                    continue
                except Exception as version_error:
                    print(f"Arize evaluator {name} was not uploaded ({_api_error(version_error)})")
                    continue
            print(f"Arize evaluator {name} was not uploaded ({_api_error(e)})")
            if any(word in text for word in ("enterprise", "not enabled", "feature")):
                print("Arize refused custom code on this space. The account can be Enterprise and still need custom code evaluators turned on for the space.")
            print("The source is still in scoring/export/.")
    print("Arize Hub names are loan_tool_check, loan_facts_check, loan_policy_check, and loan_verdict. Delete the old tool_check names in Evaluators if they are still there.")
    _publish_judges(client, space)


def _judge_config(integration: str, model: str) -> dict:
    options = {}
    for label, score in CHOICES.items():
        percent = int(round(score * 100))
        if label == "S8":
            options[label] = f"{percent} percent of requirements met, the pass line"
        elif label == "S10":
            options[label] = "every requirement is met"
        elif label == "S0":
            options[label] = "none of the requirements are met"
        else:
            options[label] = f"{percent} percent of requirements met"
    return {
        "ai_integration_id": integration,
        "model_name": model,
        "state_template": "User request: {input}\nAgent output: {output}",
        "questions": [{
            "name": "grade",
            "type": "CHOICE",
            "instructions": (
                "Grade one answer from a loan-analysis AI agent. "
                + _RULES + " " + _LABELS
            ),
            "criteria": {"options": options},
        }],
    }


def _publish_judges(client, space: str) -> None:
    integration = os.getenv("ARIZE_AI_INTEGRATION_ID") or os.getenv("ARIZE_OPENAI_INTEGRATION_ID")
    if not integration:
        print("Set ARIZE_AI_INTEGRATION_ID to the OpenAI integration in this space to upload the GPT-6 judges.")
        return

    for key, model in JUDGES.items():
        name = f"loan_ai_judge_{key}"
        config = _judge_config(integration, model)
        print(f"Arize judge {name} uses Decision Judge model {model}")
        existing = _get(client, space, name)
        description = f"Checklist judge on {model}. S8 is 0.8, the pass line."
        try:
            if existing is not None:
                kind = _kind(existing)
                if kind and "DECISION_JUDGE" not in kind:
                    print(
                        f"Arize judge {name} already exists as {kind}. "
                        "GPT-6 Sol, Luna, and Terra are Decision Judge models. "
                        f"Delete {name} in Evaluators, then upload again."
                    )
                    continue
                client.evaluators.create_decision_judge_version(
                    evaluator=name, space=space, commit_message="Update GPT-6 checklist judge",
                    decision_judge_config=config,
                )
                print(f"updated Arize judge {name} ({model})")
                continue
            client.evaluators.create_decision_judge_evaluator(
                name=name, space=space, commit_message="Add GPT-6 checklist judge",
                decision_judge_config=config, description=description,
            )
            print(f"created Arize judge {name} ({model})")
        except AttributeError:
            print("This Arize SDK has no Decision Judge upload. pip install -U arize, then upload again.")
            return
        except Exception as e:
            print(f"Arize judge {name} was not uploaded ({_api_error(e)})")
