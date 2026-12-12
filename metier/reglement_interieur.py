"""Règlement intérieur de l'immeuble, à annexer au bail et à faire signer.

Le règlement précise les règles de vie de l'immeuble. Il ne déroge pas à la loi du
6 juillet 1989, dont les dispositions sont d'ordre public : il ne prévoit ni amende,
ni pénalité, ni frais (clauses interdites par l'article 4 ; Service-Public.fr F1686),
n'interdit pas la détention d'animaux familiers (article 10 de la loi n° 70-598 du
9 juillet 1970 ; seule l'interdiction des chiens de 1re catégorie est possible) et
n'autorise aucun accès du bailleur au logement sans l'accord du locataire.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.pdfgen import canvas
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


@dataclass
class DonneesReglement:
    bailleur: str
    adresse_immeuble: str
    contact: str = ""
    parties_communes: bool = True
    exterieurs: bool = False          # cour, jardin, terrasse ou balcons
    caves: bool = False
    stationnement: bool = False
    gestion_dechets: str = ""         # ex. « conteneurs individuels sortis la veille de la collecte »
    consignes_particulieres: str = ""
    date_document: date = field(default_factory=date.today)


class _Pages(canvas.Canvas):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._etats = []

    def showPage(self):
        self._etats.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._etats)
        for etat in self._etats:
            self.__dict__.update(etat)
            self.setFont("Times-Roman", 8)
            self.drawString(1.7 * cm, 1.05 * cm, "Règlement intérieur de l'immeuble — annexe au bail")
            self.drawCentredString(A4[0] / 2, 1.05 * cm, f"Page {self._pageNumber} / {total}")
            self.drawRightString(A4[0] - 1.7 * cm, 1.05 * cm, "Paraphes : ............ / ............")
            super().showPage()
        super().save()


def articles(donnees: DonneesReglement) -> list[tuple[str, list[str]]]:
    """Articles du règlement, adaptés aux caractéristiques de l'immeuble."""
    liste: list[tuple[str, list[str]]] = [
        ("Objet et portée", [
            "Le présent règlement fixe les règles de vie de l'immeuble. Il est annexé au contrat de location et signé par le locataire. "
            "Il complète le bail sans pouvoir déroger à la loi n° 89-462 du 6 juillet 1989, dont les dispositions d'ordre public "
            "prévalent en toute hypothèse.",
            "Il ne prévoit aucune amende, pénalité ni aucun frais : un manquement ne peut avoir d'autres conséquences que celles prévues "
            "par le bail et par la loi.",
        ]),
        ("Tranquillité du voisinage", [
            "Chaque occupant veille à ne pas troubler la tranquillité des autres occupants et du voisinage, de jour comme de nuit, et "
            "particulièrement entre 22 heures et 7 heures : appareils audio et télévision à volume modéré, travaux bruyants limités "
            "aux horaires usuels, attention aux bruits de pas, de portes et de meubles.",
            "Les fêtes ou travaux exceptionnels sont, autant que possible, annoncés à l'avance aux voisins.",
        ]),
        ("Nuisances olfactives", [
            "Aucune odeur persistante ne doit incommoder les autres occupants : déchets ménagers évacués régulièrement, logement aéré, "
            "aucun stockage de denrées ou de matières en décomposition sur les balcons, paliers ou dans les parties communes.",
        ]),
        ("Animaux domestiques", [
            "La détention d'animaux familiers est permise. Leur propriétaire veille à ce qu'ils ne causent ni dégât, ni aboiement ou "
            "bruit répété, ni odeur, ni trouble à la tranquillité ou à la sécurité des occupants.",
            "Les déjections sont ramassées immédiatement, à l'intérieur comme à l'extérieur, y compris sur les balcons, terrasses, cours "
            "et parties communes, et les surfaces souillées sont nettoyées de manière appropriée. Les chiens sont tenus en laisse dans les "
            "parties communes. La détention de chiens de première catégorie (chiens d'attaque) est interdite.",
        ]),
    ]
    if donnees.parties_communes:
        liste.append(("Parties communes et circulations", [
            "Les parties communes (entrée, escaliers, paliers, couloirs) sont utilisées conformément à leur destination. Elles sont "
            "laissées libres de tout objet : aucun dépôt de meubles, de chaussures, de sacs, de vélos ou de poussettes, sauf "
            "emplacement prévu à cet effet.",
            "Chacun laisse les parties communes dans l'état de propreté où il les a trouvées et signale toute dégradation au bailleur. "
            "Les portes d'entrée sont refermées après chaque passage.",
        ]))
    dechets = donnees.gestion_dechets or "selon les consignes de collecte et de tri de la commune"
    liste.append(("Gestion des déchets", [
        f"Les déchets ménagers sont triés et déposés dans les conteneurs prévus, {dechets}. Aucun sac ni encombrant n'est laissé "
        "dans les parties communes, sur les paliers ou sur la voie publique en dehors des jours de collecte.",
        "Les encombrants sont évacués par leur propriétaire en déchetterie ou par le service de collecte de la commune.",
    ]))
    liste.append(("Sécurité incendie", [
        "Les dégagements, escaliers et issues sont maintenus libres en permanence. Aucun produit inflammable, bouteille de gaz ou "
        "matériau combustible n'est entreposé dans les parties communes, les caves ou sur les balcons.",
        "Le détecteur de fumée du logement est maintenu en état de fonctionnement. Aucun barbecue à braise n'est allumé sur les "
        "balcons ou dans les parties communes.",
    ]))
    liste.append(("Prévention des nuisibles", [
        "Pour prévenir l'apparition de nuisibles (blattes, punaises de lit, puces, rongeurs…), chaque occupant entretient son logement, "
        "ne laisse ni nourriture ni déchets accessibles, et vérifie l'état des meubles, matelas ou textiles d'occasion avant de les "
        "introduire dans l'immeuble.",
        "Toute présence ou suspicion de nuisibles est signalée sans délai au bailleur, afin qu'un traitement soit organisé et que "
        "chacun puisse en suivre les consignes.",
    ]))
    if donnees.exterieurs:
        liste.append(("Balcons, terrasses, cour et jardin", [
            "Les espaces extérieurs sont maintenus propres et dégagés. Rien n'est jeté ni secoué depuis les fenêtres et balcons ; "
            "l'arrosage des plantes ne doit pas s'écouler chez les voisins. Le linge n'est étendu qu'aux endroits non visibles de la "
            "rue lorsque la commune le prévoit.",
        ]))
    if donnees.caves:
        liste.append(("Caves et celliers", [
            "Les caves sont fermées à clé et ne contiennent ni denrées périssables ni produits dangereux. Leur accès reste réservé aux occupants.",
        ]))
    if donnees.stationnement:
        liste.append(("Stationnement", [
            "Les véhicules ne stationnent qu'aux emplacements prévus, sans gêner les accès, les issues de secours ni les autres occupants.",
        ]))
    contact = f" ({donnees.contact})" if donnees.contact else ""
    liste.append(("Signalement des incidents", [
        f"Tout incident (fuite, infiltration, panne d'éclairage, porte ou serrure endommagée, présence de nuisibles, problème de "
        f"sécurité) est signalé sans délai au bailleur{contact}, par écrit lorsque c'est possible.",
        "Le bailleur n'accède à un logement qu'avec l'accord de son occupant ; les interventions nécessaires sont organisées avec lui.",
    ]))
    if donnees.consignes_particulieres:
        liste.append(("Consignes particulières à l'immeuble", [donnees.consignes_particulieres]))
    liste.append(("Modification", [
        "Toute modification du présent règlement est communiquée par écrit aux occupants. Elle ne peut restreindre les droits que le "
        "locataire tient de la loi ni lui imposer de charge financière nouvelle.",
    ]))
    return liste


