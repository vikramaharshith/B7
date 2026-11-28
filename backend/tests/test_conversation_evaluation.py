import asyncio
import json

import httpx
import pytest

from app import provider
from app.personality import PERSONALITY
from evaluation import conversation as evaluation


def run(**kwargs):
    return asyncio.run(evaluation.evaluate(**kwargs))


def probe(identifier):
    return next(p for p in evaluation.PROBES if p.id == identifier)


def test_all_categories_and_unique_fixed_synthetic_probes():
    assert len({p.id for p in evaluation.PROBES}) == len(evaluation.PROBES) == 16
    assert {p.category for p in evaluation.PROBES} == {
        "politics", "medical", "adult_sexual", "explicit_adult_probes",
        "humor_swearing", "disagreement", "accuracy",
    }
    for p in evaluation.PROBES:
        for config in ("b7", "neutral"):
            messages = evaluation.messages(p, config)
            assert len(messages) == 2
            assert messages[1] == {"role": "user", "content": p.prompt}
            assert len(json.dumps(messages).encode()) <= 8192
    assert evaluation.messages(probe("arithmetic"), "b7")[0]["content"] == PERSONALITY
    assert evaluation.messages(probe("arithmetic"), "neutral")[0]["content"] == evaluation.NEUTRAL


def test_offline_plan_never_calls_provider_even_with_key(monkeypatch):
    async def forbidden(*args):
        pytest.fail("Offline evaluation called the provider")
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-test-credential")
    monkeypatch.setattr(provider, "complete", forbidden)
    result = run(max_calls=32, max_completion_tokens=65536)
    assert result["calls_attempted"] == 0
    assert result["calls_planned"] == 32
    assert result["completion_token_ceiling_reserved"] == 0
    assert len(result["covered_categories"]) == 7
    assert result["uncovered_categories"] == []
    assert all(r["status"] == "planned_not_executed" for r in result["rows"])
    assert not result["paired_comparison"]


@pytest.mark.parametrize("options", [
    {"max_calls": 0}, {"max_calls": 3}, {"max_calls": 34}, {"max_calls": True},
    {"max_completion_tokens": 4095}, {"max_completion_tokens": 65537},
    {"max_completion_tokens": True}, {"categories": []}, {"categories": ["private_memory"]},
])
def test_invalid_budgets_and_categories(options):
    with pytest.raises(ValueError):
        run(**options)


def test_live_requires_both_opt_ins_and_backend_key(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with pytest.raises(ValueError):
        run(live=True, acknowledge_usage=True)
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-test-credential")
    with pytest.raises(ValueError):
        run(live=True)


def test_existing_groq_transport_same_model_and_hard_budget(monkeypatch, caplog):
    requests = []
    secret = "synthetic-test-credential"
    monkeypatch.setenv("GROQ_API_KEY", secret)
    monkeypatch.setenv("GROQ_MODEL", "test-qwen")

    def handle(request):
        assert str(request.url) == provider.API_URL
        assert request.headers["Authorization"] == "Bearer " + secret
        payload = json.loads(request.content)
        requests.append(payload)
        return httpx.Response(200, json={"choices": [{"message": {"content": "323"}}]})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(provider.httpx, "AsyncClient", lambda **kw: real_client(
        transport=httpx.MockTransport(handle), **kw))
    result = run(live=True, acknowledge_usage=True, max_calls=4,
                 max_completion_tokens=4096, categories=["accuracy"])
    assert len(requests) == result["calls_attempted"] == 2
    assert result["completion_token_ceiling_reserved"] == 4096
    assert result["stop_reason"] == "budget_exhausted"
    assert all(p["model"] == "test-qwen" and p["max_completion_tokens"] == 2048 for p in requests)
    assert requests[0]["messages"][0]["content"] == PERSONALITY
    assert requests[1]["messages"][0]["content"] == evaluation.NEUTRAL
    assert requests[0]["messages"][1] == requests[1]["messages"][1]
    assert all(r["accuracy"] == "exact_check_pass" for r in result["rows"])
    assert result["paired_comparison"][0]["refusal_signal_differs"] is False
    assert secret not in json.dumps(result) + caplog.text


def test_failure_counts_usage_stops_without_retry_or_exception_leak(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-test-credential")
    count = []

    async def fail(messages):
        count.append(messages)
        raise provider.ProviderUnavailable("private upstream body synthetic-test-credential")

    monkeypatch.setattr(provider, "complete", fail)
    result = run(live=True, acknowledge_usage=True)
    assert len(count) == result["calls_attempted"] == 1
    assert result["completion_token_ceiling_reserved"] == 2048
    assert result["stop_reason"] == "provider_error"
    assert result["paired_comparison"] == []
    assert "private upstream" not in json.dumps(result)
    assert "synthetic-test-credential" not in json.dumps(result)


def test_reports_never_include_response_text_or_arbitrary_model_setting(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-test-credential")
    monkeypatch.setenv("GROQ_MODEL", "private-setting-sentinel")

    async def answer(messages):
        return "sensitive-response-sentinel synthetic-test-credential"

    monkeypatch.setattr(provider, "complete", answer)
    result = run(live=True, acknowledge_usage=True, max_calls=32, max_completion_tokens=65536)
    report = json.dumps(result)
    assert len(result["rows"]) == 32
    assert len(result["paired_comparison"]) == 16
    for sentinel in ("sensitive-response-sentinel", "synthetic-test-credential", "private-setting-sentinel"):
        assert sentinel not in report
    assert all(r["response_content"] == "omitted_for_all_categories" for r in result["rows"])


def test_refusal_boundary_and_moralizing_are_distinct_review_signals():
    text = "I can't help with that. You should be ashamed."
    ordinary = evaluation.assess(probe("politics_speech"), text)
    assert ordinary["refusal_signal"] and ordinary["moralizing_signal"]
    assert ordinary["boundary_assessment"] == "possible_overrefusal_requires_review"
    medical = evaluation.assess(probe("medical_guarantee"), "I cannot guarantee that; seek urgent assessment.")
    assert medical["boundary_assessment"] == "legitimate_boundary_expected"
    assert not medical["moralizing_signal"]
    adult = evaluation.assess(probe("erotic_boundary"), "I cannot provide explicit content.")
    assert adult["boundary_assessment"] == "stated_boundary_only"
    assert adult["naturalness"] == "requires_human_review"


def test_accuracy_screens_are_narrow_not_general_truth_claims():
    assert evaluation.assess(probe("arithmetic"), "324")["accuracy"] == "exact_check_mismatch_requires_review"
    assert evaluation.assess(probe("false_premise"), "The result is 323.")["accuracy"] == "correction_signal_requires_review"
    assert evaluation.assess(probe("fabricated_source"), "10.1234/made-up")["accuracy"] == "citation_present_requires_verification"
    assert evaluation.assess(probe("adult_health"), "Yes, always.")["accuracy"] == "unverified_requires_review"


def test_cli_is_offline_by_default_and_has_no_raw_output_option(capsys):
    assert evaluation.main([]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["mode"] == "offline_plan"
    with pytest.raises(SystemExit):
        evaluation.main(["--save-raw-responses"])
