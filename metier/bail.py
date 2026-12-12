"""Moteur de bail d'habitation (logement nu) : données, contrôles, rendu et contrôle PDF.

Le contrat suit la structure du contrat type du décret n° 2015-587 du 29 mai 2015
(rubriques I à XI) et reprend les clauses protectrices autorisées par la loi
n° 89-462 du 6 juillet 1989. Les clauses interdites par l'article 4 de la loi
(pénalités, frais de relance, prélèvement imposé, visites les jours fériés ou plus
de deux heures les jours ouvrables…) ne sont jamais ajoutées.

Les clauses dépendent de la situation : nature du bailleur (personne physique,
SCI familiale, SCI non familiale, autre personne morale), lien entre les
preneurs, garanties, date de signature. Une donnée inconnue n'est jamais
remplacée par une valeur par défaut juridiquement significative : elle est
signalée « [à compléter] » dans le brouillon et bloque la version à signer.

Sources (vérifiées le 12/12/2026 ; liste complète et conditions dans le README) :
- loi n° 89-462 du 6 juillet 1989, articles 3, 4, 6, 7, 8-1, 10, 13, 15, 17-1, 22, 22-1, 23 et 24 ;
- décret n° 2015-587 du 29 mai 2015 (contrat type), modifié par le décret n° 2026-596 du
  6 juillet 2026 (article 1 : contrats conclus ou renouvelés à partir du 1er octobre 2026, confirmé
  au Journal officiel) ;
- loi n° 2023-668 du 27 juillet 2023 (clause résolutoire obligatoire, délai de six semaines) et
  avis de la Cour de cassation du 13 juin 2024 n° 24-70002 (pas d'application aux baux antérieurs) ;
- code civil, articles 220, 515-4, 1751 (cotitularité : époux de plein droit, partenaires de PACS
  sur demande conjointe) ;
- Service-Public.fr F920 (mentions du bail), F1686 (clauses interdites), F22730 (TEOM récupérable
  hors frais de gestion), F2693 (animaux : interdiction possible des seuls chiens de 1re catégorie),
  F31269 (dépôt de garantie).
"""
from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
from io import BytesIO
import math
import re
from typing import Literal
from xml.sax.saxutils import escape

import fitz
import pandas as pd
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.pdfgen import canvas
from reportlab.platypus import CondPageBreak, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


@dataclass(frozen=True)
class LegalTemplateVersion:
    identifier: str
    lease_type: str
    starts_on: date
    ends_on: date | None
    source: str
    last_checked: date


LEGAL_TEMPLATES = (
    LegalTemplateVersion("bail_nu_2015", "logement_nu", date(2015, 8, 1), date(2024, 12, 31),
                         "Décret n° 2015-587 du 29 mai 2015, annexe 1", date(2026, 12, 12)),
    LegalTemplateVersion("bail_nu_2025", "logement_nu", date(2025, 1, 1), date(2026, 9, 30),
                         "Décret n° 2015-587 du 29 mai 2015, annexe 1", date(2026, 12, 12)),
    LegalTemplateVersion("bail_nu_2026", "logement_nu", date(2026, 10, 1), None,
                         "Décret n° 2015-587 du 29 mai 2015 modifié par le décret n° 2026-596 du 6 juillet 2026", date(2026, 12, 12)),
)

# Loi n° 2023-668 : en vigueur le 29 juillet 2023 ; le délai de six semaines ne s'applique pas aux baux antérieurs.
DATE_LOI_2023_668 = date(2023, 7, 29)

