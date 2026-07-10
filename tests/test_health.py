"""Tests for the /health endpoint."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_returns_200():
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200


def test_health_shape():
    body = client.get("/api/v1/health").json()
    assert body["status"] == "ok"
    assert "version" in body
    assert "app" in body
    assert "model_provider" in body
    assert "retrieval_provider" in body


def test_health_does_not_expose_credentials():
    body = client.get("/api/v1/health").json()
    text = str(body)
    # Ensure no API keys, project IDs, or sensitive env vars leak
    assert "GEMINI_API_KEY" not in text
    assert "api_key" not in text.lower() or "api_key" not in str(body.values())


def test_health_model_provider_is_local_fallback():
    """Without Gemini credentials, provider must be the local fallback."""
    body = client.get("/api/v1/health").json()
    assert "local-fallback" in body["model_provider"]


def test_health_retrieval_provider_is_local():
    body = client.get("/api/v1/health").json()
    assert "local" in body["retrieval_provider"].lower()
    assert body["retrieval_provider_status"] == "ok"


def test_root_returns_app_info():
    resp = client.get("/")
    assert resp.status_code == 200
    body = resp.json()
    assert "docs" in body
    assert "health" in body


def test_docs_available():
    resp = client.get("/docs")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
