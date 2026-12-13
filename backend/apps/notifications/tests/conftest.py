import pytest

from apps.notifications import jobs


@pytest.fixture
def registry(monkeypatch):
    """An isolated job registry so tests never touch the real jobs."""
    monkeypatch.setattr(jobs, "REGISTRY", {})
    return jobs.REGISTRY
