"""Groq transport; credentials never leave the backend except to Groq."""
import os
import json
import re
import math
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from dataclasses import dataclass, field

import httpx
from .memory_diagnostics import provider_event, provider_budget
from . import rate_limits

API_URL = "https://api.groq.com/openai/v1/chat/completions"
MAX_COMPLETION_TOKENS = 2048


def safe_metadata(response):
    """Allowlisted identifiers and normalized retry seconds; no arbitrary strings."""
    if response is None:
        return {}
    request_id = next((response.headers.get(key) for key in
        ("x-request-id", "x-groq-request-id", "request-id") if response.headers.get(key)), "")
    if not re.fullmatch(r"(?:req_[A-Za-z0-9]{8,80}|[a-fA-F0-9]{16,64}|"
                        r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12})", request_id):
        request_id = None
    retry = response.headers.get("retry-after", "")
    seconds = None
    try:
        if re.fullmatch(r"\d{1,5}(?:\.\d{1,3})?", retry):
            seconds = math.ceil(float(retry))
        elif len(retry) <= 64 and retry:
            date = parsedate_to_datetime(retry)
            if date.tzinfo is not None:
                seconds = max(0, math.ceil((date - datetime.now(timezone.utc)).total_seconds()))
        if seconds is not None and not 0 <= seconds <= 86400:
            seconds = None
    except (ValueError, TypeError, OverflowError):
        seconds = None
    header_seconds = seconds
    error_code = None
    quota, reported_wait = {}, None
    if response.is_error and len(response.content) <= 65536:
        try:
            code = response.json()["error"].get("code")
            if code in ("json_validate_failed", "rate_limit_exceeded", "context_length_exceeded",
                        "model_not_found", "invalid_api_key", "permission_denied", "invalid_request_error"):
                error_code = code
            if response.status_code == 429 and error_code == "rate_limit_exceeded":
                quota, reported_wait = rate_limits.reported_quota(response.json()["error"].get("message"))
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            pass
    limits = {}
    resets = []
    for kind in ("requests", "tokens"):
        for label in ("limit", "remaining"):
            value = response.headers.get(f"x-ratelimit-{label}-{kind}", "")
            if re.fullmatch(r"\d{1,12}", value):
                limits[f"{label}_{kind}"] = int(value)
        reset = rate_limits.duration(response.headers.get(f"x-ratelimit-reset-{kind}", ""))
        if reset is not None:
            limits[f"reset_{kind}_seconds"] = reset
            if limits.get(f"remaining_{kind}") == 0:
                resets.append(reset)
    if seconds is None and resets:
        seconds = max(resets)
    if response.status_code == 429:
        # Retry-After is authoritative. Prefer an explicit error wait to reset
        # estimates; if absent, use only the reported quota's matching window.
        if header_seconds is None and reported_wait is not None:
            seconds = reported_wait
        if seconds is None:
            window = quota.get("reported_window")
            if window in {"TPM", "RPD"}:
                seconds = limits.get("reset_tokens_seconds" if window == "TPM" else "reset_requests_seconds")
    limits.update(quota)
    return {"upstream_status": response.status_code, "upstream_request_id": request_id,
            "rate_limits": limits,
            "retry_after_seconds": seconds, "upstream_error_code": error_code}


class ProviderUnavailable(Exception):
    def __init__(self, _legacy_message=None, *, category="unavailable", response=None, completion=None, outcome="failed"):
        # Older callers may pass an exception message. Never retain or log it.
        self.category = category if category in {"unavailable", "rate_limit", "upstream_http",
            "timeout", "network", "response_json", "response_schema", "structured_json",
            "structured_schema", "completion_limit", "structured_size"} else "unavailable"
        self.metadata = safe_metadata(response) if completion is None else getattr(completion, "metadata", {})
        if self.metadata.get("upstream_error_code") == "json_validate_failed" and self.category == "upstream_http":
            self.category = "structured_rejected"
        super().__init__("AI provider unavailable")
        provider_event(self.category, outcome=outcome if outcome in {"failed", "cooldown"} else "failed", **self.metadata)


class StructuredMessages(list):
    """Marks memory-aware chat. Transport remains ordinary text generation."""


class Completion(str):
    def __new__(cls, value, usage=None, finish_reason=None, metadata=None):
        obj = super().__new__(cls, value)
        obj.usage = {key: value for key, value in (usage if isinstance(usage, dict) else {}).items()
                     if key in {"prompt_tokens", "completion_tokens", "total_tokens"}
                     and type(value) is int and value >= 0}
        obj.finish_reason = finish_reason
        obj.metadata = metadata or {}
        return obj


