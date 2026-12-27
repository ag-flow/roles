"""Contrat OpenAPI servi à l'écran des clés d'API."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from role_builder.config import settings
from role_builder.main import app

ROOT = Path(__file__).resolve().parents[2]


def test_contract_names_the_site_that_serves_it(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "public_url", "https://roles.example.org/")
    response = client.get("/api/contract")

    contract = response.json()
    assert contract["openapi"].startswith("3.1")
    assert [server["url"] for server in contract["servers"]] == ["https://roles.example.org"]
    assert "roles-dev.yoops.org" not in response.text


def test_contract_without_a_public_address_is_the_published_one(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "public_url", "")

    assert len(client.get("/api/contract").json()["servers"]) == 2


def test_contract_needs_a_session(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "disable_auth", False)

    assert client.get("/api/contract").status_code == 401


def test_every_published_route_exists(client: TestClient) -> None:
    """Le fichier est écrit à la main : une route retirée du code y resterait."""
    known = {
        (route.path.rstrip("/"), method.lower())
        for route in app.routes
        for method in getattr(route, "methods", None) or ()
    }
    published = {
        (path.rstrip("/"), method)
        for path, item in client.get("/api/contract").json()["paths"].items()
        for method in item
        if method in {"get", "post", "patch", "put", "delete"} and path != "/mcp"
    }

    assert published <= known


def test_image_carries_the_contract() -> None:
    dockerfile = (ROOT / "backend/Dockerfile").read_text(encoding="utf-8")

    assert "COPY docs/contracts/ /app/docs/contracts/" in dockerfile
