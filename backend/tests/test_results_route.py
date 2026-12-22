"""Tests de `GET /api/results/{item_id}`."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from role_builder.config import TENANT_ID_DEFAULT, settings
from role_builder.schemas.results import ItemResult
from role_builder.services.acquisition.errors import AcquisitionError

ITEM_ID = uuid4()


def _stub_service(monkeypatch: pytest.MonkeyPatch, outcome: Any) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    async def _fake(item_id: UUID, **kwargs: Any) -> ItemResult:
        captured.update(kwargs, item_id=item_id)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr("role_builder.routes.results.get_result", _fake)
    return captured


def test_available_result_is_returned(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    captured = _stub_service(
        monkeypatch, ItemResult(item_id=ITEM_ID, status="succeeded", result={"segments": []})
    )

    response = client.get(f"/api/results/{ITEM_ID}")

    assert response.status_code == 200
    assert response.json()["status"] == "succeeded"
    assert response.json()["result"] == {"segments": []}
    assert captured["item_id"] == ITEM_ID
    assert captured["tenant_id"] == TENANT_ID_DEFAULT
    assert captured["now"].tzinfo is not None


@pytest.mark.parametrize(("code", "http"), [("UNKNOWN_ITEM", 404), ("RESULT_EXPIRED", 410)])
def test_business_error_maps_to_http_status(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, code: str, http: int
) -> None:
    _stub_service(monkeypatch, AcquisitionError(code, "message"))

    response = client.get(f"/api/results/{ITEM_ID}")

    assert response.status_code == http
    assert response.json()["detail"]["code"] == code


def test_malformed_item_id_is_refused(client: TestClient) -> None:
    assert client.get("/api/results/pas-un-uuid").status_code == 422


def test_route_requires_authentication(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "disable_auth", False)
    captured = _stub_service(monkeypatch, ItemResult(item_id=ITEM_ID, status="in_progress"))

    assert client.get(f"/api/results/{ITEM_ID}").status_code == 401
    assert captured == {}
