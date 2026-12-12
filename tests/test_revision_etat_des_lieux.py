from datetime import date
from io import BytesIO
import unittest

import fitz
from PIL import Image

from metier.etat_des_lieux import DonneesEtatDesLieux, PhotoEtatDesLieux, Piece, generer_etat_des_lieux
from metier.revision_loyer import calculer_loyer_revise, derniere_date_anniversaire, restriction_revision, verifier_revision


class RevisionLegaleTests(unittest.TestCase):
    def test_demande_avant_echeance_et_apres_delai(self):
        bail = {"clause_revision_loyer": True, "start_date": date(2025, 6, 15), "property_type": "Appartement", "dpe": "D"}
        echeance = date(2026, 6, 15)
        self.assertTrue(verifier_revision(bail, echeance, date(2026, 6, 14))[0])
        self.assertEqual(verifier_revision(bail, echeance, date(2027, 6, 14))[0], [])
        self.assertTrue(verifier_revision(bail, echeance, date(2027, 6, 15))[0])
        self.assertTrue(verifier_revision(bail, date(2026, 6, 16), date(2026, 6, 16))[0])

    def test_renouvellement_et_zones_irl(self):
        self.assertIsNone(restriction_revision("F", "Métropole", date(2022, 8, 23)))
        self.assertIsNotNone(restriction_revision("F", "Corse", date(2022, 8, 24)))
        self.assertIsNone(restriction_revision("G", "Outre-mer", date(2024, 6, 30)))
        self.assertIsNotNone(restriction_revision("G", "Outre-mer", date(2024, 7, 1)))
        self.assertIsNone(restriction_revision("E", "Métropole", date(2026, 1, 1)))
        bail = {"clause_revision_loyer": True, "start_date": date(2022, 1, 1), "property_type": "Appartement", "dpe": "F",
                "date_dernier_renouvellement": date(2025, 1, 1), "zone_irl": "Métropole"}
        self.assertTrue(verifier_revision(bail, date(2026, 1, 1), date(2026, 2, 1))[0])

    def test_anniversaire_retour_annee_bissextile(self):
        reference = date(2024, 2, 29)
        self.assertEqual(derniere_date_anniversaire(reference, date(2027, 2, 28)), date(2027, 2, 28))
        self.assertEqual(derniere_date_anniversaire(reference, date(2028, 2, 28)), date(2027, 2, 28))
        self.assertEqual(derniere_date_anniversaire(reference, date(2028, 2, 29)), date(2028, 2, 29))

    def test_revision_successive_sur_le_loyer_hors_charges_actuel(self):
        premier, _ = calculer_loyer_revise(600, 145.17, 146.68)
        deuxieme, _ = calculer_loyer_revise(premier, 146.68, 148.37)
        self.assertEqual((premier, deuxieme), (606.24, 613.22))
        self.assertEqual(calculer_loyer_revise(600, 146.68, 148.37)[0], 606.91)


class EtatDesLieuxPhotoTests(unittest.TestCase):
    def test_observation_et_photo_datee_rattachees_a_une_piece(self):
        image = BytesIO()
        Image.new("RGB", (340, 220), color="gray").save(image, format="PNG")
        donnees = DonneesEtatDesLieux(
            sortie=False, date_etat=None, bailleur="Bailleur fictif", adresse_bailleur="1 rue Exemple",
            locataires=["Camille Exemple"], adresse_logement="2 rue Exemple", type_logement="Appartement",
            surface="30", pieces_principales="1", pieces=[Piece("Cuisine", "Cuisine", "Joint à contrôler")],
            mandataire="Agence Exemple, 3 rue Exemple", grille_vetuste="Grille convenue",
            photos=[PhotoEtatDesLieux("Cuisine", "Évier", date(2026, 12, 12), image.getvalue())],
        )
        with fitz.open(stream=generer_etat_des_lieux(donnees), filetype="pdf") as pdf:
            texte = " ".join(" ".join(page.get_text().split()) for page in pdf)
            self.assertTrue(any(page.get_images() for page in pdf))
        for attendu in ("Joint à contrôler", "Cuisine — Évier — prise de vue le 12/12/2026", "Grille convenue",
                        "Agence Exemple", "désordres sanitaires", "dix jours", "premier mois"):
            self.assertIn(attendu, texte)
