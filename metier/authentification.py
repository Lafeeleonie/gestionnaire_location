"""Jetons de session signés pour l'authentification de Gestion Location."""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import time


NOM_COOKIE_SESSION = "gestion_location_session"


def _cle_signature() -> bytes:
    """Utilise une clé dédiée, ou APP_PASSWORD pour préserver la simplicité locale."""
    secret = os.getenv("APP_SESSION_SECRET") or os.getenv("APP_PASSWORD", "")
    if not secret:
        raise RuntimeError("APP_SESSION_SECRET ou APP_PASSWORD doit être défini.")
    return secret.encode("utf-8")


def _encoder(payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    body = base64.urlsafe_b64encode(raw).rstrip(b"=")
    signature = hmac.new(_cle_signature(), body, hashlib.sha256).digest()
    return f"{body.decode('ascii')}.{base64.urlsafe_b64encode(signature).rstrip(b'=').decode('ascii')}"


def _decoder(token: str, expected_type: str) -> bool:
    try:
        body, supplied_signature = token.split(".", 1)
        body_bytes = body.encode("ascii")
        expected_signature = hmac.new(_cle_signature(), body_bytes, hashlib.sha256).digest()
        padding = "=" * (-len(supplied_signature) % 4)
        signature = base64.urlsafe_b64decode(supplied_signature + padding)
        payload_padding = "=" * (-len(body) % 4)
        payload = json.loads(base64.urlsafe_b64decode(body + payload_padding))
    except (ValueError, UnicodeError, binascii.Error, json.JSONDecodeError):
        return False
    return (
        hmac.compare_digest(signature, expected_signature)
        and payload.get("type") == expected_type
        and isinstance(payload.get("exp"), int)
        and payload["exp"] > int(time.time())
    )


def creer_jeton_souvenir() -> str:
    """Crée un droit à usage bref permettant au navigateur de demander un cookie."""
    return _encoder({"type": "remember", "exp": int(time.time()) + 60})


def creer_jeton_session(days: int) -> str:
    return _encoder({"type": "session", "exp": int(time.time()) + max(1, days) * 86_400})


def jeton_souvenir_valide(token: str) -> bool:
    return _decoder(token, "remember")


def jeton_session_valide(token: str) -> bool:
    return _decoder(token, "session")


def duree_session_jours() -> int:
    try:
        return min(max(int(os.getenv("APP_SESSION_DAYS", "30")), 1), 90)
    except ValueError:
        return 30


class LimiteurTentatives:
    """Limite les essais de mot de passe par origine (adresse IP).

    Après ``maximum`` échecs dans la fenêtre glissante, l'origine est bloquée
    jusqu'à ce que le plus ancien échec sorte de la fenêtre.
    """

    def __init__(self, maximum: int = 5, fenetre_secondes: int = 900) -> None:
        self.maximum = maximum
        self.fenetre = fenetre_secondes
        self._echecs: dict[str, list[float]] = {}

    def _recents(self, cle: str, maintenant: float) -> list[float]:
        recents = [moment for moment in self._echecs.get(cle, []) if maintenant - moment < self.fenetre]
        if recents:
            self._echecs[cle] = recents
        else:
            self._echecs.pop(cle, None)
        return recents

    def attente_restante(self, cle: str, maintenant: float | None = None) -> int:
        """Secondes à attendre avant un nouvel essai (0 si autorisé)."""
        maintenant = time.time() if maintenant is None else maintenant
        recents = self._recents(cle, maintenant)
        if len(recents) < self.maximum:
            return 0
        return max(1, int(self.fenetre - (maintenant - recents[-self.maximum])))

    def echec(self, cle: str, maintenant: float | None = None) -> None:
        maintenant = time.time() if maintenant is None else maintenant
        self._recents(cle, maintenant)
        self._echecs.setdefault(cle, []).append(maintenant)

    def reussite(self, cle: str) -> None:
        self._echecs.pop(cle, None)
