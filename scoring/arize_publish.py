"""Create or update the Arize custom-code evaluators from the local code checks."""
import json
import os
import urllib.error
import urllib.request

os.environ.setdefault("GRPC_DNS_RESOLVER", "native")
from arize import ArizeClient
from arize.evaluators.types import (
    DecisionJudgeChoiceCriteriaInput,
    DecisionJudgeChoiceQuestionInput,
    DecisionJudgeConfigInput,
    DecisionJudgeQuestionInput,
)

from .arize_source import EVALUATORS, IMPORTS, VARIABLES, code_for, probe_code
from .judge_text import CHOICES, JUDGES, _LABELS, _RULES

ARIZE_API = os.getenv("ARIZE_API_URL", "https://api.arize.com").rstrip("/")
PROBE_NAME = "loan_upload_probe"


def _config(name: str, code: str, variables=None) -> dict:
    return {
        "type": "CUSTOM",
        "name": name,
        "code": code,
        "imports": IMPORTS,
        "variables": list(variables if variables is not None else VARIABLES),
    }


def _payload(config: dict) -> dict:
    data = dict(config)
    if isinstance(data.get("code"), str) and len(data["code"]) > 80:
        data["code"] = data["code"][:80] + f"... ({len(config['code'])} chars)"
    return data


def _is_unauthorized(e: Exception) -> bool:
    status = getattr(e, "status", None)
    text = str(getattr(e, "body", "") or getattr(e, "data", "") or e).lower()
    return status == 401 or "invalid api key" in text or "unauthorized" in text


def _api_error(e: Exception) -> str:
    parts = [type(e).__name__]
    status = getattr(e, "status", None)
    if status is not None:
        parts.append(str(status))
    for attr in ("body", "data", "reason"):
        value = getattr(e, attr, None)
        if value in (None, ""):
            continue
        if isinstance(value, bytes):
            value = value.decode("utf-8", "replace")
        if isinstance(value, (dict, list)):
            parts.append(json.dumps(value)[:4000])
        else:
            text = str(value)
            if text and text not in parts:
                parts.append(text[:4000])
    if len(parts) == 1:
        parts.append(str(e)[:4000])
    return " ".join(parts)


def _kind(evaluator) -> str:
    value = getattr(evaluator, "type", None) or getattr(evaluator, "evaluator_type", None)
    return str(value or "").upper()


def _get(client, space: str, name: str):
    try:
        return client.evaluators.get(evaluator=name, space=space)
    except Exception:
        return None


def _rest(method: str, path: str, payload: dict | None = None):
    url = ARIZE_API + path
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": "Bearer " + os.environ["ARIZE_API_KEY"],
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            body = response.read().decode("utf-8")
            parsed = json.loads(body) if body else {}
            return response.status, parsed
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = {"raw": raw[:4000]}
        return e.code, parsed


def _rest_create_code(space: str, name: str, description: str, commit_message: str, config: dict):
    status, body = _rest("POST", "/v2/evaluators", {
        "name": name,
        "space_id": space,
        "type": "CODE",
        "description": description,
        "version": {"commit_message": commit_message, "code_config": config},
    })
    return status, body


def _rest_version_code(evaluator_id: str, commit_message: str, config: dict):
    return _rest("POST", f"/v2/evaluators/{evaluator_id}/versions", {
        "commit_message": commit_message,
        "code_config": config,
    })


def _rest_delete(evaluator_id: str):
    return _rest("DELETE", f"/v2/evaluators/{evaluator_id}")


def _print_rest(label: str, status: int, body) -> None:
    if isinstance(body, (dict, list)):
        text = json.dumps(body)[:4000]
    else:
        text = str(body)[:4000]
    print(f"{label} REST {status}: {text}")


def _upload_code(client, space: str, name: str, description: str, config: dict, commit_new: str, commit_update: str) -> bool:
    print(f"Arize code evaluator {name} payload: {json.dumps(_payload(config))}")
    existing = _get(client, space, name)
    try:
        if existing is not None:
            kind = _kind(existing)
            if kind and "CODE" not in kind:
                print(f"Arize evaluator {name} already exists as {kind}. Delete it in Evaluators, then upload again.")
                return False
            client.evaluators.create_code_version(
                evaluator=name, space=space, commit_message=commit_update, code_config=config,
            )
            print(f"updated Arize evaluator {name}")
            return True
        client.evaluators.create_code_evaluator(
            name=name, space=space, commit_message=commit_new,
            code_config=config, description=description,
        )
        print(f"created Arize evaluator {name}")
        return True
    except Exception as e:
        print(f"Arize SDK did not upload {name} ({_api_error(e)})")
        if _is_unauthorized(e):
            raise SystemExit(
                "Arize rejected ARIZE_API_KEY. Use a User API Key from "
                "app.arize.com -> Settings -> Account Settings -> API Keys. "
                "A Space Settings tracing key returns 401 on evaluator upload."
            )
    if existing is not None:
        evaluator_id = getattr(existing, "id", None) or name
        status, body = _rest_version_code(evaluator_id, commit_update, config)
        _print_rest(name, status, body)
        if status in (200, 201):
            print(f"updated Arize evaluator {name} over REST")
            return True
        return False
    status, body = _rest_create_code(space, name, description, commit_new, config)
    _print_rest(name, status, body)
    if status in (200, 201):
        print(f"created Arize evaluator {name} over REST")
        return True
    if status in (409, 400) and "exist" in json.dumps(body).lower():
        status, body = _rest_version_code(name, commit_update, config)
        _print_rest(name, status, body)
        if status in (200, 201):
            print(f"updated Arize evaluator {name} over REST")
            return True
    return False


