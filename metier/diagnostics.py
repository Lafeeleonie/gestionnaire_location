"""Documents d'un logement : diagnostics, durées de validité et annexes du bail.

Un diagnostic est déposé une fois par logement et resservi à chaque bail tant
qu'il est valide. Les règles de validité sont celles applicables à la location
(et non à la vente) :

- DPE : 10 ans ; les DPE réalisés avant le 1er janvier 2018 ont expiré le
  31/12/2022, ceux réalisés entre le 1er janvier 2018 et le 30 juin 2021 le
  31/12/2024 ;
- constat de risque d'exposition au plomb (CREP) : 6 ans s'il révèle du plomb,
  sans limite sinon ;
- états de l'installation intérieure d'électricité et de gaz : 6 ans ;
- état des risques (ERP) : 6 mois ;
- amiante, bruit, surface, règlement de copropriété : sans limite de durée.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

DPE = "DPE"
PLOMB = "Plomb (CREP)"
ELECTRICITE = "Électricité"
GAZ = "Gaz"
ERP = "État des risques (ERP)"
# Service officiel ERRIAL de Géorisques : produit gratuitement l'état des risques réglementaire à partir de l'adresse.
URL_ETAT_DES_RISQUES = "https://errial.georisques.gouv.fr/"
AMIANTE = "Amiante (DAPP)"
BRUIT = "Bruit (aérodromes)"
SURFACE = "Surface habitable"
COPROPRIETE = "Règlement de copropriété (extrait)"
AUTORISATION = "Autorisation de mise en location"
REGLEMENT_INTERIEUR = "Règlement intérieur de l'immeuble"
NOTICE = "Notice d'information"
VETUSTE = "Grille de vétusté"
AUTRE = "Autre"

TYPES_DOCUMENTS_BIEN = [DPE, PLOMB, ELECTRICITE, GAZ, ERP, AMIANTE, BRUIT, SURFACE, COPROPRIETE, AUTORISATION, REGLEMENT_INTERIEUR, AUTRE]
TYPES_DOCUMENTS_COMMUNS = [NOTICE, VETUSTE, AUTRE]

BAIL_SIGNE = "Bail signé"
EDL_ENTREE = "État des lieux d'entrée signé"
EDL_SORTIE = "État des lieux de sortie signé"
ASSURANCE = "Attestation d'assurance"
CAUTION = "Acte de cautionnement"
AVENANT = "Avenant"
IDENTITE = "Pièce justificative"
TYPES_DOCUMENTS_BAIL = [BAIL_SIGNE, EDL_ENTREE, EDL_SORTIE, ASSURANCE, CAUTION, AVENANT, IDENTITE, AUTRE]

AIDE_VALIDITE = {
    DPE: "10 ans (DPE antérieurs à juillet 2021 : validité réduite).",
    PLOMB: "6 ans si du plomb est détecté, illimité sinon. Obligatoire si le logement date d'avant 1949.",
    ELECTRICITE: "6 ans. Obligatoire si l'installation a plus de 15 ans.",
    GAZ: "6 ans. Obligatoire si l'installation de gaz a plus de 15 ans.",
    ERP: ("Moins de 6 mois à la signature, daté et signé par le locataire. Obligatoire si le logement est en zone de plan de "
          "prévention des risques, de sismicité 2 à 5, de radon niveau 3, de recul du trait de côte ou de débroussaillement "
          "obligatoire (code de l'environnement, art. L125-5). À établir en ligne sur Géorisques."),
    AMIANTE: "Sans limite si aucun amiante. Permis de construire avant le 1er juillet 1997 : à tenir à disposition du locataire.",
    BRUIT: "Sans limite. Seulement si le logement est dans une zone d'exposition au bruit d'un aérodrome.",
    SURFACE: "Sans limite, sauf travaux modifiant la surface.",
    COPROPRIETE: "Extraits concernant la destination de l'immeuble, la jouissance des parties privatives et communes, et la quote-part des charges.",
    AUTORISATION: "Si la commune impose le « permis de louer ».",
    ASSURANCE: "1 an : redemandez l'attestation chaque année.",
}


def _plus_annees(value: date, annees: int) -> date:
    try:
        return value.replace(year=value.year + annees)
    except ValueError:  # 29 février
        return value.replace(year=value.year + annees, day=28)


def date_expiration_document(type_document: str, date_realisation: date | None,
                             plomb_detecte: bool = False) -> date | None:
    """Date de fin de validité d'un document, ou None s'il n'expire pas."""
    if date_realisation is None:
        return None
    if type_document == DPE:
        if date_realisation < date(2018, 1, 1):
            return min(_plus_annees(date_realisation, 10), date(2022, 12, 31))
        if date_realisation <= date(2021, 6, 30):
            return date(2024, 12, 31)
        return _plus_annees(date_realisation, 10) - timedelta(days=1)
    if type_document == PLOMB:
        return _plus_annees(date_realisation, 6) - timedelta(days=1) if plomb_detecte else None
    if type_document in (ELECTRICITE, GAZ):
        return _plus_annees(date_realisation, 6) - timedelta(days=1)
    if type_document == ERP:
        mois = date_realisation.month + 6
        annee = date_realisation.year + (mois - 1) // 12
        mois = (mois - 1) % 12 + 1
        jours = [31, 29 if annee % 4 == 0 and (annee % 100 or annee % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
        return date(annee, mois, min(date_realisation.day, jours[mois - 1])) - timedelta(days=1)
    if type_document == ASSURANCE:
        return _plus_annees(date_realisation, 1) - timedelta(days=1)
    return None


def statut_validite(date_expiration, reference: date, alerte_jours: int = 60) -> str:
    """« Valide », « Expire bientôt », « Expiré » ou « Sans limite »."""
    if date_expiration is None or pd.isna(date_expiration):
        return "Sans limite"
    expiration = date_expiration if isinstance(date_expiration, date) else pd.Timestamp(date_expiration).date()
    if expiration < reference:
        return "Expiré"
    if expiration <= reference + timedelta(days=alerte_jours):
        return "Expire bientôt"
    return "Valide"


# Nature d'une pièce au regard du bail :
# - à annexer : jointe au contrat et remise au locataire à la signature ;
# - à la remise des clés : établie (état des lieux) ou recueillie (assurance) lors de l'entrée dans les lieux ;
# - à tenir à disposition : communiquée au locataire sur demande (amiante, parties privatives).
ANNEXER = "à annexer"
REMISE_CLES = "à la remise des clés"
DISPOSITION = "à tenir à disposition"

PERMIS_DE_LOUER = ["Non concerné", "Déclaration de mise en location", "Autorisation préalable de mise en location"]


@dataclass(frozen=True)
class AnnexeAttendue:
    nom: str
    source: str            # "bien", "commun" ou "bail"
    types_document: tuple[str, ...]
    requise: bool
    raison: str
    nature: str = ANNEXER


def _texte(value) -> str:
    return "" if value is None or (not isinstance(value, str) and pd.isna(value)) else str(value)


def annexes_attendues(bien, garantie_type: str = "") -> list[AnnexeAttendue]:
    """Annexes à joindre au bail d'un logement vide, selon ses caractéristiques."""
    periode = _texte(bien.get("periode_construction"))
    regime = _texte(bien.get("regime_juridique"))
    energie = (_texte(bien.get("chauffage")) + " " + _texte(bien.get("eau_chaude"))).lower()
    avant_1949 = periode in ("Avant 1949", "", "À compléter")
    avant_1997 = periode in ("Avant 1949", "1949 à 1974", "1975 à 1989", "1990 à 2005", "", "À compléter")
    caution = garantie_type.startswith("Caution")
    permis = _texte(bien.get("permis_de_louer"))
    permis_requis = permis in PERMIS_DE_LOUER[1:]
    return [
        AnnexeAttendue("Notice d'information", "commun", (NOTICE,), True, "Arrêté du 29 mai 2015 : à joindre à tout bail."),
        AnnexeAttendue("État des lieux d'entrée", "bail", (EDL_ENTREE,), True, "Établi contradictoirement à la remise des clés.", REMISE_CLES),
        AnnexeAttendue("Diagnostic de performance énergétique (DPE)", "bien", (DPE,), True, "Obligatoire pour toute location."),
        AnnexeAttendue("Constat de risque d'exposition au plomb (CREP)", "bien", (PLOMB,), avant_1949,
                       "Logement construit avant 1949." if avant_1949 else "Logement construit après 1949."),
        AnnexeAttendue("État de l'installation intérieure d'électricité", "bien", (ELECTRICITE,), True, "Si l'installation a plus de 15 ans."),
        AnnexeAttendue("État de l'installation intérieure de gaz", "bien", (GAZ,), "gaz" in energie,
                       "Installation de gaz de plus de 15 ans." if "gaz" in energie else "Pas de gaz déclaré pour ce logement."),
        AnnexeAttendue("État des risques (ERP)", "bien", (ERP,), True,
                       "Moins de 6 mois à la signature, si la commune est exposée à un risque réglementé (Géorisques)."),
        AnnexeAttendue("Informations amiante (DAPP)", "bien", (AMIANTE,), False,
                       "À tenir à disposition (permis de construire avant le 1er juillet 1997)." if avant_1997 else "Logement récent.", DISPOSITION),
        AnnexeAttendue("Diagnostic bruit", "bien", (BRUIT,), False, "Seulement en zone de bruit d'un aérodrome."),
        AnnexeAttendue("Extrait du règlement de copropriété", "bien", (COPROPRIETE,), regime == "Copropriété",
                       "Logement en copropriété." if regime == "Copropriété" else "Pas de copropriété."),
        AnnexeAttendue("Attestation d'assurance du locataire", "bail", (ASSURANCE,), True, "Remise au plus tard avec les clés, puis chaque année.",
                       REMISE_CLES),
        AnnexeAttendue("Acte de cautionnement", "bail", (CAUTION,), caution, "Garant personne physique." if caution else "Pas de caution."),
        AnnexeAttendue("Autorisation ou récépissé de déclaration de mise en location", "bien", (AUTORISATION,), permis_requis,
                       f"Commune soumise au permis de louer ({permis.lower()})." if permis_requis else "Commune non soumise au permis de louer."),
        AnnexeAttendue("Règlement intérieur de l'immeuble", "bien", (REGLEMENT_INTERIEUR,), False,
                       "Facultatif : à annexer et faire signer s'il existe (Appartements → Documents du logement)."),
        AnnexeAttendue("Grille de vétusté", "commun", (VETUSTE,), False, "Facultative, recommandée pour les retenues sur dépôt."),
    ]


def statut_annexes(attendues: list[AnnexeAttendue], documents: pd.DataFrame, choix: dict[str, str],
                   reference: date) -> list[dict]:
    """Statut de chaque annexe à la date ``reference`` (en principe la signature).

    ``documents`` : colonnes type_document, nom_fichier, date_expiration, cree_le, chemin_fichier.
    ``choix`` : réglage manuel par annexe : « non applicable » ou « présente » (remise sur papier).
    """
    lignes = []
    for annexe in attendues:
        candidats = documents[documents.type_document.isin(annexe.types_document)] if not documents.empty else documents
        manuel = choix.get(annexe.nom, "")
        document = None
        if candidats is not None and not candidats.empty:
            document = candidats.sort_values("cree_le", ascending=False).iloc[0]
        if manuel == "non applicable":
            statut = "non applicable"
        elif document is not None:
            statut = "expirée" if statut_validite(document.date_expiration, reference, 0) == "Expiré" else "présente"
        elif manuel == "présente":
            statut = "présente (papier)"
        else:
            statut = "manquante" if annexe.requise else "non applicable"
        lignes.append({
            "annexe": annexe.nom, "statut": statut, "requise": annexe.requise, "raison": annexe.raison, "nature": annexe.nature,
            "fichier": None if document is None else document.nom_fichier,
            "chemin": None if document is None else document.chemin_fichier,
            "expiration": None if document is None else document.date_expiration,
        })
    return lignes
