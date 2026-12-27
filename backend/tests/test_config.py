"""Tests for the Settings module."""

from __future__ import annotations

from pathlib import Path

import pytest


def test_settings_loads_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings reads required values from environment variables."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://test:test@localhost/test")

    from role_builder.config import Settings

    s = Settings()
    assert s.database_url == "postgresql://test:test@localhost/test"
    assert s.log_level == "INFO"  # default
    # Sprint 2 Phase C defaults
    assert s.youtube_cookies_b64 == ""
    assert s.instagram_cookies_b64 == ""
    assert s.tiktok_cookies_b64 == ""
    assert s.max_concurrent_scrapers == 5
    # Auth Keycloak — Phase A
    assert s.keycloak_issuer_url == ""
    assert s.keycloak_client_id == ""
    assert s.keycloak_audience == ""
    assert s.disable_auth is False
    # Sprint 6 — Scheduler
    assert s.disable_scheduler is False


def test_settings_sprint2_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sprint 2 env overrides flow into Settings (cookies, cap, image tag)."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://test:test@localhost/test")
    monkeypatch.setenv("YOUTUBE_COOKIES_B64", "yt-cookies")
    monkeypatch.setenv("INSTAGRAM_COOKIES_B64", "ig-cookies")
    monkeypatch.setenv("TIKTOK_COOKIES_B64", "tt-cookies")
    monkeypatch.setenv("MAX_CONCURRENT_SCRAPERS", "12")

    from role_builder.config import Settings

    s = Settings()
    assert s.youtube_cookies_b64 == "yt-cookies"
    assert s.instagram_cookies_b64 == "ig-cookies"
    assert s.tiktok_cookies_b64 == "tt-cookies"
    assert s.max_concurrent_scrapers == 12


def _require_core(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pose les champs obligatoires, pour n'éprouver que le comportement testé."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://test:test@localhost/test")


def test_settings_unknown_env_file_key_is_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Une clef inconnue du .env fait échouer le démarrage (fail closed).

    C'est la régression que extra="ignore" laissait passer : la clef était
    avalée et le défaut s'appliquait, loin de la cause.
    """
    from pydantic import ValidationError

    from role_builder.config import Settings

    _require_core(monkeypatch)
    env_file = tmp_path / ".env"
    # Faute de frappe volontaire sur LOG_LEVEL — valeur discriminante.
    env_file.write_text("LOG_LEVELL=DEBUG\n", encoding="utf-8")

    with pytest.raises(ValidationError) as exc:
        Settings(_env_file=str(env_file))  # type: ignore[call-arg]
    assert any(e["type"] == "extra_forbidden" for e in exc.value.errors())


def test_settings_accepts_compose_only_keys(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """Les clefs du .env qui appartiennent au compose ne bloquent pas le boot.

    Sans leur déclaration dans Settings, extra="forbid" refuserait le fichier
    entier — le .env de la cible est partagé entre compose et le backend.
    """
    from role_builder.config import Settings

    _require_core(monkeypatch)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "POSTGRES_USER=rb_abcd1234\n"
        "POSTGRES_PASSWORD=s3cret-pg\n"
        "POSTGRES_DB=role_builder\n"
        "POSTGRES_PORT=5432\n"
        "BACKEND_PORT=8000\n"
        "FRONTEND_PORT=3000\n"
        "IMAGE_TAG=latest\n"
        "HARPOCRATE_ALLOW_INSECURE=0\n"
        "KEYCLOAK_CLIENT_SECRET=s3cret-kc\n"
        "NEXTAUTH_SECRET=s3cret-na\n"
        "NEXTAUTH_URL=http://localhost:3000\n"
        "NEXT_PUBLIC_API_URL=http://localhost:8000\n",
        encoding="utf-8",
    )

    s = Settings(_env_file=str(env_file))  # type: ignore[call-arg]

    assert s.postgres_user == "rb_abcd1234"
    assert s.backend_port == 8000


def test_settings_compose_secrets_are_not_printable(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Un secret du compose ne doit pas apparaître dans la repr du modèle."""
    from role_builder.config import Settings

    _require_core(monkeypatch)
    env_file = tmp_path / ".env"
    env_file.write_text("POSTGRES_PASSWORD=discriminant-pg-value\n", encoding="utf-8")

    s = Settings(_env_file=str(env_file))  # type: ignore[call-arg]

    assert "discriminant-pg-value" not in repr(s)
    assert s.postgres_password.get_secret_value() == "discriminant-pg-value"


def test_result_retention_defaults_to_thirty_days(
    monkeypatch: pytest.MonkeyPatch, stubbed_env: None
) -> None:
    from role_builder.config import Settings

    monkeypatch.delenv("RESULT_RETENTION_DAYS", raising=False)
    assert Settings(_env_file=None).result_retention_days == 30  # type: ignore[call-arg]


def test_result_retention_is_read_from_environment(
    monkeypatch: pytest.MonkeyPatch, stubbed_env: None
) -> None:
    from role_builder.config import Settings

    monkeypatch.setenv("RESULT_RETENTION_DAYS", "7")
    assert Settings(_env_file=None).result_retention_days == 7  # type: ignore[call-arg]


def test_result_retention_below_one_day_is_refused(
    monkeypatch: pytest.MonkeyPatch, stubbed_env: None
) -> None:
    """Zéro jour supprimerait un résultat avant que l'appelant ait pu le lire."""
    from pydantic import ValidationError

    from role_builder.config import Settings

    monkeypatch.setenv("RESULT_RETENTION_DAYS", "0")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_settings_accepts_the_delivered_env_example(monkeypatch: pytest.MonkeyPatch) -> None:
    """dev-deploy.sh en fait le .env de la cible : une clef non déclarée y bloque le boot."""
    from role_builder.config import Settings

    _require_core(monkeypatch)
    example = Path(__file__).resolve().parents[2] / ".env.example"

    s = Settings(_env_file=str(example))  # type: ignore[call-arg]

    assert s.result_retention_days == 30


def test_settings_no_longer_knows_minio(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from pydantic import ValidationError

    from role_builder.config import Settings

    _require_core(monkeypatch)
    env_file = tmp_path / ".env"
    env_file.write_text("MINIO_ROOT_USER=minioadmin\n", encoding="utf-8")

    with pytest.raises(ValidationError):
        Settings(_env_file=str(env_file))  # type: ignore[call-arg]


def test_unknown_env_key_is_refused_without_showing_its_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://test:test@localhost/test")
    env_file = tmp_path / ".env"
    env_file.write_text("OPENAI_API_KEY=sk-ne-pas-afficher\n", encoding="utf-8")

    from role_builder.config import Settings

    with pytest.raises(ValueError, match="openai_api_key") as refused:
        Settings(_env_file=env_file)  # type: ignore[call-arg]
    assert "sk-ne-pas-afficher" not in str(refused.value)
