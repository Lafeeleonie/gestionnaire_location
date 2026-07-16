import asyncio
import json
import os
import unittest
from unittest.mock import patch

from starlette.requests import Request

from asgi_app import creer_session, supprimer_session
from metier.authentification import (
    _encoder,
    creer_jeton_session,
    creer_jeton_souvenir,
    jeton_session_valide,
    jeton_souvenir_valide,
)


class AuthenticationTests(unittest.TestCase):
    @staticmethod
    def _request(method: str, payload: dict | None = None) -> Request:
        body = json.dumps(payload or {}).encode("utf-8")

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        return Request({"type": "http", "method": method, "path": "/auth/session", "headers": []}, receive)

    @patch.dict(os.environ, {"APP_SESSION_SECRET": "test-session-secret", "APP_PASSWORD": "test-password"}, clear=False)
    def test_jetons_sont_signes_et_distinguent_les_usages(self):
        session = creer_jeton_session(1)
        souvenir = creer_jeton_souvenir()

        self.assertTrue(jeton_session_valide(session))
        self.assertTrue(jeton_souvenir_valide(souvenir))
        self.assertFalse(jeton_session_valide(souvenir))
        self.assertFalse(jeton_souvenir_valide(session))

    @patch.dict(os.environ, {"APP_SESSION_SECRET": "test-session-secret", "APP_PASSWORD": "test-password"}, clear=False)
    def test_jeton_modifie_ou_expire_est_refuse(self):
        token = creer_jeton_session(1)
        self.assertFalse(jeton_session_valide(token + "x"))
        self.assertFalse(jeton_session_valide(_encoder({"type": "session", "exp": 0})))

    @patch.dict(os.environ, {"APP_SESSION_SECRET": "test-session-secret", "APP_PASSWORD": "test-password", "APP_COOKIE_SECURE": "false"}, clear=False)
    def test_route_de_session_emet_et_efface_un_cookie_httponly(self):
        response = asyncio.run(creer_session(self._request("POST", {"grant": creer_jeton_souvenir()})))
        self.assertEqual(response.status_code, 200)
        self.assertIn("httponly", response.headers["set-cookie"].lower())
        self.assertIn("samesite=strict", response.headers["set-cookie"].lower())

        logout = asyncio.run(supprimer_session(self._request("DELETE")))
        self.assertIn("max-age=0", logout.headers["set-cookie"].lower())


if __name__ == "__main__":
    unittest.main()
