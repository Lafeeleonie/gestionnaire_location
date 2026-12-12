"""État des lieux rempli dans l'application : cotation par élément, compteurs facultatifs, enregistrement JSON."""
import json
import unittest
from datetime import date

import fitz

from metier.etat_des_lieux import (ETATS, DonneesEtatDesLieux, ElementEtat, Piece, elements_par_defaut, generer_etat_des_lieux,
                                   piece_depuis_dict, piece_vers_dict)


def donnees(pieces, compteurs=None, sortie=False):
    return DonneesEtatDesLieux(sortie=sortie, date_etat=date(2026, 12, 12), bailleur="SCI Essai", adresse_bailleur="1 place du Test, 66000 Perpignan",
                               locataires=["Camille Essai"], adresse_logement="4 rue de l'Essai, 66000 Perpignan", type_logement="Appartement",
                               surface="44", pieces_principales="3", pieces=pieces,
                               compteurs=["Électricité (n° PDL)"] if compteurs is None else compteurs, cles=[("Logement", "2")])


def texte(pdf: bytes) -> str:
    with fitz.open(stream=pdf, filetype="pdf") as document:
        return " ".join(page.get_text() for page in document)


class SaisieEtatDesLieuxTests(unittest.TestCase):
    def test_piece_sans_saisie_garde_la_liste_type_a_remplir_a_la_main(self):
        piece = Piece("Chambre", "Chambre")
        self.assertEqual([e.nom for e in piece.elements_examines()], elements_par_defaut("Chambre"))
        self.assertTrue(all(e.etat == "" for e in piece.elements_examines()))

    def test_cotation_et_commentaire_imprimes(self):
        piece = Piece("Salle d'eau", "Salle d'eau / salle de bains", "Joints refaits en 2026",
                      [ElementEtat("Sol", "Bon"), ElementEtat("Douche / baignoire / paroi", "Moyen", "Calcaire sur la paroi"),
                       ElementEtat("Sèche-serviettes", "")])
        contenu = texte(generer_etat_des_lieux(donnees([piece])))
        self.assertIn("Calcaire sur la paroi", contenu)
        self.assertIn("Sèche-serviettes", contenu)
        self.assertIn("Joints refaits en 2026", contenu)
        self.assertEqual(contenu.count("\nX\n"), 2)  # une croix par élément coté, aucune pour l'élément laissé vide

    def test_compteurs_facultatifs(self):
        piece = Piece("Séjour", "Séjour")
        self.assertNotIn("Relevé des compteurs", texte(generer_etat_des_lieux(donnees([piece], compteurs=[]))))
        self.assertIn("Relevé des compteurs", texte(generer_etat_des_lieux(donnees([piece]))))

    def test_enregistrement_json_aller_retour(self):
        piece = Piece("Cuisine", "Cuisine", "RAS", [ElementEtat("Évier / robinetterie", "Très bon", "Neuf"), ElementEtat("Hotte ajoutée", "Bon")])
        relue = piece_depuis_dict(json.loads(json.dumps(piece_vers_dict(piece), ensure_ascii=False)))
        self.assertEqual(relue, piece)

    def test_cotation_inconnue_ignoree_a_la_relecture(self):
        relue = piece_depuis_dict({"nom": "WC", "type": "WC", "elements": [{"nom": "Sol", "etat": "Excellent"}, {"nom": " "}]})
        self.assertEqual(relue.elements, [ElementEtat("Sol", "", "")])
        self.assertNotIn("Excellent", ETATS)

    def test_piece_longue_sur_plusieurs_pages(self):
        elements = [ElementEtat(f"Élément {i}", "Bon", "Commentaire détaillé " * 8) for i in range(40)]
        pdf = generer_etat_des_lieux(donnees([Piece("Séjour", "Séjour", "", elements)]))
        with fitz.open(stream=pdf, filetype="pdf") as document:
            self.assertGreater(document.page_count, 2)
            self.assertIn("Séjour", document[document.page_count - 2].get_text())  # en-tête répété


if __name__ == "__main__":
    unittest.main()
