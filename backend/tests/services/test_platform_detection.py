"""Tests for services.acquisition.platform_detection — déduction plateforme + INVALID_URL/UNSUPPORTED_PLATFORM."""

from __future__ import annotations

import pytest

from role_builder.services.acquisition.errors import AcquisitionError
from role_builder.services.acquisition.platform_detection import (
    deduce_platform,
    infer_source_type,
)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://youtube.com/@clea-ux", "youtube"),
        ("https://www.youtube.com/@clea-ux", "youtube"),
        ("https://youtu.be/abc123", "youtube"),
        ("https://instagram.com/somehandle", "instagram"),
        ("https://www.tiktok.com/@handle", "tiktok"),
    ],
)
def test_deduce_platform_from_known_hosts(url: str, expected: str) -> None:
    assert deduce_platform(url, platform_hint=None) == expected


def test_deduce_platform_uses_explicit_hint_over_url() -> None:
    assert deduce_platform("https://youtube.com/@x", platform_hint="instagram") == "instagram"


def test_deduce_platform_rejects_unsupported_hint() -> None:
    with pytest.raises(AcquisitionError) as exc_info:
        deduce_platform("https://youtube.com/@x", platform_hint="vimeo")
    assert exc_info.value.code == "UNSUPPORTED_PLATFORM"


def test_deduce_platform_rejects_unknown_host() -> None:
    with pytest.raises(AcquisitionError) as exc_info:
        deduce_platform("https://vimeo.com/12345", platform_hint=None)
    assert exc_info.value.code == "UNSUPPORTED_PLATFORM"


def test_deduce_platform_rejects_unparseable_url() -> None:
    with pytest.raises(AcquisitionError) as exc_info:
        deduce_platform("not-a-url", platform_hint=None)
    assert exc_info.value.code == "INVALID_URL"


def test_deduce_platform_rejects_empty_url() -> None:
    with pytest.raises(AcquisitionError) as exc_info:
        deduce_platform("", platform_hint=None)
    assert exc_info.value.code == "INVALID_URL"


@pytest.mark.parametrize(
    "url",
    [
        "https://revoila.app/visual/revoila-presentation.mp4",
        "https://exemple.fr/VIDEO.MP4",
        "https://exemple.fr/video.mp4?token=abc",
        "https://exemple.fr/v.1.2%20%C3%A9t%C3%A9.mpeg#t=3",
        "https://exemple.fr/v.m4v",
        "https://exemple.fr/v.mpg",
        "https://exemple.fr/v.mov",
        "https://exemple.fr/v.webm",
        "exemple.fr/v.mp4",
        "https://exemple.fr/v.mp4;s=1",
    ],
)
def test_direct_link_to_a_video_file_is_the_web_platform(url: str) -> None:
    assert deduce_platform(url, platform_hint=None) == "web"
    assert infer_source_type("web", url) == "single"


@pytest.mark.parametrize(
    "url",
    [
        "https://exemple.fr/page",
        "https://exemple.fr/doc.pdf",
        "https://exemple.fr/page?fichier=v.mp4",
        "https://exemple.fr/v.mp4/",
        "https://exemple.mp4",
    ],
)
def test_other_address_stays_unsupported(url: str) -> None:
    with pytest.raises(AcquisitionError) as exc_info:
        deduce_platform(url, platform_hint=None)
    assert exc_info.value.code == "UNSUPPORTED_PLATFORM"


def test_known_domain_wins_over_the_file_extension() -> None:
    assert deduce_platform("https://www.tiktok.com/@a/v.mp4", platform_hint=None) == "tiktok"
