"""Points d'attention affichés sur le tableau de bord."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd

from metier.revision_loyer import ajouter_un_an, derniere_date_anniversaire, en_date


@dataclass(frozen=True)
class Alerte:
    niveau: str  # "erreur", "avertissement" ou "info"
    message: str


def _euro(value) -> str:
    return f"{float(value or 0):,.2f} €".replace(",", " ").replace(".", ",")


def _ajouter_mois(value: date, mois: int) -> date:
    annee, index = divmod(value.month - 1 + mois, 12)
    annee += value.year
    mois_cible = index + 1
    jours = [31, 29 if annee % 4 == 0 and (annee % 100 or annee % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    return date(annee, mois_cible, min(value.day, jours[index]))


def alertes_revisions(baux: pd.DataFrame, revisions: pd.DataFrame, today: date) -> list[Alerte]:
    """Révisions IRL possibles : date anniversaire passée et aucune révision enregistrée depuis."""
    alertes = []
    for _, bail in baux.iterrows():
        if not bool(bail.get("clause_revision_loyer", False)):
            continue
        reference = bail.get("date_revision_loyer")
        reference = en_date(bail["start_date"]) if reference is None or pd.isna(reference) else en_date(reference)
        anniversaire = derniere_date_anniversaire(reference, today)
        if anniversaire <= en_date(bail["start_date"]):
            continue
        deja = revisions[(revisions["bail_id"] == bail["id"])
                         & (revisions["date_revision"].map(en_date) >= anniversaire)
                         & (revisions["statut"] != "Abandonnée")] if not revisions.empty else revisions
        if deja.empty:
            alertes.append(Alerte("info", f"{bail['label']} : révision IRL possible depuis le {anniversaire.strftime('%d/%m/%Y')}, "
                                          f"à demander avant le {ajouter_un_an(anniversaire).strftime('%d/%m/%Y')}."))
    return alertes


def alertes_impayes(comptes: pd.DataFrame) -> list[Alerte]:
    alertes = []
    for _, compte in comptes.iterrows():
        if bool(compte["active"]) and float(compte["amount_to_receive"]) > 0.005:
            alertes.append(Alerte("avertissement", f"{compte['property_name']} — {compte['first_name']} {compte['last_name']} : "
                                                   f"{_euro(compte['amount_to_receive'])} à régulariser."))
    return alertes


def alertes_caf(allocations_mois_precedent: pd.DataFrame, mois: date, today: date) -> list[Alerte]:
    """CAF du mois précédent non reçue, signalée à partir du 10 du mois (versement vers le 5)."""
    if today.day < 10 or allocations_mois_precedent.empty:
        return []
    manquantes = allocations_mois_precedent[
        allocations_mois_precedent["caf_planned"].astype(float) - allocations_mois_precedent["caf_paid"].astype(float) > 0.005
    ]
    return [Alerte("avertissement", f"CAF de {mois.strftime('%m/%Y')} non reçue ou incomplète : {row['first_name']} {row['last_name']} "
                                    f"({_euro(row['caf_paid'])} sur {_euro(row['caf_planned'])}).")
            for _, row in manquantes.iterrows()]


def alertes_depots(depots: pd.DataFrame, today: date) -> list[Alerte]:
    """Dépôts de garantie à restituer : 1 mois après la remise des clés, 2 mois en cas de réserves à l'état des lieux."""
    alertes = []
    for _, depot in depots.iterrows():
        fin = en_date(depot["end_date"])
        limite_conforme, limite_reserves = _ajouter_mois(fin, 1), _ajouter_mois(fin, 2)
        niveau = "erreur" if today > limite_reserves else ("avertissement" if today > limite_conforme else "info")
        alertes.append(Alerte(niveau, f"{depot['label']} : dépôt de garantie de {_euro(depot['deposit'])} à restituer "
                                      f"(avant le {limite_conforme.strftime('%d/%m/%Y')} si l'état des lieux de sortie est conforme, "
                                      f"sinon avant le {limite_reserves.strftime('%d/%m/%Y')})."))
    return alertes


def alertes_fins_de_bail(baux: pd.DataFrame, today: date, horizon_jours: int = 60) -> list[Alerte]:
    alertes = []
    for _, bail in baux.iterrows():
        fin = bail.get("end_date")
        if fin is None or pd.isna(fin):
            continue
        fin = en_date(fin)
        if today <= fin and (fin - today).days <= horizon_jours:
            alertes.append(Alerte("info", f"{bail['label']} : fin de bail prévue le {fin.strftime('%d/%m/%Y')} — pensez à l'état des lieux de sortie."))
        elif fin < today:
            alertes.append(Alerte("avertissement", f"{bail['label']} : date de fin dépassée ({fin.strftime('%d/%m/%Y')}) mais bail encore actif — clôturez-le dans « Locations »."))
    return alertes


def alertes_documents(documents_biens: pd.DataFrame, assurances: pd.DataFrame, today: date) -> list[Alerte]:
    """Attestations d'assurance manquantes ou expirées, diagnostics expirés des logements."""
    alertes = []
    for _, bail in assurances.iterrows():
        nom = f"{bail['property_name']} — {bail['first_name']} {bail['last_name']}"
        expiration = bail.get("date_expiration")
        if int(bail.get("nombre") or 0) == 0:
            alertes.append(Alerte("info", f"{nom} : aucune attestation d'assurance enregistrée (Locations → Contrat et documents)."))
        elif expiration is not None and not pd.isna(expiration):
            expiration = en_date(expiration)
            if expiration < today:
                alertes.append(Alerte("avertissement", f"{nom} : attestation d'assurance expirée le {expiration.strftime('%d/%m/%Y')}, "
                                                       "demandez la nouvelle."))
            elif (expiration - today).days <= 30:
                alertes.append(Alerte("info", f"{nom} : attestation d'assurance à renouveler avant le {expiration.strftime('%d/%m/%Y')}."))
    for _, document in documents_biens.iterrows():
        if document["type_document"] not in ("DPE", "Plomb (CREP)", "Électricité", "Gaz"):
            continue
        expiration = document.get("date_expiration")
        if expiration is not None and not pd.isna(expiration) and en_date(expiration) < today:
            alertes.append(Alerte("info", f"{document['property_name']} : {document['type_document']} expiré depuis le "
                                          f"{en_date(expiration).strftime('%d/%m/%Y')}, à refaire avant la prochaine location."))
    return alertes
