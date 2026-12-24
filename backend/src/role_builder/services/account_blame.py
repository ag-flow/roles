"""Un téléchargement échoué accuse-t-il le compte, ou seulement la vidéo ?"""

from __future__ import annotations

import re

# La plateforme a répondu au sujet de CETTE vidéo : le compte marche. Tout le reste
# accuse le compte, car un blocage inconnu ferait échouer toute la file.
_VIDEO_ALONE = re.compile(
    r"n'a pas de son|cette adresse n'est ni|aucun audio obtenu|aucune vidéo trouvée"
    r"|ce compte instagram est introuvable|private video|video is private|video unavailable"
    r"|has been removed|no longer available|members-only|available to this channel's members"
    r"|not available in your country|not made this video available|no video in this post",
    re.IGNORECASE,
)
# YouTube dit aussi « Video unavailable » à un compte qui va trop vite.
_TOO_FAST = re.compile(r"try again later", re.IGNORECASE)


def is_account_to_blame(reason: str | None) -> bool:
    if reason is None or _TOO_FAST.search(reason):
        return True
    return _VIDEO_ALONE.search(reason) is None
