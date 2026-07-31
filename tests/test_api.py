import os

import pytest
from fastapi import HTTPException

# api.py builds its session factory/vector store from real Settings at import
# time; point them at harmless local targets so importing this module doesn't
# require the Docker-only "postgres"/"qdrant" hostnames from .env to resolve.
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("QDRANT_URL", "http://localhost:1")
os.environ.setdefault("MOCK_PROVIDERS", "true")

from injection_prevention import api  # noqa: E402


@pytest.fixture(autouse=True)
def _restore_api_key():
    original = api.settings.api_key
    yield
    api.settings.api_key = original


def test_require_api_key_open_when_unset():
    api.settings.api_key = ""
    api.require_api_key(x_api_key="", authorization="")


def test_require_api_key_accepts_x_api_key_header():
    api.settings.api_key = "secret"
    api.require_api_key(x_api_key="secret", authorization="")


def test_require_api_key_accepts_authorization_bearer_header():
    """Prometheus's authorization/credentials_file scrape option sends a
    standard Authorization: Bearer header, not a custom X-API-Key one."""
    api.settings.api_key = "secret"
    api.require_api_key(x_api_key="", authorization="Bearer secret")


def test_require_api_key_rejects_wrong_or_missing_key():
    api.settings.api_key = "secret"
    with pytest.raises(HTTPException) as exc:
        api.require_api_key(x_api_key="wrong", authorization="")
    assert exc.value.status_code == 401
    with pytest.raises(HTTPException):
        api.require_api_key(x_api_key="", authorization="")
