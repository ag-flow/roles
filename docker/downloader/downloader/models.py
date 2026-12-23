"""Demande adressée au service. Tout ce qui n'est pas reconnu est refusé."""

from __future__ import annotations

from typing import Literal, Self
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from downloader.platforms import PLATFORMS

_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"


class TaskRequest(BaseModel):
    """Énumérer une adresse (`discover`) ou en tirer l'audio (`download`)."""

    model_config = ConfigDict(extra="forbid")

    task_id: str = Field(max_length=64)
    platform: Literal["youtube", "instagram", "tiktok"]
    command: Literal["discover", "download"]
    url: str = Field(max_length=2048)
    # Identifiant et préfixe forment un chemin de fichier : aucun séparateur
    # ni `..` ne peut passer ces motifs.
    item_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    prefix: str | None = Field(default=None, pattern=rf"^{_UUID}/v2/{_UUID}/$")
    max_items: int = Field(default=100, ge=1, le=5000)
    cookies_b64: SecretStr | None = None

    @field_validator("url")
    @classmethod
    def _complete_scheme(cls, value: str) -> str:
        return value if "://" in value else f"https://{value}"

    @model_validator(mode="after")
    def _check(self) -> Self:
        parsed = urlparse(self.url)
        host = (parsed.hostname or "").lower()
        allowed = PLATFORMS[self.platform].hosts
        if parsed.scheme not in ("http", "https") or not any(
            host == domain or host.endswith(f".{domain}") for domain in allowed
        ):
            raise ValueError(f"adresse étrangère à {self.platform}")
        if self.command == "download" and not (self.item_id and self.prefix):
            raise ValueError("item_id et prefix sont requis pour un téléchargement")
        return self
