"""Faux yt-dlp : un vrai exécutable, pour éprouver aussi le lancement du processus."""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from downloader import runner


@pytest.fixture
def fake_yt_dlp(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[[str], Path]:
    """Remplace yt-dlp par `body`, qui dispose de `args` et de `out(nom, octets)`.

    Rend le fichier où les arguments reçus sont consignés.
    """
    log = tmp_path / "args.txt"

    def install(body: str) -> Path:
        script = tmp_path / "fake.py"
        script.write_text(
            "import sys, time, pathlib\n"
            "args = sys.argv[1:]\n"
            f"pathlib.Path({str(log)!r}).write_text('\\n'.join(args))\n"
            "def out(ext, data):\n"
            "    pathlib.Path(args[args.index('-o') + 1].replace('%(ext)s', ext))"
            ".write_bytes(data)\n" + body
        )
        fake = runner.YtDlp((sys.executable, str(script)), "2020.01.01")
        monkeypatch.setattr(runner, "active", fake)
        return log

    return install
