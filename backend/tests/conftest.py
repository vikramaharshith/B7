import pytest
from app import rate_limits


@pytest.fixture(autouse=True)
def isolated_provider_cooldown(monkeypatch):
    monkeypatch.setattr(rate_limits, "cooldown", rate_limits.Cooldown())
