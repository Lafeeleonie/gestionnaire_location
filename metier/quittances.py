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


def _nombre(value) -> float | None:
    return None if value is None or value != value else float(value)


def montants_quittance(lease) -> tuple[float, float]:
    """Loyer et charges réellement appelés pour la période.

    Les montants de l'échéance du mois (prorata d'entrée ou de sortie, loyer
    avant révision) priment sur les conditions actuelles du bail.
    """
    get = lease.get if hasattr(lease, "get") else (lambda key, default=None: lease[key] if key in lease else default)
    rent, charges = _nombre(get("due_rent")), _nombre(get("due_charges"))
    if rent is not None and charges is not None:
        return round(rent, 2), round(charges, 2)
    due = _nombre(get("due_amount"))
    rent_bail, charges_bail = float(get("monthly_rent") or 0), float(get("monthly_charges") or 0)
    if due is not None and due > 0 and abs(due - rent_bail - charges_bail) >= 0.005:
        charges_part = round(min(charges_bail, due), 2)
        return round(due - charges_part, 2), charges_part
    return round(rent_bail, 2), round(charges_bail, 2)


def make_receipt(lease, month: date, organisation: dict, issue_date: date | None = None) -> bytes:
    """Génère une quittance pour une période intégralement réglée.

    Les montants du loyer et des charges sont détaillés séparément, sans
    reprendre le total des règlements enregistrés dans l'application.
    """
    issue_date = issue_date or date.today()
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
    pdf.drawString(2.3 * cm, y - 0.6 * cm, "Détail des sommes versées")
    pdf.setFont("Helvetica", 10)
    rent, charges = montants_quittance(lease)
    pdf.drawString(2.3 * cm, y - 1.2 * cm, f"Loyer hors charges : {_euro(rent)}")
    if charges != 0:
        pdf.drawString(8.5 * cm, y - 1.2 * cm, f"Charges : {_euro(charges)}")
    pdf.setFont("Helvetica-Bold", 10)
    pdf.drawRightString(width - 2.3 * cm, y - 1.2 * cm, f"Total : {_euro(rent + charges)}")
    pdf.setFont("Helvetica", 10)
    # Aide au logement versée directement au bailleur (tiers payant) : son
    # montant doit apparaître sur la quittance, à côté de la part du locataire.
    caf = lease.get("caf_paid", 0) if hasattr(lease, "get") else 0
    caf = 0.0 if caf is None or caf != caf else float(caf)
    if caf > 0.005:
        pdf.drawString(2.3 * cm, y - 1.7 * cm, f"Dont aide au logement versée par la CAF : {_euro(caf)}")
        pdf.drawString(2.3 * cm, y - 2.15 * cm, f"Dont part réglée par le locataire : {_euro(max(rent + charges - caf, 0))}")

    y -= 4.0 * cm
    pdf.setFont("Helvetica", 10)
    pdf.drawString(2 * cm, y, f"{forme} {bailleur}, en qualité de bailleur, atteste que le loyer et les charges")
    pdf.drawString(2 * cm, y - 0.5 * cm, "ci-dessus sont intégralement réglés pour la période indiquée.")
    pdf.setFont("Helvetica-Bold", 10)
    pdf.drawString(2 * cm, y - 1.15 * cm, "Aucune somme n'est due au titre de cette période.")
    pdf.setFont("Helvetica", 10)
    pdf.drawString(2 * cm, y - 1.9 * cm, f"Fait le {issue_date.strftime('%d/%m/%Y')}")
    pdf.setFont("Helvetica-Oblique", 8)
    pdf.drawString(2 * cm, 1.8 * cm, "Cette quittance concerne uniquement la période indiquée.")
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


def make_revision_letter(bail, revision, organisation: dict) -> bytes:
    """Prépare un courrier de notification d'une révision annuelle de loyer."""
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4
    pdf.setTitle("Notification de révision de loyer")
    pdf.setFont("Helvetica", 10)
    bailleur = organisation.get("legal_name") or "SCI"
    pdf.drawString(2 * cm, height - 2 * cm, f"{organisation.get('legal_form') or 'SCI'} {bailleur}")
    for index, line in enumerate((organisation.get("address") or "").splitlines()[:3]):
        pdf.drawString(2 * cm, height - (2.5 + index * 0.45) * cm, line)
    pdf.drawString(width - 8 * cm, height - 4.2 * cm, f"À l'attention de {bail['first_name']} {bail['last_name']}")
    pdf.drawString(width - 8 * cm, height - 4.7 * cm, str(bail["address"]))
    pdf.drawString(2 * cm, height - 6.2 * cm, f"Objet : révision annuelle du loyer — effet au {revision['date_effet'].strftime('%d/%m/%Y')}")
    y = height - 7.6 * cm
    lines = [
        "Madame, Monsieur,",
        "Conformément à la clause de révision annuelle figurant dans votre bail, nous vous informons de la révision du loyer du logement ci-dessous :",
        f"{bail['property_name']} — {bail['address']}",
        f"Loyer hors charges actuel : {_euro(revision['loyer_avant'])}",
        f"Indice IRL de référence ({revision.get('periode_indice_ancien') or 'période à compléter'}) : {float(revision['indice_ancien']):.2f}".replace(".", ","),
        f"Nouvel indice IRL ({revision.get('periode_indice_nouveau') or 'période à compléter'}) : {float(revision['indice_nouveau']):.2f}".replace(".", ","),
        f"Calcul : {_euro(revision['loyer_avant'])} × {float(revision['indice_nouveau']):.2f} / {float(revision['indice_ancien']):.2f}".replace(".", ","),
        f"Nouveau loyer hors charges à compter du {revision['date_effet'].strftime('%d/%m/%Y')} : {_euro(revision['loyer_apres'])}",
        "Les modalités de paiement et les charges restent inchangées.",
        "Veuillez agréer, Madame, Monsieur, l'expression de nos salutations distinguées.",
    ]
    for line in lines:
        for fragment in _wrap(line, 95):
            pdf.drawString(2 * cm, y, fragment)
            y -= 0.55 * cm
        y -= 0.18 * cm
    pdf.drawString(2 * cm, 2 * cm, f"Fait le {date.today().strftime('%d/%m/%Y')}")
    pdf.save()
    return buffer.getvalue()


def _wrap(text: str, length: int) -> list[str]:
    words, lines, line = text.split(), [], ""
    for word in words:
        candidate = f"{line} {word}".strip()
        if len(candidate) > length and line:
            lines.append(line)
            line = word
        else:
            line = candidate
    if line:
        lines.append(line)
    return lines
