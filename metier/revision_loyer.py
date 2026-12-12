"""Règles métier de révision annuelle des loyers selon l'IRL."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
import re

import pandas as pd


ZONES_IRL = ["Métropole", "Corse", "Outre-mer"]


def en_date(value) -> date:
    """Convertit les dates MariaDB/Pandas vers date."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return pd.Timestamp(value).date()


def ajouter_un_an(value: date) -> date:
    """Gère notamment le 29 février lors du calcul du délai annuel."""
    try:
        return value.replace(year=value.year + 1)
    except ValueError:
        return value.replace(year=value.year + 1, day=28)


def derniere_date_anniversaire(reference: date, today: date) -> date:
    """Dernière date anniversaire de ``reference`` atteinte à ``today`` (la date elle-même au plus tôt).

    La révision se rattache à la date annuelle prévue au bail : chaque année,
    c'est l'anniversaire le plus récent qui ouvre le délai d'un an.
    """
    if today <= reference:
        return reference
    for annee in (today.year, today.year - 1):
        try:
            anniversaire = reference.replace(year=annee)
        except ValueError:
            anniversaire = reference.replace(year=annee, day=28)
        if anniversaire <= today:
            return max(reference, anniversaire)
    return reference


def periode_suivante(periode: str | None) -> str | None:
    """« T1 2025 » → « T1 2026 » : l'indice du même trimestre un an plus tard."""
    if not periode:
        return None
    parties = str(periode).split()
    if len(parties) != 2 or not parties[1].isdigit():
        return None
    return f"{parties[0]} {int(parties[1]) + 1}"


def calculer_loyer_revise(loyer_actuel, indice_ancien, indice_nouveau) -> tuple[float, float]:
    """Applique la formule légale : loyer hors charges × nouvel IRL / ancien IRL."""
    ancien = Decimal(str(indice_ancien))
    nouveau = Decimal(str(indice_nouveau))
    loyer = Decimal(str(loyer_actuel))
    if ancien <= 0 or nouveau <= 0:
        raise ValueError("Les deux indices IRL doivent être strictement positifs.")
    loyer_revise = (loyer * nouveau / ancien).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    variation = (loyer_revise - loyer).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return float(loyer_revise), float(variation)


def restriction_revision(dpe, zone: str, date_contrat: date | None) -> str | None:
    """Gel F/G de l'article 17-1 III, selon la conclusion ou le dernier renouvellement."""
    if dpe is None or pd.isna(dpe) or str(dpe).strip().upper() not in ("F", "G") or date_contrat is None:
        return None
    seuil = date(2024, 7, 1) if zone == "Outre-mer" else date(2022, 8, 24)
    if en_date(date_contrat) >= seuil:
        return "La révision est interdite pour ce logement classé F ou G (article 17-1 de la loi du 6 juillet 1989)."
    return None


def verifier_revision(bail, date_revision: date, date_effet: date) -> tuple[list[str], list[str]]:
    """Retourne les blocages et avertissements à examiner avant une révision."""
    blocages: list[str] = []
    avertissements: list[str] = []

    if not bool(bail["clause_revision_loyer"]):
        blocages.append("Le bail ne mentionne pas de clause de révision annuelle.")
    debut = en_date(bail["start_date"])
    reference = bail.get("date_revision_loyer")
    reference = debut if pd.isna(reference) else en_date(reference)
    if date_revision <= debut or date_revision != derniere_date_anniversaire(reference, date_revision):
        blocages.append("La date de révision doit être une échéance annuelle prévue au bail.")
    if date_effet >= ajouter_un_an(date_revision):
        blocages.append("La demande doit intervenir dans l'année qui suit la date de révision.")
    elif date_effet < date_revision:
        blocages.append("La demande ne peut pas prendre effet avant la date annuelle prévue au bail.")
    fin = bail.get("end_date")
    if not pd.isna(fin) and date_effet > en_date(fin):
        blocages.append("La date d'effet est postérieure à la fin du bail.")

    type_bien = str(bail.get("property_type", ""))
    dpe = bail.get("dpe")
    dpe = "" if pd.isna(dpe) else str(dpe).strip().upper()
    zone = str(bail.get("zone_irl", "Métropole"))
    renouvellement = bail.get("date_dernier_renouvellement")
    signature = bail.get("date_signature")
    date_contrat = next((en_date(value) for value in (renouvellement, signature) if not pd.isna(value)), debut)
    if type_bien in ("Appartement", "Meublé"):
        gel = restriction_revision(dpe, zone, date_contrat)
        if gel:
            blocages.append(gel)
        elif dpe in ("F", "G") and pd.isna(renouvellement):
            avertissements.append("Vérifiez la date du dernier renouvellement ou de la reconduction du bail classé F ou G.")
        elif dpe not in ("A", "B", "C", "D", "E"):
            avertissements.append("La classe DPE est inconnue : vérifiez qu'il n'y a pas d'interdiction de révision (F ou G).")
    elif type_bien == "Garage":
        avertissements.append("Pour un garage, la révision dépend du contrat : vérifiez la clause et la formule applicables.")
    if bool(bail.get("encadrement_loyer", False)):
        avertissements.append("Vérifiez les règles locales d'encadrement, en particulier si l'opération coïncide avec un renouvellement.")

    avertissements.append("La hausse porte sur le loyer hors charges et s'applique à compter de la demande, sans rétroactivité.")
    return blocages, avertissements


