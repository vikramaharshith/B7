from app import rate_limits
from app import provider
import httpx
import pytest


@pytest.mark.parametrize("value,expected", [("1m2.5s", 63), ("250ms", 1), ("1h2m", 3720),
    ("secret", None), ("-1s", None), ("999999h", None)])
def test_bounded_reset_durations(value, expected):
    assert rate_limits.duration(value) == expected


def test_reset_fallback_only_uses_exhausted_buckets():
    result = provider.safe_metadata(httpx.Response(429, headers={
        "x-ratelimit-remaining-tokens": "0", "x-ratelimit-reset-tokens": "2.5s",
        "x-ratelimit-limit-tokens": "8000", "x-ratelimit-remaining-requests": "999",
        "x-ratelimit-reset-requests": "23h"}))
    assert result["retry_after_seconds"] == 3
    assert result["rate_limits"]["limit_tokens"] == 8000


def test_cooldown_scoping_and_expiry():
    now = [10.0]
    gate = rate_limits.Cooldown(lambda: now[0])
    key = gate.key("synthetic-credential", "model")
    gate.block(key, 5)
    assert gate.remaining(key) == 5
    assert gate.remaining(gate.key("another-credential", "model")) == 0
    assert gate.remaining(gate.key("synthetic-credential", "another-model")) == 0
    now[0] += 6
    assert gate.remaining(key) == 0


def test_429_wait_blocks_duplicate_calls_without_retry(monkeypatch):
    import asyncio
    calls = []
    now = [0.0]
    monkeypatch.setattr(rate_limits, "cooldown", rate_limits.Cooldown(lambda: now[0]))
    original = httpx.AsyncClient
    def transport(request):
        calls.append(1)
        return httpx.Response(429, headers={"retry-after": "20"})
    monkeypatch.setattr(provider.httpx, "AsyncClient", lambda **kwargs:
        original(transport=httpx.MockTransport(transport), **kwargs))
    async def attempt():
        with pytest.raises(provider.ProviderUnavailable) as error:
            await provider.complete([{"role": "user", "content": "synthetic"}])
        return error.value
    assert asyncio.run(attempt()).metadata["retry_after_seconds"] == 20
    assert asyncio.run(attempt()).metadata["retry_after_seconds"] == 20
    assert len(calls) == 1
    now[0] += 21
    asyncio.run(attempt())
    assert len(calls) == 2


def test_429_with_full_header_buckets_honors_reported_rpm_wait():
    result = provider.safe_metadata(httpx.Response(429, headers={
        "x-ratelimit-limit-requests": "1000", "x-ratelimit-remaining-requests": "999",
        "x-ratelimit-reset-requests": "87s", "x-ratelimit-limit-tokens": "8000",
        "x-ratelimit-remaining-tokens": "8000", "x-ratelimit-reset-tokens": "1s"}, json={
        "error": {"code": "rate_limit_exceeded", "message":
            "Rate limit reached for model in organization on requests per minute (RPM): "
            "Limit 30, Used 30, Requested 1. Please try again in 2.1s."}}))
    assert result["retry_after_seconds"] == 3
    assert result["rate_limits"]["reported_window"] == "RPM"
    assert result["rate_limits"]["reported_requested"] == 1


def test_tpm_rejection_can_have_positive_remaining_without_reducing_completion_cap():
    result = provider.safe_metadata(httpx.Response(429, headers={
        "x-ratelimit-remaining-tokens": "3000", "x-ratelimit-reset-tokens": "10s"}, json={
        "error": {"code": "rate_limit_exceeded", "message":
            "Rate limit reached for model on tokens per minute (TPM): "
            "Limit 8000, Used 5000, Requested 3500. Please try again in 10s."}}))
    assert result["retry_after_seconds"] == 10
    assert result["rate_limits"]["reported_requested"] > result["rate_limits"]["remaining_tokens"]
