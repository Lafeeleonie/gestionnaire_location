from datetime import date
import unittest

import fitz
import pandas as pd

from metier.caf import (
    bail_caf_individuel, est_libelle_caf, mois_concerne_par_defaut, mois_proposables,
    montant_prevu, repartition_caf_collective, reventiler_virements, suivi_caf_annuel,
)
from metier.quittances import make_receipt
from metier.rapprochement import proposition_bail
from metier.suivi import enrichir_suivi_mensuel, statut_reglement


def previsions(*items):
    return pd.DataFrame([{"bail_id": bail_id, "caf_planned": amount} for bail_id, amount in items])


class DetectionCafTests(unittest.TestCase):
    def test_libelles_caf_reconnus(self):
        for libelle in ("VIR CAF DES PYRENEES ORIENTALES", "PRESTATIONS C.A.F. 66", "Vir. Caisse d'Allocations Familiales"):
            self.assertTrue(est_libelle_caf(libelle), libelle)

    def test_faux_positifs_ecartes(self):
        for libelle in ("CB CAFE DE LA GARE", "CAFETERIA", "VIR DUPONT ESCAFIT"):
            self.assertFalse(est_libelle_caf(libelle), libelle)


class MoisCafTests(unittest.TestCase):
    def test_caf_affectee_au_mois_precedent(self):
        self.assertEqual(mois_concerne_par_defaut(date(2026, 2, 5), True), date(2026, 1, 1))
        self.assertEqual(mois_concerne_par_defaut(date(2026, 1, 5), True), date(2025, 12, 1))
        self.assertEqual(mois_concerne_par_defaut(date(2026, 2, 5), False), date(2026, 2, 1))

    def test_mois_proposables_incluent_le_mois_precedent(self):
        self.assertEqual(
            mois_proposables([date(2026, 2, 5), date(2026, 3, 2)]),
            [date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1)],
        )

    def test_montant_prevu_retient_la_derniere_valeur_en_vigueur(self):
        historique = pd.DataFrame([
            {"mois_effet": date(2025, 1, 1), "montant": 200},
            {"mois_effet": date(2026, 1, 1), "montant": 180},
        ])
        self.assertEqual(montant_prevu(historique, date(2024, 12, 1)), 0.0)
        self.assertEqual(montant_prevu(historique, date(2025, 6, 1)), 200.0)
        self.assertEqual(montant_prevu(historique, date(2026, 3, 1)), 180.0)


class RepartitionCafTests(unittest.TestCase):
    def test_repartition_exacte_quand_le_total_correspond(self):
        repartition, exacte = repartition_caf_collective(350.0, previsions((1, 200), (2, 150), (3, 0)))
        self.assertTrue(exacte)
        self.assertEqual(repartition, [(1, 200.0), (2, 150.0)])

    def test_repartition_au_prorata_signalee_et_equilibree(self):
        repartition, exacte = repartition_caf_collective(100.0, previsions((1, 100), (2, 100), (3, 100)))
        self.assertFalse(exacte)
        self.assertAlmostEqual(sum(montant for _, montant in repartition), 100.0, places=2)

    def test_sans_prevision_aucune_repartition(self):
        self.assertEqual(repartition_caf_collective(100.0, previsions((1, 0))), ([], False))

    def test_virement_individuel_reconnu_par_son_montant(self):
        self.assertEqual(bail_caf_individuel(150.0, previsions((1, 200), (2, 150))), 2)
        self.assertEqual(bail_caf_individuel(150.0, previsions((1, 150), (2, 150))), 0)

    def test_part_locataire_reconnue_dans_le_rapprochement(self):
        baux = pd.DataFrame([
            {"id": 1, "last_name": "Martin", "due_amount": 600, "caf_monthly_amount": 250},
            {"id": 2, "last_name": "Durand", "due_amount": 500, "caf_monthly_amount": 0},
        ])
        operation = pd.Series({"reference": "VIR M OU MME X", "amount": 350.0})
        self.assertEqual(proposition_bail(operation, baux), 1)


