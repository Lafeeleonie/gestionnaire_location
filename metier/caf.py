"""Règles métier des aides au logement versées par la CAF au bailleur (tiers payant).

La CAF verse l'aide d'un mois donné au début du mois suivant (terme échu) :
un virement reçu le 5 février correspond à l'aide de janvier. Le montant de
l'aide évolue dans le temps ; il est donc enregistré bail par bail avec un mois
d'effet, et le montant applicable à un mois est la dernière valeur connue.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date

import pandas as pd

MOTIFS_VIREMENT_CAF = (
    r"\bcaf\b",
    r"\bc a f\b",
    r"\ballocations? familiales?\b",
)


def _texte_normalise(value: object) -> str:
    """Minuscules, sans accents, ponctuation remplacée par des espaces."""
    sans_accents = "".join(
        char for char in unicodedata.normalize("NFD", str(value).lower())
        if unicodedata.category(char) != "Mn"
    )
    return " ".join(re.sub(r"[^a-z0-9]+", " ", sans_accents).split())


def est_libelle_caf(libelle: object) -> bool:
    """Reconnaît un virement CAF sans confondre « CAFE » ou « CAFETERIA »."""
    texte = _texte_normalise(libelle)
    return any(re.search(motif, texte) for motif in MOTIFS_VIREMENT_CAF)


def mois_precedent(value: date) -> date:
    return date(value.year - (value.month == 1), 12 if value.month == 1 else value.month - 1, 1)


def mois_suivant(value: date) -> date:
    return date(value.year + (value.month == 12), (value.month % 12) + 1, 1)


def mois_concerne_par_defaut(date_operation: date, est_caf: bool) -> date:
    """Mois couvert proposé : le mois précédent pour la CAF, le mois de l'opération sinon."""
    premier = date_operation.replace(day=1)
    return mois_precedent(premier) if est_caf else premier


def mois_proposables(dates_operations: list[date]) -> list[date]:
    """Tous les mois entre le mois précédant la première opération et la dernière."""
    if not dates_operations:
        return []
    mois = mois_precedent(min(dates_operations).replace(day=1))
    dernier = max(dates_operations).replace(day=1)
    resultat = []
    while mois <= dernier:
        resultat.append(mois)
        mois = mois_suivant(mois)
    return resultat


def repartition_caf_collective(montant: float, previsions: pd.DataFrame) -> tuple[list[tuple[int, float]], bool]:
    """Répartit un virement CAF global entre les baux ayant une CAF prévue.

    ``previsions`` contient les colonnes ``bail_id`` et ``caf_planned`` pour le
    mois couvert. Si le virement correspond exactement au total prévu, chaque
    bail reçoit son montant prévu (répartition exacte). Sinon, la répartition
    se fait au prorata et l'arrondi est affecté à la plus grosse part ; le
    second élément du résultat vaut alors ``False`` pour signaler qu'un
    contrôle est nécessaire dans la page CAF.
    """
    if previsions.empty:
        return [], False
    eligibles = [
        (int(row["bail_id"]), round(float(row["caf_planned"]), 2))
        for _, row in previsions.iterrows()
        if not pd.isna(row["caf_planned"]) and float(row["caf_planned"]) > 0
    ]
    total = round(sum(valeur for _, valeur in eligibles), 2)
    montant = round(float(montant), 2)
    if not total:
        return [], False
    if abs(total - montant) < 0.005:
        return eligibles, True
    repartition = [(bail_id, round(valeur * montant / total, 2)) for bail_id, valeur in eligibles]
    ecart = round(montant - sum(valeur for _, valeur in repartition), 2)
    if ecart:
        index = max(range(len(repartition)), key=lambda i: repartition[i][1])
        bail_id, valeur = repartition[index]
        repartition[index] = (bail_id, round(valeur + ecart, 2))
    return repartition, False


