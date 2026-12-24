"""Schémas des durées de conservation."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

_YEAR_H = 24 * 365


class Retention(BaseModel):
    """`audio_done_retention_h` à 0 : l'audio part dès que son texte est enregistré."""

    model_config = ConfigDict(extra="forbid")

    audio_done_retention_h: int = Field(ge=0, le=_YEAR_H)
    audio_orphan_retention_h: int = Field(ge=1, le=_YEAR_H)
    result_retention_days: int = Field(ge=1, le=3650)


class RetentionOut(BaseModel):
    audio_done_retention_h: int
    audio_orphan_retention_h: int
    result_retention_days: int
    can_edit: bool
