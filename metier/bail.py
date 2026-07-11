"""Moteur de bail d'habitation : données, règles, rendu et contrôle PDF."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from calendar import monthrange
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
from io import BytesIO
import math
import re
from typing import Literal
from xml.sax.saxutils import escape

import fitz
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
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
    LegalTemplateVersion("bail_nu_2025", "logement_nu", date(2025, 1, 1), date(2026, 9, 30), "Décret n°2015-587, annexe 1", date(2026, 7, 10)),
    LegalTemplateVersion("bail_nu_2026", "logement_nu", date(2026, 10, 1), None, "Décret n°2015-587, annexe 1", date(2026, 7, 10)),
)


@dataclass
class LandlordData:
    name: str
    address: str
    legal_form: str
    sci_nature: str
    representative: str = ""
    email: str = ""
    phone: str = ""


@dataclass
class TenantData:
    first_name: str
    last_name: str
    email: str = ""
    phone: str = ""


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


@dataclass
class LeaseValidationResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not self.errors


def legal_template_for(when: date) -> LegalTemplateVersion:
    for version in LEGAL_TEMPLATES:
        if version.starts_on <= when and (version.ends_on is None or when <= version.ends_on):
            return version
    raise ValueError("Aucune version juridique disponible pour cette date.")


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
    if isinstance(value, date):
        return value
    return fallback


def format_number(value: float | None) -> str:
    if value is None:
        return ""
    return str(int(value)) if float(value).is_integer() else f"{value:.1f}".replace(".", ",")


def format_euro(value: float | None) -> str:
    return f"{float(value or 0):,.2f} €".replace(",", " ").replace(".", ",")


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


def build_lease_data(row, organisation: dict, annexes: list[AnnexData] | None = None) -> LeaseData:
    landlord = LandlordData(
        _clean(organisation.get("legal_name")), _clean(organisation.get("address")), _clean(organisation.get("legal_form"), "SCI"),
        _clean(organisation.get("nature_sci")), _clean(organisation.get("representant_legal")), _clean(organisation.get("email")), _clean(organisation.get("phone")),
    )
    property_data = PropertyData(
        internal_name=_clean(row.get("property_name")), address=_clean(row.get("address")), number=_clean(row.get("numero_voie")),
        street=_clean(row.get("voie")), complement=_clean(row.get("complement_adresse")), building=_clean(row.get("batiment")),
        staircase=_clean(row.get("escalier")), floor=_clean(row.get("floor")), door=_clean(row.get("porte_lot")),
        postal_code=_clean(row.get("postal_code")), city=_clean(row.get("city")), fiscal_id=_clean(row.get("identifiant_fiscal")),
        property_type=_clean(row.get("property_type"), "Appartement"), habitat_type=_clean(row.get("type_habitat")),
        legal_regime=_clean(row.get("regime_juridique")), construction_period=_clean(row.get("periode_construction")),
        surface=_number(row.get("surface")), rooms=_number(row.get("rooms")), annexes=_clean(row.get("parties_annexes")),
        equipment=_clean(row.get("equipements")), heating=_clean(row.get("chauffage")), hot_water=_clean(row.get("eau_chaude")),
        communication=_clean(row.get("acces_communication")), destination=_clean(row.get("destination_locative"), "Habitation principale"),
        dpe=_clean(row.get("dpe")), energy_min=_number(row.get("depenses_energie_min")), energy_max=_number(row.get("depenses_energie_max")),
        energy_year=int(row["annee_reference_energie"]) if _number(row.get("annee_reference_energie")) else None,
    )
    financial = FinancialTerms(
        rent=float(row.get("monthly_rent") or 0), charges=float(row.get("monthly_charges") or 0),
        charges_mode=_clean(row.get("mode_charges"), "Provision avec régularisation annuelle"), payment_day=int(row.get("payment_day") or 5),
        periodicity=_clean(row.get("periodicite_paiement"), "Mensuelle"), payment_term=_clean(row.get("terme_paiement"), "À échoir"),
        deposit=float(row.get("deposit") or 0), first_payment=_number(row.get("premiere_echeance")), first_period=_clean(row.get("periode_premiere_echeance")),
        irl_period=_clean(row.get("periode_irl_reference")), irl_value=_number(row.get("indice_irl_reference")),
        revision_date=_date(row.get("date_revision_loyer")), tense_zone=bool(row.get("zone_tendue")), rent_control=bool(row.get("encadrement_loyer")),
        reference_rent=_number(row.get("loyer_reference")), reference_rent_ceiling=_number(row.get("loyer_reference_majore")),
        rent_supplement=_number(row.get("complement_loyer")), supplement_reason=_clean(row.get("justification_complement")),
    )
    tenant = TenantData(_clean(row.get("first_name")), _clean(row.get("last_name")), _clean(row.get("email")), _clean(row.get("phone")))
    start = _date(row.get("start_date"), date.today()) or date.today()
    return LeaseData(int(row.get("id") or 0), start, _date(row.get("date_signature"), start) or start, "logement_nu", landlord, [tenant], property_data, financial, DiagnosticData(property_data.dpe, property_data.energy_min, property_data.energy_max, property_data.energy_year), annexes or [], _clean(row.get("conditions_particulieres")))


def validate_lease(data: LeaseData, mode: Literal["brouillon", "final"]) -> LeaseValidationResult:
    result = LeaseValidationResult()
    required = {
        "Bailleur : dénomination": data.landlord.name, "Bailleur : siège social": data.landlord.address,
        "SCI : nature familiale ou non familiale": data.landlord.sci_nature,
        "Locataire : prénom": data.tenants[0].first_name, "Locataire : nom": data.tenants[0].last_name,
        "Logement : identifiant fiscal": data.property.fiscal_id, "Logement : adresse": format_address(data.property),
        "Logement : type d'habitat": data.property.habitat_type, "Logement : régime juridique": data.property.legal_regime,
        "Logement : période de construction": data.property.construction_period, "Logement : surface habitable": data.property.surface,
        "Logement : nombre de pièces": data.property.rooms, "Diagnostic : DPE": data.diagnostics.dpe,
        "Diagnostic : estimation basse énergie": data.diagnostics.energy_min, "Diagnostic : estimation haute énergie": data.diagnostics.energy_max,
        "Diagnostic : année de référence énergie": data.diagnostics.energy_year, "IRL : période de référence": data.financial.irl_period,
        "IRL : valeur": data.financial.irl_value, "IRL : date de révision": data.financial.revision_date,
        "Conditions financières : mode de charges": data.financial.charges_mode, "Première échéance / prorata": data.financial.first_payment,
    }
    for label, value in required.items():
        if value in (None, "", 0):
            result.missing.append(label)
    if data.property.surface is not None and data.property.surface < 9:
        result.errors.append("La surface habitable est inférieure à 9 m² : vérifiez la décence du logement.")
    if data.property.rooms is not None and not float(data.property.rooms).is_integer():
        result.errors.append("Le nombre de pièces principales doit être un entier.")
    if data.financial.deposit > data.financial.rent:
        result.errors.append("Le dépôt de garantie dépasse un mois de loyer hors charges pour un logement nu.")
    if data.financial.rent_control and (data.financial.reference_rent is None or data.financial.reference_rent_ceiling is None):
        result.missing.append("Encadrement : loyer de référence et loyer de référence majoré")
    if (data.financial.rent_supplement or 0) > 0 and not data.financial.supplement_reason:
        result.missing.append("Complément de loyer : justification")
    required_annexes = {"notice d'information", "état des lieux d'entrée", "dossier de diagnostic technique", "attestation d'assurance"}
    present = {annex.type for annex in data.annexes if annex.status == "présente" and (annex.expires_on is None or annex.expires_on >= date.today())}
    if mode == "final":
        for annex in required_annexes - present:
            result.missing.append(f"Annexe requise : {annex}")
        result.errors.extend(result.missing)
    else:
        result.warnings.extend(result.missing)
    return result


class NumberedCanvas(canvas.Canvas):
    """Ajoute Page X / Y sans perturber la pagination Platypus."""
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
            self.drawCentredString(A4[0] / 2, 1.05 * cm, f"Page {self._pageNumber} / {total}")
            self.drawRightString(A4[0] - 1.7 * cm, 1.05 * cm, "Contrat de location")
            super().showPage()
        super().save()


def _paragraph(text: str, style: ParagraphStyle) -> Paragraph:
    return Paragraph(escape(text).replace("\n", "<br/>"), style)


def render_lease_pdf(data: LeaseData, mode: Literal["brouillon", "final"]) -> bytes:
    template = legal_template_for(data.signature_date)
    buffer = BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=1.7 * cm, rightMargin=1.7 * cm, topMargin=1.55 * cm, bottomMargin=1.6 * cm, title="Contrat de location")
    styles = getSampleStyleSheet()
    title = ParagraphStyle("LeaseTitle", parent=styles["Title"], fontName="Times-Bold", alignment=TA_CENTER, fontSize=14, leading=17, spaceAfter=7)
    subtitle = ParagraphStyle("LeaseSub", parent=styles["BodyText"], fontName="Times-Roman", alignment=TA_CENTER, fontSize=8.8, leading=11, spaceAfter=9)
    heading = ParagraphStyle("LeaseHeading", parent=styles["Heading2"], fontName="Times-Bold", fontSize=10.5, leading=13, spaceBefore=8, spaceAfter=4, keepWithNext=True)
    body = ParagraphStyle("LeaseBody", parent=styles["BodyText"], fontName="Times-Roman", fontSize=9.5, leading=12, spaceAfter=4)
    small = ParagraphStyle("LeaseSmall", parent=body, fontSize=8.6, leading=10.5)
    property_address = format_address(data.property)
    duration = "trois ans" if data.landlord.legal_form not in ("SCI", "Société") or data.landlord.sci_nature == "familiale" else "six ans"
    story = [Paragraph("CONTRAT DE LOCATION DE LOGEMENT NU", title), Paragraph("Soumis au titre Ier de la loi du 6 juillet 1989 — " + template.identifier, subtitle)]
    if mode == "brouillon":
        story.append(Paragraph("BROUILLON — DOCUMENT NON SIGNABLE", ParagraphStyle("Draft", parent=title, textColor=colors.red, fontSize=10, spaceAfter=8)))
    story += [
        Paragraph("I. Désignation des parties", heading),
        _paragraph(f"Bailleur : {data.landlord.legal_form} {data.landlord.name}, siège social : {data.landlord.address}.", body),
        _paragraph(f"Locataire : {data.tenants[0].first_name} {data.tenants[0].last_name}" + (f", courriel : {data.tenants[0].email}" if data.tenants[0].email else "") + (f", téléphone : {data.tenants[0].phone}" if data.tenants[0].phone else "") + ".", body),
        Paragraph("II. Objet et consistance du logement", heading),
    ]
    rows = [["Localisation", property_address], ["Identifiant fiscal", data.property.fiscal_id], ["Nature", data.property.property_type], ["Habitat", data.property.habitat_type], ["Régime juridique", data.property.legal_regime], ["Construction", data.property.construction_period], ["Surface", f"{format_number(data.property.surface)} m²"], ["Pièces principales", f"{format_number(data.property.rooms)} pièces"], ["DPE", data.property.dpe], ["Destination", data.property.destination]]
    for label, value in (("Annexes", data.property.annexes), ("Équipements", data.property.equipment), ("Chauffage", data.property.heating), ("Eau chaude", data.property.hot_water), ("Accès communication", data.property.communication)):
        if value:
            rows.append([label, value])
    table = Table(rows, colWidths=[4.25 * cm, 13 * cm], repeatRows=0)
    table.setStyle(TableStyle([("GRID", (0,0), (-1,-1), .3, colors.HexColor("#B0B0B0")), ("BACKGROUND", (0,0), (0,-1), colors.HexColor("#F2F2F2")), ("FONTNAME", (0,0), (0,-1), "Times-Bold"), ("FONTNAME", (1,0), (1,-1), "Times-Roman"), ("FONTSIZE", (0,0), (-1,-1), 8.8), ("LEADING", (0,0), (-1,-1), 10.5), ("VALIGN", (0,0), (-1,-1), "TOP"), ("PADDING", (0,0), (-1,-1), 4)]))
    story += [table, Paragraph("III. Date de prise d'effet et durée", heading), _paragraph(f"Le bail prend effet le {data.start_date.strftime('%d/%m/%Y')}. Sa durée est de {duration}; la reconduction tacite intervient pour la durée légalement applicable.", body)]
    story += [
        Paragraph("IV. Conditions financières", heading),
        _paragraph(f"Loyer mensuel hors charges : {format_euro(data.financial.rent)}. Charges : {format_euro(data.financial.charges)} ({data.financial.charges_mode}). Paiement {data.financial.periodicity.lower()}, {data.financial.payment_term.lower()}, exigible le {data.financial.payment_day} de chaque mois. Première échéance : {format_euro(data.financial.first_payment)}" + (f" pour {data.financial.first_period}" if data.financial.first_period else "") + ".", body),
    ]
    if data.financial.rent_control:
        story.append(_paragraph(f"Encadrement : loyer de référence {format_euro(data.financial.reference_rent)} ; loyer de référence majoré {format_euro(data.financial.reference_rent_ceiling)}.", body))
    if data.financial.rent_supplement:
        story.append(_paragraph(f"Complément de loyer : {format_euro(data.financial.rent_supplement)}. Justification : {data.financial.supplement_reason}.", body))
    story += [
        Paragraph("V. Travaux", heading), _paragraph("Néant, sauf conditions particulières expressément indiquées ci-dessous.", body),
        Paragraph("VI. Garanties", heading), _paragraph(f"Dépôt de garantie : {format_euro(data.financial.deposit)}. Il ne peut excéder un mois de loyer hors charges.", body),
        Paragraph("VIII. Clause résolutoire", heading), _paragraph("À défaut de paiement du loyer ou des charges aux termes convenus, ou de versement du dépôt de garantie, le contrat peut être résilié de plein droit six semaines après un commandement de payer demeuré infructueux. La clause s'applique également, dans les conditions légales, au défaut d'assurance des risques locatifs et aux troubles de voisinage constatés par une décision de justice passée en force de chose jugée.", body),
        Paragraph("IX. Conditions particulières", heading),
    ]
    if data.special_conditions:
        story.append(_paragraph(data.special_conditions, body))
    else:
        story.append(_paragraph("Néant.", body))
    story += [
        Paragraph("X. Annexes", heading),
        _paragraph(", ".join(f"{annex.type} : {annex.status}" for annex in data.annexes) if data.annexes else "Aucune annexe renseignée.", small),
        Paragraph("XI. Signatures", heading),
        CondPageBreak(2 * cm),
    ]
    signatures = Table([[f"Le locataire\n{data.tenants[0].first_name} {data.tenants[0].last_name}", f"Le bailleur\n{data.landlord.name}"]], colWidths=[8.6 * cm, 8.6 * cm], rowHeights=[1.3 * cm])
    signatures.setStyle(TableStyle([("BOX",(0,0),(-1,-1),.4,colors.grey),("LINEBEFORE",(1,0),(1,0),.4,colors.grey),("FONTNAME",(0,0),(-1,-1),"Times-Roman"),("FONTSIZE",(0,0),(-1,-1),9),("VALIGN",(0,0),(-1,-1),"TOP"),("PADDING",(0,0),(-1,-1),6)]))
    story += [_paragraph(f"Fait à ................................, le ................................ . Version juridique : {template.identifier}.", body), signatures]
    document.build(story, canvasmaker=NumberedCanvas)
    pdf = buffer.getvalue()
    return pdf


def inspect_pdf(pdf: bytes, mode: Literal["brouillon", "final"]) -> dict:
    document = fitz.open(stream=pdf, filetype="pdf")
    texts = [page.get_text("text") for page in document]
    forbidden = ["à compléter", "projet préparé", "document à relire", "none", "null"]
    findings = [word for word in forbidden if mode == "final" and any(word in text.lower() for text in texts)]
    required = ["I. Désignation des parties", "VIII. Clause résolutoire", "Version juridique"]
    missing_titles = [title for title in required if not any(title in text for text in texts)]
    low_density = [index + 1 for index, text in enumerate(texts) if len(text.strip()) < 220 and index < len(texts) - 1]
    return {"pages": len(document), "empty_pages": [index + 1 for index, text in enumerate(texts) if not text.strip()], "low_density_pages": low_density, "forbidden": findings, "missing_titles": missing_titles, "hash": sha256(pdf).hexdigest()}


def generate_lease_document(row, organisation: dict, annexes: list[AnnexData], mode: Literal["brouillon", "final"]) -> tuple[bytes | None, LeaseValidationResult, dict, LegalTemplateVersion]:
    data = build_lease_data(row, organisation, annexes)
    validation = validate_lease(data, mode)
    template = legal_template_for(data.signature_date)
    if mode == "final" and not validation.valid:
        return None, validation, {}, template
    pdf = render_lease_pdf(data, mode)
    report = inspect_pdf(pdf, mode)
    if mode == "final" and (report["empty_pages"] or report["low_density_pages"] or report["forbidden"] or report["missing_titles"]):
        validation.errors.append("Le contrôle automatique du PDF a détecté une anomalie de rendu.")
        return None, validation, report, template
    return pdf, validation, report, template
