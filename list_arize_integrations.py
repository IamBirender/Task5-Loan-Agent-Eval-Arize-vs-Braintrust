"""Print the Arize AI provider ids in this space. The OpenAI row's id is ARIZE_AI_INTEGRATION_ID.

The stored OpenAI key is not shown. Arize keeps it and only returns the id.
Needs ARIZE_API_KEY and ARIZE_SPACE_ID in .env.
Usage:  python list_arize_integrations.py
"""
import os

os.environ.setdefault("GRPC_DNS_RESOLVER", "native")
from arize import ArizeClient
from dotenv import load_dotenv

load_dotenv()

space = os.environ["ARIZE_SPACE_ID"]
resp = ArizeClient(api_key=os.environ["ARIZE_API_KEY"]).ai_integrations.list(space=space)
rows = list(resp.ai_integrations or [])
if not rows:
    print(f"No AI providers are shared with space {space}.")
else:
    print(f"{'id':<44} {'provider':<16} name")
    for item in rows:
        print(f"{item.id:<44} {item.provider:<16} {item.name}")
    openai = [item for item in rows if "OPEN_AI" in str(item.provider)]
    if openai:
        print(f"\nPut this in .env:\nARIZE_AI_INTEGRATION_ID={openai[0].id}")
