"""Rejet des demandes : ce service lance un programme avec une adresse reçue."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from downloader.models import TaskRequest

VALID: dict[str, Any] = {
    "task_id": "t1",
    "platform": "youtube",
    "command": "download",
    "url": "https://www.youtube.com/watch?v=abc",
    "item_id": "abc",
    "prefix": "11111111-1111-1111-1111-111111111111/v2/22222222-2222-2222-2222-222222222222/",
}


@pytest.mark.parametrize(
    ("platform", "url"),
    [
        ("youtube", "https://youtu.be/abc"),
        ("youtube", "https://music.youtube.com/watch?v=abc"),
        ("tiktok", "https://vm.tiktok.com/abc/"),
        ("instagram", "https://www.instagram.com/reel/abc/"),
    ],
)
def test_platform_hosts_are_accepted(platform: str, url: str) -> None:
    assert TaskRequest(**{**VALID, "platform": platform, "url": url}).url == url


def test_missing_scheme_is_completed() -> None:
    assert TaskRequest(**{**VALID, "url": "youtube.com/@x"}).url == "https://youtube.com/@x"


@pytest.mark.parametrize(
    "fault",
    [
        {"url": "http://backend:8000/api"},
        {"url": "https://169.254.169.254/latest"},
        {"url": "https://youtube.com.attaquant.org/x"},
        {"url": "https://youtube.com@attaquant.org/x"},
        {"url": "file:///etc/passwd"},
        {"url": "--exec=id"},
        {"url": "https://www.tiktok.com/@a/video/1"},
        {"item_id": "../../etc/x"},
        {"item_id": None},
        {"prefix": "../../"},
        {"prefix": "/etc/"},
        {"prefix": None},
        {"platform": "vimeo"},
        {"command": "shell"},
        {"inconnu": 1},
    ],
)
def test_unsafe_or_unknown_request_is_refused(fault: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TaskRequest(**{**VALID, **fault})


WEB: dict[str, Any] = {**VALID, "platform": "web"}


@pytest.mark.parametrize(
    "url",
    [
        "https://exemple.fr/v.mp4", "https://exemple.fr/V.MP4", "http://exemple.fr/v.m4v?token=a.b",
        "https://exemple.fr/a/v.1.mpeg", "https://exemple.fr/v.mpg", "https://exemple.fr/v.mov#t=1",
        "https://exemple.fr/%C3%A9t%C3%A9%201.webm", "exemple.fr/v.mp4", "https://exemple.fr/v.mp4;s=1",
    ],
)  # fmt: skip
def test_direct_link_to_a_video_file_is_accepted(url: str) -> None:
    assert TaskRequest(**{**WEB, "url": url}).url.endswith(url)


@pytest.mark.parametrize(
    "fault",
    [
        {"url": "https://exemple.fr/page"},
        {"url": "https://exemple.fr/doc.pdf"},
        {"url": "https://exemple.fr/page?f=v.mp4"},
        {"url": "https://exemple.fr/v.mp4/"},
        {"url": "https://exemple.mp4"},
        {"url": "file:///etc/v.mp4"},
        {"url": "https:///v.mp4"},
        # Aucun compte n'existe pour un site quelconque : rien ne doit lui être envoyé.
        {"url": "https://exemple.fr/v.mp4", "cookies_b64": "QQ=="},
        # Une plateforme connue garde ses seuls domaines.
        {"url": "https://exemple.fr/v.mp4", "platform": "youtube"},
    ],
)
def test_other_link_is_refused_as_a_file(fault: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TaskRequest(**{**WEB, **fault})
