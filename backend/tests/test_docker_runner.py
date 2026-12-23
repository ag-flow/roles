"""services.docker_runner : passage des variables à `docker run`."""

from __future__ import annotations

from pathlib import Path

from role_builder.services.docker_runner import env_file


def test_env_file_is_private_then_erased() -> None:
    with env_file({"A": "1", "B": "x=y"}) as path:
        assert Path(path).read_text(encoding="utf-8") == "A=1\nB=x=y\n"
        assert Path(path).stat().st_mode & 0o777 == 0o600

    assert not Path(path).exists()