MODES_PAIEMENT = ["Virement bancaire", "Chèque", "Espèces (contre quittance)", "Prélèvement (au choix du locataire)"]
GARANTIES = ["Aucune", "Caution personne physique", "Garantie Visale (Action Logement)", "Autre garantie"]
RELATIONS_PRENEURS = ["Locataire seul", "Époux", "Partenaires de PACS", "Concubins ou colocataires"]
STATUTS_LOCATAIRE = ["Non précisé", "Étudiant non boursier", "Étudiant boursier", "Apprenti", "Autre situation"]
FORMES_BAILLEUR = ["SCI", "Personne physique", "Indivision", "SARL de famille", "Autre personne morale"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
VALEURS_A_COMPLETER = ("à compléter", "autre / à préciser")
A_COMPLETER = "[à compléter]"

# Nature des annexes (voir metier/diagnostics.py).
ANNEXER, REMISE_CLES, DISPOSITION = "à annexer", "à la remise des clés", "à tenir à disposition"


@dataclass
class LandlordData:
    name: str
    address: str
    legal_form: str
    sci_nature: str
    representative: str = ""
    email: str = ""
    phone: str = ""
    siren: str = ""
    rcs: str = ""


@dataclass
class TenantData:
    first_name: str
    last_name: str
    email: str = ""
    phone: str = ""

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()


@dataclass
class PropertyData:
    internal_name: str
    address: str
    number: str = ""
    street: str = ""
    complement: str = ""
    building: str = ""
    staircase: str = ""
    floor: str = ""
    door: str = ""
    postal_code: str = ""
    city: str = ""
    fiscal_id: str = ""
    property_type: str = "Appartement"
    habitat_type: str = ""
    legal_regime: str = ""
    construction_period: str = ""
    surface: float | None = None
    rooms: float | None = None
    annexes: str = ""
    accessories: str = ""
    common_parts: str = ""
    equipment: str = ""
    heating: str = ""
    hot_water: str = ""
    communication: str = ""
    destination: str = "Habitation principale"
    dpe: str = ""
    energy_min: float | None = None
    energy_max: float | None = None
    energy_year: int | None = None
    kitchen: str = ""
    sanitary: str = ""
    rental_permit: str = ""


@dataclass
class FinancialTerms:
    rent: float
    charges: float
    charges_mode: str
    payment_day: int
    periodicity: str
    payment_term: str
    deposit: float
    first_payment: float | None
    first_period: str
    irl_period: str
    irl_value: float | None
    revision_date: date | None
    tense_zone: bool = False
    rent_control: bool = False
    reference_rent: float | None = None
    reference_rent_ceiling: float | None = None
    rent_supplement: float | None = None
    supplement_reason: str = ""
    payment_method: str = "Virement bancaire"
    irl_zone: str = "Métropole"
    previous_rent: float | None = None
    previous_rent_date: date | None = None
    previous_rent_revision: date | None = None
    previous_situation: str = "inconnu"   # « précédent », « vacant », « vacant confirmé » ou « inconnu »
    previous_source: str = ""
    previous_end: date | None = None
    irl_published_period: str = ""
    irl_published_value: float | None = None


@dataclass
class DiagnosticData:
    dpe: str
    energy_min: float | None
    energy_max: float | None
    energy_year: int | None


@dataclass
class AnnexData:
    type: str
    status: str
    expires_on: date | None = None
    filename: str = ""
    nature: str = ANNEXER
    required: bool = True


@dataclass
class LeaseData:
    id: int
    start_date: date
    signature_date: date
    lease_type: str
    landlord: LandlordData
    tenants: list[TenantData]
    property: PropertyData
    financial: FinancialTerms
    diagnostics: DiagnosticData
    annexes: list[AnnexData] = field(default_factory=list)
    special_conditions: str = ""
    signature_place: str = ""
    works_since_last_lease: str = ""
    guarantee_type: str = "Aucune"
    guarantor: str = ""
    primary_residence_servitude: bool = False
    tenant_relation: str = ""
    tenant_status: str = "Non précisé"
    rent_guarantee_insurance: bool = False


@dataclass
class LeaseValidationResult:
    """Contrôles à trois niveaux. ``missing`` : informations indispensables, bloquantes pour la version à signer."""
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    infos: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not self.errors

    @property
    def blocking(self) -> list[str]:
        """Tout ce qui empêche d'éditer la version à signer, quel que soit le mode demandé."""
        return list(dict.fromkeys(self.errors + [f"Information manquante : {label}" for label in self.missing]))


def legal_template_for(when: date) -> LegalTemplateVersion:
    """Version du contrat type applicable à la date de signature.

    Un bail signé avant le contrat type (1er août 2015) est réédité selon la
    première version disponible : le document est alors une copie de travail.
    """
    for version in LEGAL_TEMPLATES:
        if version.starts_on <= when and (version.ends_on is None or when <= version.ends_on):
            return version
    return LEGAL_TEMPLATES[0]


def _clean(value, default: str = "") -> str:
    if value is None:
        return default
    try:
        if math.isnan(float(value)):
            return default
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    return default if text.lower() in ("", "nan", "nat", "none", "null") else text


def _number(value) -> float | None:
    try:
        number = float(value)
        return None if math.isnan(number) else number
    except (TypeError, ValueError):
        return None


def _bool_or_none(value) -> bool | None:
    number = _number(value)
    if number is None:
        return value if isinstance(value, bool) else None
    return bool(number)


def _date(value, fallback: date | None = None) -> date | None:
    if value is None:
        return fallback
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        stamp = pd.Timestamp(value)
    except (TypeError, ValueError):
        return fallback
    return fallback if pd.isna(stamp) else stamp.date()


def format_number(value: float | None) -> str:
    if value is None:
        return ""
    return str(int(value)) if float(value).is_integer() else f"{value:.1f}".replace(".", ",")


def format_euro(value: float | None) -> str:
    return f"{float(value or 0):,.2f} €".replace(",", " ").replace(".", ",")


def format_date_longue(value: date | None) -> str:
    if value is None:
        return ""
    return f"{'1er' if value.day == 1 else value.day} {MOIS[value.month - 1]} {value.year}"


def _arrondi(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def premiere_echeance(date_entree: date, loyer: float, charges: float, terme: str = "À échoir", jour_paiement: int = 5) -> dict:
    """Première échéance au prorata des jours calendaires réels du mois d'entrée (années bissextiles comprises).

    Renvoie le loyer et les charges proratisés séparément, le total, la période couverte et la date d'exigibilité :
    à la prise d'effet pour un paiement d'avance, au jour de paiement du mois suivant pour un paiement à terme échu.
    """
    jours_mois = monthrange(date_entree.year, date_entree.month)[1]
    jours = jours_mois - date_entree.day + 1
    part = Decimal(jours) / Decimal(jours_mois)
    loyer_du = _arrondi(Decimal(str(loyer)) * part)
    charges_dues = _arrondi(Decimal(str(charges)) * part)
    fin = date(date_entree.year, date_entree.month, jours_mois)
    if terme.lower().startswith("à échoir"):
        exigible = date_entree
    else:
        suivant = fin + timedelta(days=1)
        exigible = date(suivant.year, suivant.month, min(max(int(jour_paiement or 1), 1), monthrange(suivant.year, suivant.month)[1]))
    return {"jours": jours, "jours_mois": jours_mois, "debut": date_entree, "fin": fin, "loyer": loyer_du, "charges": charges_dues,
            "total": _arrondi(Decimal(str(loyer_du)) + Decimal(str(charges_dues))), "exigible": exigible}


def calculer_premiere_echeance_prorata(date_entree: date, loyer: float, charges: float) -> float:
    """Total de l'échéance du mois d'entrée, au prorata des jours d'occupation."""
    return premiere_echeance(date_entree, loyer, charges)["total"]


_ETAGE_NUMERIQUE = re.compile(r"^\d+$")


def _etage(texte: str) -> str:
    if not texte:
        return ""
    if _ETAGE_NUMERIQUE.match(texte):
        rang = int(texte)
        return "rez-de-chaussée" if rang == 0 else ("1er étage" if rang == 1 else f"{rang}e étage")
    return texte


def _avec_libelle(libelle: str, valeur: str) -> str:
    """« Bâtiment 1 » pour une valeur numérique ou brève, la valeur telle quelle si elle contient déjà le libellé."""
    if not valeur or valeur == "0":
        return ""
    return valeur if libelle.lower() in valeur.lower() else f"{libelle} {valeur}"


def format_address(property_data: PropertyData) -> str:
    """Adresse complète, sans répéter les numéros : « 4 rue Voltaire, bâtiment 1, escalier 1, 1er étage, porte 1, 66720 Tautavel »."""
    first = " ".join(part.strip() for part in (property_data.number, property_data.street) if part and part.strip())
    place = " ".join(part for part in (property_data.postal_code, property_data.city) if part)
    base = first or property_data.address
    if place and place in base:
        place = ""
    parts = [base, property_data.complement, _avec_libelle("bâtiment", property_data.building),
             _avec_libelle("escalier", property_data.staircase), _etage(property_data.floor), _avec_libelle("porte", property_data.door)]
    vus: list[str] = []
    for part in parts:
        if part and part.lower() not in (v.lower() for v in vus):
            vus.append(part)
    return ", ".join(vus) + (f", {place}" if place else "")


def parse_other_tenants(text: str) -> list[TenantData]:
    """Une ligne par preneur supplémentaire : « Prénom Nom »."""
    tenants = []
    for line in (text or "").splitlines():
        line = line.strip(" ,;")
        if not line:
            continue
        parts = line.split(maxsplit=1)
        tenants.append(TenantData(parts[0], parts[1] if len(parts) > 1 else ""))
    return tenants


def landlord_identity(landlord: LandlordData) -> str:
    """« SCI Dupont » sans répéter la forme si la dénomination la contient déjà."""
    if landlord.legal_form in ("Personne physique", "Indivision", "Autre personne morale", "Autre"):
        return landlord.name
    if landlord.legal_form and not landlord.name.lower().startswith(landlord.legal_form.lower()):
        return f"{landlord.legal_form} {landlord.name}".strip()
    return landlord.name


def landlord_kind(landlord: LandlordData) -> str:
    """« personne physique », « SCI familiale », « personne morale » ou « inconnu » (nature de la SCI non renseignée).

    Article 13 : une société civile constituée exclusivement entre parents et alliés jusqu'au quatrième
    degré inclus est assimilée à un bailleur personne physique (durée, reprise au profit d'un associé).
    La qualification doit être renseignée explicitement dans « Paramètres SCI » : elle n'est jamais déduite.
    """
    if landlord.legal_form in ("Personne physique", "Indivision"):
        return "personne physique"
    if landlord.legal_form == "SCI":
        return {"familiale": "SCI familiale", "non familiale": "personne morale"}.get(landlord.sci_nature, "inconnu")
    return "personne morale"


def lease_duration_years(landlord: LandlordData) -> int:
    """Trois ans pour un bailleur personne physique ou une SCI familiale, six ans sinon (articles 10 et 13)."""
    return 3 if landlord_kind(landlord) in ("personne physique", "SCI familiale") else 6


def build_lease_data(row, organisation: dict, annexes: list[AnnexData] | None = None) -> LeaseData:
    """Assemble les données du contrat. ``row`` peut porter, en plus des colonnes du bail, les clés calculées par l'application :
    ``precedent_etat``, ``precedent_loyer``, ``precedent_date``, ``precedent_revision``, ``precedent_fin`` (historique des baux)
    et ``irl_publie_periode`` / ``irl_publie_valeur`` (dernier IRL publié à la date de signature)."""
    get = row.get
    landlord = LandlordData(
        _clean(organisation.get("legal_name")), _clean(organisation.get("address")), _clean(organisation.get("legal_form"), "SCI"),
        _clean(organisation.get("nature_sci")), _clean(organisation.get("representant_legal")), _clean(organisation.get("email")),
        _clean(organisation.get("phone")), _clean(organisation.get("siren")), _clean(organisation.get("rcs")),
    )
    property_data = PropertyData(
        internal_name=_clean(get("property_name")), address=_clean(get("address")), number=_clean(get("numero_voie")),
        street=_clean(get("voie")), complement=_clean(get("complement_adresse")), building=_clean(get("batiment")),
        staircase=_clean(get("escalier")), floor=_clean(get("floor")), door=_clean(get("porte_lot")),
        postal_code=_clean(get("postal_code")), city=_clean(get("city")), fiscal_id=_clean(get("identifiant_fiscal")),
        property_type=_clean(get("property_type"), "Appartement"), habitat_type=_clean(get("type_habitat")),
        legal_regime=_clean(get("regime_juridique")), construction_period=_clean(get("periode_construction")),
        surface=_number(get("surface")), rooms=_number(get("rooms")), annexes=_clean(get("parties_annexes")),
        common_parts=_clean(get("parties_communes")), equipment=_clean(get("equipements")), heating=_clean(get("chauffage")),
        hot_water=_clean(get("eau_chaude")), communication=_clean(get("acces_communication")),
        destination=_clean(get("destination_locative"), "Habitation principale"),
        dpe=_clean(get("dpe")), energy_min=_number(get("depenses_energie_min")), energy_max=_number(get("depenses_energie_max")),
        energy_year=int(_number(get("annee_reference_energie"))) if _number(get("annee_reference_energie")) else None,
        kitchen=_clean(get("equipements_cuisine")), sanitary=_clean(get("equipements_sanitaires")),
        rental_permit=_clean(get("permis_de_louer")),
    )
    start = _date(get("start_date"), date.today()) or date.today()
    signature = _date(get("date_signature"), start) or start

    # Précédent locataire : saisie manuelle prioritaire, sinon historique des baux, sinon confirmation de vacance.
    stored_rent = _number(get("loyer_precedent"))
    if stored_rent:
        situation, source = "précédent", "saisie"
        previous = (stored_rent, _date(get("date_loyer_precedent")), _date(get("date_revision_precedent")), _date(get("precedent_fin")))
    else:
        etat = _clean(get("precedent_etat"))
        previous = (_number(get("precedent_loyer")), _date(get("precedent_date")), _date(get("precedent_revision")), _date(get("precedent_fin")))
        if etat in ("précédent", "vacant"):
            situation, source = etat, "historique"
        elif _bool_or_none(get("logement_vacant_18_mois")):
            situation, source = "vacant confirmé", "saisie"
        else:
            situation, source = "inconnu", ""
    if situation == "précédent" and source == "historique" and _date(get("date_revision_precedent")):
        previous = (previous[0], previous[1], _date(get("date_revision_precedent")), previous[3])

    stored_period, stored_value = _clean(get("periode_irl_reference")), _number(get("indice_irl_reference"))
    published_period, published_value = _clean(get("irl_publie_periode")), _number(get("irl_publie_valeur"))
    financial = FinancialTerms(
        rent=float(_number(get("monthly_rent")) or 0), charges=float(_number(get("monthly_charges")) or 0),
        charges_mode=_clean(get("mode_charges"), "Provision avec régularisation annuelle"), payment_day=int(_number(get("payment_day")) or 5),
        periodicity=_clean(get("periodicite_paiement"), "Mensuelle"), payment_term=_clean(get("terme_paiement"), "À échoir"),
        deposit=float(_number(get("deposit")) or 0), first_payment=_number(get("premiere_echeance")), first_period=_clean(get("periode_premiere_echeance")),
        irl_period=stored_period or published_period, irl_value=stored_value if stored_period else published_value,
        revision_date=_date(get("date_revision_loyer"), start), tense_zone=bool(_number(get("zone_tendue")) or 0),
        rent_control=bool(_number(get("encadrement_loyer")) or 0),
        reference_rent=_number(get("loyer_reference")), reference_rent_ceiling=_number(get("loyer_reference_majore")),
        rent_supplement=_number(get("complement_loyer")), supplement_reason=_clean(get("justification_complement")),
        payment_method=_clean(get("mode_paiement"), "Virement bancaire"), irl_zone=_clean(get("zone_irl"), "Métropole"),
        previous_rent=previous[0], previous_rent_date=previous[1], previous_rent_revision=previous[2],
        previous_situation=situation, previous_source=source, previous_end=previous[3],
        irl_published_period=published_period, irl_published_value=published_value,
    )
    tenants = [TenantData(_clean(get("first_name")), _clean(get("last_name")), _clean(get("email")), _clean(get("phone")))]
    tenants += parse_other_tenants(_clean(get("autres_preneurs")))
    relation = _clean(get("relation_preneurs")) or ("Locataire seul" if len(tenants) == 1 else "")
    return LeaseData(
        int(_number(get("id")) or 0), start, signature, "logement_nu", landlord, tenants,
        property_data, financial, DiagnosticData(property_data.dpe, property_data.energy_min, property_data.energy_max, property_data.energy_year),
        annexes or [], _clean(get("conditions_particulieres")),
        _clean(get("lieu_signature")) or property_data.city,   # par défaut, la ville du logement
        _clean(get("travaux_depuis_dernier_bail")),
        _clean(get("garantie_type"), "Aucune"), _clean(get("garant")), bool(_number(get("servitude_residence_principale")) or 0),
        relation, _clean(get("statut_locataire"), "Non précisé"), bool(_number(get("assurance_loyers_impayes")) or 0),
    )


def _is_missing(value) -> bool:
    if value in (None, "", 0):
        return True
    return isinstance(value, str) and value.strip().lower() in VALEURS_A_COMPLETER


def _plus_mois(jour: date, mois: int) -> date:
    annee, rang = divmod(jour.month - 1 + mois, 12)
    return date(jour.year + annee, rang + 1, min(jour.day, monthrange(jour.year + annee, rang + 1)[1]))


def validate_lease(data: LeaseData, mode: Literal["brouillon", "final"]) -> LeaseValidationResult:
    """Contrôles avant finalisation, à trois niveaux.

    - Erreur bloquante : donnée ou pièce indispensable manquante, incohérence juridique. En brouillon, les
      informations manquantes sont listées dans ``missing`` (le brouillon reste éditable) ; en version finale,
      elles deviennent des erreurs.
    - Avertissement : point à vérifier par une personne.
    - Information : recommandation facultative, ou pièce établie plus tard (état des lieux, assurance à la remise des clés).
    """
    result = LeaseValidationResult()
    prop, fin = data.property, data.financial
    kind = landlord_kind(data.landlord)
    required = {
        "Bailleur : dénomination (Paramètres SCI)": data.landlord.name, "Bailleur : siège social ou domicile (Paramètres SCI)": data.landlord.address,
        "Locataire : prénom": data.tenants[0].first_name, "Locataire : nom": data.tenants[0].last_name,
        "Logement : adresse": format_address(prop), "Logement : type d'habitat": prop.habitat_type,
        "Logement : régime juridique": prop.legal_regime, "Logement : période de construction": prop.construction_period,
        "Logement : surface habitable": prop.surface, "Logement : nombre de pièces principales": prop.rooms,
        "Logement : chauffage (individuel ou collectif)": prop.heating, "Logement : production d'eau chaude": prop.hot_water,
        "Logement : équipements de la cuisine (Appartements → Modifier)": prop.kitchen,
        "Logement : équipements sanitaires (Appartements → Modifier)": prop.sanitary,
        "Logement : classe DPE": data.diagnostics.dpe, "IRL : trimestre de référence": fin.irl_period,
        "IRL : valeur de référence": fin.irl_value, "Loyer hors charges": fin.rent,
        "Travaux depuis le dernier bail (nature et montant, ou « Néant »)": data.works_since_last_lease,
    }
    if kind == "inconnu":
        required["SCI : nature familiale ou non familiale (Paramètres SCI)"] = ""
    for label, value in required.items():
        if _is_missing(value):
            result.missing.append(label)
    if len(data.tenants) > 1 and data.tenant_relation in ("", "Locataire seul"):
        result.missing.append("Lien entre les preneurs (époux, partenaires de PACS, concubins ou colocataires)")
    if len(data.tenants) == 1 and data.tenant_relation in RELATIONS_PRENEURS[1:]:
        result.warnings.append(f"Lien « {data.tenant_relation} » indiqué, mais un seul preneur est nommé : ajoutez l'autre preneur ou choisissez « Locataire seul ».")

    # Précédent locataire (article 3) : jamais affirmé sans source.
    if fin.previous_situation == "inconnu":
        result.missing.append("Précédent locataire : dernier loyer, ou confirmation que le logement n'a pas été loué dans les 18 mois")
    elif fin.previous_situation == "précédent":
        if not fin.previous_rent:
            result.missing.append("Précédent locataire : montant du dernier loyer")
        if not fin.previous_rent_date:
            result.missing.append("Précédent locataire : date du dernier versement du loyer")
        if fin.previous_source == "historique":
            result.infos.append("Loyer du précédent locataire repris de l'historique des baux" +
                                (f" (bail terminé le {fin.previous_end.strftime('%d/%m/%Y')})." if fin.previous_end else "."))

    recommended = {
        "Logement : identifiant fiscal (avis de taxe foncière)": prop.fiscal_id,
        "Logement : dépenses annuelles d'énergie (estimation basse du DPE)": data.diagnostics.energy_min,
        "Logement : dépenses annuelles d'énergie (estimation haute du DPE)": data.diagnostics.energy_max,
        "Logement : année de référence des prix de l'énergie (DPE)": data.diagnostics.energy_year,
        "Lieu de signature": data.signature_place,
    }
    for label, value in recommended.items():
        if _is_missing(value):
            result.warnings.append(f"À compléter : {label}.")

    # Logement
    if prop.surface is not None and prop.surface < 9:
        result.errors.append("La surface habitable est inférieure à 9 m² : le logement n'est pas décent.")
    if prop.rooms is not None and not float(prop.rooms).is_integer():
        result.errors.append("Le nombre de pièces principales doit être un entier.")
    dpe = data.diagnostics.dpe.upper()
    metropole = fin.irl_zone != "Outre-mer"
    if dpe == "G" and data.signature_date >= (date(2025, 1, 1) if metropole else date(2028, 1, 1)):
        result.errors.append("Logement classé G : il n'est plus considéré comme décent pour un nouveau bail (loi Climat et résilience).")
    elif dpe == "F":
        result.warnings.append("Logement classé F : loyer gelé (pas de révision ni de hausse à la relocation) et logement non décent à partir de 2028.")
    elif dpe == "E":
        result.infos.append("Logement classé E : il ne sera plus considéré comme décent à partir de 2034.")

    # Dates
    if data.signature_date > data.start_date:
        result.warnings.append("La date de signature est postérieure à la prise d'effet : vérifiez les dates.")
    if fin.revision_date and fin.revision_date < data.start_date:
        result.warnings.append("La date annuelle de révision est antérieure à la prise d'effet du bail.")
    if fin.irl_published_period and fin.irl_period and fin.irl_period != fin.irl_published_period:
        result.warnings.append(f"IRL de référence {fin.irl_period} : le dernier indice publié à la date de signature est le "
                               f"{fin.irl_published_period}. Vérifiez le trimestre choisi.")
    elif fin.irl_published_period and fin.irl_period == fin.irl_published_period and not data.financial.irl_value:
        result.missing.append("IRL : valeur de référence")

    # Conditions financières
    if fin.deposit > fin.rent + 0.005:
        result.errors.append("Le dépôt de garantie dépasse un mois de loyer hors charges (maximum légal pour un logement nu).")
    colocation = data.tenant_relation == "Concubins ou colocataires" and len(data.tenants) > 1
    if fin.charges_mode.startswith("Forfait") and not colocation:
        result.errors.append("Forfait de charges : il n'est permis, pour un logement nu, qu'en colocation (article 8-1). "
                             "Choisissez des provisions avec régularisation annuelle.")
    if fin.payment_method.startswith("Prélèvement"):
        result.warnings.append("Le prélèvement automatique ne peut pas être imposé au locataire : il doit le choisir (article 4 de la loi de 1989).")
    echeance = premiere_echeance(data.start_date, fin.rent, fin.charges, fin.payment_term, fin.payment_day)
    if fin.first_payment is not None and abs(fin.first_payment - echeance["total"]) > 0.01:
        result.warnings.append(f"Première échéance enregistrée {format_euro(fin.first_payment)} ; le prorata calculé sur "
                               f"{echeance['jours']} jours / {echeance['jours_mois']} donne {format_euro(echeance['total'])}. Le contrat retient le calcul.")
    if fin.rent_control:
        if fin.reference_rent is None or fin.reference_rent_ceiling is None:
            result.missing.append("Encadrement : loyer de référence et loyer de référence majoré")
        elif fin.rent > fin.reference_rent_ceiling + 0.005 and not (fin.rent_supplement or 0):
            result.errors.append("Encadrement : le loyer dépasse le loyer de référence majoré sans complément de loyer justifié.")
    if (fin.rent_supplement or 0) > 0 and not fin.supplement_reason:
        result.missing.append("Complément de loyer : justification")

    # Garanties (article 22-1)
    if data.guarantee_type == "Caution personne physique":
        if not data.guarantor:
            result.missing.append("Caution : nom et adresse du garant")
        if kind == "personne morale" and data.tenant_status != "Étudiant non boursier":
            result.errors.append("Bailleur personne morale (hors SCI familiale) : une caution personne physique n'est permise que pour "
                                 "un étudiant non boursier (article 22-1). Sinon, utilisez un organisme comme Visale.")
    if data.guarantee_type.startswith("Caution") and data.rent_guarantee_insurance and data.tenant_status not in ("Étudiant non boursier", "Étudiant boursier", "Apprenti"):
        result.errors.append("Assurance loyers impayés souscrite : le cautionnement ne peut pas être demandé, à peine de nullité, "
                             "sauf pour un étudiant ou un apprenti (article 22-1).")
    if data.guarantee_type.startswith("Garantie Visale") and data.rent_guarantee_insurance:
        result.warnings.append("Visale et assurance loyers impayés : vérifiez les conditions de Visale, qui excluent en principe ce cumul.")

    if data.signature_date < LEGAL_TEMPLATES[0].starts_on:
        result.warnings.append("Bail signé avant le contrat type du 1er août 2015 : ce document est une réédition de travail.")

    # Annexes
    for annex in data.annexes:
        if annex.nature == REMISE_CLES:
            if annex.status in ("manquante", "expirée"):
                result.infos.append(f"{annex.type} : à établir ou recueillir lors de la remise des clés.")
        elif annex.nature == DISPOSITION:
            if annex.status in ("manquante", "expirée"):
                result.infos.append(f"{annex.type} : à tenir à la disposition du locataire.")
        elif annex.status == "manquante" and annex.required:
            result.missing.append(f"Annexe à joindre : {annex.type}")
        elif annex.status == "expirée" and annex.required:
            result.missing.append(f"Annexe expirée à la date de signature : {annex.type}")
    if not any(annex.type.startswith("Règlement intérieur") and annex.status.startswith("présente") for annex in data.annexes):
        result.infos.append("Aucun règlement intérieur annexé : il peut être généré dans Appartements → Documents du logement.")

    if mode == "final":
        result.errors.extend(f"Information manquante : {label}" for label in result.missing)
    return result


class NumberedCanvas(canvas.Canvas):
    """Ajoute « Page X / Y » et la zone de paraphes sans perturber la pagination Platypus."""

    def __init__(self, *args, draft: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        self._states = []
        self._draft = draft

    def showPage(self):
        self._states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._states)
        for state in self._states:
            self.__dict__.update(state)
            if self._draft:
                self.saveState()
                self.setFont("Times-Bold", 44)
                self.setFillColor(colors.Color(0.85, 0.1, 0.1, alpha=0.12))
                self.translate(A4[0] / 2, A4[1] / 2)
                self.rotate(45)
                self.drawCentredString(0, 0, "BROUILLON — NE PAS SIGNER")
                self.restoreState()
            self.setFont("Times-Roman", 8)
            self.drawString(1.7 * cm, 1.05 * cm, "Contrat de location — logement nu")
            self.drawCentredString(A4[0] / 2, 1.05 * cm, f"Page {self._pageNumber} / {total}")
            self.drawRightString(A4[0] - 1.7 * cm, 1.05 * cm, "Paraphes : ............ / ............")
            super().showPage()
        super().save()


def _paragraph(text: str, style: ParagraphStyle) -> Paragraph:
    return Paragraph(escape(text).replace("\n", "<br/>"), style)


def _bullets(items: list[str], style: ParagraphStyle) -> list[Paragraph]:
    return [Paragraph("•&nbsp;&nbsp;" + escape(item), style) for item in items if item]


def _tenant_line(tenant: TenantData) -> str:
    contact = ", ".join(part for part in (tenant.phone and f"tél. {tenant.phone}", tenant.email and f"courriel : {tenant.email}") if part)
    return tenant.full_name + (f" ({contact})" if contact else "")


def _solidarity_text(data: LeaseData) -> list[str]:
    """Clause adaptée au lien entre les preneurs (articles 8-1 de la loi de 1989, 220, 515-4 et 1751 du code civil)."""
    relation = data.tenant_relation
    caution = " et de sa caution" if data.guarantee_type == "Caution personne physique" else ""
    if len(data.tenants) == 1:
        return ["Le locataire est seul preneur du présent contrat. Conformément à l'article 1751 du code civil, s'il est marié, le bail du "
                "local servant effectivement à l'habitation des deux époux est réputé appartenir à l'un et à l'autre ; des partenaires "
                "liés par un pacte civil de solidarité n'en deviennent cotitulaires que s'ils en font la demande conjointe au bailleur."]
    commun = ("Pour l'exécution de toutes les obligations du présent contrat, et notamment le paiement des loyers, charges, indemnités "
              "d'occupation et réparations locatives, les preneurs sont tenus solidairement et indivisiblement entre eux.")
    if relation == "Époux":
        return [commun, "Les preneurs, mariés, sont cotitulaires du bail (article 1751 du code civil) et tenus solidairement des dettes "
                        "ménagères dans les conditions de l'article 220 du même code, jusqu'à la transcription du divorce."]
    if relation == "Partenaires de PACS":
        return [commun, "Les preneurs, partenaires liés par un pacte civil de solidarité, signent tous deux le présent contrat et en sont "
                        "cotitulaires ; ils sont en outre tenus solidairement des dettes contractées pour les besoins de la vie courante "
                        "(article 515-4 du code civil)."]
    return [commun, "Le présent contrat constitue une colocation au sens de l'article 8-1 de la loi du 6 juillet 1989. En cas de congé "
                    f"délivré par l'un des colocataires, la solidarité de celui-ci{caution} prend fin à la date d'effet du congé si un "
                    "nouveau colocataire figure au bail et, à défaut, au plus tard à l'expiration d'un délai de six mois après la date "
                    "d'effet du congé."]


def render_lease_pdf(data: LeaseData, mode: Literal["brouillon", "final"]) -> bytes:
    template = legal_template_for(data.signature_date)
    draft = mode == "brouillon"
    buffer = BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=1.9 * cm, rightMargin=1.9 * cm, topMargin=1.6 * cm,
                                 bottomMargin=1.7 * cm, title="Contrat de location", author=data.landlord.name)
    styles = getSampleStyleSheet()
    title = ParagraphStyle("LeaseTitle", parent=styles["Title"], fontName="Times-Bold", alignment=TA_CENTER, fontSize=15, leading=18, spaceAfter=4)
    subtitle = ParagraphStyle("LeaseSub", parent=styles["BodyText"], fontName="Times-Italic", alignment=TA_CENTER, fontSize=8.8, leading=11, spaceAfter=10)
    heading = ParagraphStyle("LeaseHeading", parent=styles["Heading2"], fontName="Times-Bold", fontSize=11.5, leading=14, spaceBefore=10, spaceAfter=4, keepWithNext=True)
    subheading = ParagraphStyle("LeaseSubHeading", parent=heading, fontSize=10, leading=12.5, spaceBefore=5, spaceAfter=2)
    body = ParagraphStyle("LeaseBody", parent=styles["BodyText"], fontName="Times-Roman", fontSize=9.8, leading=12.4, spaceAfter=4,
                          alignment=TA_JUSTIFY, allowWidows=0, allowOrphans=0)
    bullet = ParagraphStyle("LeaseBullet", parent=body, leftIndent=12, firstLineIndent=-8, spaceAfter=2)
    small = ParagraphStyle("LeaseSmall", parent=body, fontSize=8.6, leading=10.6)
    table_style = TableStyle([("GRID", (0, 0), (-1, -1), .3, colors.HexColor("#B0B0B0")), ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F2F2F2")),
                              ("FONTNAME", (0, 0), (0, -1), "Times-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 8.8), ("LEADING", (0, 0), (-1, -1), 10.5),
                              ("VALIGN", (0, 0), (-1, -1), "TOP"), ("PADDING", (0, 0), (-1, -1), 4)])

    def valeur(texte, defaut: str = A_COMPLETER) -> str:
        """Une valeur inconnue apparaît « [à compléter] » : le brouillon ne la remplace jamais par un défaut."""
        return texte if not _is_missing(texte) else defaut

    def tableau(rows: list[list[str]]) -> Table:
        table = Table([[label, Paragraph(escape(str(content)), small)] for label, content in rows], colWidths=[4.6 * cm, 12.7 * cm], repeatRows=0)
        table.setStyle(table_style)
        return table

    landlord, prop, fin = data.landlord, data.property, data.financial
    tenants = data.tenants
    several = len(tenants) > 1
    le_locataire = "les locataires" if several else "le locataire"
    kind = landlord_kind(landlord)
    years = lease_duration_years(landlord)
    duration = "trois (3) ans" if years == 3 else "six (6) ans"
    identity = landlord_identity(landlord)
    collective = prop.habitat_type == "Immeuble collectif"
    story: list = [
        Paragraph("CONTRAT DE LOCATION DE LOGEMENT VIDE", title),
        Paragraph("Soumis au titre Ier de la loi n° 89-462 du 6 juillet 1989 tendant à améliorer les rapports locatifs et portant "
                  "modification de la loi n° 86-1290 du 23 décembre 1986. Contrat type : " + escape(template.source) + ".", subtitle),
    ]
    if draft:
        story.append(Paragraph("BROUILLON — DOCUMENT DE TRAVAIL, NE PAS SIGNER",
                               ParagraphStyle("Draft", parent=title, textColor=colors.red, fontSize=10.5, spaceAfter=8)))
    story += [
        _paragraph("Champ d'application : le présent contrat s'applique à la location d'un logement vide constituant la résidence "
                   "principale du preneur, c'est-à-dire occupée au moins huit mois par an, sauf obligation professionnelle, raison de "
                   "santé ou cas de force majeure. Le régime de ce contrat est défini par la loi du 6 juillet 1989, dont les "
                   "dispositions sont d'ordre public : les parties ne peuvent pas y déroger.", small),
        Paragraph("I. Désignation des parties", heading),
        Paragraph("A. Le bailleur", subheading),
    ]
    if kind == "personne physique":
        landlord_text = (f"{identity}, demeurant {landlord.address.replace(chr(10), ', ')}"
                         + (f" (tél. {landlord.phone})" if landlord.phone else "") + (f", courriel : {landlord.email}" if landlord.email else "")
                         + ", ci-après dénommé(e) « le bailleur », personne physique.")
    else:
        nature = {"SCI familiale": ", société civile constituée exclusivement entre parents et alliés jusqu'au quatrième degré inclus "
                                   "(SCI familiale, article 13 de la loi du 6 juillet 1989)",
                  "personne morale": ", société civile non familiale" if landlord.legal_form == "SCI" else ""}.get(kind, f", nature {A_COMPLETER}")
        landlord_text = (f"{identity}{nature}, dont le siège social est situé {landlord.address.replace(chr(10), ', ')}"
                         + (f", immatriculée {landlord.rcs}" if landlord.rcs else (f", SIREN {landlord.siren}" if landlord.siren else ""))
                         + (f", représentée par {landlord.representative}" if landlord.representative else "")
                         + (f" (tél. {landlord.phone})" if landlord.phone else "") + (f", courriel : {landlord.email}" if landlord.email else "")
                         + ", ci-après dénommée « le bailleur », personne morale.")
    story.append(_paragraph(landlord_text + " Le bail est conclu directement entre les parties, sans mandataire.", body))
    story.append(Paragraph("B. Le(s) locataire(s)", subheading))
    story += _bullets([_tenant_line(tenant) for tenant in tenants], bullet)
    lien = {"Époux": " Les preneurs sont mariés.", "Partenaires de PACS": " Les preneurs sont liés par un pacte civil de solidarité.",
            "Concubins ou colocataires": " Les preneurs sont colocataires."}.get(data.tenant_relation, "") if several else ""
    story.append(_paragraph("ci-après dénommé(s) « le locataire »." + lien + (" Les preneurs sont tenus solidairement (rubrique VII)." if several else ""), body))

    # II. Objet du contrat
    story.append(Paragraph("II. Objet du contrat", heading))
    story.append(_paragraph("Le présent contrat a pour objet la location du logement et des dépendances ci-après désignés :", body))
    story.append(Paragraph("A. Consistance du logement", subheading))
    rows = [["Adresse", valeur(format_address(prop))]]
    rows.append(["Identifiant fiscal", valeur(prop.fiscal_id, "non communiqué")])
    rows += [["Type", prop.property_type + (f" — {prop.habitat_type}" if prop.habitat_type else f" — {A_COMPLETER}")],
             ["Régime juridique", valeur(prop.legal_regime)], ["Période de construction", valeur(prop.construction_period)],
             ["Surface habitable", f"{format_number(prop.surface)} m²" if prop.surface else A_COMPLETER],
             ["Pièces principales", format_number(prop.rooms) if prop.rooms else A_COMPLETER]]
    if prop.annexes:
        rows.append(["Autres parties du logement", prop.annexes])
    rows += [["Équipements de la cuisine", valeur(prop.kitchen)], ["Équipements sanitaires", valeur(prop.sanitary)]]
    if prop.equipment:
        rows.append(["Autres équipements", prop.equipment])
    rows += [["Chauffage", valeur(prop.heating)], ["Eau chaude sanitaire", valeur(prop.hot_water)]]
    energy = f"Classe énergétique (DPE) : {prop.dpe or A_COMPLETER}"
    if prop.energy_min and prop.energy_max:
        energy += (f". Montant estimé des dépenses annuelles d'énergie pour un usage standard : entre {format_euro(prop.energy_min)} "
                   f"et {format_euro(prop.energy_max)} par an" + (f" (prix de référence {prop.energy_year})" if prop.energy_year else ""))
    rows.append(["Performance énergétique", energy + "."])
    story.append(tableau(rows))
    common = prop.common_parts or (
        "Le locataire a l'usage des parties et équipements communs dans les conditions prévues par le règlement de copropriété, "
        "dont les extraits lui sont communiqués." if prop.legal_regime == "Copropriété"
        else ("Le locataire a l'usage des parties communes de l'immeuble (accès, escaliers, boîte aux lettres) conformément à leur destination."
              if collective else "Néant."))
    story += [
        Paragraph("B. Destination des locaux", subheading),
        _paragraph("Usage d'habitation exclusivement, à titre de résidence principale du locataire. Aucune activité professionnelle, "
                   "commerciale ou artisanale ne peut y être exercée, ni aucune location meublée ou de courte durée, sans l'accord "
                   "préalable et écrit du bailleur." if prop.destination == "Habitation principale"
                   else f"{prop.destination}. Le locataire s'oblige à respecter cette destination.", body),
        Paragraph("C. Locaux et équipements accessoires à usage privatif", subheading),
        _paragraph(prop.annexes or "Néant.", body),
        Paragraph("D. Parties et équipements communs", subheading),
        _paragraph(common, body),
        Paragraph("E. Équipements d'accès aux technologies de l'information et de la communication", subheading),
        _paragraph(prop.communication or "Raccordement téléphonique / internet selon les réseaux disponibles ; les abonnements sont souscrits par le locataire.", body),
    ]
    if data.primary_residence_servitude:
        story += [Paragraph("F. Servitude de résidence principale", subheading),
                  _paragraph("Le logement est soumis à une servitude de résidence principale instituée par le plan local d'urbanisme "
                             "(article L. 151-14-1 du code de l'urbanisme) : il doit être occupé à titre de résidence principale.", body)]

    # III. Durée
    if kind in ("personne physique", "SCI familiale"):
        reprise = ("D. Congé donné par le bailleur : six mois au moins avant le terme du contrat, uniquement pour reprendre le logement afin "
                   + ("de l'habiter lui-même ou d'y loger un proche" if kind == "personne physique"
                      else "d'y loger l'un des associés de la société (article 13 de la loi du 6 juillet 1989)")
                   + ", pour le vendre, ou pour un motif légitime et sérieux, notamment l'inexécution par le locataire de l'une de ses "
                   "obligations, dans les conditions et sous les réserves de l'article 15 de la loi du 6 juillet 1989 (notamment la "
                   "protection des locataires âgés de plus de soixante-cinq ans aux ressources modestes).")
    else:
        reprise = ("D. Congé donné par le bailleur : six mois au moins avant le terme du contrat, uniquement pour vendre le logement ou pour "
                   "un motif légitime et sérieux, notamment l'inexécution par le locataire de l'une de ses obligations, dans les conditions "
                   "et sous les réserves de l'article 15 de la loi du 6 juillet 1989. Le bailleur, personne morale non familiale, ne peut "
                   "pas donner congé pour reprendre le logement afin de l'habiter.")
    story += [
        Paragraph("III. Date de prise d'effet et durée du contrat", heading),
        _paragraph(f"A. Prise d'effet : le contrat prend effet le {format_date_longue(data.start_date)}.", body),
        _paragraph(f"B. Durée : le contrat est conclu pour une durée de {duration}"
                   + (", le bailleur étant une personne morale" if years == 6 else
                      (", le bailleur étant une personne physique" if kind == "personne physique" else ", le bailleur étant une société civile familiale"))
                   + f". À défaut de congé délivré dans les conditions ci-dessous, il est reconduit tacitement pour des périodes de {duration}, "
                   "ou renouvelé.", body),
        _paragraph("C. Congé donné par le locataire : le locataire peut donner congé à tout moment. Le préavis est de trois mois. Il est "
                   "réduit à un mois si le logement est situé dans une zone tendue, en cas d'obtention d'un premier emploi, de mutation, "
                   "de perte d'emploi ou de nouvel emploi consécutif à une perte d'emploi, pour raison de santé justifiée par certificat "
                   "médical, pour le bénéficiaire du RSA ou de l'AAH, ou en cas d'attribution d'un logement social ; le locataire précise "
                   "alors le motif et le justifie lors de l'envoi du congé, à défaut de quoi le préavis de trois mois s'applique. "
                   "Le loyer et les charges restent dus pendant toute la durée du préavis, sauf si le logement est occupé avant son "
                   "terme par un autre locataire en accord avec le bailleur.", body),
        _paragraph(reprise, body),
        _paragraph("E. Forme du congé : le congé est notifié par lettre recommandée avec demande d'avis de réception, signifié par acte "
                   "de commissaire de justice ou remis en main propre contre récépissé ou émargement. Le délai de préavis court à "
                   "compter du jour de la réception de la lettre, de la signification de l'acte ou de la remise en main propre.", body),
    ]

    # IV. Conditions financières
    story.append(Paragraph("IV. Conditions financières", heading))
    story.append(Paragraph("A. Loyer", subheading))
    story.append(_paragraph(f"1° Montant du loyer mensuel hors charges : {format_euro(fin.rent)}.", body))
    story.append(_paragraph("2° Le logement " + ("est" if fin.tense_zone else "n'est pas") + " situé dans une zone soumise au décret fixant "
                            "annuellement le montant maximum d'évolution des loyers à la relocation (zone tendue). Le loyer "
                            + ("est" if fin.rent_control else "n'est pas") + " soumis au loyer de référence majoré fixé par arrêté préfectoral "
                            "(encadrement des loyers).", body))
    if fin.rent_control:
        story.append(_paragraph(f"Loyer de référence : {format_euro(fin.reference_rent) if fin.reference_rent is not None else A_COMPLETER} par mois ; "
                                f"loyer de référence majoré : {format_euro(fin.reference_rent_ceiling) if fin.reference_rent_ceiling is not None else A_COMPLETER} par mois.", body))
    if fin.rent_supplement:
        story.append(_paragraph(f"Complément de loyer : {format_euro(fin.rent_supplement)}. Caractéristiques le justifiant : {valeur(fin.supplement_reason)}.", body))
    revision = fin.revision_date or data.start_date
    irl_value = f"{fin.irl_value:.2f}".replace(".", ",") if fin.irl_value else A_COMPLETER
    story.append(_paragraph(
        f"3° Révision annuelle : le loyer est révisé chaque année le {revision.day} {MOIS[revision.month - 1]}, en fonction de la "
        f"variation de l'indice de référence des loyers (IRL) publié par l'INSEE ({fin.irl_zone}). Le trimestre de référence est le "
        f"{fin.irl_period[:2] if fin.irl_period else A_COMPLETER} ; l'indice de référence à la signature est celui du "
        f"{fin.irl_period or A_COMPLETER} (valeur {irl_value}). À chaque révision, le nouveau loyer est égal au loyer en vigueur "
        "multiplié par l'IRL de ce trimestre publié l'année de la révision et divisé par l'IRL du même trimestre de l'année "
        "précédente. Le bailleur dispose d'un délai d'un an à compter de la date de révision pour en faire la demande ; la révision "
        "prend alors effet à la date de sa demande, sans effet rétroactif, et à défaut de demande dans ce délai il est réputé y avoir "
        "renoncé pour l'année écoulée (article 17-1 de la loi du 6 juillet 1989). Aucune révision ne peut intervenir lorsque le "
        "logement relève des classes F ou G du diagnostic de performance énergétique, dans les conditions de cet article.", body))
    if fin.previous_situation == "précédent":
        story.append(_paragraph(
            "4° Information relative au précédent locataire, parti moins de dix-huit mois avant la signature du présent contrat : "
            f"dernier loyer acquitté {format_euro(fin.previous_rent) if fin.previous_rent else A_COMPLETER} hors charges"
            + (f", versé le {fin.previous_rent_date.strftime('%d/%m/%Y')}" if fin.previous_rent_date else f", date de versement {A_COMPLETER}")
            + (f" ; dernière révision le {fin.previous_rent_revision.strftime('%d/%m/%Y')}" if fin.previous_rent_revision
               else " ; aucune révision enregistrée pour ce locataire")
            + ".", body))
    elif fin.previous_situation in ("vacant", "vacant confirmé"):
        story.append(_paragraph("4° Information relative au précédent locataire : sans objet, aucun locataire n'ayant quitté le logement "
                                "dans les dix-huit mois précédant la signature du présent contrat.", body))
    else:
        story.append(_paragraph(f"4° Information relative au précédent locataire : {A_COMPLETER} (dernier loyer, date de versement et date de la "
                                "dernière révision, ou absence de location dans les dix-huit derniers mois).", body))

    story.append(Paragraph("B. Charges récupérables", subheading))
    teom = ("la taxe d'enlèvement des ordures ménagères, à l'exclusion des frais de gestion qui s'y ajoutent sur l'avis d'imposition")
    if fin.charges_mode.startswith("Forfait"):
        story.append(_paragraph(f"Les charges sont réglées sous forme d'un forfait mensuel de {format_euro(fin.charges)}, versé en même temps "
                                "que le loyer, comme le permet l'article 8-1 de la loi du 6 juillet 1989 pour une colocation. Ce forfait ne "
                                "donne lieu à aucune régularisation ; il peut être révisé chaque année dans les mêmes conditions que le loyer "
                                "principal et ne peut être manifestement disproportionné au regard du dernier décompte de charges.", body))
    elif fin.charges > 0:
        story.append(_paragraph(f"Les charges récupérables, limitativement énumérées par le décret n° 87-713 du 26 août 1987 (notamment {teom}), "
                                f"sont réglées par provisions mensuelles de {format_euro(fin.charges)}, versées avec le loyer et régularisées au moins "
                                "une fois par an au vu des dépenses réelles. Un mois avant la régularisation, le bailleur communique le décompte "
                                "par nature de charges ; les pièces justificatives sont tenues à la disposition du locataire pendant six mois. "
                                "Le montant des provisions peut être ajusté en fonction des dépenses de l'année précédente.", body))
    else:
        story.append(_paragraph("Aucune provision pour charges n'est appelée. Le bailleur peut demander le remboursement des charges "
                                f"récupérables limitativement énumérées par le décret n° 87-713 du 26 août 1987 (notamment {teom}) sur "
                                "présentation des justificatifs, au plus une fois par an, pour leur montant exact.", body))
    story.append(_paragraph("Les abonnements et consommations propres au logement (électricité, gaz, eau lorsque le logement dispose d'un "
                            "compteur individuel du distributeur, téléphone, internet) sont souscrits directement par le locataire auprès "
                            "des fournisseurs de son choix. Aucune charge non récupérable au sens du décret n° 87-713 ne peut lui être "
                            "réclamée.", body))

    story.append(Paragraph("C. Modalités de paiement", subheading))
    terme = "d'avance (à échoir)" if fin.payment_term.lower().startswith("à échoir") else "à terme échu"
    payment = fin.payment_method if not fin.payment_method.startswith("Prélèvement") else "prélèvement, à la demande expresse du locataire"
    story.append(_paragraph(
        f"Le loyer et les charges sont payables mensuellement, {terme}, au plus tard le {fin.payment_day} de chaque mois, par {payment.lower()} "
        "ou par tout autre moyen légal convenu entre les parties. Le bailleur remet gratuitement une quittance au locataire qui en fait "
        "la demande. En cas d'aide au logement versée directement au bailleur, elle vient en déduction de la somme due par le locataire. "
        "Aucune pénalité ni aucun frais de relance ou de quittance ne peut être réclamé ; toute somme restée impayée à son échéance porte "
        "seulement intérêt au taux légal à compter de la mise en demeure (article 1231-6 du code civil).", body))
    echeance = premiere_echeance(data.start_date, fin.rent, fin.charges, fin.payment_term, fin.payment_day)
    prorata = echeance["jours"] != echeance["jours_mois"]
    periode = (f"du {echeance['debut'].strftime('%d/%m/%Y')} au {echeance['fin'].strftime('%d/%m/%Y')}"
               + (f" ({echeance['jours']} jours sur {echeance['jours_mois']})" if prorata else ""))
    a_lentree = echeance["total"] + fin.deposit if fin.payment_term.lower().startswith("à échoir") else fin.deposit
    story.append(KeepTogether([tableau([
        ["Loyer mensuel hors charges", format_euro(fin.rent)],
        ["Charges mensuelles", format_euro(fin.charges) + (" (forfait)" if fin.charges_mode.startswith("Forfait") else (" (provision)" if fin.charges else ""))],
        ["Total mensuel", format_euro(fin.rent + fin.charges)],
        ["Première échéance", f"Période {periode} : loyer {format_euro(echeance['loyer'])} + charges {format_euro(echeance['charges'])} = "
                              f"{format_euro(echeance['total'])}" + (", calculée au prorata des jours calendaires" if prorata else "")
                              + f". Exigible le {echeance['exigible'].strftime('%d/%m/%Y')}."],
        ["Dépôt de garantie", format_euro(fin.deposit) + (" (versé à la signature)" if fin.deposit else "")],
        ["Total dû à l'entrée dans les lieux", format_euro(a_lentree) + (" (première échéance et dépôt de garantie)" if fin.payment_term.lower().startswith("à échoir") and fin.deposit
                                                                         else (" (dépôt de garantie ; la première échéance est payable à terme échu)" if fin.deposit else ""))],
    ])]))

    # V. Travaux
    works = data.works_since_last_lease
    story += [
        Paragraph("V. Travaux", heading),
        _paragraph("A. Travaux d'amélioration ou de mise en conformité avec les caractéristiques de décence effectués depuis la fin du "
                   "dernier contrat de location ou depuis le dernier renouvellement (nature et montant) : "
                   + (works.rstrip(".") if works and not _is_missing(works) else A_COMPLETER) + ".", body),
        _paragraph("B. Travaux du bailleur en cours de bail : le locataire laisse exécuter dans le logement les travaux d'amélioration "
                   "des parties communes ou privatives, les travaux nécessaires au maintien en état et à l'entretien normal du logement, "
                   "les travaux d'amélioration de la performance énergétique et ceux nécessaires à la mise en conformité avec les "
                   "caractéristiques de décence. Avant leur début, il est informé de leur nature et de leurs modalités par une "
                   "notification remise en main propre ou par lettre recommandée avec demande d'avis de réception. Sauf urgence ou "
                   "accord exprès du locataire, aucun travaux n'est réalisé les samedis, dimanches et jours fériés. Si les travaux "
                   "durent plus de vingt et un jours, le loyer est diminué à proportion du temps et de la partie du logement dont le "
                   "locataire a été privé (article 1724 du code civil).", body),
        _paragraph("C. Travaux du locataire : le locataire ne peut transformer les locaux et équipements loués sans l'accord exprès et "
                   "écrit du bailleur. À défaut, le bailleur peut exiger, au départ du locataire, la remise en l'état des lieux, ou "
                   "conserver les transformations sans indemnité ; il peut exiger aux frais du locataire la remise immédiate en l'état "
                   "lorsque les transformations mettent en péril le bon fonctionnement des équipements ou la sécurité du logement. "
                   "Les travaux d'adaptation du logement aux personnes en situation de handicap ou de perte d'autonomie et les travaux "
                   "de rénovation énergétique demandés par écrit par le locataire suivent la procédure de l'article 7 f) de la loi du "
                   "6 juillet 1989.", body),
    ]

    # VI. Garanties
    deposit_text = (f"Le locataire verse à la signature un dépôt de garantie de {format_euro(fin.deposit)}, garantissant l'exécution "
                    "de ses obligations. Il ne peut excéder un mois de loyer hors charges, n'est pas productif d'intérêts et ne peut être "
                    "révisé en cours de bail ni lors de son renouvellement." if fin.deposit > 0 else "Aucun dépôt de garantie n'est demandé.")
    story += [Paragraph("VI. Garanties", heading), Paragraph("A. Dépôt de garantie", subheading), _paragraph(deposit_text, body)]
    if fin.deposit > 0:
        story.append(_paragraph(
            "Il est restitué dans un délai maximal d'un mois à compter de la remise des clés si l'état des lieux de sortie est conforme "
            "à l'état des lieux d'entrée, de deux mois dans le cas contraire, déduction faite des sommes restant dues au bailleur "
            "(loyers, charges, réparations locatives, dégradations) sous réserve qu'elles soient dûment justifiées (état des lieux, "
            "devis, factures, photographies, décomptes). Aucune retenue ne peut porter sur l'usure normale ou la vétusté ; une grille "
            "de vétusté peut être convenue entre les parties."
            + (" Le logement étant situé dans un immeuble collectif, le bailleur procède à un arrêté des comptes provisoire et peut, "
               "lorsqu'elle est dûment justifiée, conserver une provision ne pouvant excéder 20 % du montant du dépôt de garantie jusqu'à "
               "l'arrêté annuel des comptes de l'immeuble ; la régularisation définitive et la restitution du solde interviennent dans "
               "le mois qui suit l'approbation définitive des comptes. Les parties peuvent amiablement convenir de solder immédiatement "
               "l'ensemble des comptes." if collective else "")
            + " À défaut de restitution dans le délai, le dépôt dû est majoré d'une somme égale à 10 % du loyer mensuel hors charges "
            "pour chaque mois de retard commencé, sauf si le retard résulte de l'absence de transmission par le locataire de l'adresse "
            "de son nouveau domicile. Le dépôt de garantie ne peut en aucun cas être affecté par le locataire au paiement des derniers loyers.", body))
    story.append(Paragraph("B. Garantie complémentaire", subheading))
    if data.guarantee_type == "Caution personne physique":
        story.append(_paragraph(f"Les obligations du locataire sont garanties par le cautionnement de {data.guarantor or A_COMPLETER}, "
                                "selon l'acte de cautionnement annexé au présent contrat, dont la caution reçoit un exemplaire "
                                "(article 22-1 de la loi du 6 juillet 1989).", body))
    elif data.guarantee_type.startswith("Garantie Visale"):
        story.append(_paragraph("Les obligations du locataire sont garanties par la garantie Visale délivrée par Action Logement"
                                + (f" (visa n° {data.guarantor})" if data.guarantor else "") + ".", body))
    elif data.guarantee_type == "Autre garantie":
        story.append(_paragraph(f"Garantie : {data.guarantor or A_COMPLETER}.", body))
    else:
        story.append(_paragraph("Néant.", body))

    # VII. Solidarité
    story.append(Paragraph("VII. Clause de solidarité", heading))
    story += [_paragraph(text, body) for text in _solidarity_text(data)]

    # VIII. Clause résolutoire (article 24, loi n° 2023-668 pour les baux signés à partir du 29 juillet 2023)
    delai = "six semaines" if data.signature_date >= DATE_LOI_2023_668 else "deux mois"
    clauses = [
        f"à défaut de paiement de tout ou partie du loyer ou des charges récupérables aux termes convenus, {delai} après un "
        "commandement de payer demeuré infructueux ;",
        f"à défaut de versement du dépôt de garantie, {delai} après un commandement de payer demeuré infructueux ;",
        "à défaut d'assurance contre les risques locatifs justifiée par le locataire, un mois après un commandement demeuré infructueux ;",
        "en cas de troubles de voisinage constatés par une décision de justice passée en force de chose jugée ;",
    ]
    if data.primary_residence_servitude:
        clauses.append("en cas de non-respect de l'obligation d'occupation à titre de résidence principale liée à la servitude de "
                       "résidence principale, un mois après une mise en demeure demeurée infructueuse ;")
    story += [Paragraph("VIII. Clause résolutoire", heading),
              _paragraph("Le présent contrat sera résilié de plein droit, si bon semble au bailleur :", body)]
    story += _bullets(clauses, bullet)
    story.append(_paragraph(
        "Le commandement est délivré par commissaire de justice et reproduit les mentions prévues à l'article 24 de la loi du 6 juillet "
        "1989. La résiliation est constatée par le juge, qui peut, dans les conditions prévues par la loi, accorder des délais de paiement "
        "et suspendre les effets de la clause. Lorsque le bailleur a souscrit une assurance pour le compte du locataire, il renonce à "
        "se prévaloir de la clause résolutoire pour défaut d'assurance (article 7 g de la loi du 6 juillet 1989). Une fois la "
        "résiliation acquise, le locataire et tout occupant de son chef devront libérer les lieux ; à défaut, leur expulsion ne pourra "
        "être poursuivie qu'en vertu d'une décision de justice et dans le respect des délais légaux. Jusqu'à la libération effective des "
        "lieux, une indemnité d'occupation égale au montant du loyer et des charges, révisé le cas échéant, sera due en contrepartie de "
        "l'occupation.", body))

    # IX. Honoraires
    story += [Paragraph("IX. Honoraires de location", heading),
              _paragraph("Néant : le contrat est conclu directement entre le bailleur et le locataire, sans intermédiaire. Aucun frais "
                         "ni honoraire n'est demandé au locataire.", body)]

    # X. Autres conditions particulières
    story += [Paragraph("X. Autres conditions particulières", heading), Paragraph("A. Obligations du bailleur", subheading),
              _paragraph("Outre les obligations de l'article 6 de la loi du 6 juillet 1989, le bailleur est notamment tenu :", body)]
    story += _bullets([
        "de remettre au locataire un logement décent, ne laissant pas apparaître de risques manifestes pouvant porter atteinte à la "
        "sécurité physique ou à la santé, exempt de toute infestation d'espèces nuisibles et parasites, répondant à un critère de "
        "performance énergétique minimale et doté des éléments le rendant conforme à l'usage d'habitation (décret n° 2002-120 du "
        "30 janvier 2002) ;",
        "de délivrer le logement en bon état d'usage et de réparation, ainsi que les équipements mentionnés au contrat en bon état de fonctionnement ;",
        "d'assurer au locataire la jouissance paisible du logement et de le garantir des vices ou défauts de nature à y faire obstacle, "
        "hormis ceux consignés dans l'état des lieux d'entrée ;",
        "d'entretenir les locaux en état de servir à l'usage prévu et d'y faire toutes les réparations, autres que locatives, nécessaires "
        "au maintien en état et à l'entretien normal du logement ;",
        "de ne pas s'opposer aux aménagements réalisés par le locataire dès lors qu'ils ne constituent pas une transformation de la chose louée ;",
        "de remettre gratuitement une quittance au locataire qui en fait la demande.",
    ], bullet)
    reglement = any(annex.type.startswith("Règlement intérieur") and annex.status.startswith("présente") for annex in data.annexes)
    story += [Paragraph("B. Obligations du locataire", subheading),
              _paragraph(f"Outre les obligations de l'article 7 de la loi du 6 juillet 1989, {le_locataire} s'engage notamment à :", body)]
    story += _bullets([
        "payer le loyer et les charges récupérables aux termes convenus ;",
        "user paisiblement des locaux suivant la destination prévue au contrat, sans troubler la tranquillité du voisinage, et "
        + ("respecter le règlement intérieur de l'immeuble annexé au présent contrat ;" if reglement
           else "respecter le règlement de l'immeuble ou de copropriété dont les extraits lui ont été communiqués ;"),
        "occuper personnellement le logement ; ne pas céder le contrat ni sous-louer tout ou partie du logement, y compris en location "
        "saisonnière ou par l'intermédiaire de plateformes, sans l'accord écrit du bailleur, y compris sur le prix du loyer ; le "
        "prix au mètre carré d'une sous-location autorisée ne peut excéder celui payé par le locataire principal ;",
        "répondre des dégradations et pertes survenant pendant la durée du contrat dans les locaux dont il a la jouissance exclusive, "
        "à moins qu'il ne prouve qu'elles ont eu lieu par cas de force majeure, par la faute du bailleur ou par le fait d'un tiers "
        "qu'il n'a pas introduit dans le logement ;",
        "prendre à sa charge l'entretien courant du logement et des équipements, les menues réparations et l'ensemble des réparations "
        "locatives définies par le décret n° 87-712 du 26 août 1987, sauf si elles sont occasionnées par vétusté, malfaçon, vice de "
        "construction, cas fortuit ou force majeure ;",
        "faire entretenir chaque année, à ses frais, la chaudière et les appareils de chauffage ou de production d'eau chaude à "
        "combustion le cas échéant, et faire ramoner les conduits de fumée selon la réglementation, et en justifier sur demande ;",
        "entretenir le détecteur de fumée installé par le bailleur, en vérifier régulièrement le fonctionnement et remplacer ses piles ;",
        "laisser exécuter les travaux mentionnés à la rubrique V et permettre l'accès au logement pour la préparation et l'exécution "
        "de ces travaux, ainsi que pour toute réparation urgente ou la sécurité de l'immeuble ;",
        "laisser visiter le logement, dès la délivrance d'un congé ou en cas de mise en vente, deux heures par jour les jours ouvrables, "
        "à des horaires fixés d'un commun accord, jamais les jours fériés ;",
        "ne pas transformer les locaux et équipements sans l'accord écrit du bailleur ;",
        "ne pas encombrer les parties communes et ne rien déposer sur les fenêtres, balcons ou appuis qui puisse nuire à la sécurité "
        "ou à l'aspect de l'immeuble ;",
        "à son départ, restituer toutes les clés et moyens d'accès, participer à l'état des lieux de sortie et communiquer au bailleur "
        "l'adresse de son nouveau domicile.",
    ], bullet)
    story += [Paragraph("C. Hygiène et salubrité du logement", subheading),
              _paragraph(f"Dans le cadre de l'usage paisible et de l'entretien courant qui lui incombent, {le_locataire} s'engage à :", body)]
    story += _bullets([
        "maintenir le logement dans un état normal de propreté, d'hygiène et de salubrité, et entretenir régulièrement les sanitaires, "
        "les équipements et les surfaces ;",
        "évacuer régulièrement ses déchets ménagers dans les conteneurs prévus, en respectant le tri, et ne laisser s'accumuler dans le "
        "logement, ses annexes ou les parties communes ni déchets ni objets susceptibles de provoquer des nuisances, des odeurs "
        "incommodant les autres occupants ou la prolifération de nuisibles ;",
        "aérer suffisamment le logement chaque jour, ne jamais obstruer les entrées d'air, grilles, bouches d'extraction ni aucun "
        "dispositif de ventilation, et entretenir ceux dont l'entretien lui incombe ;",
    ], bullet)
    story += [Paragraph("D. Nuisibles et infestations", subheading),
              _paragraph("Le bailleur délivre un logement exempt de toute infestation d'espèces nuisibles et parasites. En cas d'infestation "
                         f"ou de suspicion d'infestation (blattes et cafards, punaises de lit, puces, rongeurs ou tout autre parasite ou nuisible), "
                         f"{le_locataire} s'engage à la signaler sans délai et par écrit au bailleur, à coopérer au diagnostic et aux opérations de "
                         "traitement, à préparer le logement et à respecter les consignes des professionnels intervenants, et à permettre leur "
                         "accès au logement dans les conditions de l'article 7 e) de la loi du 6 juillet 1989. La charge financière d'un "
                         "traitement n'incombe au locataire que s'il est établi que l'infestation résulte d'un manquement qui lui est imputable ; "
                         "à défaut, elle reste à la charge du bailleur.", body)]
    story += [Paragraph("E. Animaux domestiques", subheading),
              _paragraph(f"La détention d'animaux familiers est permise (article 10 de la loi n° 70-598 du 9 juillet 1970). {le_locataire[0].upper() + le_locataire[1:]} "
                         "veille à ce qu'ils ne causent ni dégât, ni nuisance sonore ou olfactive, ni trouble à la tranquillité des autres "
                         "occupants ; il ramasse immédiatement leurs déjections, y compris sur les terrasses, balcons, cours et parties communes, "
                         "nettoie de manière appropriée les surfaces souillées et répond des dégradations qu'ils causent. La détention de chiens "
                         "de première catégorie (chiens d'attaque) est interdite.", body)]
    story += [Paragraph("F. Signalement des anomalies", subheading),
              _paragraph(f"{le_locataire[0].upper() + le_locataire[1:]} informe le bailleur sans délai, par écrit, de toute anomalie susceptible "
                         "de provoquer ou d'aggraver un dommage : fuite d'eau, infiltration, moisissures ou humidité anormale, dysfonctionnement "
                         "de la ventilation, anomalie électrique, dégradation d'un équipement, présence de nuisibles, ou tout désordre affectant "
                         "la sécurité du logement ou de l'immeuble, même s'il n'en résulte aucun dommage apparent. Il répond des conséquences "
                         "d'un défaut de signalement qui lui serait imputable.", body)]
    story += [Paragraph("G. Accès au logement et visite d'entretien", subheading),
              _paragraph("Le bailleur ne peut pénétrer dans le logement sans l'accord du locataire. L'accès pour les travaux et interventions "
                         "nécessaires (réparations, diagnostics réglementaires, traitement de nuisibles, mise en conformité) a lieu après "
                         "notification et, hors urgence, à une date convenue, dans les conditions de l'article 7 e) de la loi du 6 juillet 1989. "
                         "Le bailleur peut en outre proposer une fois par an une visite d'entretien du logement, destinée à vérifier l'état "
                         "général du bâti, des équipements et des installations techniques et à prévenir les désordres ; cette visite a lieu "
                         "sur rendez-vous, à une date et une heure fixées avec l'accord préalable du locataire.", body)]
    story += [
        Paragraph("H. Assurance du locataire", subheading),
        _paragraph("Le locataire est tenu de s'assurer contre les risques locatifs (incendie, dégât des eaux, explosion) et d'en justifier "
                   "lors de la remise des clés, puis chaque année à la demande du bailleur, par la remise d'une attestation de son "
                   "assureur. À défaut, le bailleur peut soit se prévaloir de la clause résolutoire (rubrique VIII), soit, un mois après "
                   "une mise en demeure restée sans effet et annonçant cette intention, souscrire une assurance pour le compte du "
                   "locataire et en récupérer le montant, majoré de 10 % au plus, par douzième à chaque paiement du loyer ; cette "
                   "souscription vaut renonciation à la clause résolutoire pour défaut d'assurance (article 7 g de la loi du 6 juillet 1989).", body),
        Paragraph("I. Données personnelles", subheading),
        _paragraph("Les informations recueillies sont utilisées par le bailleur pour la gestion du présent contrat (quittances, "
                   "comptabilité, aides au logement, contentieux éventuel) et conservées pendant la durée nécessaire à cette gestion "
                   "et aux prescriptions légales. Le locataire dispose d'un droit d'accès, de rectification et d'effacement auprès du bailleur.", body),
        Paragraph("J. Élection de domicile", subheading),
        _paragraph("Pour l'exécution du présent contrat, le bailleur fait élection de domicile en son siège social ou à son domicile et le "
                   "locataire dans les lieux loués.", body),
    ]
    if data.special_conditions:
        story += [Paragraph("K. Conditions particulières convenues entre les parties", subheading), _paragraph(data.special_conditions, body)]

    # XI. Annexes : seules les pièces réellement présentes sont déclarées remises.
    remises = [annex.type + (" (remise sur papier)" if annex.status == "présente (papier)" else "")
               for annex in data.annexes if annex.nature == ANNEXER and annex.status.startswith("présente")]
    cles = [annex for annex in data.annexes if annex.nature == REMISE_CLES]
    disposition = [annex.type for annex in data.annexes if annex.nature == DISPOSITION and annex.required]
    manquantes = [f"{annex.type} — {annex.status}" for annex in data.annexes
                  if annex.nature == ANNEXER and annex.status in ("manquante", "expirée")]
    story.append(Paragraph("XI. Annexes", heading))
    if remises:
        story.append(_paragraph(f"Sont annexées au présent contrat les pièces suivantes, dont {le_locataire} reconnaît avoir reçu un exemplaire :", body))
        story += _bullets(remises, bullet)
    else:
        story.append(_paragraph("Aucune pièce n'est annexée à ce jour." + (f" {A_COMPLETER}" if draft else ""), body))
    if cles:
        story.append(_paragraph("Sont établies ou remises lors de la remise des clés, et non à la signature :", body))
        story += _bullets([("l'état des lieux d'entrée, établi contradictoirement" if annex.type.startswith("État des lieux") else
                            ("l'attestation d'assurance du locataire, à remettre par celui-ci" if annex.type.startswith("Attestation d'assurance") else annex.type))
                           + (" (déjà établi)" if annex.status.startswith("présente") else "") for annex in cles], bullet)
    if disposition:
        story.append(_paragraph("Sont tenus à la disposition du locataire : " + ", ".join(disposition) + ".", body))
    if draft and manquantes:
        story.append(_paragraph("Pièces à régulariser avant signature (brouillon uniquement, non remises) :", small))
        story += _bullets(manquantes, small)

    # Signatures
    place = data.signature_place or "................................"
    signed_on = data.signature_date.strftime("%d/%m/%Y")
    parties = [f"Le bailleur\n{identity}" + (f"\nreprésentée par {landlord.representative}" if landlord.representative and kind != "personne physique" else "")]
    parties += [f"Le locataire\n{tenant.full_name}" for tenant in tenants]
    if data.guarantee_type == "Caution personne physique" and data.guarantor:
        parties.append(f"La caution\n{data.guarantor}")
    cells = [Paragraph(escape(party).replace("\n", "<br/>") + "<br/><font size=7.5>Signature précédée de la mention manuscrite "
                       "« Lu et approuvé »</font>", small) for party in parties]
    rows_sign = [cells[index:index + 2] + ([""] if len(cells[index:index + 2]) == 1 else []) for index in range(0, len(cells), 2)]
    signatures = Table(rows_sign, colWidths=[8.6 * cm, 8.6 * cm], rowHeights=[3.3 * cm] * len(rows_sign))
    signatures.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), .4, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("PADDING", (0, 0), (-1, -1), 6)]))
    copies = len(tenants) + 1 + (1 if data.guarantee_type == "Caution personne physique" and data.guarantor else 0)
    story += [CondPageBreak(6 * cm), Spacer(1, 6), KeepTogether([
        _paragraph(f"Fait à {place}, le {signed_on}, en {copies} exemplaires originaux, dont un remis à chacune des parties.", body),
        _paragraph("Chaque page est paraphée par les parties. Version juridique : " + template.identifier + ".", small),
        signatures,
    ])]
    document.build(story, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, draft=draft, **kwargs))
    return buffer.getvalue()