def reventiler_virements(restant: dict[int, float], virements: list[tuple[str, float]],
                         priorite: list[int] | None = None) -> tuple[dict[str, dict[int, float]], dict[int, float]]:
    """Répartit à nouveau des virements CAF groupés selon les montants voulus par bail.

    ``restant`` : CAF que les virements doivent porter pour chaque bail (≥ 0) ;
    ``virements`` : (clé, montant) des virements groupés du mois ;
    ``priorite`` : baux qui portent en premier un éventuel écart avec la banque
    (en pratique ceux que l'utilisateur vient de modifier).

    Chaque virement garde son montant exact (la trace bancaire reste juste).
    Si le total voulu égale le total des virements, chaque bail reçoit
    exactement son montant. Sinon, l'écart est porté par le moins de baux
    possible (dans l'ordre de ``priorite``) et retourné comme ajustement.
    """
    total_voulu = round(sum(restant.values()), 2)
    total_vire = round(sum(montant for _, montant in virements), 2)
    if total_voulu <= 0 or not virements:
        return {}, {bail: valeur for bail, valeur in restant.items() if abs(valeur) >= 0.005}

    cibles = dict(restant)
    ecart = round(total_vire - total_voulu, 2)
    if abs(ecart) >= 0.005:
        ordre = [bail for bail in (priorite or []) if bail in cibles]
        ordre += sorted((bail for bail in cibles if bail not in ordre), key=lambda bail: -cibles[bail])
        for bail in ordre:
            nouvelle = max(round(cibles[bail] + ecart, 2), 0.0)
            ecart = round(ecart - (nouvelle - cibles[bail]), 2)
            cibles[bail] = nouvelle
            if abs(ecart) < 0.005:
                break

    attribue = {bail: 0.0 for bail in cibles}
    parts: dict[str, dict[int, float]] = {}
    total_cible = round(sum(cibles.values()), 2)
    for index, (cle, montant) in enumerate(virements):
        if index == len(virements) - 1:
            repartition = {bail: round(cibles[bail] - attribue[bail], 2) for bail in cibles}
        else:
            repartition = {bail: round(montant * cibles[bail] / total_cible, 2) for bail in cibles}
            reste = round(montant - sum(repartition.values()), 2)
            if reste:
                plus_grand = max(repartition, key=repartition.get)
                repartition[plus_grand] = round(repartition[plus_grand] + reste, 2)
        for bail, valeur in repartition.items():
            attribue[bail] = round(attribue[bail] + valeur, 2)
        parts[cle] = repartition
    ajustements = {bail: round(restant[bail] - attribue[bail], 2) for bail in restant
                   if abs(restant[bail] - attribue[bail]) >= 0.005}
    return parts, ajustements


def bail_caf_individuel(montant: float, previsions: pd.DataFrame) -> int:
    """Identifiant du seul bail dont la CAF prévue égale le virement, sinon 0."""
    if previsions.empty:
        return 0
    correspondances = [
        int(row["bail_id"]) for _, row in previsions.iterrows()
        if not pd.isna(row["caf_planned"]) and float(row["caf_planned"]) > 0
        and abs(float(row["caf_planned"]) - float(montant)) < 0.02
    ]
    return correspondances[0] if len(correspondances) == 1 else 0


def montant_prevu(previsions_bail: pd.DataFrame, mois: date) -> float:
    """Montant CAF applicable à un mois : dernière prévision dont l'effet est passé."""
    if previsions_bail.empty:
        return 0.0
    applicables = previsions_bail[previsions_bail["mois_effet"].map(lambda value: value <= mois)]
    if applicables.empty:
        return 0.0
    return float(applicables.sort_values("mois_effet").iloc[-1]["montant"])


def _bail_couvre(bail: pd.Series, mois: date) -> bool:
    fin_mois = mois_suivant(mois)
    debut, fin = bail["start_date"], bail["end_date"]
    return debut < fin_mois and (pd.isna(fin) or fin is None or fin >= mois)


def suivi_caf_annuel(baux: pd.DataFrame, previsions: pd.DataFrame, versements: pd.DataFrame,
                     annee: int, dernier_mois: date) -> pd.DataFrame:
    """Tableau annuel de la CAF versée par bail et par mois, avec l'écart au prévu.

    - ``baux`` : id, label, start_date, end_date ;
    - ``previsions`` : bail_id, mois_effet, montant ;
    - ``versements`` : bail_id, mois, montant (CAF créditée sur le mois couvert).

    Seuls les mois antérieurs ou égaux à ``dernier_mois`` entrent dans le total
    prévu, afin de ne pas signaler comme manquante une aide pas encore due.
    Les colonnes ``_manque_<n>`` indiquent les mois où la CAF reçue est
    inférieure à la CAF prévue.
    """
    lignes = []
    for _, bail in baux.iterrows():
        previsions_bail = previsions[previsions["bail_id"] == bail["id"]] if not previsions.empty else previsions
        versements_bail = versements[versements["bail_id"] == bail["id"]] if not versements.empty else versements
        ligne = {"bail_id": int(bail["id"]), "Location": bail["label"]}
        total_prevu = total_verse = 0.0
        for numero in range(1, 13):
            mois = date(annee, numero, 1)
            verse = float(versements_bail.loc[versements_bail["mois"].map(lambda value: value == mois), "montant"].sum()) if not versements_bail.empty else 0.0
            prevu = montant_prevu(previsions_bail, mois) if _bail_couvre(bail, mois) and mois <= dernier_mois else 0.0
            ligne[numero] = round(verse, 2)
            ligne[f"_manque_{numero}"] = prevu - verse > 0.005
            total_prevu += prevu
            total_verse += verse
        ligne["Total prévu"] = round(total_prevu, 2)
        ligne["Total versé"] = round(total_verse, 2)
        ligne["Écart"] = round(total_verse - total_prevu, 2)
        if total_prevu or total_verse:
            lignes.append(ligne)
    return pd.DataFrame(lignes)
