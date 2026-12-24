"""Freine les essais de mots de passe : un seul à la fois par identifiant.

En mémoire : le backend est unique.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

_THROTTLE_AFTER = 3
_BASE_DELAY_S = 0.5
_MAX_DELAY_S = 8.0
_MAX_WAITING = 5
# Identifiants suivis : sans plafond, des noms inventés rempliraient la mémoire.
_MAX_TRACKED = 10_000


class TooManyAttemptsError(Exception):
    """Trop d'essais attendent déjà leur tour pour cet identifiant."""


@dataclass
class _Queue:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    size: int = 0


_failed_attempts: dict[str, int] = {}
_queues: dict[str, _Queue] = {}


def _key(username: str) -> str:
    # Le compte se retrouve sans égard à la casse : compter chaque graphie à part
    # rendrait des essais sans délai à qui change une majuscule.
    return username.strip().lower()


def _delay(key: str) -> float:
    extra = _failed_attempts.get(key, 0) - _THROTTLE_AFTER
    if extra < 0:
        return 0.0
    # Exposant borné : une longue série d'échecs le ferait déborder, et ce compte ne
    # pourrait plus se connecter.
    return min(_BASE_DELAY_S * 2 ** min(extra, 10), _MAX_DELAY_S)


@asynccontextmanager
async def attempt(username: str) -> AsyncIterator[None]:
    """Attend son tour, puis le délai dû aux échecs précédents.

    Avant la vérification, et non après : sinon des essais envoyés ensemble
    seraient tous vérifiés aussitôt, et le bon mot de passe répondrait sans délai.
    """
    key = _key(username)
    queue = _queues.setdefault(key, _Queue())
    if queue.size >= _MAX_WAITING:
        raise TooManyAttemptsError
    queue.size += 1
    try:
        async with queue.lock:
            await asyncio.sleep(_delay(key))
            yield
    finally:
        queue.size -= 1
        if queue.size == 0:
            del _queues[key]


def record_failure(username: str) -> None:
    key = _key(username)
    # Retiré puis remis : le plus ancien, premier du dictionnaire, est celui qu'on oublie.
    _failed_attempts[key] = _failed_attempts.pop(key, 0) + 1
    if len(_failed_attempts) > _MAX_TRACKED:
        del _failed_attempts[next(iter(_failed_attempts))]


def record_success(username: str) -> None:
    _failed_attempts.pop(_key(username), None)
