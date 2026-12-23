"""Passage de variables à `docker run` sans les exposer sur sa ligne de commande."""

from __future__ import annotations

import contextlib
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def env_file(env: dict[str, str]) -> Iterator[str]:
    """Écrit `env` dans un fichier temporaire 0600 pour `docker run --env-file`.

    Passer les secrets (clés SaaS, DATABASE_URL, cookies) en
    `-e K=V` les exposerait sur la ligne de commande du CLI docker, lisible par
    tout process du host (`ps`, `/proc/<pid>/cmdline`). Un env-file 0600, lu par
    docker au démarrage puis supprimé, retire cette exposition. (`docker inspect`
    reste un point d'exposition inhérent aux env Docker.)
    """
    fd, path = tempfile.mkstemp(prefix="rb-env-")  # mkstemp crée en 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            for key, value in env.items():
                handle.write(f"{key}={value}\n")
        yield path
    finally:
        with contextlib.suppress(OSError):
            os.unlink(path)
