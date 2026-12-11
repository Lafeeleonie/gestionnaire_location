from datetime import date
import unittest

import pandas as pd

from metier.alertes import alertes_caf, alertes_depots, alertes_fins_de_bail, alertes_impayes, alertes_revisions
from metier.authentification import LimiteurTentatives
from metier.database import calculer_echeance
from metier.quittances import montants_quittance
from metier.rapprochement import identifiant_transaction, lire_operations_positives
from metier.revision_loyer import derniere_date_anniversaire, periode_suivante


class EcheanceTests(unittest.TestCase):
    def test_mois_courant_complet(self):
        self.assertEqual(calculer_echeance(date(2026, 3, 1), date(2025, 1, 1), None, 500, 50), (550.0, 500.0, 50.0))

    def test_premier_mois_reprend_la_premiere_echeance_ventilee(self):
        total, loyer, charges = calculer_echeance(date(2026, 1, 1), date(2026, 1, 16), None, 500, 50, 275)
        self.assertEqual(total, 275.0)
        self.assertEqual(loyer + charges, 275.0)
        self.assertAlmostEqual(loyer, 250.0)

    def test_dernier_mois_au_prorata(self):
        total, _, _ = calculer_echeance(date(2026, 4, 1), date(2025, 1, 1), date(2026, 4, 15), 600, 0)
        self.assertEqual(total, 300.0)

    def test_fin_le_dernier_jour_du_mois_reste_complet(self):
        self.assertEqual(calculer_echeance(date(2026, 4, 1), date(2025, 1, 1), date(2026, 4, 30), 600, 0)[0], 600.0)

    def test_entree_et_sortie_le_meme_mois(self):
        self.assertEqual(calculer_echeance(date(2026, 4, 1), date(2026, 4, 1), date(2026, 4, 15), 600, 0)[0], 300.0)


class RevisionTests(unittest.TestCase):
    def test_derniere_date_anniversaire(self):
        self.assertEqual(derniere_date_anniversaire(date(2023, 7, 1), date(2026, 6, 30)), date(2025, 7, 1))
        self.assertEqual(derniere_date_anniversaire(date(2023, 7, 1), date(2026, 7, 1)), date(2026, 7, 1))
        self.assertEqual(derniere_date_anniversaire(date(2026, 7, 1), date(2026, 8, 1)), date(2026, 7, 1))

    def test_periode_suivante(self):
        self.assertEqual(periode_suivante("T2 2025"), "T2 2026")
        self.assertIsNone(periode_suivante(None))
        self.assertIsNone(periode_suivante("à compléter"))

    def test_alerte_revision_possible_puis_traitee(self):
        baux = pd.DataFrame([{"id": 1, "label": "T2 — Martin", "clause_revision_loyer": True,
                              "date_revision_loyer": date(2024, 7, 1), "start_date": date(2024, 7, 1)}])
        sans = pd.DataFrame(columns=["bail_id", "date_revision", "statut"])
        self.assertEqual(len(alertes_revisions(baux, sans, date(2026, 8, 1))), 1)
        faite = pd.DataFrame([{"bail_id": 1, "date_revision": date(2026, 7, 1), "statut": "Appliquée"}])
        self.assertEqual(alertes_revisions(baux, faite, date(2026, 8, 1)), [])

    def test_pas_de_revision_la_premiere_annee(self):
        baux = pd.DataFrame([{"id": 1, "label": "T2", "clause_revision_loyer": True,
                              "date_revision_loyer": date(2026, 7, 1), "start_date": date(2026, 7, 1)}])
        self.assertEqual(alertes_revisions(baux, pd.DataFrame(), date(2026, 12, 1)), [])


