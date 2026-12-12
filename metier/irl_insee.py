"""Récupération des indices IRL publiés par l'INSEE (API publique SDMX de la BDM)."""
from __future__ import annotations

from datetime import date
from urllib.request import Request, urlopen
from xml.etree import ElementTree

SERIES_IRL = {
    "Métropole": "001515333",
    "Corse": "010760507",
    "Outre-mer": "010760509",
}
URL_SERIE = "https://bdm.insee.fr/series/sdmx/data/SERIES_BDM/{idbank}?lastNObservations={nombre}"


def lire_observations(xml: bytes | str) -> list[dict]:
    """Extrait (annee, trimestre, valeur, date_publication) d'une réponse SDMX de l'INSEE."""
    racine = ElementTree.fromstring(xml)
    indices = []
    for element in racine.iter():
        if not element.tag.endswith("Obs"):
            continue
        periode = element.attrib.get("TIME_PERIOD", "")
        valeur = element.attrib.get("OBS_VALUE")
        if "-Q" not in periode or not valeur:
            continue
        annee, trimestre = periode.split("-Q")
        publication = element.attrib.get("DATE_JO")
        indices.append({
            "annee": int(annee), "trimestre": int(trimestre), "valeur": round(float(valeur), 2),
            "date_publication": date.fromisoformat(publication[:10]) if publication else None,
        })
    return indices


def telecharger_indices(zone: str, nombre: int = 12, timeout: float = 15) -> list[dict]:
    """Derniers indices IRL d'une zone. Lève une exception si l'INSEE ne répond pas."""
    url = URL_SERIE.format(idbank=SERIES_IRL[zone], nombre=int(nombre))
    requete = Request(url, headers={"User-Agent": "gestion-location", "Accept": "application/xml"})
    with urlopen(requete, timeout=timeout) as reponse:  # noqa: S310 - URL fixe de l'INSEE
        return lire_observations(reponse.read())
