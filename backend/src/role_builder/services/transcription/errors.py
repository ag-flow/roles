"""Ce qui peut mal tourner avec un service distant, rangé selon la suite à donner."""

from __future__ import annotations


class ProviderError(Exception):
    """Base des erreurs ci-dessous."""

    # Déjà facturé par le service alors qu'aucun transcript n'en sortira.
    billed_usd: float = 0.0
    # Facturé aussi, mais le transcript peut encore être relu : à compter si on y renonce.
    owed_usd: float = 0.0


class TranscriptionFailedError(ProviderError):
    """Cette vidéo ne sera pas transcrite : réessayer donnerait la même réponse."""


class ProviderUnavailableError(ProviderError):
    """Panne passagère : à réessayer plus tard."""


class ProviderJobLostError(ProviderUnavailableError):
    """La demande en cours n'aboutira pas : il faudra en refaire une."""


class KeyUnreadableError(Exception):
    """La clé ne peut pas être lue pour l'instant : la vidéo attend, sans limite d'essais."""


class KeyRefusedError(ProviderError):
    """La clé est refusée : la vidéo attend que la personne la remplace."""


class KeyExhaustedError(KeyRefusedError):
    """La clé est bonne mais le compte n'a plus de crédit."""
