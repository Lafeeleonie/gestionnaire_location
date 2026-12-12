"""Règles métier de révision annuelle des loyers selon l'IRL."""
from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP

import pandas as pd


ZONES_IRL = ["Métropole", "Corse", "Outre-mer"]


def en_date(value) -> date:
    """Convertit les dates MariaDB/Pandas vers date."""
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
    anniversaire = reference
    while ajouter_un_an(anniversaire) <= today:
        anniversaire = ajouter_un_an(anniversaire)
    if anniversaire.month == 2 and anniversaire.day == 28 and reference.month == 2 and reference.day == 29:
        try:
            anniversaire = anniversaire.replace(day=29)
        except ValueError:
            pass
    return anniversaire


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


def verifier_revision(bail, date_revision: date, date_effet: date) -> tuple[list[str], list[str]]:
    """Retourne les blocages et avertissements à examiner avant une révision."""
    blocages: list[str] = []
    avertissements: list[str] = []

    if not bool(bail["clause_revision_loyer"]):
        blocages.append("Le bail ne mentionne pas de clause de révision annuelle.")
    if date_effet > ajouter_un_an(date_revision):
        blocages.append("Le délai d'un an après la date de révision est dépassé : la révision est perdue.")
    if date_effet < date_revision:
        avertissements.append("La date d'effet est antérieure à la date de révision : vérifiez la date inscrite au bail.")

    type_bien = str(bail.get("property_type", ""))
    dpe = str(bail.get("dpe", "") or "").upper()
    zone = str(bail.get("zone_irl", "Métropole"))
    date_debut = en_date(bail["start_date"])
    renouvellement = bail.get("date_dernier_renouvellement")
    date_contrat = en_date(renouvellement) if not pd.isna(renouvellement) else date_debut
    if type_bien in ("Appartement", "Meublé"):
        date_interdiction = date(2024, 7, 1) if zone == "Outre-mer" else date(2022, 8, 24)
        if dpe in ("F", "G") and date_contrat >= date_interdiction:
            blocages.append("Le logement classé F ou G ne peut pas faire l'objet d'une révision de loyer dans ce cas.")
        elif dpe in ("F", "G") and pd.isna(renouvellement) and date_debut < date_interdiction:
            avertissements.append("La date du dernier renouvellement n'est pas renseignée : vérifiez l'interdiction de révision liée au DPE F ou G.")
        elif not dpe:
            avertissements.append("La classe DPE est inconnue : vérifiez qu'il n'y a pas d'interdiction de révision (F ou G).")
    else:
        avertissements.append("Pour un garage, la révision dépend du contrat : vérifiez la clause et la formule applicables.")

    avertissements.append("La hausse porte sur le loyer hors charges et s'applique à compter de la demande, sans rétroactivité.")
    return blocages, avertissements


def publication_estimee(annee: int, trimestre: int) -> date:
    """Date habituelle de publication d'un IRL par l'INSEE (mi-avril, mi-juillet, mi-octobre, mi-janvier)."""
    if trimestre == 4:
        return date(annee + 1, 1, 15)
    return date(annee, 3 * trimestre + 1, 15)


def trimestre_de(periode: str | None) -> int | None:
    """« T3 2025 » → 3."""
    if not periode:
        return None
    texte = str(periode).strip().upper()
    if len(texte) >= 2 and texte[0] == "T" and texte[1].isdigit() and 1 <= int(texte[1]) <= 4:
        return int(texte[1])
    return None


def periodes_pour_revision(trimestre: int, date_revision: date) -> tuple[str, str]:
    """IRL à comparer pour une révision : le dernier indice du trimestre prévu au bail publié
    à la date de révision, et celui du même trimestre un an plus tôt.

    Comparer deux indices distants d'un an évite de rattraper une révision
    oubliée : la hausse ne peut pas dépasser la variation annuelle de l'IRL.
    """
    annee = date_revision.year
    while publication_estimee(annee, trimestre) > date_revision:
        annee -= 1
    return f"T{trimestre} {annee - 1}", f"T{trimestre} {annee}"


def situation_revision(bail, revisions_bail: pd.DataFrame, periodes_connues: set[str], today: date) -> dict:
    """État de la révision annuelle d'un bail, pour la liste « À faire »."""
    debut = en_date(bail["start_date"])
    reference = bail.get("date_revision_loyer")
    reference = debut if reference is None or pd.isna(reference) else en_date(reference)
    anniversaire = derniere_date_anniversaire(reference, today)
    if anniversaire <= debut:
        anniversaire = ajouter_un_an(reference) if reference <= debut else reference
    trimestre = trimestre_de(bail.get("periode_irl_reference"))
    ancienne, nouvelle = periodes_pour_revision(trimestre, anniversaire) if trimestre else (None, None)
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
    if nouvelle not in periodes_connues or ancienne not in periodes_connues:
        manquant = nouvelle if nouvelle not in periodes_connues else ancienne
        return {**situation, "etat": f"IRL {manquant} à importer", "niveau": "avertissement"}
    return {**situation, "etat": f"À faire avant le {limite.strftime('%d/%m/%Y')}", "niveau": "a_faire"}