class AlertesTests(unittest.TestCase):
    def test_impayes_des_baux_actifs_seulement(self):
        comptes = pd.DataFrame([
            {"active": True, "amount_to_receive": 120.5, "property_name": "T2", "first_name": "M.", "last_name": "Martin"},
            {"active": False, "amount_to_receive": 80, "property_name": "T3", "first_name": "A", "last_name": "B"},
        ])
        alertes = alertes_impayes(comptes)
        self.assertEqual(len(alertes), 1)
        self.assertIn("120,50 €", alertes[0].message)
        self.assertIn("M. Martin", alertes[0].message)

    def test_caf_signalee_apres_le_10(self):
        allocations = pd.DataFrame([{"first_name": "Jean", "last_name": "Martin", "caf_planned": 200, "caf_paid": 0}])
        self.assertEqual(alertes_caf(allocations, date(2026, 11, 1), date(2026, 12, 5)), [])
        self.assertEqual(len(alertes_caf(allocations, date(2026, 11, 1), date(2026, 12, 11))), 1)

    def test_depot_en_retard(self):
        depots = pd.DataFrame([{"label": "T2", "end_date": date(2026, 9, 30), "deposit": 500}])
        self.assertEqual(alertes_depots(depots, date(2026, 10, 15))[0].niveau, "info")
        self.assertEqual(alertes_depots(depots, date(2026, 11, 15))[0].niveau, "avertissement")
        self.assertEqual(alertes_depots(depots, date(2026, 12, 15))[0].niveau, "erreur")

    def test_fin_de_bail_proche_ou_depassee(self):
        baux = pd.DataFrame([{"label": "A", "end_date": date(2027, 1, 15)}, {"label": "B", "end_date": date(2026, 11, 1)},
                             {"label": "C", "end_date": None}])
        niveaux = [alerte.niveau for alerte in alertes_fins_de_bail(baux, date(2026, 12, 11))]
        self.assertEqual(niveaux, ["info", "avertissement"])


class SecuriteTests(unittest.TestCase):
    def test_limiteur_bloque_apres_cinq_echecs(self):
        limiteur = LimiteurTentatives(maximum=5, fenetre_secondes=900)
        for seconde in range(5):
            self.assertEqual(limiteur.attente_restante("1.2.3.4", 1000 + seconde), 0)
            limiteur.echec("1.2.3.4", 1000 + seconde)
        self.assertGreater(limiteur.attente_restante("1.2.3.4", 1010), 0)
        self.assertEqual(limiteur.attente_restante("5.6.7.8", 1010), 0)
        self.assertEqual(limiteur.attente_restante("1.2.3.4", 1000 + 901), 0)

    def test_reussite_remet_a_zero(self):
        limiteur = LimiteurTentatives(maximum=2, fenetre_secondes=900)
        limiteur.echec("a", 1)
        limiteur.reussite("a")
        limiteur.echec("a", 2)
        self.assertEqual(limiteur.attente_restante("a", 3), 0)


class ReleveTests(unittest.TestCase):
    def test_operations_identiques_d_un_meme_releve_distinguees(self):
        raw = pd.DataFrame({"Date": ["05/12/2026", "05/12/2026", "06/12/2026"],
                            "Libellé": ["VIR MARTIN", "VIR MARTIN", "VIR DURAND"],
                            "Montant": ["300,00", "300,00", "450,00"]})
        operations = lire_operations_positives(raw, "Date", "Libellé", "Montant")
        identifiants = [identifiant_transaction(row) for _, row in operations.iterrows()]
        self.assertEqual(len(set(identifiants)), 3)
        self.assertEqual(identifiants[0], "csv-2026-12-05-300.00-vir martin")


class QuittanceTests(unittest.TestCase):
    def test_montants_de_l_echeance_priment(self):
        lease = pd.Series({"monthly_rent": 520, "monthly_charges": 30, "due_amount": 530, "due_rent": 500, "due_charges": 30})
        self.assertEqual(montants_quittance(lease), (500.0, 30.0))

    def test_repli_sans_ventilation(self):
        lease = pd.Series({"monthly_rent": 520, "monthly_charges": 30, "due_amount": 530, "due_rent": None, "due_charges": None})
        self.assertEqual(montants_quittance(lease), (500.0, 30.0))
        lease = pd.Series({"monthly_rent": 520, "monthly_charges": 30, "due_amount": 550, "due_rent": None, "due_charges": None})
        self.assertEqual(montants_quittance(lease), (520.0, 30.0))


if __name__ == "__main__":
    unittest.main()
