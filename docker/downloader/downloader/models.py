"""Demande adressée au service. Tout ce qui n'est pas reconnu est refusé."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Literal, Self
from urllib.parse import unquote, urlparse

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from downloader.platforms import PLATFORMS

# Même liste que le backend (`platform_detection.py`), qui refuse le reste à la soumission.
_VIDEO_EXTENSIONS = {".mp4", ".m4v", ".mpeg", ".mpg", ".mov", ".webm"}
_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"


class TaskRequest(BaseModel):
    """Énumérer une adresse (`discover`) ou en tirer l'audio (`download`)."""

    model_config = ConfigDict(extra="forbid")

    task_id: str = Field(max_length=64)
    # `web` : lien direct vers un fichier vidéo, sur un site quelconque.
    platform: Literal["youtube", "instagram", "tiktok", "web"]
    command: Literal["discover", "download"]
    url: str = Field(max_length=2048)
    # Identifiant et préfixe forment un chemin de fichier : aucun séparateur
    # ni `..` ne peut passer ces motifs.
    item_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    prefix: str | None = Field(default=None, pattern=rf"^{_UUID}/v2/{_UUID}/$")
    cookies_b64: SecretStr | None = None

    @field_validator("url")
    @classmethod
    def _complete_scheme(cls, value: str) -> str:
        return value if "://" in value else f"https://{value}"

    @model_validator(mode="after")
    def _check(self) -> Self:
        parsed = urlparse(self.url)
        host = (parsed.hostname or "").lower()
        known = _is_video_file(self.url) if self.platform == "web" else self._has_own_host(host)
        if parsed.scheme not in ("http", "https") or not host or not known:
            raise ValueError(f"adresse étrangère à {self.platform}")
        if self.platform == "web" and self.cookies_b64 is not None:
            raise ValueError("aucun cookie ne part vers un site quelconque")
        if self.command == "download" and not (self.item_id and self.prefix):
            raise ValueError("item_id et prefix sont requis pour un téléchargement")
        return self

    def _has_own_host(self, host: str) -> bool:
        domains = PLATFORMS[self.platform].hosts
        return any(host == domain or host.endswith(f".{domain}") for domain in domains)


def _is_video_file(url: str) -> bool:
    path = unquote(urlparse(url).path)
    return not path.endswith("/") and PurePosixPath(path).suffix.lower() in _VIDEO_EXTENSIONS
