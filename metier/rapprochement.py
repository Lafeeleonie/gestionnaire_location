"""Règles de rapprochement entre un relevé bancaire et les baux."""
from __future__ import annotations

import unicodedata

import pandas as pd

from metier.caf import est_libelle_caf

FILTRES_RAPPROCHEMENT_AUTOMATIQUES = (
    "ech pret", "echeance pret", "frais", "abonnement", "optimex", "engie",
    "arrete de compte", "assurance", "assurances",
)


def normalise(value: object) -> str:
    return "".join(
        char for char in unicodedata.normalize("NFD", str(value).lower())
        if unicodedata.category(char) != "Mn"
    )


def lire_dates(values: pd.Series) -> pd.Series:
    """Lit les formats de dates usuels sans déclencher l'inférence ambiguë de Pandas."""
    return pd.to_datetime(values.astype(str).str.strip(), format="mixed", dayfirst=True, errors="coerce")


def lire_montants(values: pd.Series) -> pd.Series:
    """Convertit les montants français ou internationaux, avec séparateurs de milliers."""
    def normaliser_montant(value: object) -> str:
        texte = "".join(char for char in str(value).strip() if char.isdigit() or char in ",.-")
        derniere_virgule, dernier_point = texte.rfind(","), texte.rfind(".")
        if derniere_virgule >= 0 and dernier_point >= 0:
            separateur_decimal = "," if derniere_virgule > dernier_point else "."
        elif derniere_virgule >= 0:
            separateur_decimal = ","
        else:
            separateur_decimal = "."
        sans_milliers = texte.replace(",", "").replace(".", "")
        if separateur_decimal in texte:
            decimals = texte.rsplit(separateur_decimal, 1)[-1]
            return f"{sans_milliers[:-len(decimals)] or '0'}.{decimals}"
        return sans_milliers

    return pd.to_numeric(values.map(normaliser_montant), errors="coerce")


def est_operation_filtre(reference: object) -> bool:
    libelle = normalise(reference)
    return any(motif in libelle for motif in FILTRES_RAPPROCHEMENT_AUTOMATIQUES)


def lire_operations_positives(raw: pd.DataFrame, date_col: str, description_col: str, amount_col: str) -> pd.DataFrame:
    """Normalise les trois colonnes choisies et conserve uniquement les crédits."""
    operations = raw[[date_col, description_col, amount_col]].copy()
    operations.columns = ["date", "reference", "amount"]
    operations["date"] = lire_dates(operations["date"]).dt.date
    operations["amount"] = lire_montants(operations["amount"])
    operations = operations.dropna(subset=["date", "amount"])
    operations = operations[operations.amount > 0].copy()
    mask = operations.reference.map(est_operation_filtre)
    resultat = operations[~mask].copy()
    # Deux opérations identiques (même date, montant et libellé) dans un même
    # relevé sont deux règlements distincts : on les numérote pour ne pas
    # prendre la seconde pour un doublon de la première.
    resultat["occurrence"] = resultat.groupby(["date", "amount", "reference"], sort=False).cumcount()
    resultat.attrs["lignes_filtrees"] = int(mask.sum())
    return resultat


def proposition_bail(operation: pd.Series, baux: pd.DataFrame) -> int:
    """Retourne l'identifiant du bail le plus probable, ou 0 en l'absence d'indice.

    Pour un locataire bénéficiaire de la CAF, le virement attendu est sa part
    personnelle (loyer et charges moins la CAF prévue) : les deux montants
    sont donc reconnus.
    """
    reference = normalise(operation.reference)
    montant = float(operation.amount)
    scores: list[tuple[int, int]] = []
    for _, bail in baux.iterrows():
        nom_present = normalise(bail.last_name) in reference
        attendu = float(bail.due_amount)
        caf = bail.get("caf_monthly_amount", 0)
        caf = 0.0 if caf is None or pd.isna(caf) else float(caf)
        montants_possibles = [attendu] + ([attendu - caf] if caf > 0 else [])
        montant_identique = any(abs(valeur - montant) < 0.02 for valeur in montants_possibles)
        scores.append((int(nom_present) * 10 + int(montant_identique), int(bail.id)))
    if not scores:
        return 0
    score, bail_id = max(scores)
    return bail_id if score else 0


def est_virement_caf(operation: pd.Series) -> bool:
    return est_libelle_caf(operation.reference)


def identifiant_transaction(operation: pd.Series) -> str:
    """Identifiant stable qui permet d'éviter le réimport d'une même opération."""
    base = f"csv-{operation.date}-{float(operation.amount):.2f}-{normalise(operation.reference)[:100]}"
    occurrence = int(operation.get("occurrence", 0) or 0)
    return f"{base}-{occurrence + 1}" if occurrence else base
