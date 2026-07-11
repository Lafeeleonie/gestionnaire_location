"""Lecture des fichiers de relevés bancaires exportés au format CSV."""
from __future__ import annotations

import csv
from io import StringIO
from datetime import date

import pandas as pd


def lire_releve_csv(contenu: bytes) -> pd.DataFrame:
    """Lit un export CSV bancaire en gérant les encodages français usuels."""
    try:
        texte = contenu.decode("utf-8-sig")
    except UnicodeDecodeError:
        texte = contenu.decode("latin-1")
    premiere_ligne = next((ligne for ligne in texte.splitlines() if ligne.strip()), "")
    separateurs = [";", ",", "\t", "|"]
    separateur = max(separateurs, key=premiere_ligne.count)
    lecteur = csv.reader(StringIO(texte), delimiter=separateur)
    entete = next(lecteur, [])
    if not entete:
        return pd.DataFrame()
    lignes = [ligne[:len(entete)] for ligne in lecteur if ligne]
    return pd.DataFrame(lignes, columns=entete)


def premier_jour_mois(value: date) -> date:
    return value.replace(day=1)
