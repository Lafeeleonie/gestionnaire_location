"""Lecture des fichiers de relevés bancaires exportés au format CSV."""
from __future__ import annotations

from io import BytesIO
from datetime import date

import pandas as pd


def lire_releve_csv(contenu: bytes) -> pd.DataFrame:
    """Lit un export CSV bancaire en gérant les encodages français usuels."""
    try:
        return pd.read_csv(BytesIO(contenu), sep=None, engine="python", encoding="utf-8-sig")
    except UnicodeDecodeError:
        return pd.read_csv(BytesIO(contenu), sep=None, engine="python", encoding="latin-1")


def premier_jour_mois(value: date) -> date:
    return value.replace(day=1)