@dataclass(frozen=True)
class MemoryCompletion:
    reply: str = field(repr=False)
    decisions: str | None = field(default=None, repr=False)
    usage: dict = field(default_factory=dict)


def _split_memory_footer(output):
    """Find the footer outside Markdown fences. Older output can place it inline."""
    if "<b7-memory" not in output:
        return None
    fence = None
    offset = 0
    for line in output.splitlines(keepends=True):
        marker = re.match(r" {0,3}(\x60{3,}|~{3,})([^\r\n]*)", line)
        if marker:
            fence_run, info = marker.groups()
            if fence is None:
                fence = fence_run
            elif fence_run.startswith(fence) and not info.strip():
                fence = None
        elif fence is None:
            stripped = line.lstrip()
            if stripped.startswith("<b7-memory"):
                start = offset + len(line) - len(stripped)
            else:
                inline = re.search(r"<b7-memory>[ \t]*\{.*</b7-memory>[ \t]*\r?\n?$", line)
                start = offset + inline.start() if inline else None
            if start is not None:
                return output[:start].strip(), output[start + len("<b7-memory"):].strip()
        offset += len(line)
    return None


async def complete_memory(messages):
    """Exactly one request; malformed/truncated output never authorizes a write."""
    from .memory_decisions import _unique_json
    output = await complete(StructuredMessages(messages))
    usage = getattr(output, "usage", {})
    # The user reply is ordinary text, independent of an optional memory footer.
    # Never force Groq JSON mode for the conversational response. A broken footer
    # is discarded wholesale, not exposed and never executed.
    parts = _split_memory_footer(output)
    if parts is not None:
        reply, footer = parts
        if reply:
            decisions = None
            try:
                if getattr(output, "finish_reason", None) == "length":
                    raise ValueError("Incomplete memory footer")
                if not footer.startswith(">") or not footer.endswith("</b7-memory>"):
                    raise ValueError("Invalid memory footer")
                raw = footer[1:-len("</b7-memory>")].strip()
                if len(raw.encode()) > 16384:
                    raise ValueError("Memory footer too large")
                from .memory_decisions import DecisionBatch
                parsed = json.loads(raw, object_pairs_hook=_unique_json)
                DecisionBatch.model_validate_json(json.dumps(parsed))
                decisions = json.dumps(parsed)
            except (ValueError, TypeError, RecursionError):
                provider_event("decision_schema", outcome="ignored", **getattr(output, "metadata", {}))
            return MemoryCompletion(reply, decisions, usage)
        raise ProviderUnavailable(category="structured_schema", completion=output)
    # A fenced answer is ordinary Markdown. Still reject a fenced copy of
    # the legacy internal envelope rather than showing its decisions.
    if re.match(r"^(?:\x60{3,}|~{3,})", output):
        internal = re.match(r'^(?:\x60{3,}|~{3,})[^\r\n]*\s+\{\s*"(?:reply|decisions|proposals)"\s*:', output)
        if internal:
            raise ProviderUnavailable(category="structured_json", completion=output)
        if getattr(output, "finish_reason", None) == "length":
            raise ProviderUnavailable(category="completion_limit", completion=output)
        return MemoryCompletion(str(output), usage=usage)
    shape = {"content_chars": len(output), "finish": getattr(output, "finish_reason", None)
             if getattr(output, "finish_reason", None) in {"stop", "length", "content_filter", "tool_calls"} else "other"}
    shape.update({k: v for k, v in usage.items() if k in {"prompt_tokens", "completion_tokens"}
                  and type(v) is int and v >= 0})
    # Metadata is produced locally, never copied from arbitrary response keys.
    output_metadata = {**getattr(output, "metadata", {}), "response_shape": shape}
    if isinstance(output, Completion):
        output.metadata = output_metadata
    else:
        output = Completion(output, usage=usage, metadata=output_metadata)
    category = "structured_json"
    try:
        if getattr(output, "finish_reason", None) == "length":
            category = "completion_limit"
            raise ValueError("Incomplete envelope")
        if len(output.encode()) > 24576:
            category = "structured_size"
            raise ValueError("Incomplete envelope")
        envelope = json.loads(output, object_pairs_hook=_unique_json)
        shape["root"] = "object" if isinstance(envelope, dict) else "non_object"
        if isinstance(envelope, dict):
            value = envelope.get("reply")
            shape["reply"] = ("missing" if "reply" not in envelope else "null" if value is None else
                              "non_text" if not isinstance(value, str) else "blank" if not value.strip() else
                              "oversize" if len(value) > 8000 else "text")
            shape["decisions_present"] = "decisions" in envelope
        category = "structured_schema"
        valid_reply = (isinstance(envelope, dict) and isinstance(envelope.get("reply"), str)
                       and 0 < len(envelope["reply"].strip()) <= 8000)
        if (not isinstance(envelope, dict) or set(envelope) != {"reply", "decisions"}
                or not isinstance(envelope["reply"], str) or not envelope["reply"].strip()
                or len(envelope["reply"]) > 8000):
            if valid_reply:
                provider_event(category, outcome="ignored", **getattr(output, "metadata", {}))
                return MemoryCompletion(envelope["reply"].strip(), usage=usage)
            raise ValueError("Invalid envelope")
        from .memory_decisions import DecisionBatch
        try:
            DecisionBatch.model_validate_json(json.dumps(envelope["decisions"]))
        except ValueError:
            provider_event("decision_schema", outcome="ignored", **getattr(output, "metadata", {}))
            return MemoryCompletion(envelope["reply"].strip(), usage=usage)
        return MemoryCompletion(envelope["reply"].strip(), json.dumps(envelope["decisions"]), usage)
    except (ValueError, TypeError, RecursionError):
        # Preserve legacy plain replies, but never report a failed structured
        # generation as a successful conversational reply or parse partial JSON.
        reply = str(output).strip()
        if reply.startswith(("{", "[", "```")) or category in {"completion_limit", "structured_size", "structured_schema"}:
            raise ProviderUnavailable(category=category, completion=output) from None
        provider_event(category, outcome="ignored", **getattr(output, "metadata", {}))
        return MemoryCompletion(reply, usage=usage)


