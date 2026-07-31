import os

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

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


def test_ingest_rejects_upload_over_the_configured_size_limit(tmp_path):
    api.settings.api_key = ""
    original_data_dir = api.settings.data_dir
    original_max_bytes = api.settings.max_upload_bytes
    api.settings.data_dir = tmp_path
    api.settings.max_upload_bytes = 100
    try:
        client = TestClient(api.app)
        oversized = b"%PDF-1.4\n" + b"0" * 1000
        response = client.post(
            "/v1/documents/ingest",
            files={"file": ("big.pdf", oversized, "application/pdf")},
        )
        assert response.status_code == 413
        assert list((tmp_path / "raw").glob("*.upload")) == []
        assert list((tmp_path / "raw").glob("*.pdf")) == []
    finally:
        api.settings.data_dir = original_data_dir
        api.settings.max_upload_bytes = original_max_bytes