def trimestre_de(periode: str | None) -> int | None:
    """« T3 2025 » → 3."""
    if not periode:
        return None
    motif = re.fullmatch(r"T([1-4])\s+\d{4}", str(periode).strip().upper())
    return int(motif[1]) if motif else None


def periodes_pour_revision(trimestre: int, date_revision: date,
                          publications: Mapping[str, date | None]) -> tuple[str | None, str | None]:
    """IRL à comparer pour une révision : le dernier indice du trimestre prévu au bail publié
    à la date de révision, et celui du même trimestre un an plus tôt.

    Comparer deux indices distants d'un an évite de rattraper une révision
    oubliée : la hausse ne peut pas dépasser la variation annuelle de l'IRL.
    """
    annees = [int(periode[3:]) for periode, publication in publications.items()
              if re.fullmatch(rf"T{trimestre} \d{{4}}", periode) and not pd.isna(publication)
              and en_date(publication) <= date_revision and int(periode[3:]) >= date_revision.year - 1]
    if not annees:
        return None, None
    annee = max(annees)
    return f"T{trimestre} {annee - 1}", f"T{trimestre} {annee}"


def situation_revision(bail, revisions_bail: pd.DataFrame, publications: Mapping[str, date | None], today: date) -> dict:
    """État de la révision annuelle d'un bail, pour la liste « À faire »."""
    debut = en_date(bail["start_date"])
    reference = bail.get("date_revision_loyer")
    reference = debut if reference is None or pd.isna(reference) else en_date(reference)
    anniversaire = derniere_date_anniversaire(reference, today)
    if anniversaire <= debut:
        anniversaire = ajouter_un_an(reference) if reference <= debut else reference
    trimestre = trimestre_de(bail.get("periode_irl_reference"))
    ancienne, nouvelle = periodes_pour_revision(trimestre, anniversaire, publications) if trimestre else (None, None)
    limite = ajouter_un_an(anniversaire)
    situation = {"anniversaire": anniversaire, "limite": limite, "periode_ancienne": ancienne,
                 "periode_nouvelle": nouvelle, "revision_id": None}
    if not bool(bail.get("clause_revision_loyer", False)):
        return {**situation, "etat": "Clause de révision à confirmer", "niveau": "avertissement"}
    if anniversaire > today:
        return {**situation, "etat": f"Première révision possible le {anniversaire.strftime('%d/%m/%Y')}", "niveau": "info"}
    if not revisions_bail.empty:
        recentes = revisions_bail[(revisions_bail["date_revision"].map(en_date) >= anniversaire)
                                  & (revisions_bail["statut"] != "Abandonnée")]
        if not recentes.empty:
            derniere = recentes.sort_values("id").iloc[-1]
            etat = "Révisée" if derniere["statut"] == "Appliquée" else f"En cours ({str(derniere['statut']).lower()})"
            return {**situation, "etat": etat, "niveau": "ok" if etat == "Révisée" else "info", "revision_id": int(derniere["id"])}
    if trimestre is None:
        return {**situation, "etat": "IRL de référence du bail à renseigner", "niveau": "avertissement"}
    blocages, _ = verifier_revision(bail, anniversaire, today)
    if blocages:
        return {**situation, "etat": blocages[0], "niveau": "avertissement"}
    if nouvelle == bail.get("periode_irl_reference"):
        return {**situation, "etat": "Indice annuel plus récent à importer", "niveau": "avertissement"}
    if nouvelle is None or pd.isna(publications.get(ancienne)) or en_date(publications[ancienne]) > anniversaire:
        manquant = ancienne or "du trimestre de référence"
        return {**situation, "etat": f"IRL {manquant} à importer avec sa date de publication", "niveau": "avertissement"}
    return {**situation, "etat": f"À faire avant le {limite.strftime('%d/%m/%Y')}", "niveau": "a_faire"}