def generer_reglement_interieur(donnees: DonneesReglement) -> bytes:
    tampon = BytesIO()
    document = SimpleDocTemplate(tampon, pagesize=A4, leftMargin=1.9 * cm, rightMargin=1.9 * cm, topMargin=1.6 * cm,
                                 bottomMargin=1.7 * cm, title="Règlement intérieur de l'immeuble", author=donnees.bailleur)
    styles = getSampleStyleSheet()
    titre = ParagraphStyle("RITitre", parent=styles["Title"], fontName="Times-Bold", alignment=TA_CENTER, fontSize=15, leading=18, spaceAfter=4)
    sous_titre = ParagraphStyle("RISous", parent=styles["BodyText"], fontName="Times-Italic", alignment=TA_CENTER, fontSize=9, leading=11, spaceAfter=10)
    rubrique = ParagraphStyle("RIRubrique", parent=styles["Heading2"], fontName="Times-Bold", fontSize=11, leading=14, spaceBefore=8, spaceAfter=3, keepWithNext=True)
    corps = ParagraphStyle("RICorps", parent=styles["BodyText"], fontName="Times-Roman", fontSize=9.8, leading=12.4, spaceAfter=4,
                           alignment=TA_JUSTIFY, allowWidows=0, allowOrphans=0)
    histoire: list = [
        Paragraph("RÈGLEMENT INTÉRIEUR DE L'IMMEUBLE", titre),
        Paragraph(escape(f"{donnees.adresse_immeuble} — établi par {donnees.bailleur}, le {donnees.date_document.strftime('%d/%m/%Y')}"), sous_titre),
    ]
    for numero, (intitule, paragraphes) in enumerate(articles(donnees), start=1):
        histoire.append(Paragraph(escape(f"Article {numero}. {intitule}"), rubrique))
        histoire += [Paragraph(escape(texte), corps) for texte in paragraphes]
    cellules = [Paragraph(escape(texte).replace("\n", "<br/>") + "<br/><font size=7.5>Signature précédée de la mention « Lu et approuvé »</font>", corps)
                for texte in (f"Le bailleur\n{donnees.bailleur}", "Le(s) locataire(s)\n")]
    signatures = Table([cellules], colWidths=[8.6 * cm, 8.6 * cm], rowHeights=[3.2 * cm])
    signatures.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), .4, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("PADDING", (0, 0), (-1, -1), 6)]))
    histoire += [Spacer(1, 8), KeepTogether([Paragraph("Fait à ................................, le ....................", corps), signatures])]
    document.build(histoire, canvasmaker=_Pages)
    return tampon.getvalue()
