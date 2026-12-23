"""services.download_request : ce que le backend demande au téléchargeur."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from role_builder.config import settings
from role_builder.services import download_request
from role_builder.services.download_request import RequestError, build_request

TENANT, SOURCE, ITEM = uuid4(), uuid4(), uuid4()


def _source(**fields: Any) -> dict[str, Any]:
    return {"id": SOURCE, "platform": "youtube", "url": "https://www.youtube.com/@x", **fields}


def _job(**fields: Any) -> dict[str, Any]:
    base = {"id": uuid4(), "tenant_id": TENANT, "command": "discover", "source_item_id": None}
    return {**base, **fields}


@pytest.fixture(autouse=True)
def _no_instance_cookies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "youtube_cookies_b64", "")


def _with_item(monkeypatch: pytest.MonkeyPatch, item: dict[str, Any] | None) -> None:
    async def fake_get_by_id(item_id: Any, *, pool: Any) -> dict[str, Any] | None:
        assert item_id == ITEM
        return item

    monkeypatch.setattr(download_request.source_items, "get_by_id", fake_get_by_id)


async def test_discover_asks_for_the_source_url() -> None:
    job = _job()

    assert await build_request(job, _source(), pool=object()) == {
        "task_id": str(job["id"]),
        "platform": "youtube",
        "command": "discover",
        "url": "https://www.youtube.com/@x",
    }


async def test_download_asks_for_the_video(monkeypatch: pytest.MonkeyPatch) -> None:
    """BUG-01 : la vidéo n'était pas transmise, le job finissait en succès sans audio."""
    video = "https://www.youtube.com/watch?v=v1"
    _with_item(monkeypatch, {"platform_item_id": "v1", "url": video})

    request = await build_request(
        _job(command="download", source_item_id=ITEM), _source(), pool=object()
    )

    assert request["url"] == video
    assert request["item_id"] == "v1"
    assert request["prefix"] == f"{TENANT}/v2/{SOURCE}/"


@pytest.mark.parametrize("item", [None, {"platform_item_id": "v1", "url": None}])
async def test_download_without_known_url_is_refused(
    monkeypatch: pytest.MonkeyPatch, item: dict[str, Any] | None
) -> None:
    _with_item(monkeypatch, item)

    with pytest.raises(RequestError, match="soumettre à nouveau"):
        await build_request(
            _job(command="download", source_item_id=ITEM), _source(), pool=object()
        )


async def test_account_cookies_win_over_the_instance_ones(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "youtube_cookies_b64", "de-l-instance")
    cred_id, user_id, secret_id = uuid4(), uuid4(), uuid4()

    async def fake_credential(value: Any, *, pool: Any) -> dict[str, Any]:
        assert value == cred_id
        return {"id": cred_id, "user_id": user_id, "secret_id": secret_id}

    class _Store:
        async def read_secret_by_id(self, **kwargs: Any) -> str:
            assert (kwargs["secret_id"], kwargs["user_id"]) == (secret_id, user_id)
            return "du-compte"

    monkeypatch.setattr(download_request, "get_credential_by_id", fake_credential)
    monkeypatch.setattr(download_request, "get_secret_store", lambda: _Store())

    with_account = await build_request(_job(), _source(credentials_id=cred_id), pool=object())
    without = await build_request(_job(), _source(credentials_id=None), pool=object())

    assert with_account["cookies_b64"] == "du-compte"
    assert without["cookies_b64"] == "de-l-instance"
