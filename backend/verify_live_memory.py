"""Explicitly opt-in, two-request live check. Synthetic data in a temporary DB.

Never prints replies, prompts, memory contents, exceptions or credentials.
No automatic retry, no deployment and no access to the normal memory directory.
"""
import argparse
import json
import tempfile
from uuid import uuid4

from fastapi.testclient import TestClient

from app import provider
from app.autonomous_memory import instructions
from app.chat_memory import ChatMemory
from app.main import app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Authorize at most 2 Groq requests")
    args = parser.parse_args()
    if not args.live or not provider.api_key():
        parser.exit(2, "Requires --live and an existing backend GROQ_API_KEY environment variable.\n")
    original_complete, original_memory = provider.complete, app.state.memory
    counts = {"requests": 0, "max_requests": 2, "max_completion_tokens_per_request": 2048,
              "prompt_tokens": 0, "completion_tokens": 0, "usage_reported": False,
              "retrieved": False, "management_visible": False, "saved": False}
    fact = "I enjoy restoring antique barometers."

    async def bounded(messages):
        # All limits checked BEFORE invoking transport. The existing provider caps
        # each completion at 2048 tokens; there is no retry or fallback request.
        if counts["requests"] >= 2 or not isinstance(messages, provider.StructuredMessages):
            raise provider.ProviderUnavailable()
        counts["requests"] += 1
        counts["retrieved"] |= any(m["content"].startswith("Verified persistent user facts")
                                   and fact in m["content"] for m in messages)
        output = await original_complete(messages)
        usage = getattr(output, "usage", {})
        counts["usage_reported"] |= bool(usage)
        for key in ("prompt_tokens", "completion_tokens"):
            counts[key] += usage.get(key, 0)
        return output

    try:
        provider.complete = bounded
        with tempfile.TemporaryDirectory(prefix="b7-live-stage3-") as directory:
            app.state.memory = ChatMemory(directory)
            token = uuid4().hex + uuid4().hex[:11]
            client = TestClient(app, base_url="https://testserver")

            def send(text):
                return client.post("/chat", headers={"X-B7-Device-Token": token}, json={
                    "message": text, "conversation_id": "chat-" + uuid4().hex, "history": [],
                    "behavior": {"history_retention": "off"}})

            response = send(fact)
            if response.status_code != 200:
                print(json.dumps({**counts, "stopped_http_status": response.status_code}))
                return 1
            counts["saved"] = bool(response.json().get("memory_write"))
            if not counts["saved"]:
                print(json.dumps(counts))
                return 1  # Do not spend the second request if no save was verified.
            auth = {"Authorization": "Bearer " + token}
            client.post("/device/register", headers=auth)
            listing = client.post("/memory/search", headers=auth, json={"level": 1})
            counts["management_visible"] = listing.status_code == 200 and listing.json()["total"] == 1
            app.state.memory = ChatMemory(directory)  # New service, same committed SQLite.
            response = send("What do I enjoy restoring?")
            counts["restart_reply_ok"] = response.status_code == 200
            counts["instruction_bytes_empty_context"] = len(instructions((), fact).encode())
            print(json.dumps(counts))
            return 0 if all(counts[k] for k in ("saved", "retrieved", "management_visible", "restart_reply_ok")) else 1
    finally:
        provider.complete, app.state.memory = original_complete, original_memory


if __name__ == "__main__":
    raise SystemExit(main())
