"""Moteur de bail d'habitation (logement nu) : données, contrôles, rendu et contrôle PDF.

Le contrat suit la structure du contrat type du décret n° 2015-587 du 29 mai 2015
(rubriques I à XI) et reprend les clauses protectrices autorisées par la loi
n° 89-462 du 6 juillet 1989 : clause résolutoire, solidarité, assurance pour
compte du locataire, révision IRL, obligations détaillées des parties.
Les clauses interdites par l'article 4 de la loi (pénalités, frais de relance,
prélèvement imposé, responsabilité collective…) ne sont jamais ajoutées.

Textes vérifiés le 12/12/2026 (liste complète dans le README) : loi n° 89-462,
décret n° 2015-587 modifié par le décret n° 2026-596 (baux signés à partir du
1er octobre 2026), loi n° 2023-668 (clause résolutoire à six semaines).
"""
from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, datetime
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

MODES_PAIEMENT = ["Virement bancaire", "Chèque", "Espèces (contre quittance)", "Prélèvement (au choix du locataire)"]
GARANTIES = ["Aucune", "Caution personne physique", "Garantie Visale (Action Logement)", "Autre garantie"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
VALEURS_A_COMPLETER = ("à compléter", "autre / à préciser")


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


@dataclass
class LeaseValidationResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not self.errors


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


def calculer_premiere_echeance_prorata(date_entree: date, loyer: float, charges: float) -> float:
    """Calcule l'échéance du mois d'entrée, au prorata des jours d'occupation."""
    jours_mois = monthrange(date_entree.year, date_entree.month)[1]
    jours_occuper = jours_mois - date_entree.day + 1
    total = Decimal(str(loyer)) + Decimal(str(charges))
    return float((total * Decimal(jours_occuper) / Decimal(jours_mois)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def format_address(property_data: PropertyData) -> str:
    first = " ".join(part for part in (property_data.number, property_data.street) if part)
    parts = [first or property_data.address, property_data.complement, property_data.building, property_data.staircase, property_data.floor, property_data.door]
    place = " ".join(part for part in (property_data.postal_code, property_data.city) if part)
    return ", ".join(part for part in parts if part) + (f", {place}" if place else "")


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
    if landlord.legal_form and not landlord.name.lower().startswith(landlord.legal_form.lower()):
        return f"{landlord.legal_form} {landlord.name}".strip()
    return landlord.name


def lease_duration_years(landlord: LandlordData) -> int:
    """Trois ans pour un bailleur personne physique ou une SCI familiale, six ans sinon (art. 10 et 13)."""
    if landlord.legal_form in ("Personne physique", "Indivision"):
        return 3
    return 3 if landlord.legal_form == "SCI" and landlord.sci_nature == "familiale" else 6


def build_lease_data(row, organisation: dict, annexes: list[AnnexData] | None = None) -> LeaseData:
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
        equipment=_clean(get("equipements")), heating=_clean(get("chauffage")), hot_water=_clean(get("eau_chaude")),
        communication=_clean(get("acces_communication")), destination=_clean(get("destination_locative"), "Habitation principale"),
        dpe=_clean(get("dpe")), energy_min=_number(get("depenses_energie_min")), energy_max=_number(get("depenses_energie_max")),
        energy_year=int(_number(get("annee_reference_energie"))) if _number(get("annee_reference_energie")) else None,
    )
    start = _date(get("start_date"), date.today()) or date.today()
    financial = FinancialTerms(
        rent=float(_number(get("monthly_rent")) or 0), charges=float(_number(get("monthly_charges")) or 0),
        charges_mode=_clean(get("mode_charges"), "Provision avec régularisation annuelle"), payment_day=int(_number(get("payment_day")) or 5),
        periodicity=_clean(get("periodicite_paiement"), "Mensuelle"), payment_term=_clean(get("terme_paiement"), "À échoir"),
        deposit=float(_number(get("deposit")) or 0), first_payment=_number(get("premiere_echeance")), first_period=_clean(get("periode_premiere_echeance")),
        irl_period=_clean(get("periode_irl_reference")), irl_value=_number(get("indice_irl_reference")),
        revision_date=_date(get("date_revision_loyer"), start), tense_zone=bool(_number(get("zone_tendue")) or 0),
        rent_control=bool(_number(get("encadrement_loyer")) or 0),
        reference_rent=_number(get("loyer_reference")), reference_rent_ceiling=_number(get("loyer_reference_majore")),
        rent_supplement=_number(get("complement_loyer")), supplement_reason=_clean(get("justification_complement")),
        payment_method=_clean(get("mode_paiement"), "Virement bancaire"), irl_zone=_clean(get("zone_irl"), "Métropole"),
        previous_rent=_number(get("loyer_precedent")), previous_rent_date=_date(get("date_loyer_precedent")),
    )
    tenants = [TenantData(_clean(get("first_name")), _clean(get("last_name")), _clean(get("email")), _clean(get("phone")))]
    tenants += parse_other_tenants(_clean(get("autres_preneurs")))
    return LeaseData(
        int(_number(get("id")) or 0), start, _date(get("date_signature"), start) or start, "logement_nu", landlord, tenants,
        property_data, financial, DiagnosticData(property_data.dpe, property_data.energy_min, property_data.energy_max, property_data.energy_year),
        annexes or [], _clean(get("conditions_particulieres")), _clean(get("lieu_signature")), _clean(get("travaux_depuis_dernier_bail")),
        _clean(get("garantie_type"), "Aucune"), _clean(get("garant")), bool(_number(get("servitude_residence_principale")) or 0),
    )


def _is_missing(value) -> bool:
    if value in (None, "", 0):
        return True
    return isinstance(value, str) and value.strip().lower() in VALEURS_A_COMPLETER


def validate_lease(data: LeaseData, mode: Literal["brouillon", "final"]) -> LeaseValidationResult:
    """Contrôles bloquants (erreurs) et points à vérifier (avertissements).

    Les annexes manquantes ne bloquent pas l'édition du bail : elles sont à
    remettre au plus tard à la signature et sont signalées en avertissement.
    """
    result = LeaseValidationResult()
    required = {
        "Bailleur : dénomination (Paramètres SCI)": data.landlord.name, "Bailleur : siège social (Paramètres SCI)": data.landlord.address,
        "Locataire : prénom": data.tenants[0].first_name, "Locataire : nom": data.tenants[0].last_name,
        "Logement : adresse": format_address(data.property), "Logement : type d'habitat": data.property.habitat_type,
        "Logement : régime juridique": data.property.legal_regime, "Logement : période de construction": data.property.construction_period,
        "Logement : surface habitable": data.property.surface, "Logement : nombre de pièces principales": data.property.rooms,
        "Logement : classe DPE": data.diagnostics.dpe, "IRL : trimestre de référence": data.financial.irl_period,
        "IRL : valeur de référence": data.financial.irl_value, "Loyer hors charges": data.financial.rent,
    }
    if data.landlord.legal_form == "SCI":
        required["SCI : nature familiale ou non familiale (Paramètres SCI)"] = data.landlord.sci_nature
    for label, value in required.items():
        if _is_missing(value):
            result.missing.append(label)
    recommended = {
        "Logement : identifiant fiscal (avis de taxe foncière)": data.property.fiscal_id,
        "Logement : dépenses annuelles d'énergie (estimation basse du DPE)": data.diagnostics.energy_min,
        "Logement : dépenses annuelles d'énergie (estimation haute du DPE)": data.diagnostics.energy_max,
        "Logement : année de référence des prix de l'énergie (DPE)": data.diagnostics.energy_year,
        "Logement : chauffage": data.property.heating, "Logement : production d'eau chaude": data.property.hot_water,
        "Lieu de signature": data.signature_place,
    }
    for label, value in recommended.items():
        if _is_missing(value):
            result.warnings.append(f"À compléter : {label}.")
    if data.property.surface is not None and data.property.surface < 9:
        result.errors.append("La surface habitable est inférieure à 9 m² : le logement n'est pas décent.")
    if data.property.rooms is not None and not float(data.property.rooms).is_integer():
        result.errors.append("Le nombre de pièces principales doit être un entier.")
    if data.financial.deposit > data.financial.rent + 0.005:
        result.errors.append("Le dépôt de garantie dépasse un mois de loyer hors charges (maximum légal pour un logement nu).")
    dpe = data.diagnostics.dpe.upper()
    metropole = data.financial.irl_zone != "Outre-mer"
    if dpe == "G" and data.signature_date >= (date(2025, 1, 1) if metropole else date(2028, 1, 1)):
        result.errors.append("Logement classé G : il n'est plus considéré comme décent pour un nouveau bail (loi Climat et résilience).")
    elif dpe == "F":
        result.warnings.append("Logement classé F : loyer gelé (pas de révision ni de hausse à la relocation) et logement non décent à partir de 2028.")
    elif dpe == "E":
        result.warnings.append("Logement classé E : il ne sera plus considéré comme décent à partir de 2034.")
    if data.financial.rent_control and (data.financial.reference_rent is None or data.financial.reference_rent_ceiling is None):
        result.missing.append("Encadrement : loyer de référence et loyer de référence majoré")
    if (data.financial.rent_supplement or 0) > 0 and not data.financial.supplement_reason:
        result.missing.append("Complément de loyer : justification")
    if data.financial.payment_method.startswith("Prélèvement"):
        result.warnings.append("Le prélèvement automatique ne peut pas être imposé au locataire : il doit le choisir (article 4 de la loi de 1989).")
    if data.guarantee_type == "Caution personne physique":
        if not data.guarantor:
            result.missing.append("Caution : nom du garant")
        if lease_duration_years(data.landlord) == 6:
            result.warnings.append("Bailleur personne morale (hors SCI familiale) : une caution personne physique n'est permise que pour un "
                                   "étudiant non boursier (article 22-1). Sinon, préférez Visale.")
    if data.signature_date < LEGAL_TEMPLATES[0].starts_on:
        result.warnings.append("Bail signé avant le contrat type du 1er août 2015 : ce document est une réédition de travail.")
    for annex in data.annexes:
        if annex.status == "manquante":
            result.warnings.append(f"Annexe à remettre au locataire : {annex.type}.")
        elif annex.status == "expirée":
            result.warnings.append(f"Annexe expirée à la date de signature : {annex.type}.")
    if mode == "final":
        result.errors.extend(f"Information manquante : {label}" for label in result.missing)
    else:
        result.warnings.extend(f"Information manquante : {label}" for label in result.missing)
    return result


class NumberedCanvas(canvas.Canvas):
    """Ajoute « Page X / Y » et la zone de paraphes sans perturber la pagination Platypus."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._states = []

    def showPage(self):
        self._states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._states)
        for state in self._states:
            self.__dict__.update(state)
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


def render_lease_pdf(data: LeaseData, mode: Literal["brouillon", "final"]) -> bytes:
    template = legal_template_for(data.signature_date)
    buffer = BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=1.9 * cm, rightMargin=1.9 * cm, topMargin=1.6 * cm,
                                 bottomMargin=1.7 * cm, title="Contrat de location", author=data.landlord.name)
    styles = getSampleStyleSheet()
    title = ParagraphStyle("LeaseTitle", parent=styles["Title"], fontName="Times-Bold", alignment=TA_CENTER, fontSize=15, leading=18, spaceAfter=4)
    subtitle = ParagraphStyle("LeaseSub", parent=styles["BodyText"], fontName="Times-Italic", alignment=TA_CENTER, fontSize=8.8, leading=11, spaceAfter=10)
    heading = ParagraphStyle("LeaseHeading", parent=styles["Heading2"], fontName="Times-Bold", fontSize=11.5, leading=14, spaceBefore=10, spaceAfter=4, keepWithNext=True)
    subheading = ParagraphStyle("LeaseSubHeading", parent=heading, fontSize=10, leading=12.5, spaceBefore=5, spaceAfter=2)
    body = ParagraphStyle("LeaseBody", parent=styles["BodyText"], fontName="Times-Roman", fontSize=9.8, leading=12.4, spaceAfter=4, alignment=TA_JUSTIFY)
    bullet = ParagraphStyle("LeaseBullet", parent=body, leftIndent=12, firstLineIndent=-8, spaceAfter=2)
    small = ParagraphStyle("LeaseSmall", parent=body, fontSize=8.6, leading=10.6)

    landlord, prop, fin = data.landlord, data.property, data.financial
    tenants = data.tenants
    several = len(tenants) > 1
    le_locataire = "les locataires" if several else "le locataire"
    property_address = format_address(prop)
    years = lease_duration_years(landlord)
    duration = "trois (3) ans" if years == 3 else "six (6) ans"
    identity = landlord_identity(landlord)
    story: list = [
        Paragraph("CONTRAT DE LOCATION DE LOGEMENT VIDE", title),
        Paragraph("Soumis au titre Ier de la loi n° 89-462 du 6 juillet 1989 tendant à améliorer les rapports locatifs et portant "
                  "modification de la loi n° 86-1290 du 23 décembre 1986. Contrat type : " + escape(template.source) + ".", subtitle),
    ]
    if mode == "brouillon":
        story.append(Paragraph("BROUILLON — DOCUMENT DE TRAVAIL, NE PAS SIGNER",
                               ParagraphStyle("Draft", parent=title, textColor=colors.red, fontSize=10.5, spaceAfter=8)))
    story += [
        _paragraph("Champ d'application : le présent contrat s'applique à la location d'un logement vide constituant la résidence "
                   "principale du preneur, c'est-à-dire occupée au moins huit mois par an, sauf obligation professionnelle, raison de "
                   "santé ou cas de force majeure. Le régime de ce contrat est défini par la loi du 6 juillet 1989, dont les "
                   "dispositions sont d'ordre public : les parties ne peuvent pas y déroger.", small),

        Paragraph("I. Désignation des parties", heading),
        Paragraph("A. Le bailleur", subheading),
        _paragraph(f"{identity}" + (f", {landlord.sci_nature}" if landlord.sci_nature and landlord.legal_form == "SCI" else "")
                   + f", dont le siège social est situé {landlord.address.replace(chr(10), ', ')}"
                   + (f", immatriculée {landlord.rcs}" if landlord.rcs else (f", SIREN {landlord.siren}" if landlord.siren else ""))
                   + (f", représentée par {landlord.representative}" if landlord.representative else "")
                   + (f" (tél. {landlord.phone})" if landlord.phone else "") + (f", courriel : {landlord.email}" if landlord.email else "")
                   + ", ci-après dénommée « le bailleur ». Le bail est conclu directement entre les parties, sans mandataire.", body),
        Paragraph("B. Le(s) locataire(s)", subheading),
    ]
    story += _bullets([_tenant_line(tenant) for tenant in tenants], bullet)
    story.append(_paragraph("ci-après dénommé(s) « le locataire »." + (" Les locataires sont tenus solidairement (rubrique VII)." if several else ""), body))

    # II. Objet du contrat
    story.append(Paragraph("II. Objet du contrat", heading))
    story.append(_paragraph("Le présent contrat a pour objet la location du logement et des dépendances ci-après désignés :", body))
    story.append(Paragraph("A. Consistance du logement", subheading))
    rows = [["Adresse", property_address]]
    if prop.fiscal_id:
        rows.append(["Identifiant fiscal", prop.fiscal_id])
    rows += [["Type", prop.property_type + (f" — {prop.habitat_type}" if prop.habitat_type else "")],
             ["Régime juridique", prop.legal_regime], ["Période de construction", prop.construction_period],
             ["Surface habitable", f"{format_number(prop.surface)} m²"], ["Pièces principales", format_number(prop.rooms)]]
    for label, value in (("Autres parties du logement", prop.annexes), ("Équipements", prop.equipment),
                         ("Chauffage", prop.heating), ("Eau chaude sanitaire", prop.hot_water)):
        if value:
            rows.append([label, value])
    energy = f"Classe énergétique (DPE) : {prop.dpe or 'non renseignée'}"
    if prop.energy_min and prop.energy_max:
        energy += (f". Montant estimé des dépenses annuelles d'énergie pour un usage standard : entre {format_euro(prop.energy_min)} "
                   f"et {format_euro(prop.energy_max)} par an" + (f" (prix de référence {prop.energy_year})" if prop.energy_year else ""))
    rows.append(["Performance énergétique", energy + "."])
    table = Table([[label, Paragraph(escape(str(value)), small)] for label, value in rows], colWidths=[4.3 * cm, 13 * cm])
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), .3, colors.HexColor("#B0B0B0")), ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F2F2F2")),
                               ("FONTNAME", (0, 0), (0, -1), "Times-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 8.8), ("LEADING", (0, 0), (-1, -1), 10.5),
                               ("VALIGN", (0, 0), (-1, -1), "TOP"), ("PADDING", (0, 0), (-1, -1), 4)]))
    story.append(table)
    story += [
        Paragraph("B. Destination des locaux", subheading),
        _paragraph("Usage d'habitation exclusivement, à titre de résidence principale du locataire. Aucune activité professionnelle, "
                   "commerciale ou artisanale ne peut y être exercée, ni aucune location meublée ou de courte durée, sans l'accord "
                   "préalable et écrit du bailleur." if prop.destination == "Habitation principale"
                   else f"{prop.destination}. Le locataire s'oblige à respecter cette destination.", body),
        Paragraph("C. Locaux et équipements accessoires à usage privatif", subheading),
        _paragraph(prop.annexes or "Néant.", body),
        Paragraph("D. Parties et équipements communs", subheading),
        _paragraph("Le locataire a l'usage des parties et équipements communs dans les conditions prévues par le règlement de copropriété, "
                   "dont les extraits lui sont communiqués." if prop.legal_regime == "Copropriété"
                   else (prop.common_parts or "Le locataire a l'usage des parties communes de l'immeuble (accès, escaliers, boîte aux lettres) "
                                              "conformément à leur destination."), body),
        Paragraph("E. Équipements d'accès aux technologies de l'information et de la communication", subheading),
        _paragraph(prop.communication or "Raccordement téléphonique / internet selon les réseaux disponibles ; les abonnements sont souscrits par le locataire.", body),
    ]
    if data.primary_residence_servitude:
        story += [Paragraph("F. Servitude de résidence principale", subheading),
                  _paragraph("Le logement est soumis à une servitude de résidence principale instituée par le plan local d'urbanisme "
                             "(article L. 151-14-1 du code de l'urbanisme) : il doit être occupé à titre de résidence principale.", body)]

    # III. Durée
    story += [
        Paragraph("III. Date de prise d'effet et durée du contrat", heading),
        _paragraph(f"A. Prise d'effet : le contrat prend effet le {format_date_longue(data.start_date)}.", body),
        _paragraph(f"B. Durée : le contrat est conclu pour une durée de {duration}"
                   + (", le bailleur étant une personne morale" if years == 6 else "") + ". À défaut de congé délivré dans les conditions "
                   f"ci-dessous, il est reconduit tacitement pour la même durée ({duration}), ou renouvelé.", body),
        _paragraph("C. Congé donné par le locataire : le locataire peut donner congé à tout moment. Le préavis est de trois mois. Il est "
                   "réduit à un mois si le logement est situé dans une zone tendue, en cas d'obtention d'un premier emploi, de mutation, "
                   "de perte d'emploi ou de nouvel emploi consécutif à une perte d'emploi, pour raison de santé justifiée par certificat "
                   "médical, pour le bénéficiaire du RSA ou de l'AAH, ou en cas d'attribution d'un logement social ; le locataire précise "
                   "alors le motif et le justifie lors de l'envoi du congé, à défaut de quoi le préavis de trois mois s'applique. "
                   "Le loyer et les charges restent dus pendant toute la durée du préavis, sauf si le logement est occupé avant son "
                   "terme par un autre locataire en accord avec le bailleur.", body),
        _paragraph("D. Congé donné par le bailleur : six mois au moins avant le terme du contrat, uniquement pour reprendre le logement "
                   "afin de l'habiter lui-même ou d'y loger un proche dans les conditions de l'article 15 de la loi du 6 juillet 1989, "
                   "pour le vendre, ou pour un motif légitime et sérieux, notamment l'inexécution par le locataire de l'une de ses "
                   "obligations.", body),
        _paragraph("E. Forme du congé : le congé est notifié par lettre recommandée avec demande d'avis de réception, signifié par acte "
                   "de commissaire de justice ou remis en main propre contre récépissé ou émargement. Le délai de préavis court à "
                   "compter du jour de la réception de la lettre, de la signification de l'acte ou de la remise en main propre.", body),
    ]

    # IV. Conditions financières
    story.append(Paragraph("IV. Conditions financières", heading))
    story.append(Paragraph("A. Loyer", subheading))
    story.append(_paragraph(f"1° Montant du loyer mensuel hors charges : {format_euro(fin.rent)}.", body))
    if fin.tense_zone:
        story.append(_paragraph("2° Le logement est situé dans une zone soumise au décret fixant annuellement le montant maximum "
                                "d'évolution des loyers lors d'une relocation (zone tendue).", body))
    if fin.rent_control:
        story.append(_paragraph(f"Le logement est soumis à l'encadrement des loyers : loyer de référence {format_euro(fin.reference_rent)} "
                                f"par mois ; loyer de référence majoré {format_euro(fin.reference_rent_ceiling)} par mois.", body))
    if fin.rent_supplement:
        story.append(_paragraph(f"Complément de loyer : {format_euro(fin.rent_supplement)}. Caractéristiques le justifiant : {fin.supplement_reason}.", body))
    revision = fin.revision_date or data.start_date
    irl_value = f"{fin.irl_value:.2f}".replace(".", ",") if fin.irl_value else "...."
    story.append(_paragraph(
        f"Révision annuelle : le loyer est révisé chaque année le {revision.day} {MOIS[revision.month - 1]}, en fonction de la "
        f"variation de l'indice de référence des loyers (IRL) publié par l'INSEE ({fin.irl_zone}). L'indice de référence est celui du "
        f"{fin.irl_period or '....'} (valeur {irl_value}) ; l'indice de comparaison est celui du même trimestre de l'année de la révision. "
        "Nouveau loyer = loyer en cours × nouvel indice / indice de référence. Le bailleur dispose d'un délai d'un an à compter de la "
        "date de révision pour en faire la demande ; la révision prend alors effet à la date de sa demande, sans effet rétroactif "
        "(article 17-1 de la loi du 6 juillet 1989). Aucune révision n'est possible tant que le logement relève des classes F ou G "
        "du diagnostic de performance énergétique.", body))
    if fin.previous_rent:
        story.append(_paragraph(f"Information relative au précédent locataire : le dernier loyer appliqué au précédent locataire, "
                                f"parti moins de dix-huit mois avant la signature du présent contrat, s'élevait à {format_euro(fin.previous_rent)} "
                                f"hors charges" + (f", versé le {fin.previous_rent_date.strftime('%d/%m/%Y')}" if fin.previous_rent_date else "") + ".", body))
    else:
        story.append(_paragraph("Information relative au précédent locataire : sans objet, le logement n'ayant pas été loué au cours des "
                                "dix-huit mois précédant la signature du présent contrat.", body))

    story.append(Paragraph("B. Charges récupérables", subheading))
    if fin.charges_mode.startswith("Forfait"):
        story.append(_paragraph(f"Les charges sont réglées sous forme d'un forfait mensuel de {format_euro(fin.charges)}, versé en même temps "
                                "que le loyer. Ce forfait ne donne lieu à aucune régularisation ; il peut être révisé chaque année dans les "
                                "mêmes conditions que le loyer principal.", body))
    elif fin.charges > 0:
        story.append(_paragraph(f"Les charges récupérables (décret n° 87-713 du 26 août 1987) sont réglées par provisions mensuelles de "
                                f"{format_euro(fin.charges)}, versées avec le loyer et régularisées au moins une fois par an au vu des "
                                "dépenses réelles. Un mois avant la régularisation, le bailleur communique le décompte par nature de charges ; "
                                "les pièces justificatives sont tenues à la disposition du locataire pendant six mois. Le montant des "
                                "provisions peut être ajusté en fonction des dépenses de l'année précédente.", body))
    else:
        story.append(_paragraph("Aucune provision pour charges n'est appelée à la signature. Les abonnements et consommations d'eau, "
                                "d'électricité et de gaz, la taxe d'enlèvement des ordures ménagères et les autres charges "
                                "récupérables au sens du décret n° 87-713 du 26 août 1987 sont à la charge du locataire : souscrits à "
                                "son nom, ou remboursés au bailleur sur justificatifs lorsque l'abonnement est au nom de ce dernier.", body))

    story.append(Paragraph("C. Modalités de paiement", subheading))
    terme = "d'avance (à échoir)" if fin.payment_term.lower().startswith("à échoir") else "à terme échu"
    payment = fin.payment_method if not fin.payment_method.startswith("Prélèvement") else "prélèvement, à la demande expresse du locataire"
    first = (f" Montant de la première échéance : {format_euro(fin.first_payment)}" + (f" ({fin.first_period})" if fin.first_period else "")
             + ", calculé au prorata des jours d'occupation." if fin.first_payment else "")
    story.append(_paragraph(
        f"Le loyer et les charges sont payables mensuellement, {terme}, au plus tard le {fin.payment_day} de chaque mois, par {payment.lower()}. "
        f"Montant total dû pour une période complète : {format_euro(fin.rent + fin.charges)} ({format_euro(fin.rent)} de loyer et "
        f"{format_euro(fin.charges)} de charges).{first} Le bailleur remet gratuitement une quittance au locataire qui en fait la "
        "demande. En cas d'aide au logement versée directement au bailleur, elle vient en déduction de la somme due par le locataire. "
        "Toute somme restée impayée à son échéance porte intérêt au taux légal à compter de la mise en demeure (article 1231-6 du code civil).", body))

    # V. Travaux
    story += [
        Paragraph("V. Travaux", heading),
        _paragraph("A. Travaux effectués depuis la fin du dernier contrat ou le dernier renouvellement : "
                   + (data.works_since_last_lease or "néant") + ".", body),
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
    story += [
        Paragraph("VI. Garanties", heading),
        Paragraph("A. Dépôt de garantie", subheading),
        _paragraph(deposit_text, body),
    ]
    if fin.deposit > 0:
        story.append(_paragraph(
            "Il est restitué dans un délai maximal d'un mois à compter de la remise des clés si l'état des lieux de sortie est conforme "
            "à l'état des lieux d'entrée, de deux mois dans le cas contraire, déduction faite des sommes restant dues au bailleur "
            "(loyers, charges, réparations locatives, dégradations) sous réserve qu'elles soient dûment justifiées (état des lieux, "
            "devis, factures, photographies, décomptes). Lorsque le logement est situé dans un immeuble en copropriété, le bailleur "
            "peut conserver une provision de 20 % au plus jusqu'à l'arrêté annuel des comptes de l'immeuble, la régularisation "
            "définitive intervenant dans le mois qui suit l'approbation des comptes. À défaut de restitution dans le délai, le dépôt "
            "dû est majoré d'une somme égale à 10 % du loyer mensuel hors charges pour chaque mois de retard commencé, sauf si le "
            "retard résulte de l'absence de transmission par le locataire de l'adresse de son nouveau domicile. Le dépôt de garantie "
            "ne peut en aucun cas être affecté par le locataire au paiement des derniers loyers.", body))
    story.append(Paragraph("B. Garantie complémentaire", subheading))
    if data.guarantee_type == "Caution personne physique":
        story.append(_paragraph(f"Les obligations du locataire sont garanties par le cautionnement de {data.guarantor or '....'}, "
                                "selon l'acte de cautionnement annexé au présent contrat (article 22-1 de la loi du 6 juillet 1989).", body))
    elif data.guarantee_type.startswith("Garantie Visale"):
        story.append(_paragraph("Les obligations du locataire sont garanties par la garantie Visale délivrée par Action Logement"
                                + (f" (visa n° {data.guarantor})" if data.guarantor else "") + ".", body))
    elif data.guarantee_type == "Autre garantie":
        story.append(_paragraph(f"Garantie : {data.guarantor or '....'}.", body))
    else:
        story.append(_paragraph("Néant.", body))

    # VII. Solidarité
    story += [
        Paragraph("VII. Clause de solidarité", heading),
        _paragraph("Pour l'exécution de toutes les obligations du présent contrat, et notamment le paiement des loyers, charges, "
                   "indemnités d'occupation et réparations locatives, les locataires et toute personne cotitulaire du bail sont tenus "
                   "solidairement et indivisiblement entre eux. En cas de congé délivré par l'un des colocataires, la solidarité de "
                   "celui-ci et de sa caution prend fin à la date d'effet du congé si un nouveau colocataire figure au bail, et au plus "
                   "tard six mois après la date d'effet du congé (article 8-1 de la loi du 6 juillet 1989). Les époux et partenaires de "
                   "PACS sont en outre cotitulaires du bail et solidaires des dettes locatives dans les conditions des articles 220, "
                   "515-4 et 1751 du code civil.", body),
    ]

    # VIII. Clause résolutoire
    clauses = [
        "à défaut de paiement de tout ou partie du loyer ou des charges aux termes convenus, ou de versement du dépôt de garantie, "
        "six semaines après un commandement de payer demeuré infructueux ;",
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
        "1989. La résiliation est constatée par le juge, qui peut accorder des délais de paiement dans les conditions prévues par la loi. "
        "Une fois la résiliation acquise, le locataire et tout occupant de son chef devront libérer les lieux ; à défaut, leur expulsion "
        "pourra être poursuivie en vertu d'une décision de justice. Jusqu'à la libération effective des lieux, une indemnité "
        "d'occupation égale au montant du loyer et des charges sera due.", body))

    # IX. Honoraires
    story += [Paragraph("IX. Honoraires de location", heading),
              _paragraph("Néant : le contrat est conclu directement entre le bailleur et le locataire, sans intermédiaire. Aucun frais "
                         "ni honoraire n'est demandé au locataire.", body)]

    # X. Autres conditions particulières
    story += [Paragraph("X. Autres conditions particulières", heading), Paragraph("A. Obligations du bailleur", subheading),
              _paragraph("Outre les obligations de l'article 6 de la loi du 6 juillet 1989, le bailleur est notamment tenu :", body)]
    story += _bullets([
        "de remettre au locataire un logement décent, ne laissant pas apparaître de risques manifestes pouvant porter atteinte à la "
        "sécurité physique ou à la santé, répondant à un critère de performance énergétique minimale et doté des éléments le rendant "
        "conforme à l'usage d'habitation (décret n° 2002-120 du 30 janvier 2002) ;",
        "de délivrer le logement en bon état d'usage et de réparation, ainsi que les équipements mentionnés au contrat en bon état de fonctionnement ;",
        "d'assurer au locataire la jouissance paisible du logement et de le garantir des vices ou défauts de nature à y faire obstacle, "
        "hormis ceux consignés dans l'état des lieux d'entrée ;",
        "d'entretenir les locaux en état de servir à l'usage prévu et d'y faire toutes les réparations, autres que locatives, nécessaires "
        "au maintien en état et à l'entretien normal du logement ;",
        "de ne pas s'opposer aux aménagements réalisés par le locataire dès lors qu'ils ne constituent pas une transformation de la chose louée ;",
        "de remettre gratuitement une quittance au locataire qui en fait la demande.",
    ], bullet)
    story += [Paragraph("B. Obligations du locataire", subheading),
              _paragraph(f"Outre les obligations de l'article 7 de la loi du 6 juillet 1989, {le_locataire} s'engage notamment à :", body)]
    story += _bullets([
        "payer le loyer et les charges récupérables aux termes convenus ;",
        "user paisiblement des locaux suivant la destination prévue au contrat, sans troubler la tranquillité du voisinage, et "
        "respecter le règlement de l'immeuble ou de copropriété dont les extraits lui ont été communiqués ;",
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
        "maintenir dégagées les grilles et bouches de ventilation, entretenir les joints et canalisations, et ne rien jeter dans les "
        "canalisations qui puisse les obstruer ;",
        "informer immédiatement le bailleur de tout sinistre et de toute dégradation se produisant dans les lieux loués, même s'il n'en "
        "résulte aucun dommage apparent ;",
        "laisser exécuter les travaux mentionnés à la rubrique V et permettre l'accès au logement pour la préparation et l'exécution "
        "de ces travaux, ainsi que pour toute réparation urgente ou la sécurité de l'immeuble ;",
        "laisser visiter le logement, dès la délivrance d'un congé ou en cas de mise en vente, deux heures par jour les jours ouvrables, "
        "à des horaires fixés d'un commun accord ;",
        "ne pas transformer les locaux et équipements sans l'accord écrit du bailleur ;",
        "veiller à ce que les animaux familiers détenus dans le logement ne causent ni dégât ni trouble de jouissance ; la détention "
        "de chiens de première catégorie (chiens d'attaque) est interdite ;",
        "ne pas encombrer les parties communes et ne rien déposer sur les fenêtres, balcons ou appuis qui puisse nuire à la sécurité "
        "ou à l'aspect de l'immeuble ;",
        "à son départ, restituer toutes les clés et moyens d'accès, participer à l'état des lieux de sortie et communiquer au bailleur "
        "l'adresse de son nouveau domicile.",
    ], bullet)
    story += [
        Paragraph("C. Assurance du locataire", subheading),
        _paragraph("Le locataire est tenu de s'assurer contre les risques locatifs (incendie, dégât des eaux, explosion) et d'en justifier "
                   "lors de la remise des clés, puis chaque année à la demande du bailleur, par la remise d'une attestation de son "
                   "assureur. À défaut, et un mois après une mise en demeure restée sans effet, le bailleur peut souscrire une assurance "
                   "pour le compte du locataire et en récupérer le montant, majoré de 10 %, par douzième à chaque paiement du loyer "
                   "(article 7 g de la loi du 6 juillet 1989) ; il peut aussi se prévaloir de la clause résolutoire.", body),
        Paragraph("D. Données personnelles", subheading),
        _paragraph("Les informations recueillies sont utilisées par le bailleur pour la gestion du présent contrat (quittances, "
                   "comptabilité, aides au logement, contentieux éventuel) et conservées pendant la durée nécessaire à cette gestion "
                   "et aux prescriptions légales. Le locataire dispose d'un droit d'accès, de rectification et d'effacement auprès du bailleur.", body),
        Paragraph("E. Élection de domicile", subheading),
        _paragraph("Pour l'exécution du présent contrat, le bailleur fait élection de domicile en son siège social et le locataire dans "
                   "les lieux loués.", body),
    ]
    if data.special_conditions:
        story += [Paragraph("F. Conditions particulières convenues entre les parties", subheading), _paragraph(data.special_conditions, body)]

    # XI. Annexes
    story += [Paragraph("XI. Annexes", heading),
              _paragraph("Sont annexées au présent contrat et remises au locataire les pièces suivantes :", body)]
    if mode == "final":
        joined = [annex.type for annex in data.annexes if annex.status.startswith("présente")]
        story += _bullets(joined or ["la notice d'information relative aux droits et obligations des locataires et des bailleurs",
                                     "l'état des lieux d'entrée", "le dossier de diagnostic technique"], bullet)
    else:
        story += _bullets([f"{annex.type} — {annex.status}" for annex in data.annexes] or ["Aucune annexe renseignée."], bullet)
    story.append(_paragraph("Le locataire reconnaît avoir reçu un exemplaire de chacune de ces pièces.", body))

    # Signatures
    place = data.signature_place or "................................"
    signed_on = data.signature_date.strftime("%d/%m/%Y")
    parties = [f"Le bailleur\n{identity}" + (f"\nreprésentée par {landlord.representative}" if landlord.representative else "")]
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
    document.build(story, canvasmaker=NumberedCanvas)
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
