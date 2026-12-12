"""Calculs métier du suivi mensuel des locations."""
from __future__ import annotations

import pandas as pd


def statut_reglement(due: float, paid: float, caf_planned: float = 0.0, caf_paid: float = 0.0) -> str:
    """Statut d'une échéance mensuelle.

    « CAF en attente » signale que la part du locataire est réglée et que seule
    l'aide prévue n'a pas encore été reçue (elle arrive en général le mois suivant).
    """
    if due <= 0:
        return "Aucune échéance"
    if paid >= due - 0.005:
        return "À jour"
    caf_manquante = max(caf_planned - caf_paid, 0.0)
    if caf_manquante > 0.005 and paid + caf_manquante >= due - 0.005:
        return "CAF en attente"
    return "Partiel" if paid > 0 else "Impayé"


def enrichir_suivi_mensuel(locations: pd.DataFrame) -> pd.DataFrame:
    """Ventile le montant restant de l'échéance et détermine son statut."""
    suivi = locations.copy()
    for colonne in ("caf_planned", "caf_paid"):
        if colonne not in suivi:
            suivi[colonne] = 0.0
        suivi[colonne] = suivi[colonne].fillna(0).astype(float)
    appele = suivi["due_amount"].astype(float)
    recu = suivi["paid_amount"].astype(float)
    suivi["restant"] = (appele - recu).round(2).clip(lower=0).where(appele > 0, 0.0)
    caf_manquante = (suivi["caf_planned"] - suivi["caf_paid"]).round(2).clip(lower=0)
    suivi["caf_a_recevoir"] = caf_manquante.clip(upper=suivi["restant"])
    suivi["locataire_a_recevoir"] = (suivi["restant"] - suivi["caf_a_recevoir"]).round(2)
    suivi["part_locataire_payee"] = recu - suivi["caf_paid"]
    suivi["statut"] = suivi.apply(
        lambda row: statut_reglement(float(row.due_amount), float(row.paid_amount),
                                     float(row.caf_planned), float(row.caf_paid)),
        axis=1,
    ) if not suivi.empty else pd.Series(dtype=str)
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
