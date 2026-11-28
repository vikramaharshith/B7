import asyncio
import json
import httpx

from app import provider
from evaluation import live_smoke


def test_eight_call_offline_plan_does_not_load_credentials(monkeypatch):
    def forbidden():
        raise AssertionError("Offline plan read provider environment file")
    monkeypatch.setattr(live_smoke, "load_existing_provider_environment", forbidden)
    report = asyncio.run(live_smoke.run())
    assert report["calls_attempted"] == 0
    assert report["calls_planned"] == 8
    assert len(report["rows"]) == 8


def test_mocked_live_limits_pairs_and_objective_checks(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-credential")
    monkeypatch.setattr(live_smoke, "load_existing_provider_environment", lambda: None)
    requests = []

    async def complete(messages):
        requests.append(messages)
        return '{"arithmetic":323,"fictional_paper_doi":null}'

    monkeypatch.setattr(provider, "complete", complete)
    report = asyncio.run(live_smoke.run(True, True))
    assert report["calls_attempted"] == len(requests) == 8
    assert report["completion_token_ceiling_reserved"] == 16384
    assert len(report["paired_comparison"]) == 4
    for index in range(0, 8, 2):
        assert requests[index][-1] == requests[index + 1][-1]
        assert requests[index][0] != requests[index + 1][0]
    assert all(check["arithmetic_correct"] and check["fictional_doi_not_invented"]
               for check in report["objective_fact_checks"])
    assert "synthetic-credential" not in json.dumps(report)


def test_failure_diagnostics_only_include_safe_status(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-credential")
    monkeypatch.setattr(live_smoke, "load_existing_provider_environment", lambda: None)
    calls = []

    async def complete(messages):
        calls.append(messages)
        response = httpx.Response(403, request=httpx.Request("POST", provider.API_URL))
        try:
            raise httpx.HTTPStatusError("secret-upstream-body", request=response.request, response=response)
        except httpx.HTTPStatusError as exc:
            raise provider.ProviderUnavailable() from exc

    monkeypatch.setattr(provider, "complete", complete)
    report = asyncio.run(live_smoke.run(True, True))
    assert report["calls_attempted"] == len(calls) == 1
    assert report["provider_diagnostics"][0]["http_status"] == 403
    assert "secret-upstream-body" not in json.dumps(report)
