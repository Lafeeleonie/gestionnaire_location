from datetime import date
import unittest

from metier.bail import AnnexData, build_lease_data, format_address, generate_lease_document, legal_template_for, validate_lease


def base_row():
    return {
        "id": 1, "start_date": date(2026, 7, 1), "date_signature": date(2026, 7, 1),
        "property_name": "T2 Voltaire", "address": "4 rue Voltaire", "numero_voie": "4", "voie": "rue Voltaire",
        "floor": "2e étage", "postal_code": "66720", "city": "Tautavel", "identifiant_fiscal": "123",
        "property_type": "Appartement", "type_habitat": "Immeuble collectif", "regime_juridique": "Copropriété",
        "periode_construction": "Avant 1949", "surface": 45, "rooms": 3, "dpe": "D",
        "depenses_energie_min": 500, "depenses_energie_max": 700, "annee_reference_energie": 2024,
        "monthly_rent": 500, "monthly_charges": 20, "mode_charges": "Provision avec régularisation annuelle",
        "payment_day": 5, "periodicite_paiement": "Mensuelle", "terme_paiement": "À échoir",
        "deposit": 500, "premiere_echeance": 520, "periode_premiere_echeance": "juillet 2026",
        "periode_irl_reference": "T1 2026", "indice_irl_reference": 146.60,
        "date_revision_loyer": date(2026, 7, 1), "first_name": "Jean", "last_name": "Dupont",
        "chauffage": "Individuel électrique", "eau_chaude": "Individuelle électrique", "equipements_cuisine": "Évier, Plaques de cuisson",
        "equipements_sanitaires": "Douche, Lavabo, WC séparé", "travaux_depuis_dernier_bail": "Néant", "logement_vacant_18_mois": True,
    }


def organisation(nature="non familiale"):
    return {"legal_name": "SCI Exemple", "address": "1 rue Test", "legal_form": "SCI", "nature_sci": nature}


ANNEXES = [AnnexData(name, "présente") for name in ("notice d'information", "état des lieux d'entrée", "dossier de diagnostic technique", "attestation d'assurance")]


class LeaseTests(unittest.TestCase):
    def test_versions(self):
        self.assertEqual(legal_template_for(date(2026, 9, 30)).identifier, "bail_nu_2025")
        self.assertEqual(legal_template_for(date(2026, 10, 1)).identifier, "bail_nu_2026")

    def test_address_and_integer_rooms(self):
        data = build_lease_data(base_row(), organisation(), ANNEXES)
        self.assertEqual(format_address(data.property), "4 rue Voltaire, 2e étage, 66720 Tautavel")
        self.assertEqual(data.property.rooms, 3)

    def test_deposit_blocking(self):
        row = base_row()
        row["deposit"] = 501
        result = validate_lease(build_lease_data(row, organisation(), ANNEXES), "final")
        self.assertFalse(result.valid)
        self.assertTrue(any("dépôt" in error for error in result.errors))

    def test_final_document_has_clause(self):
        pdf, validation, report, _ = generate_lease_document(base_row(), organisation(), ANNEXES, "final")
        self.assertTrue(validation.valid)
        self.assertIsNotNone(pdf)
        self.assertFalse(report["forbidden"])
        self.assertFalse(report["missing_titles"])


if __name__ == "__main__":
    unittest.main()

