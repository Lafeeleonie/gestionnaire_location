from datetime import date
import unittest
from unittest.mock import Mock, patch

import pandas as pd

from metier.database import _next_month, _payment_due_date, terminer_bail
from metier.suivi import enrichir_suivi_mensuel, preparer_grand_livre


class SuiviTests(unittest.TestCase):
    def test_terminer_bail_utilise_le_moteur_configure(self):
        connection = Mock()
        connection.execute.return_value.rowcount = 0
        connection.execute.return_value.mappings.return_value.first.return_value = {
            "date_debut": date(2025, 1, 1), "loyer_mensuel": 500, "charges_mensuelles": 20, "premiere_echeance": None,
        }
        context = Mock()
        context.__enter__ = Mock(return_value=connection)
        context.__exit__ = Mock(return_value=False)
        engine = Mock()
        engine.begin.return_value = context

        with patch("metier.database.get_engine", return_value=engine):
            terminer_bail(1, date(2026, 7, 31), None, None, None, None, None, None)

        engine.begin.assert_called_once()
        # clôture, loyer de base du bien, suppression des échéances postérieures,
        # lecture du bail et prorata du dernier mois : une seule transaction.
        self.assertEqual(connection.execute.call_count, 5)

    def test_echeance_du_premier_mois_ne_precede_pas_le_debut_du_bail(self):
        self.assertEqual(
            _payment_due_date(date(2026, 7, 1), date(2026, 7, 18), 5),
            date(2026, 7, 18),
        )

    def test_echeance_des_mois_suivants_utilise_le_jour_de_paiement(self):
        self.assertEqual(
            _payment_due_date(date(2026, 8, 1), date(2026, 7, 18), 5),
            date(2026, 8, 5),
        )
        self.assertEqual(_next_month(date(2026, 12, 1)), date(2027, 1, 1))

    def test_mois_sans_echeance_a_un_statut_explicit(self):
        suivi = enrichir_suivi_mensuel(pd.DataFrame([{"due_amount": 0, "paid_amount": 0}]))
        self.assertEqual(suivi.iloc[0].statut, "Aucune échéance")

    def test_reste_mensuel_ventile_sans_depasser_le_montant_appele(self):
        suivi = enrichir_suivi_mensuel(pd.DataFrame([
            {"due_amount": 550, "paid_amount": 100, "caf_planned": 250, "caf_paid": 100},
            {"due_amount": 380, "paid_amount": 350, "caf_planned": 140, "caf_paid": 0},
            {"due_amount": 470, "paid_amount": 500, "caf_planned": 100, "caf_paid": 0},
            {"due_amount": 0, "paid_amount": -20, "caf_planned": 100, "caf_paid": 0},
        ]))

        self.assertEqual(suivi["locataire_a_recevoir"].tolist(), [300, 0, 0, 0])
        self.assertEqual(suivi["caf_a_recevoir"].tolist(), [150, 30, 0, 0])
        self.assertEqual(suivi["restant"].tolist(), [450, 30, 0, 0])

    def test_grand_livre_garde_un_ordre_stable_pour_les_ecritures_du_meme_jour(self):
        ecritures = pd.DataFrame([
            {"date": date(2025, 11, 29), "nature": "Crédit", "libelle": "Règlement Locataire", "debit": 0, "credit": 33, "reference": "", "ordre_type": 2, "ordre": 8},
            {"date": date(2025, 11, 29), "nature": "Débit", "libelle": "Loyer et charges — 11/2025", "debit": 33.33, "credit": 0, "reference": "", "ordre_type": 1, "ordre": 2},
            {"date": date(2025, 11, 29), "nature": "Débit", "libelle": "Dépôt de garantie", "debit": 500, "credit": 0, "reference": "", "ordre_type": 0, "ordre": 1},
        ])

        affichage = preparer_grand_livre(ecritures)

        self.assertEqual(affichage["libelle"].tolist(), ["Règlement Locataire", "Loyer et charges — 11/2025", "Dépôt de garantie"])
        self.assertEqual(affichage["Solde du compte"].round(2).tolist(), [-500.33, -533.33, -500.0])


if __name__ == "__main__":
    unittest.main()
