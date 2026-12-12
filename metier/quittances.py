"""Génération locale des quittances de loyer au format PDF."""
from __future__ import annotations

from io import BytesIO
from datetime import date, datetime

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


def _as_date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    import pandas as pd
    return pd.Timestamp(value).date()


def _indice(value) -> str:
    return f"{float(value):.2f}".replace(".", ",")


def make_revision_letter(bail, revision, organisation: dict, letter_date: date | None = None) -> bytes:
    """Courrier de notification d'une révision annuelle de loyer (article 17-1 de la loi du 6 juillet 1989)."""
    from xml.sax.saxutils import escape

    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    letter_date = letter_date or date.today()
    get = bail.get if hasattr(bail, "get") else (lambda key, default=None: bail[key] if key in bail else default)
    buffer = BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=2.2 * cm, rightMargin=2.2 * cm, topMargin=2 * cm, bottomMargin=2 * cm,
                                 title="Révision annuelle du loyer")
    styles = getSampleStyleSheet()
    body = ParagraphStyle("Lettre", parent=styles["BodyText"], fontName="Helvetica", fontSize=10, leading=13.5, spaceAfter=7)
    bold = ParagraphStyle("LettreGras", parent=body, fontName="Helvetica-Bold")
    small = ParagraphStyle("LettrePetit", parent=body, fontSize=8.5, leading=11)

    def para(text: str, style=body) -> Paragraph:
        return Paragraph(escape(str(text)).replace("\n", "<br/>"), style)

    forme = organisation.get("legal_form") or "SCI"
    nom = organisation.get("legal_name") or ""
    bailleur = nom if nom.lower().startswith(forme.lower()) else f"{forme} {nom}"
    expediteur = [bailleur] + [line for line in str(organisation.get("address") or "").replace("\\n", "\n").splitlines() if line.strip()]
    contact = " — ".join(part for part in (organisation.get("phone"), organisation.get("email")) if part)
    if contact:
        expediteur.append(contact)
    locataires = [f"{get('first_name', '')} {get('last_name', '')}".strip()]
    locataires += [line.strip() for line in str(get("autres_preneurs") or "").splitlines() if line.strip()]
    ville_logement = " ".join(str(part) for part in (get("postal_code") or "", get("city") or "") if part and str(part) != "nan")
    destinataire = locataires + [str(get("address") or "")] + ([ville_logement] if ville_logement else [])
    ville_bailleur = ""
    for line in reversed(expediteur[1:]):
        words = line.split()
        if words and words[0].isdigit() and len(words[0]) == 5:
            ville_bailleur = " ".join(words[1:])
            break
    entete = Table([[para("\n".join(expediteur)), ""], ["", para("\n".join(destinataire), bold)]],
                   colWidths=[9 * cm, 7.6 * cm], rowHeights=[None, None])
    entete.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 1), (-1, 1), 18)]))

    effet = _as_date(revision["date_effet"])
    date_revision = _as_date(revision["date_revision"]) if revision.get("date_revision") is not None else effet
    loyer_avant, loyer_apres = float(revision["loyer_avant"]), float(revision["loyer_apres"])
    charges = get("monthly_charges")
    charges = 0.0 if charges is None or charges != charges else float(charges)
    ancien = revision.get("periode_indice_ancien") or "de référence"
    nouveau = revision.get("periode_indice_nouveau") or "nouveau"
    calcul = Table([
        ["Loyer mensuel hors charges actuel", _euro(loyer_avant)],
        [f"IRL de référence ({ancien})", _indice(revision["indice_ancien"])],
        [f"Nouvel IRL ({nouveau})", _indice(revision["indice_nouveau"])],
        ["Calcul", f"{_euro(loyer_avant)} × {_indice(revision['indice_nouveau'])} / {_indice(revision['indice_ancien'])}"],
        ["Nouveau loyer mensuel hors charges", _euro(loyer_apres)],
        ["Charges (inchangées)", _euro(charges)],
        ["Nouveau montant mensuel total", _euro(loyer_apres + charges)],
    ], colWidths=[9.5 * cm, 6.5 * cm])
    calcul.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, (0.7, 0.7, 0.7)), ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
                                ("FONTSIZE", (0, 0), (-1, -1), 9.5), ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                                ("FONTNAME", (0, 4), (-1, 4), "Helvetica-Bold"), ("FONTNAME", (0, 6), (-1, 6), "Helvetica-Bold"),
                                ("BACKGROUND", (0, 4), (-1, 4), (0.94, 0.95, 0.96)), ("PADDING", (0, 0), (-1, -1), 4)]))
    adresse_logement = ", ".join(part for part in (str(get("address") or ""), ville_logement) if part)
    histoire = [
        entete, Spacer(1, 16),
        para(f"{('À ' + ville_bailleur + ', le ') if ville_bailleur else 'Le '}{letter_date.strftime('%d/%m/%Y')}"),
        para("Lettre recommandée avec demande d'avis de réception, ou remise en main propre contre décharge", small),
        Spacer(1, 6),
        para(f"Objet : révision annuelle du loyer — {adresse_logement}", bold),
        para("Madame, Monsieur," if len(locataires) == 1 else "Mesdames, Messieurs,"),
        para(f"Votre bail prévoit une révision annuelle du loyer le {date_revision.strftime('%d/%m')}. En application de cette clause "
             "et de l'article 17-1 de la loi n° 89-462 du 6 juillet 1989, je vous demande l'application de la révision suivante, "
             "calculée d'après la variation annuelle de l'indice de référence des loyers (IRL) publié par l'INSEE."),
        calcul, Spacer(1, 10),
        para(f"Ce nouveau loyer s'applique à compter du {effet.strftime('%d/%m/%Y')} et au plus tôt à la date de la demande, sans effet rétroactif. À partir de cette date, "
             f"le montant mensuel à régler sera de {_euro(loyer_apres + charges)}, charges comprises. Les autres conditions de votre bail "
             "restent inchangées."),
        para("Si vous percevez une aide au logement, je vous invite à signaler ce nouveau montant de loyer à votre caisse (CAF ou MSA)."),
        para("Je reste à votre disposition pour toute question et vous prie d'agréer, "
             + ("Madame, Monsieur," if len(locataires) == 1 else "Mesdames, Messieurs,") + " l'expression de mes salutations distinguées."),
        Spacer(1, 18),
        para(f"Pour {bailleur}" + (f"\n{organisation.get('representant_legal')}" if organisation.get("representant_legal") else "") + "\nSignature :"),
    ]
    document.build(histoire)
    return buffer.getvalue()
