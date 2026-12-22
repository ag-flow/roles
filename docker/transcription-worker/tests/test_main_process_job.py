"""Tests pour worker.main::process_job — lecture de l'audio sur le volume local,
suppression après succès uniquement.

Fichier dédié (plutôt que regroupé dans test_main_loop.py) pour rester sous
la limite de 300 lignes par fichier — même convention que les autres fichiers
de test de ce dépôt (chacun autoporteur, fixtures locales dupliquées plutôt
que partagées via conftest.py).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from worker.pivot import PivotTranscript


class _StubProvider:
    """Provider stub : enregistre les appels transcribe + estimate_cost."""

    name = "openai-whisper"

    def __init__(self, pivot: PivotTranscript | None = None) -> None:
        self._pivot = pivot or PivotTranscript(
            provider="openai-whisper",
            model="whisper-1",
            language="fr",
            language_confidence=None,
            duration_s=120.0,
            segments=[],
            metadata={"transcribed_at": "2026-04-26T10:00:00+00:00"},
        )
        self.transcribe_calls: list[dict[str, Any]] = []

    async def transcribe(
        self, audio_path: str, *, language: str | None = None,
        options: dict[str, Any] | None = None,
    ) -> PivotTranscript:
        self.transcribe_calls.append({
            "audio_path": audio_path, "language": language, "options": options,
        })
        return self._pivot

    def estimate_cost(self, duration_s: float) -> float:
        return (duration_s / 60.0) * 0.006

    async def get_remaining_credit(self) -> None:
        return None


class _FailingProvider:
    """Provider stub dont `transcribe` échoue toujours — pour le cas échec."""

    name = "openai-whisper"

    def __init__(self, exc: BaseException) -> None:
        self._exc = exc
        self.transcribe_calls: list[dict[str, Any]] = []

    async def transcribe(
        self, audio_path: str, *, language: str | None = None,
        options: dict[str, Any] | None = None,
    ) -> PivotTranscript:
        self.transcribe_calls.append({"audio_path": audio_path})
        raise self._exc

    def estimate_cost(self, duration_s: float) -> float:
        return 0.0

    async def get_remaining_credit(self) -> None:
        return None


@pytest.fixture()
def stored(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Remplace l'écriture en base (éprouvé sur une vraie base dans test_store_result_db)."""
    from worker import main as wm

    calls: list[dict[str, Any]] = []

    async def fake_store(job_id: Any, **kwargs: Any) -> bool:
        calls.append({"job_id": job_id, **kwargs})
        return True

    monkeypatch.setattr(wm, "store_with_retry", fake_store)
    return calls


def _write_audio(tmp_path: Path, name: str = "abc.mp3") -> Path:
    """Crée un fichier audio réel sous tmp_path, simulant l'écriture du scraper."""
    audio_file = tmp_path / name
    audio_file.write_bytes(b"fake-audio")
    return audio_file


async def test_process_job_reads_audio_from_path(
    tmp_path: Path, stored: list[dict[str, Any]],
) -> None:
    """process_job passe job["audio_path"] tel quel au provider."""
    from worker import main as wm

    audio_file = _write_audio(tmp_path)
    job = {
        "id": uuid4(),
        "source_item_id": uuid4(),
        "audio_path": str(audio_file),
        "language": "fr",
    }
    provider = _StubProvider()

    await wm.process_job(job, provider, pool=object(), settings=wm.settings)

    assert len(provider.transcribe_calls) == 1
    assert provider.transcribe_calls[0]["audio_path"] == str(audio_file)


async def test_audio_file_deleted_after_successful_transcription(
    tmp_path: Path, stored: list[dict[str, Any]],
) -> None:
    """Après un succès complet (résultat stocké), l'audio est supprimé du
    disque partagé : il a fait son office, le retenir gaspillerait l'espace."""
    from worker import main as wm

    audio_file = _write_audio(tmp_path)
    job = {
        "id": uuid4(),
        "source_item_id": uuid4(),
        "audio_path": str(audio_file),
        "language": None,
    }
    provider = _StubProvider()

    await wm.process_job(job, provider, pool=object(), settings=wm.settings)

    assert not audio_file.exists()


