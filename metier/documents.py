"""Classement local des documents locatifs par locataire."""
from __future__ import annotations

import re
from hashlib import sha256
from pathlib import Path


RACINE_DOCUMENTS = Path(__file__).resolve().parents[1] / "data" / "documents" / "locataires"
RACINE_RELEVES_BANCAIRES = Path(__file__).resolve().parents[1] / "data" / "releves_bancaires"


def _nom_securise(value: str) -> str:
    nettoye = re.sub(r"[^a-zA-Z0-9._-]", "_", value.strip())
    return nettoye.strip("._") or "document"


def sauvegarder_document_locatif(locataire_id: int, prenom: str, nom: str, categorie: str,
                                 nom_fichier: str, contenu: bytes) -> Path:
    """Enregistre un document sous le dossier stable d'un locataire et renvoie son chemin."""
    dossier_locataire = f"{locataire_id:04d}_{_nom_securise(nom)}_{_nom_securise(prenom)}"
    dossier = RACINE_DOCUMENTS / dossier_locataire / _nom_securise(categorie)
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = dossier / _nom_securise(nom_fichier)
    chemin.write_bytes(contenu)
    return chemin


def sauvegarder_releve_bancaire(nom_fichier: str, contenu: bytes, annee: int, mois: int) -> Path:
    """Conserve une copie dédupliquée d'un relevé dans son dossier année/mois."""
    dossier = RACINE_RELEVES_BANCAIRES / f"{annee:04d}" / f"{mois:02d}"
    dossier.mkdir(parents=True, exist_ok=True)
    empreinte = sha256(contenu).hexdigest()[:12]
    chemin = dossier / f"{empreinte}_{_nom_securise(nom_fichier)}"
    chemin.write_bytes(contenu)
    return chemin


RACINE_PROJET = Path(__file__).resolve().parents[1]
RACINE_DOCUMENTS_BIENS = RACINE_PROJET / "data" / "documents" / "biens"
RACINES_AUTORISEES = (RACINE_PROJET / "data" / "documents", RACINE_PROJET / "data" / "diagnostics")


def _dossier_document_bien(bien_id: int | None, nom_bien: str, categorie: str) -> Path:
    dossier_bien = f"{bien_id:04d}_{_nom_securise(nom_bien)}" if bien_id is not None else "communs"
    return RACINE_DOCUMENTS_BIENS / dossier_bien / _nom_securise(categorie)


def sauvegarder_document_bien(bien_id: int | None, nom_bien: str, categorie: str, nom_fichier: str,
                              contenu: bytes, prefixe: str = "") -> Path:
    """Enregistre un document de logement (ou commun à tous les logements) et renvoie son chemin."""
    dossier = _dossier_document_bien(bien_id, nom_bien, categorie)
    dossier.mkdir(parents=True, exist_ok=True)
    empreinte = sha256(contenu).hexdigest()[:8]
    chemin = dossier / f"{prefixe + '_' if prefixe else ''}{empreinte}_{_nom_securise(nom_fichier)}"
    chemin.write_bytes(contenu)
    return chemin


def chemin_relatif(chemin: Path) -> str:
    return str(chemin.relative_to(RACINE_PROJET)).replace("\\", "/")


def chemin_document(relatif: str | None) -> Path | None:
    """Chemin absolu d'un document enregistré, seulement s'il reste dans les dossiers de données."""
    if not relatif:
        return None
    # Les chemins enregistrés lorsque l'application tournait sous Windows contiennent des « \ ».
    chemin = (RACINE_PROJET / str(relatif).replace("\\", "/")).resolve()
    if any(racine.resolve() in chemin.parents for racine in RACINES_AUTORISEES) and chemin.is_file():
        return chemin
    return None


def deplacer_document_bien(relatif: str | None, bien_id: int | None, nom_bien: str, categorie: str) -> str | None:
    """Range le fichier dans le dossier d'un autre logement ou d'une autre catégorie et renvoie son nouveau chemin relatif.

    Le nom du fichier est conservé. Si le fichier est introuvable, le chemin d'origine est renvoyé inchangé."""
    source = chemin_document(relatif)
    if source is None:
        return relatif
    destination = _dossier_document_bien(bien_id, nom_bien, categorie) / source.name
    if destination.resolve() != source:
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists() and destination.read_bytes() != source.read_bytes():
            destination = destination.with_name(f"{sha256(source.read_bytes()).hexdigest()[:8]}_{source.name}")
        if destination.exists():
            source.unlink()
        else:
            source.replace(destination)
    return chemin_relatif(destination)


def lire_document(relatif: str | None) -> bytes | None:
    chemin = chemin_document(relatif)
    return chemin.read_bytes() if chemin else None


def effacer_document(relatif: str | None) -> None:
    chemin = chemin_document(relatif)
    if chemin:
        chemin.unlink(missing_ok=True)


def assembler_pdf(principal: bytes, annexes: list[tuple[str, Path]]) -> tuple[bytes, list[str]]:
    """Ajoute à la suite d'un PDF les annexes PDF ou images. Renvoie le PDF et les annexes ignorées."""
    import fitz

    dossier = fitz.open(stream=principal, filetype="pdf")
    ignorees = []
    for titre, chemin in annexes:
        try:
            if chemin.suffix.lower() == ".pdf":
                annexe = fitz.open(chemin)
            else:
                image = fitz.open(chemin)
                annexe = fitz.open("pdf", image.convert_to_pdf())
            dossier.insert_pdf(annexe)
        except Exception:  # fichier illisible ou format non pris en charge
            ignorees.append(titre)
    return dossier.tobytes(garbage=3, deflate=True), ignorees
