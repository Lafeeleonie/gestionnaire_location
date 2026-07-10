"""Génération locale des quittances de loyer au format PDF."""
from __future__ import annotations

from io import BytesIO
from datetime import date

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.pdfgen import canvas

MONTHS_FR = ["", "janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]


def _euro(value: float) -> str:
    return f"{float(value):,.2f} €".replace(",", " ").replace(".", ",")


def make_receipt(lease, month: date, paid: float, organisation: dict) -> bytes:
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4
    pdf.setTitle(f"Quittance - {MONTHS_FR[month.month]} {month.year}")
    pdf.setFont("Helvetica-Bold", 18)
    pdf.drawString(2 * cm, height - 2.5 * cm, "QUITTANCE DE LOYER")
    pdf.setFont("Helvetica", 10)
    pdf.drawRightString(width - 2 * cm, height - 2.3 * cm, f"Période : {MONTHS_FR[month.month]} {month.year}")

    y = height - 4.2 * cm
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(2 * cm, y, "Bailleur")
    pdf.setFont("Helvetica", 10)
    bailleur = organisation.get("legal_name") or "Coordonnées de la SCI à compléter"
    forme = organisation.get("legal_form") or "SCI"
    adresse_bailleur = organisation.get("address") or ""
    pdf.drawString(2 * cm, y - 0.55 * cm, f"{forme} {bailleur}")
    for index, line in enumerate(adresse_bailleur.replace("\\n", "\n").splitlines()[:2]):
        pdf.drawString(2 * cm, y - (1.05 + index * 0.42) * cm, line)
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(width / 2, y, "Locataire")
    pdf.setFont("Helvetica", 10)
    pdf.drawString(width / 2, y - 0.55 * cm, f"{lease['first_name']} {lease['last_name']}")

    y -= 2.5 * cm
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(2 * cm, y, "Logement concerné")
    pdf.setFont("Helvetica", 10)
    pdf.drawString(2 * cm, y - 0.55 * cm, str(lease["property_name"]))
    pdf.drawString(2 * cm, y - 1.05 * cm, str(lease["address"]))

    y -= 2.4 * cm
    pdf.setStrokeColorRGB(0.6, 0.6, 0.6)
    pdf.rect(2 * cm, y - 2.4 * cm, width - 4 * cm, 2.4 * cm)
    pdf.setFont("Helvetica-Bold", 10)
    pdf.drawString(2.3 * cm, y - 0.6 * cm, "Détail du règlement")
    pdf.setFont("Helvetica", 10)
    pdf.drawString(2.3 * cm, y - 1.2 * cm, f"Loyer hors charges : {_euro(lease['monthly_rent'])}")
    pdf.drawString(8.5 * cm, y - 1.2 * cm, f"Charges : {_euro(lease['monthly_charges'])}")
    pdf.setFont("Helvetica-Bold", 10)
    pdf.drawRightString(width - 2.3 * cm, y - 1.85 * cm, f"Total réglé : {_euro(paid)}")

    y -= 4.0 * cm
    pdf.setFont("Helvetica", 10)
    pdf.drawString(2 * cm, y, "Je soussigné(e), bailleur, reconnais avoir reçu le règlement ci-dessus")
    pdf.drawString(2 * cm, y - 0.5 * cm, "pour la période indiquée et en donne quittance au locataire.")
    pdf.drawString(2 * cm, y - 1.7 * cm, f"Fait le {date.today().strftime('%d/%m/%Y')}")
    pdf.setFont("Helvetica-Oblique", 8)
    pdf.drawString(2 * cm, 1.8 * cm, "Cette quittance ne vaut que pour les sommes effectivement réglées.")
    mentions = []
    if organisation.get("siren"):
        mentions.append(f"SIREN {organisation['siren']}")
    if organisation.get("siret"):
        mentions.append(f"SIRET {organisation['siret']}")
    if organisation.get("rcs"):
        mentions.append(str(organisation["rcs"]))
    if mentions:
        pdf.drawRightString(width - 2 * cm, 1.8 * cm, " — ".join(mentions))
    pdf.save()
    return buffer.getvalue()
