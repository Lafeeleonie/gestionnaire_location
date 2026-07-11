"""Classement local des documents locatifs par locataire."""
from __future__ import annotations

import re
from pathlib import Path


RACINE_DOCUMENTS = Path(__file__).resolve().parents[1] / "data" / "documents" / "locataires"


def _nom_securise(value: str) -> str:
    nettoye = re.sub(r"[^a-zA-Z0-9._-]", "_", value.strip())
    return nettoye.strip("._") or "document"


def sauvegarder_document_locatif(locataire_id: int, prenom: str, nom: str, categorie: str,
                                 nom_fichier: str, contenu: bytes) -> Path:
    """Enregistre un document sous le dossier stable d'un locataire et renvoie son chemin."""
    dossier_locataire = f"{locataire_id:04d}_{_nom_securise(nom)}_{_nom_securise(prenom)}"
    dossier = RACINE_DOCUMENTS / dossier_locataire / _nom_securise(categorie)
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = dossier / _nom_securise(nom_fichier)
    chemin.write_bytes(contenu)
    return chemin
