from datetime import date
import unittest

import pandas as pd

from metier.database import _next_month, _payment_due_date
from metier.suivi import enrichir_suivi_mensuel


class SuiviTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
