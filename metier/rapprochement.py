"""Règles de rapprochement entre un relevé bancaire et les baux."""
from __future__ import annotations

import unicodedata

import pandas as pd


def normalise(value: object) -> str:
    return "".join(
        char for char in unicodedata.normalize("NFD", str(value).lower())
        if unicodedata.category(char) != "Mn"
    )


def lire_operations_positives(raw: pd.DataFrame, date_col: str, description_col: str, amount_col: str) -> pd.DataFrame:
    """Normalise les trois colonnes choisies et conserve uniquement les crédits."""
    operations = raw[[date_col, description_col, amount_col]].copy()
    operations.columns = ["date", "reference", "amount"]
    operations["date"] = pd.to_datetime(operations["date"], dayfirst=True, errors="coerce").dt.date
    operations["amount"] = (
        operations["amount"].astype(str).str.replace(" ", "", regex=False)
        .str.replace(",", ".", regex=False).str.replace(r"[^0-9.-]", "", regex=True)
    )
    operations["amount"] = pd.to_numeric(operations["amount"], errors="coerce")
    operations = operations.dropna(subset=["date", "amount"])
    return operations[operations.amount > 0].copy()


def proposition_bail(operation: pd.Series, baux: pd.DataFrame) -> int:
    """Retourne l'identifiant du bail le plus probable, ou 0 en l'absence d'indice."""
    reference = normalise(operation.reference)
    scores: list[tuple[int, int]] = []
    for _, bail in baux.iterrows():
        nom_present = normalise(bail.last_name) in reference
        montant_identique = abs(float(bail.due_amount) - float(operation.amount)) < 0.02
        scores.append((int(nom_present) * 10 + int(montant_identique), int(bail.id)))
    score, bail_id = max(scores)
    return bail_id if score else 0


def identifiant_transaction(operation: pd.Series) -> str:
    """Identifiant stable qui permet d'éviter le réimport d'une même opération."""
    return f"csv-{operation.date}-{float(operation.amount):.2f}-{normalise(operation.reference)[:100]}"

