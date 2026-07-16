"""Point d'entrée ASGI : ajoute un cookie de session HttpOnly à Streamlit."""
from __future__ import annotations

import os

import streamlit as st
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from metier.authentification import (
    NOM_COOKIE_SESSION,
    creer_jeton_session,
    duree_session_jours,
    jeton_souvenir_valide,
)


def _cookie_secure() -> bool:
    return os.getenv("APP_COOKIE_SECURE", "false").lower() == "true"


async def creer_session(request: Request) -> JSONResponse:
    try:
        payload = await request.json()
        grant = str(payload.get("grant", ""))
    except (ValueError, AttributeError):
        return JSONResponse({"detail": "Requête invalide."}, status_code=400)
    if not jeton_souvenir_valide(grant):
        return JSONResponse({"detail": "Autorisation expirée."}, status_code=401)

    days = duree_session_jours()
    response = JSONResponse({"ok": True})
    response.set_cookie(
        NOM_COOKIE_SESSION,
        creer_jeton_session(days),
        max_age=days * 86_400,
        httponly=True,
        secure=_cookie_secure(),
        samesite="strict",
        path="/",
    )
    return response


async def supprimer_session(_: Request) -> JSONResponse:
    response = JSONResponse({"ok": True})
    response.delete_cookie(NOM_COOKIE_SESSION, path="/", httponly=True, secure=_cookie_secure(), samesite="strict")
    return response


app = st.App(
    "app.py",
    routes=[
        Route("/auth/session", creer_session, methods=["POST"]),
        Route("/auth/session", supprimer_session, methods=["DELETE"]),
    ],
)
