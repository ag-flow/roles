"""Textes saisis par une personne ou envoyés par un programme."""

from __future__ import annotations


def require_printable(value: str) -> str:
    """Refuse les caractères de contrôle : PostgreSQL n'accepte pas le caractère nul."""
    if not value.isprintable():
        raise ValueError("caractère non imprimable refusé")
    return value