def _probe(client, space: str) -> None:
    config = _config(PROBE_NAME, probe_code(), variables=["output"])
    ok = _upload_code(
        client, space, PROBE_NAME,
        "Temporary upload probe. Safe to delete.",
        config, "Add upload probe", "Update upload probe",
    )
    if not ok:
        print("The upload probe failed, so the 422 is the request body or the space, not the loan_* class.")
        return
    print("The upload probe succeeded. The space accepts custom code evaluators.")
    existing = _get(client, space, PROBE_NAME)
    evaluator_id = getattr(existing, "id", None) if existing is not None else PROBE_NAME
    try:
        client.evaluators.delete(evaluator=PROBE_NAME, space=space)
        print(f"deleted {PROBE_NAME}")
        return
    except Exception:
        pass
    status, body = _rest_delete(evaluator_id)
    if status in (200, 204):
        print(f"deleted {PROBE_NAME}")
        return
    print(f"Delete {PROBE_NAME} in Evaluators. It is only an upload probe.")


def publish() -> None:
    space = os.environ["ARIZE_SPACE_ID"]
    client = ArizeClient(api_key=os.environ["ARIZE_API_KEY"])
    _probe(client, space)
    for name, class_name, function_name, description in EVALUATORS:
        config = _config(name, code_for(class_name, function_name))
        _upload_code(
            client, space, name, description, config,
            "Add local loan-agent code checks",
            "Update local loan-agent code checks",
        )
    print("Arize Hub names are loan_tool_check, loan_facts_check, loan_policy_check, and loan_verdict.")
    print("Map output, expected, and metadata. Delete the old tool_check names in Evaluators if they are still there.")
    _publish_judges(client, space)


def _choice_options() -> dict:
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
    return options


def _judge_config(integration: str, model: str) -> dict:
    return {
        "ai_integration_id": integration,
        "model_name": model,
        "state_template": "User request: {input.value}\nAgent output: {output.value}",
        "questions": [{
            "name": "grade",
            "type": "CHOICE",
            "instructions": (
                "Grade one answer from a loan-analysis AI agent. "
                + _RULES + " " + _LABELS
            ),
            "criteria": {"options": _choice_options()},
        }],
    }


def _typed_judge_config(integration: str, model: str):
    question = DecisionJudgeChoiceQuestionInput(
        name="grade",
        type="CHOICE",
        instructions=(
            "Grade one answer from a loan-analysis AI agent. "
            + _RULES + " " + _LABELS
        ),
        criteria=DecisionJudgeChoiceCriteriaInput(options=_choice_options()),
    )
    return DecisionJudgeConfigInput(
        ai_integration_id=integration,
        model_name=model,
        state_template="User request: {input.value}\nAgent output: {output.value}",
        questions=[DecisionJudgeQuestionInput(question)],
    )


def _rest_create_judge(space: str, name: str, description: str, commit_message: str, config: dict):
    return _rest("POST", "/v2/evaluators", {
        "name": name,
        "space_id": space,
        "type": "DECISION_JUDGE",
        "description": description,
        "version": {"commit_message": commit_message, "decision_judge_config": config},
    })


def _rest_version_judge(evaluator_id: str, commit_message: str, config: dict):
    return _rest("POST", f"/v2/evaluators/{evaluator_id}/versions", {
        "commit_message": commit_message,
        "decision_judge_config": config,
    })


def _publish_judges(client, space: str) -> None:
    integration = os.getenv("ARIZE_AI_INTEGRATION_ID") or os.getenv("ARIZE_OPENAI_INTEGRATION_ID")
    if not integration:
        print("Set ARIZE_AI_INTEGRATION_ID to the OpenAI integration in this space to upload the GPT-6 judges.")
        return

    for key, model in JUDGES.items():
        name = f"loan_ai_judge_{key}"
        typed = _typed_judge_config(integration, model)
        raw = _judge_config(integration, model)
        print(f"Arize judge {name} uses Decision Judge model {model} with {{input.value}} and {{output.value}}")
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
                    decision_judge_config=typed,
                )
                print(f"updated Arize judge {name} ({model})")
                continue
            client.evaluators.create_decision_judge_evaluator(
                name=name, space=space, commit_message="Add GPT-6 checklist judge",
                decision_judge_config=typed, description=description,
            )
            print(f"created Arize judge {name} ({model})")
            continue
        except AttributeError:
            print("This Arize SDK has no Decision Judge upload. pip install -U arize, then upload again.")
            return
        except Exception as e:
            print(f"Arize SDK did not upload judge {name} ({_api_error(e)})")
        if existing is not None:
            evaluator_id = getattr(existing, "id", None) or name
            status, body = _rest_version_judge(evaluator_id, "Update GPT-6 checklist judge", raw)
        else:
            status, body = _rest_create_judge(space, name, description, "Add GPT-6 checklist judge", raw)
        _print_rest(name, status, body)
        if status in (200, 201):
            print(f"uploaded Arize judge {name} ({model}) over REST")
