"""Erreur métier — format uniforme {code, message, details}, commun au REST et au MCP."""

from __future__ import annotations

from typing import Any


class AcquisitionError(Exception):
    """Erreur métier portant un code stable, que les routes et les outils MCP traduisent."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {"error": {"code": self.code, "message": self.message, "details": self.details}}