def api_key() -> str:
    return os.getenv("GROQ_API_KEY", "").strip()


async def complete(messages: list[dict[str, str]]) -> str:
    model = os.getenv("GROQ_MODEL", "").strip() or "qwen/qwen3.8-27b"
    budget = rate_limits.request_budget(messages, MAX_COMPLETION_TOKENS)
    key = rate_limits.cooldown.key(api_key(), model)
    wait = rate_limits.cooldown.remaining(key)
    if wait:
        provider_budget("cooldown", budget)
        raise ProviderUnavailable(category="rate_limit", outcome="cooldown",
            completion=Completion("", metadata={"retry_after_seconds": wait}))
    result = None
    try:
        async with httpx.AsyncClient(timeout=45.0) as client:
            provider_budget("send", budget)
            result = await client.post(
                API_URL,
                headers={"Authorization": f"Bearer {api_key()}"},
                json={
                    "model": model,
                    "messages": messages,
                    "temperature": 0.7,
                    # Headroom for requested explanations; brevity is controlled by personality.
                    "max_completion_tokens": MAX_COMPLETION_TOKENS,
                },
            )
            result.raise_for_status()
            try:
                payload = result.json()
            except (ValueError, RecursionError):
                raise ProviderUnavailable(category="response_json", response=result) from None
            try:
                choice = payload["choices"][0]
                answer = choice["message"]["content"]
                if not isinstance(answer, str) or not answer.strip():
                    raise ValueError("Empty model output")
                completion = Completion(answer.strip(), payload.get("usage"), choice.get("finish_reason"),
                                        safe_metadata(result))
                provider_budget("response", budget, completion.usage, completion.metadata.get("rate_limits"))
                return completion
            except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                raise ProviderUnavailable(category="response_schema", response=result) from None
    except httpx.TimeoutException:
        raise ProviderUnavailable(category="timeout", response=result) from None
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 429:
            metadata = safe_metadata(exc.response)
            rate_limits.cooldown.block(key, metadata.get("retry_after_seconds") or 1)
        raise ProviderUnavailable(category="rate_limit" if exc.response.status_code == 429 else
                                  "timeout" if exc.response.status_code == 504 else "upstream_http",
                                  response=exc.response) from None
    except httpx.RequestError:
        raise ProviderUnavailable(category="network", response=result) from None
    except httpx.HTTPError:
        raise ProviderUnavailable(category="network", response=result) from None
