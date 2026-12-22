"""Tests de l'adaptateur MCP `roles__get_result`."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID, uuid4

import pytest

from role_builder.config import TENANT_ID_DEFAULT
from role_builder.mcp_server.tools import result as tool
from role_builder.schemas.results import ItemResult
from role_builder.services.acquisition.errors import AcquisitionError


@pytest.fixture(autouse=True)
def _stub_db_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tool.db_pool, "_pool", object(), raising=False)


async def test_result_is_a_json_serialisable_object(monkeypatch: pytest.MonkeyPatch) -> None:
    item_id = uuid4()

    async def _fake(received: UUID, *, tenant_id: UUID, **_: Any) -> ItemResult:
        assert (received, tenant_id) == (item_id, TENANT_ID_DEFAULT)
        return ItemResult(item_id=received, status="succeeded", result={"segments": []})

    monkeypatch.setattr(tool, "_get_result", _fake)

    payload = await tool.get_result(str(item_id))

    assert json.loads(json.dumps(payload))["item_id"] == str(item_id)
    assert payload["result"] == {"segments": []}


@pytest.mark.parametrize("code", ["UNKNOWN_ITEM", "RESULT_EXPIRED"])
async def test_business_error_is_returned_in_the_payload(
    monkeypatch: pytest.MonkeyPatch, code: str
) -> None:
    async def _fake(*_: Any, **__: Any) -> ItemResult:
        raise AcquisitionError(code, "message")

    monkeypatch.setattr(tool, "_get_result", _fake)

    assert (await tool.get_result(str(uuid4())))["error"]["code"] == code


async def test_malformed_item_id_is_a_business_error() -> None:
    assert (await tool.get_result("pas-un-uuid"))["error"]["code"] == "INVALID_ITEM_ID"