async def test_audio_file_kept_when_transcription_fails(
    tmp_path: Path, stored: list[dict[str, Any]],
) -> None:
    """Si la transcription échoue, l'audio reste sur le disque : sinon un
    retry n'aurait plus rien à transcrire. Pas de nettoyage dans un `finally`."""
    from worker import main as wm

    audio_file = _write_audio(tmp_path)
    job = {
        "id": uuid4(),
        "source_item_id": uuid4(),
        "audio_path": str(audio_file),
        "language": None,
    }
    provider = _FailingProvider(RuntimeError("provider boom"))

    with pytest.raises(RuntimeError, match="provider boom"):
        await wm.process_job(job, provider, pool=object(), settings=wm.settings)

    assert audio_file.exists()
    # Aucun des effets de succès n'a eu lieu — l'échec a bien coupé la chaîne
    # avant l'écriture du résultat, pas seulement avant la suppression.
    assert stored == []


async def test_unreadable_audio_file_fails_job_with_path_and_perms(
    tmp_path: Path, stored: list[dict[str, Any]],
) -> None:
    """Un audio illisible (uid/gid différents entre scraper et worker sur le
    bind mount) fait échouer le job avec un message qui nomme le chemin ET
    les droits — pas un "échec de lecture" générique (Review Focus 3)."""
    from worker import main as wm

    audio_file = _write_audio(tmp_path, "unreadable.mp3")
    audio_file.chmod(0o000)
    try:
        job = {
            "id": uuid4(),
            "source_item_id": uuid4(),
            "audio_path": str(audio_file),
            "language": None,
        }
        provider = _StubProvider()

        with pytest.raises(PermissionError) as exc_info:
            await wm.process_job(job, provider, pool=object(), settings=wm.settings)

        message = str(exc_info.value)
        assert str(audio_file) in message
        assert "droits" in message.lower()
        # Le contrôle de lisibilité précède l'appel au provider.
        assert provider.transcribe_calls == []
        # Conservé : même logique que l'échec de transcription, un retry
        # doit retrouver le fichier une fois les droits corrigés.
        assert audio_file.exists()
    finally:
        audio_file.chmod(0o644)  # restaure pour que tmp_path se nettoie


def _job(audio_file: Path) -> dict[str, Any]:
    return {
        "id": uuid4(),
        "source_item_id": uuid4(),
        "audio_path": str(audio_file),
        "language": None,
    }


async def test_audio_is_kept_when_storing_the_result_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """La base refuse l'écriture : un retry doit retrouver l'audio."""
    from worker import main as wm

    async def failing_store(*_: Any, **__: Any) -> bool:
        raise ConnectionError("base injoignable")

    monkeypatch.setattr(wm, "store_with_retry", failing_store)
    audio_file = _write_audio(tmp_path)

    with pytest.raises(ConnectionError):
        await wm.process_job(_job(audio_file), _StubProvider(), pool=object(), settings=wm.settings)

    assert audio_file.exists()


async def test_audio_is_kept_when_job_was_cancelled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rien n'a été stocké : le balayeur d'orphelins ramassera l'audio."""
    from worker import main as wm

    async def refusing_store(*_: Any, **__: Any) -> bool:
        return False

    monkeypatch.setattr(wm, "store_with_retry", refusing_store)
    audio_file = _write_audio(tmp_path)

    await wm.process_job(_job(audio_file), _StubProvider(), pool=object(), settings=wm.settings)

    assert audio_file.exists()


async def test_process_job_injects_cost_estimate_in_metadata(
    tmp_path: Path, stored: list[dict[str, Any]],
) -> None:
    """process_job ajoute cost_estimate_usd dans pivot.metadata avant l'écriture."""
    from worker import main as wm

    audio_file = _write_audio(tmp_path)
    job = {
        "id": uuid4(),
        "source_item_id": uuid4(),
        "audio_path": str(audio_file),
        "language": None,
    }
    provider = _StubProvider()

    await wm.process_job(job, provider, pool=object(), settings=wm.settings)

    payload = stored[0]["content"]
    # 120s * 0.006/60 = 0.012
    assert payload["metadata"]["cost_estimate_usd"] == pytest.approx(0.012)
    assert "transcribed_at" in payload["metadata"]
    # La colonne de coût du job reçoit la même valeur.
    assert stored[0]["cost_estimate_usd"] == pytest.approx(0.012)
