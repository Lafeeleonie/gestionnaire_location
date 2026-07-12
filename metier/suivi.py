"""Calculs métier du suivi mensuel des locations."""
from __future__ import annotations

import pandas as pd


def enrichir_suivi_mensuel(locations: pd.DataFrame) -> pd.DataFrame:
    """Ajoute le solde restant et le statut de règlement à une liste de baux."""
    suivi = locations.copy()
    suivi["restant"] = (
        suivi["due_amount"].astype(float) - suivi["paid_amount"].astype(float)
    ).clip(lower=0)
    suivi["statut"] = suivi.apply(
        lambda row: "Aucune échéance" if row.due_amount <= 0
        else ("À jour" if row.paid_amount >= row.due_amount
              else ("Partiel" if row.paid_amount > 0 else "Impayé")),
        axis=1,
    )
    return suivi


def preparer_grand_livre(ecritures: pd.DataFrame) -> pd.DataFrame:
    """Calcule les soldes successifs et affiche les écritures récentes en tête.

    Les écritures ayant la même date sont ordonnées de façon stable : dépôt de
    garantie, échéance de loyer, puis crédits. Cela évite que le tableau inverse
    les lignes sans recalculer leur solde intermédiaire.
    """
    if ecritures.empty:
        return ecritures.copy()
    chronologique = ecritures.sort_values(
        ["date", "ordre_type", "ordre"], kind="stable"
    ).copy()
    chronologique["Solde du compte"] = (
        chronologique["credit"].astype(float) - chronologique["debit"].astype(float)
    ).cumsum()
    return chronologique.iloc[::-1].drop(columns=["ordre_type", "ordre"])