_FORBIDDEN = [r"\bà compléter\b", r"\bautre / à préciser\b", r"\bnone\b", r"\bnull\b", r"\bnan\b", r"\bbrouillon\b"]


def inspect_pdf(pdf: bytes, mode: Literal["brouillon", "final"]) -> dict:
    document = fitz.open(stream=pdf, filetype="pdf")
    texts = [page.get_text("text") for page in document]
    findings = [pattern.replace(r"\b", "") for pattern in _FORBIDDEN
                if mode == "final" and any(re.search(pattern, text.lower()) for text in texts)]
    required = ["I. Désignation des parties", "VIII. Clause résolutoire", "Version juridique"]
    missing_titles = [title for title in required if not any(title in text for text in texts)]
    low_density = [index + 1 for index, text in enumerate(texts) if len(text.strip()) < 220 and index < len(texts) - 1]
    return {"pages": len(document), "empty_pages": [index + 1 for index, text in enumerate(texts) if not text.strip()],
            "low_density_pages": low_density, "forbidden": findings, "missing_titles": missing_titles, "hash": sha256(pdf).hexdigest()}


def generate_lease_document(row, organisation: dict, annexes: list[AnnexData], mode: Literal["brouillon", "final"]) -> tuple[bytes | None, LeaseValidationResult, dict, LegalTemplateVersion]:
    data = build_lease_data(row, organisation, annexes)
    validation = validate_lease(data, mode)
    template = legal_template_for(data.signature_date)
    if mode == "final" and not validation.valid:
        return None, validation, {}, template
    pdf = render_lease_pdf(data, mode)
    report = inspect_pdf(pdf, mode)
    if mode == "final" and (report["empty_pages"] or report["forbidden"] or report["missing_titles"]):
        problems = report["forbidden"] + report["missing_titles"] + [f"page vide {page}" for page in report["empty_pages"]]
        validation.errors.append("Le contrôle automatique du PDF a détecté une anomalie : " + ", ".join(problems) + ".")
        return None, validation, report, template
    return pdf, validation, report, template