class ReventilationTests(unittest.TestCase):
    def test_correction_de_repartition_sans_ajustement(self):
        parts, ajustements = reventiler_virements({1: 201.58, 2: 300.0, 3: 294.42}, [("vir", 796.0)])
        self.assertEqual(parts, {"vir": {1: 201.58, 2: 300.0, 3: 294.42}})
        self.assertEqual(ajustements, {})

    def test_deux_virements_gardent_leur_montant_bancaire(self):
        parts, ajustements = reventiler_virements({1: 500.0, 2: 528.42}, [("a", 820.0), ("b", 208.42)])
        self.assertAlmostEqual(sum(parts["a"].values()), 820.0, places=2)
        self.assertAlmostEqual(sum(parts["b"].values()), 208.42, places=2)
        self.assertAlmostEqual(parts["a"][1] + parts["b"][1], 500.0, places=2)
        self.assertEqual(ajustements, {})

    def test_ecart_avec_la_banque_porte_par_le_bail_modifie(self):
        parts, ajustements = reventiler_virements({1: 250.0, 2: 300.0, 3: 262.0}, [("vir", 806.0)], priorite=[3])
        self.assertEqual(parts["vir"], {1: 250.0, 2: 300.0, 3: 256.0})
        self.assertEqual(ajustements, {3: 6.0})

    def test_ecart_reparti_sans_part_negative(self):
        parts, ajustements = reventiler_virements({1: 5.0, 2: 300.0}, [("vir", 290.0)], priorite=[1])
        self.assertTrue(all(valeur >= 0 for valeur in parts["vir"].values()))
        self.assertAlmostEqual(sum(parts["vir"].values()), 290.0, places=2)
        self.assertAlmostEqual(sum(ajustements.values()), 15.0, places=2)

    def test_sans_virement_tout_est_ajustement(self):
        self.assertEqual(reventiler_virements({1: 50.0, 2: 0.0}, []), ({}, {1: 50.0}))


class SuiviCafTests(unittest.TestCase):
    def test_statut_caf_en_attente(self):
        self.assertEqual(statut_reglement(600, 350, caf_planned=250, caf_paid=0), "CAF en attente")
        self.assertEqual(statut_reglement(600, 600, caf_planned=250, caf_paid=250), "À jour")
        self.assertEqual(statut_reglement(600, 200, caf_planned=250, caf_paid=0), "Partiel")
        self.assertEqual(statut_reglement(600, 0, caf_planned=0, caf_paid=0), "Impayé")

    def test_suivi_mensuel_sans_colonnes_caf(self):
        suivi = enrichir_suivi_mensuel(pd.DataFrame([{"due_amount": 500, "paid_amount": 500}]))
        self.assertEqual(suivi.iloc[0].statut, "À jour")

    def test_suivi_annuel_signale_les_mois_manquants(self):
        baux = pd.DataFrame([{"id": 1, "label": "T2 — Martin", "start_date": date(2025, 11, 15), "end_date": None}])
        historique = pd.DataFrame([{"bail_id": 1, "mois_effet": date(2025, 12, 1), "montant": 200}])
        versements = pd.DataFrame([
            {"bail_id": 1, "mois": date(2026, 1, 1), "montant": 200},
            {"bail_id": 1, "mois": date(2026, 3, 1), "montant": 150},
        ])
        tableau = suivi_caf_annuel(baux, historique, versements, 2026, date(2026, 3, 1))
        ligne = tableau.iloc[0]
        self.assertEqual([ligne["_manque_1"], ligne["_manque_2"], ligne["_manque_3"], ligne["_manque_4"]], [False, True, True, False])
        self.assertEqual(ligne["Total prévu"], 600.0)
        self.assertEqual(ligne["Total versé"], 350.0)
        self.assertEqual(ligne["Écart"], -250.0)


class QuittanceCafTests(unittest.TestCase):
    def test_quittance_mentionne_l_aide_versee(self):
        lease = pd.Series({"first_name": "Jean", "last_name": "Martin", "property_name": "T2", "address": "1 rue Test",
                           "monthly_rent": 550, "monthly_charges": 50, "caf_paid": 250})
        pdf = make_receipt(lease, date(2026, 1, 1), {"legal_name": "Exemple", "address": "2 rue Test"}, date(2026, 2, 6))
        texte = "".join(page.get_text() for page in fitz.open(stream=pdf, filetype="pdf"))
        self.assertIn("aide au logement versée par la CAF : 250,00 €", texte)
        self.assertIn("part réglée par le locataire : 350,00 €", texte)


if __name__ == "__main__":
    unittest.main()
