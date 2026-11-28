"""Explicit development diagnostics: metadata only, never content or credentials."""
import hashlib
import logging
import os
from pathlib import Path
from uuid import uuid4
from contextvars import ContextVar

TRACE = ContextVar("b7_memory_trace", default="none")

INSTANCE = uuid4().hex
VERSION = hashlib.sha256(b"".join((Path(__file__).parent / name).read_bytes() for name in
    ("chat_memory.py", "main.py", "management.py", "memory_retrieval.py", "memory/store.py", "memory/commands.py", "memory/policy.py", "autonomous_memory.py", "memory_decisions.py", "provider.py"))).hexdigest()[:16]
logger = logging.getLogger("uvicorn.error")


def enabled():
    return os.getenv("B7_MEMORY_DIAGNOSTICS") == "1"


def metadata(service, owner):
    return {"instance": INSTANCE, "code": VERSION, "request": TRACE.get(),
            "database": hashlib.sha256(str(service.directory / owner / "memory.sqlite3").encode()).hexdigest()[:16]}


def event(stage, *, extracted=False, saved=False, retrieved=0, displayed=0):
    if enabled():
        logger.info("B7 memory request=%s stage=%s extracted=%s saved=%s retrieved=%d displayed=%d",
                    TRACE.get(), stage, bool(extracted), bool(saved), int(retrieved), int(displayed))


def provider_event(category, *, outcome="failed", upstream_status=None,
                   upstream_request_id=None, retry_after_seconds=None, upstream_error_code=None, rate_limits=None,
                   response_shape=None):
    """Only sanitized provider metadata; never exception text, headers or bodies."""
    if enabled():
        logger.warning("B7 provider request=%s outcome=%s category=%s upstream_status=%s "
                       "upstream_request_id=%s retry_after_seconds=%s upstream_error_code=%s rate_limits=%s response_shape=%s",
                       TRACE.get(), outcome, category, upstream_status,
                       upstream_request_id, retry_after_seconds, upstream_error_code, rate_limits, response_shape)


def chat_context(messages, history_count, recalled_count):
    if enabled():
        logger.info("B7 context request=%s messages=%d history=%d recalled=%d system=%d input_bytes=%d",
                    TRACE.get(), len(messages), history_count, recalled_count,
                    sum(m["role"] == "system" for m in messages),
                    sum(len(m["content"].encode("utf-8")) for m in messages))


def provider_budget(phase, budget, usage=None, limits=None):
    """Fixed numeric budget/usage/counters only, constructed by trusted Python."""
    if enabled():
        logger.info("B7 budget request=%s phase=%s budget=%s usage=%s rate_limits=%s",
                    TRACE.get(), phase, budget, usage, limits)
