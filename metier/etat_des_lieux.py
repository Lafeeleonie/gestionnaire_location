"""État des lieux d'entrée ou de sortie à imprimer (décret n° 2016-382 du 30 mars 2016)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from io import BytesIO
from xml.sax.saxutils import escape

from PIL import Image as ImagePIL, ImageOps
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.pdfgen import canvas
from reportlab.platypus import CondPageBreak, Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ELEMENTS_COMMUNS = ["Sol", "Murs", "Plafond", "Plinthes", "Porte / poignée / serrure", "Fenêtres / vitres / volets",
                    "Menuiseries", "Électricité / prises / interrupteurs / éclairage", "Chauffage / radiateurs"]

TYPES_PIECES = {
    "Entrée / dégagement": ["Sol", "Murs", "Plafond", "Plinthes", "Porte d'entrée / serrure / judas", "Sonnette / interphone",
                            "Électricité / prises / interrupteurs / éclairage", "Placards / rangements"],
    "Séjour": ELEMENTS_COMMUNS + ["Placards / rangements"],
    "Chambre": ELEMENTS_COMMUNS + ["Placards / rangements"],
    "Cuisine": ELEMENTS_COMMUNS + ["Plaques de cuisson", "Four / hotte", "Évier / robinetterie", "Meubles / plan de travail",
                                   "Crédence / faïence", "Ventilation / VMC"],
    "Séjour / cuisine": ELEMENTS_COMMUNS + ["Placards / rangements", "Plaques de cuisson", "Four / hotte", "Évier / robinetterie",
                                            "Meubles / plan de travail", "Crédence / faïence", "Ventilation / VMC"],
    "Salle d'eau / salle de bains": ["Sol", "Murs / faïence", "Plafond", "Porte / poignée", "Fenêtre / vitre",
                                     "Électricité / prises / éclairage", "Chauffage / sèche-serviettes", "Douche / baignoire / paroi",
                                     "Lavabo / meuble vasque", "Robinetterie", "Joints silicone", "Ventilation / VMC", "Miroir / accessoires"],
    "WC": ["Sol", "Murs", "Plafond", "Porte / poignée", "Cuvette / abattant / chasse d'eau", "Lave-mains / robinetterie",
           "Électricité / éclairage", "Ventilation"],
    "Annexe (cave, balcon, garage…)": ["Sol", "Murs", "Plafond", "Porte / accès / serrure", "Éclairage", "Équipements"],
    "Équipements généraux": ["Détecteur de fumée (présence et test)", "Tableau électrique / disjoncteur", "Chauffe-eau / ballon",
                             "Chaudière (si présente)", "Ventilation générale / VMC", "Boîte aux lettres", "Interphone / digicode"],
}

ETATS = ["Mauvais", "Moyen", "Bon", "Très bon"]


@dataclass
class ElementEtat:
    """Élément examiné dans une pièce : cotation (une valeur d'ETATS ou vide = à remplir à la main) et commentaire."""
    nom: str
    etat: str = ""
    commentaire: str = ""


@dataclass
class Piece:
    nom: str
    type_piece: str
    observations: str = ""
    elements: list[ElementEtat] | None = None  # None : liste type de la pièce, à remplir à la main

    def elements_examines(self) -> list[ElementEtat]:
        if self.elements is not None:
            return self.elements
        return [ElementEtat(nom) for nom in elements_par_defaut(self.type_piece)]


@dataclass(frozen=True)
class PhotoEtatDesLieux:
    piece: str
    element: str
    date_prise: date
    contenu: bytes


@dataclass
class DonneesEtatDesLieux:
    sortie: bool
    date_etat: date | None
    bailleur: str
    adresse_bailleur: str
    locataires: list[str]
    adresse_logement: str
    type_logement: str
    surface: str
    pieces_principales: str
    pieces: list[Piece]
    compteurs: list[str] = field(default_factory=lambda: ["Électricité (n° PDL)", "Eau froide"])
    cles: list[tuple[str, str]] = field(default_factory=list)
    date_entree: date | None = None
    observations: str = ""
    mandataire: str = ""
    grille_vetuste: str = ""
    photos: list[PhotoEtatDesLieux] = field(default_factory=list)


def elements_par_defaut(type_piece: str) -> list[str]:
    return TYPES_PIECES.get(type_piece, ELEMENTS_COMMUNS) + ["Propreté et désordres sanitaires"]


def piece_vers_dict(piece: Piece) -> dict:
    """Forme enregistrable (JSON) d'une pièce remplie."""
    return {"nom": piece.nom, "type": piece.type_piece, "observations": piece.observations,
            "elements": [{"nom": e.nom, "etat": e.etat, "commentaire": e.commentaire} for e in piece.elements_examines()]}


def piece_depuis_dict(donnees: dict) -> Piece:
    return Piece(str(donnees.get("nom") or ""), str(donnees.get("type") or ""), str(donnees.get("observations") or ""),
                 [ElementEtat(str(e.get("nom") or ""), e.get("etat") if e.get("etat") in ETATS else "", str(e.get("commentaire") or ""))
                  for e in donnees.get("elements") or [] if str(e.get("nom") or "").strip()])


def pieces_par_defaut(nombre_pieces: float | None, annexes: str = "") -> list[Piece]:
    """Pièces proposées : séjour/cuisine, chambres, salle d'eau, annexes, équipements."""
    pieces = [Piece("Entrée", "Entrée / dégagement"), Piece("Séjour / cuisine", "Séjour / cuisine")]
    chambres = max(int(nombre_pieces or 1) - 1, 0)
    pieces += [Piece(f"Chambre {numero}" if chambres > 1 else "Chambre", "Chambre") for numero in range(1, chambres + 1)]
    pieces += [Piece("Salle d'eau", "Salle d'eau / salle de bains"), Piece("WC", "WC")]
    for annexe in [partie.strip() for partie in (annexes or "").replace(";", ",").split(",") if partie.strip()]:
        pieces.append(Piece(annexe[:40].capitalize(), "Annexe (cave, balcon, garage…)"))
    pieces.append(Piece("Équipements généraux", "Équipements généraux"))
    return pieces


def compteurs_par_defaut(chauffage: str = "", eau_chaude: str = "") -> list[str]:
    compteurs = ["Électricité (n° PDL)", "Eau froide"]
    if "collecti" in (eau_chaude or "").lower():
        compteurs.append("Eau chaude")
    if "gaz" in f"{chauffage} {eau_chaude}".lower():
        compteurs.append("Gaz (n° PCE)")
    return compteurs


class _PageNumerotee(canvas.Canvas):
    """Numérotation « page X / Y » et emplacement des paraphes sur chaque page."""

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
            self.setFont("Helvetica", 7.5)
            self.drawString(1.5 * cm, 1.0 * cm, "État des lieux — Décret n° 2016-382 du 30 mars 2016")
            self.drawCentredString(A4[0] / 2, 1.0 * cm, f"Page {self._pageNumber} / {total}")
            self.drawRightString(A4[0] - 1.5 * cm, 1.0 * cm, "Paraphes : ............ / ............")
            super().showPage()
        super().save()


def _p(texte: str, style) -> Paragraph:
    return Paragraph(escape(texte).replace("\n", "<br/>"), style)


def generer_etat_des_lieux(donnees: DonneesEtatDesLieux) -> bytes:
    buffer = BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=1.5 * cm, rightMargin=1.5 * cm, topMargin=1.4 * cm,
                                 bottomMargin=1.6 * cm, title="État des lieux de " + ("sortie" if donnees.sortie else "entrée"))
    styles = getSampleStyleSheet()
    titre = ParagraphStyle("EdlTitre", parent=styles["Title"], fontName="Helvetica-Bold", fontSize=15, leading=18, alignment=TA_CENTER, spaceAfter=2)
    sous_titre = ParagraphStyle("EdlSous", parent=styles["BodyText"], fontName="Helvetica", fontSize=8.5, alignment=TA_CENTER, spaceAfter=8)
    section = ParagraphStyle("EdlSection", parent=styles["Heading3"], fontName="Helvetica-Bold", fontSize=10.5, spaceBefore=8, spaceAfter=4, keepWithNext=True)
    texte = ParagraphStyle("EdlTexte", parent=styles["BodyText"], fontName="Helvetica", fontSize=8.6, leading=10.8)
    petit = ParagraphStyle("EdlPetit", parent=texte, fontSize=7.6, leading=9.4)
    cellule = ParagraphStyle("EdlCellule", parent=texte, fontSize=8.2, leading=9.6)
    grille = [("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#9A9A9A")), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
              ("FONTNAME", (0, 0), (-1, -1), "Helvetica"), ("FONTSIZE", (0, 0), (-1, -1), 8.2), ("PADDING", (0, 0), (-1, -1), 3)]
    entete = [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#5F6B73")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
              ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold")]
    largeur = A4[0] - 3 * cm

    date_texte = donnees.date_etat.strftime("%d/%m/%Y") if donnees.date_etat else "...... / ...... / ............"
    histoire = [
        Paragraph("ÉTAT DES LIEUX", titre),
        Paragraph("Établi contradictoirement entre les parties — annexé au contrat de location dont il ne peut être dissocié", sous_titre),
    ]
    type_table = Table([[f"[{'X' if not donnees.sortie else ' '}]  ENTRÉE", f"[{'X' if donnees.sortie else ' '}]  SORTIE", f"Date : {date_texte}",
                         "Heure : ..... h ....."]], colWidths=[largeur * 0.2, largeur * 0.2, largeur * 0.35, largeur * 0.25])
    type_table.setStyle(TableStyle(grille + [("FONTNAME", (0, 0), (1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 9.5)]))
    histoire.append(type_table)
    if donnees.sortie:
        entree = donnees.date_entree.strftime("%d/%m/%Y") if donnees.date_entree else "...... / ...... / ............"
        histoire.append(Spacer(1, 4))
        histoire.append(_p(f"Date de l'état des lieux d'entrée : {entree}", texte))

    histoire.append(Paragraph("Les parties", section))
    locataires = "\n".join(donnees.locataires) or "...................................................."
    nouvelle_adresse = ("\n\nNouvelle adresse du locataire :\n....................................................\n...................................................."
                        if donnees.sortie else "")
    parties = Table([
        [_p("Bailleur", cellule), _p("Locataire(s)", cellule)],
        [_p(f"{donnees.bailleur}\n{donnees.adresse_bailleur}".strip(), cellule), _p(locataires + nouvelle_adresse, cellule)],
    ], colWidths=[largeur / 2, largeur / 2])
    parties.setStyle(TableStyle(grille + entete + [("VALIGN", (0, 1), (-1, -1), "TOP")]))
    histoire.append(parties)
    if donnees.mandataire:
        histoire.append(_p(f"Mandataire chargé de l'état des lieux (nom et adresse) : {donnees.mandataire}", texte))

    histoire.append(Paragraph("Le logement", section))
    logement = Table([
        ["Adresse", _p(donnees.adresse_logement, cellule)],
        ["Type", _p(" — ".join(part for part in (donnees.type_logement, f"{donnees.surface} m² environ" if donnees.surface else "",
                                                  f"{donnees.pieces_principales} pièce(s) principale(s)" if donnees.pieces_principales else "") if part), cellule)],
    ], colWidths=[largeur * 0.18, largeur * 0.82])
    logement.setStyle(TableStyle(grille + [("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#EEF0F1")), ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold")]))
    histoire.append(logement)

    if donnees.compteurs:
        histoire.append(Paragraph("Relevé des compteurs individuels", section))
        lignes_compteurs = [["Compteur", "N° / emplacement", "Index (jour / HP)", "Index (nuit / HC)"]]
        lignes_compteurs += [[nom, "", "", ""] for nom in donnees.compteurs]
        compteurs = Table(lignes_compteurs, colWidths=[largeur * 0.28, largeur * 0.32, largeur * 0.2, largeur * 0.2], rowHeights=[None] + [0.75 * cm] * len(donnees.compteurs))
        compteurs.setStyle(TableStyle(grille + entete))
        histoire.append(compteurs)

    histoire.append(Paragraph("Clés et moyens d'accès", section))
    lignes_cles = [["Désignation", "Nombre remis" if not donnees.sortie else "Nombre restitué", "Observations"]]
    cles = donnees.cles or [("Logement", ""), ("Boîte aux lettres", ""), ("Badge / bip / digicode", ""), ("Cave / garage / local", ""), ("Autres", "")]
    lignes_cles += [[nom, nombre, ""] for nom, nombre in cles]
    tableau_cles = Table(lignes_cles, colWidths=[largeur * 0.4, largeur * 0.2, largeur * 0.4], rowHeights=[None] + [0.65 * cm] * len(cles))
    tableau_cles.setStyle(TableStyle(grille + entete + [("ALIGN", (1, 1), (1, -1), "CENTER")]))
    histoire.append(tableau_cles)

    histoire.append(Spacer(1, 6))
    histoire.append(_p("Cotation : Très bon = neuf ou quasi neuf ; Bon = usure normale, propre ; Moyen = usure marquée, "
                       "petits défauts ; Mauvais = dégradé, hors d'usage ou à remplacer. Indiquez en commentaire "
                       "la nature, l'emplacement et l'étendue de tout défaut (taches, trous, rayures, fonctionnement…).", petit))

    largeurs = [largeur * 0.27] + [largeur * 0.085] * 4 + [largeur * 0.39]
    for piece in donnees.pieces:
        elements = piece.elements_examines()
        lignes = [[piece.nom] + ETATS + ["Commentaires"]]
        lignes += [[_p(element.nom, cellule)] + ["X" if element.etat == etat else "" for etat in ETATS] + [_p(element.commentaire, cellule)]
                   for element in elements]
        # Ligne vide à remplir à la main si l'élément n'est pas coté ; hauteur libre dès qu'un commentaire est saisi.
        hauteurs = [None] + [None if element.commentaire else 0.72 * cm for element in elements]
        tableau = Table(lignes, colWidths=largeurs, rowHeights=hauteurs, repeatRows=1)
        tableau.setStyle(TableStyle(grille + entete + [
            ("ALIGN", (1, 0), (4, -1), "CENTER"), ("FONTSIZE", (1, 0), (4, 0), 7.2), ("FONTNAME", (1, 1), (4, -1), "Helvetica-Bold"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F6F7F8")]),
        ]))
        commentaire = Table([[_p(f"Commentaire global sur la pièce :\n{piece.observations}", petit)]],
                            colWidths=[largeur], rowHeights=[None if piece.observations else 1.6 * cm])
        commentaire.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.4, colors.HexColor("#9A9A9A")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        histoire += [CondPageBreak(6 * cm), Spacer(1, 8), tableau, commentaire]

    histoire.append(Paragraph("Observations complémentaires", section))
    observations = Table([[_p(donnees.observations, texte)]], colWidths=[largeur], rowHeights=[None if donnees.observations else 3 * cm])
    observations.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.4, colors.HexColor("#9A9A9A"))]))
    histoire += [observations, Spacer(1, 4), _p("Photographies jointes sur papier : nombre de pages : ........", texte)]
    if donnees.grille_vetuste:
        histoire.append(_p(f"Grille de vétusté convenue au bail : {donnees.grille_vetuste}", texte))

    if donnees.photos:
        histoire.append(Paragraph("Photographies intégrées", section))
        for numero, photo in enumerate(donnees.photos, 1):
            try:
                normalisee = BytesIO()
                with ImagePIL.open(BytesIO(photo.contenu)) as originale:
                    pixels = ImageOps.exif_transpose(originale).convert("RGB")
                    pixels.thumbnail((1800, 1800))
                    pixels.save(normalisee, format="JPEG")
                normalisee.seek(0)
                visuel = Image(normalisee)
                echelle = min(largeur / visuel.imageWidth, 10 * cm / visuel.imageHeight, 1.0)
            except (OSError, ValueError, ImagePIL.DecompressionBombError, ZeroDivisionError) as exc:
                raise ValueError(f"La photo {numero} ne peut pas être intégrée.") from exc
            visuel.drawWidth = visuel.imageWidth * echelle
            visuel.drawHeight = visuel.imageHeight * echelle
            legende = f"Photo {numero} — {photo.piece} — {photo.element} — prise de vue le {photo.date_prise:%d/%m/%Y}"
            histoire.append(KeepTogether([_p(legende, texte), Spacer(1, 4), visuel, Spacer(1, 8)]))

    mentions = []
    if donnees.sortie:
        mentions.append("L'état des lieux de sortie est comparé à l'état des lieux d'entrée. Les dégradations imputables au locataire, "
                        "au-delà de l'usure normale et de la vétusté, peuvent être retenues sur le dépôt de garantie sur justificatifs "
                        "(devis, factures). Le dépôt est restitué dans un délai d'un mois si l'état des lieux de sortie est conforme "
                        "à celui d'entrée, de deux mois dans le cas contraire, à compter de la remise des clés.")
        mentions.append("L'usure résultant du temps et de l'usage normal relève de la vétusté. Elle ne justifie pas une retenue.")
    else:
        mentions.append("Le locataire peut demander au bailleur de compléter le présent état des lieux dans un délai de dix jours à "
                        "compter de son établissement pour tout élément concernant l'état du logement, et durant le premier mois "
                        "de la période de chauffe pour l'état des éléments de chauffage (article 3-2 de la loi n° 89-462 du 6 juillet 1989).")
    mentions.append("Le présent état des lieux, établi contradictoirement et amiablement par les parties qui le reconnaissent exact, "
                    "fait partie intégrante du contrat de location. Il est établi en autant d'exemplaires que de parties, "
                    "chacune en conservant un.")
    signatures = Table([
        [_p("Le bailleur ou son mandataire\nMention « certifié exact », date et signature", cellule),
         _p("Le(s) locataire(s)\nMention « certifié exact », date et signature", cellule)],
        [_p(donnees.bailleur, cellule), _p("\n".join(donnees.locataires), cellule)],
    ], colWidths=[largeur / 2, largeur / 2], rowHeights=[None, 3.2 * cm])
    signatures.setStyle(TableStyle(grille + entete + [("VALIGN", (0, 1), (-1, -1), "TOP")]))
    histoire.append(KeepTogether([Paragraph("Mentions et signatures", section)] + [_p(mention, petit) for mention in mentions]
                                 + [Spacer(1, 6), signatures]))
    document.build(histoire, canvasmaker=_PageNumerotee)
    return buffer.getvalue()
