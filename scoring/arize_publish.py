"""Create or update the Arize custom-code evaluators from the local code checks."""
import os

os.environ.setdefault("GRPC_DNS_RESOLVER", "native")
from arize import ArizeClient
from arize.evaluators.types import CustomCodeConfigRequest

from .arize_source import EVALUATORS, IMPORTS, VARIABLES, code_for
from .judge_text import CHOICES, JUDGES, arize_prompt


def _exists(client, space: str, name: str) -> bool:
    cursor = None
    while True:
        resp = client.evaluators.list(name=name, space=space, limit=100, cursor=cursor)
        items = getattr(resp, "evaluators", None) or getattr(resp, "data", None) or []
        if any(getattr(ev, "name", None) == name for ev in items):
            return True
        page = getattr(resp, "pagination", None)
        cursor = getattr(page, "next_cursor", None) if page is not None else None
        if not cursor or not getattr(page, "has_more", False):
            return False


def _config(name: str, code: str) -> CustomCodeConfigRequest:
    return CustomCodeConfigRequest(
        type="CUSTOM", name=name, code=code, imports=IMPORTS, variables=list(VARIABLES),
    )


def _api_error(e: Exception) -> str:
    body = getattr(e, "body", None) or getattr(e, "data", None)
    status = getattr(e, "status", None)
    detail = body if body else e
    return f"{type(e).__name__} {status or ''}: {detail}".strip()


def publish() -> None:
    space = os.environ["ARIZE_SPACE_ID"]
    client = ArizeClient(api_key=os.environ["ARIZE_API_KEY"])
    for name, class_name, function_name, description in EVALUATORS:
        code = code_for(class_name, function_name)
        config = _config(name, code)
        try:
            if _exists(client, space, name):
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
            if any(word in text for word in ("exist", "conflict", "unique", "already")):
                client.evaluators.create_code_version(
                    evaluator=name, space=space, commit_message="Update local loan-agent code checks", code_config=config,
                )
                print(f"updated Arize evaluator {name}")
                continue
            print(f"Arize evaluator {name} was not uploaded ({_api_error(e)})")
            if any(word in text for word in ("enterprise", "not enabled", "feature")):
                print("Arize refused custom code on this space. The account can be Enterprise and still need custom code evaluators turned on for the space.")
            print("The source is still in scoring/export/.")
    _publish_judges(client, space)


def _publish_judges(client, space: str) -> None:
    integration = os.getenv("ARIZE_AI_INTEGRATION_ID") or os.getenv("ARIZE_OPENAI_INTEGRATION_ID")
    if not integration:
        print("Set ARIZE_AI_INTEGRATION_ID to the OpenAI integration in this space to upload the GPT-6 judges.")
        return
    try:
        # Imported here so a missing judge-type module still leaves the code evaluators uploaded.
        from arize.evaluators.types import EvaluatorLlmConfigRequest, TemplateConfigInput
    except Exception as e:
        print(f"Could not load the Arize judge types ({type(e).__name__}: {e})")
        return

    template = arize_prompt()
    for key, model in JUDGES.items():
        name = f"ai_judge_{key}"
        config = TemplateConfigInput(
            name=name,
            template=template,
            include_explanations=True,
            use_function_calling=True,
            use_structured_output=True,
            classification_choices=dict(CHOICES),
            direction="MAXIMIZE",
            llm_config=EvaluatorLlmConfigRequest(
                ai_integration_id=integration,
                model_name=model,
                invocation_parameters={"temperature": 0},
                provider_parameters={},
            ),
        )
        description = f"Checklist judge on {model}. S8 is 0.8, the pass line."
        try:
            if _exists(client, space, name):
                client.evaluators.create_template_version(
                    evaluator=name, space=space, commit_message="Update GPT-6 checklist judge", template_config=config,
                )
                print(f"updated Arize judge {name} ({model})")
                continue
            client.evaluators.create_template_evaluator(
                name=name, space=space, commit_message="Add GPT-6 checklist judge",
                template_config=config, description=description,
            )
            print(f"created Arize judge {name} ({model})")
        except Exception as e:
            text = str(e).lower()
            if any(word in text for word in ("exist", "conflict", "unique", "already")):
                client.evaluators.create_template_version(
                    evaluator=name, space=space, commit_message="Update GPT-6 checklist judge", template_config=config,
                )
                print(f"updated Arize judge {name} ({model})")
                continue
            print(f"Arize judge {name} was not uploaded ({_api_error(e)})")
