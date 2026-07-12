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
