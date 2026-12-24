"""Durées de conservation choisies à l'écran, appliquées sans redémarrage."""

from __future__ import annotations

import asyncpg

from role_builder.config import settings
from role_builder.db_helpers.instance_settings import db_get_retention


async def apply_saved_retention(*, pool: asyncpg.Pool) -> None:
    """Remplace les valeurs du serveur par celles enregistrées, s'il y en a.

    Écrit dans `settings`, que lisent déjà la purge et la lecture des résultats :
    suffisant parce que le backend est unique.
    """
    for name, value in (await db_get_retention(pool=pool) or {}).items():
        setattr(settings, name, value)
