"""Scénarios juridiques du bail nu (données fictives) : bailleur, preneurs, précédent locataire, garanties, annexes, échéances."""
from datetime import date
import unittest

import fitz

from metier.bail import (AnnexData, build_lease_data, format_address, generate_lease_document, landlord_kind, lease_duration_years,
                         legal_template_for, premiere_echeance, validate_lease)
from metier.diagnostics import AUTORISATION, annexes_attendues
from metier.reglement_interieur import DonneesReglement, articles, generer_reglement_interieur


def texte(pdf: bytes) -> str:
    return " ".join(page.get_text("text") for page in fitz.open(stream=pdf, filetype="pdf")).replace("\n", " ")


def ligne(**changes) -> dict:
    row = {
        "id": 1, "start_date": date(2026, 12, 12), "date_signature": date(2026, 12, 12), "property_name": "Essai",
        "address": "4 rue de l'Essai", "numero_voie": "4", "voie": "rue de l'Essai", "batiment": "1", "escalier": "1", "floor": "1",
        "porte_lot": "1", "postal_code": "66000", "city": "Perpignan", "identifiant_fiscal": "000000000000",
        "property_type": "Appartement", "type_habitat": "Immeuble collectif", "regime_juridique": "Mono-propriété",
        "periode_construction": "Avant 1949", "surface": 44, "rooms": 3, "dpe": "D", "depenses_energie_min": 870,
        "depenses_energie_max": 1220, "annee_reference_energie": 2023, "monthly_rent": 500, "monthly_charges": 0,
        "mode_charges": "Provision avec régularisation annuelle", "payment_day": 5, "terme_paiement": "À échoir", "deposit": 500,
        "periode_irl_reference": "T3 2026", "indice_irl_reference": 148.06, "date_revision_loyer": date(2026, 12, 12),
        "first_name": "Camille", "last_name": "Essai", "chauffage": "Individuel électrique", "eau_chaude": "Individuelle électrique",
        "equipements_cuisine": "Évier, Plaques de cuisson", "equipements_sanitaires": "Douche, Lavabo, WC séparé",
        "travaux_depuis_dernier_bail": "Néant", "logement_vacant_18_mois": True,
    }
    row.update(changes)
    return row


SCI_NON_FAMILIALE = {"legal_name": "SCI Essai", "address": "1 place du Test\n66000 Perpignan", "legal_form": "SCI", "nature_sci": "non familiale"}
SCI_FAMILIALE = {**SCI_NON_FAMILIALE, "nature_sci": "familiale"}
PERSONNE_PHYSIQUE = {"legal_name": "Dominique Essai", "address": "2 rue du Test, 66000 Perpignan", "legal_form": "Personne physique", "nature_sci": ""}
SARL = {**SCI_NON_FAMILIALE, "legal_name": "Essai", "legal_form": "SARL de famille", "nature_sci": ""}
ANNEXES = [AnnexData("Notice d'information", "présente"), AnnexData("Diagnostic de performance énergétique (DPE)", "présente"),
           AnnexData("État des lieux d'entrée", "manquante", nature="à la remise des clés")]


def final(row: dict, organisation: dict = SCI_NON_FAMILIALE, annexes=None):
    return generate_lease_document(row, organisation, ANNEXES if annexes is None else annexes, "final")


class NatureDuBailleurTests(unittest.TestCase):
    def test_personne_physique(self):
        pdf, validation, _, _ = final(ligne(), PERSONNE_PHYSIQUE)
        self.assertIsNotNone(pdf, validation.errors)
        contenu = texte(pdf)
        self.assertIn("trois (3) ans", contenu)
        self.assertIn("de l'habiter lui-même", contenu)
        self.assertNotIn("SCI", contenu.split("I. Désignation des parties")[1][:200])

    def test_sci_familiale(self):
        data = build_lease_data(ligne(), SCI_FAMILIALE)
        self.assertEqual((landlord_kind(data.landlord), lease_duration_years(data.landlord)), ("SCI familiale", 3))
        pdf, validation, _, _ = final(ligne(), SCI_FAMILIALE)
        self.assertIn("d'y loger l'un des associés", texte(pdf))

    def test_sci_non_familiale_sans_reprise(self):
        pdf, validation, _, _ = final(ligne())
        contenu = texte(pdf)
        self.assertIn("six (6) ans", contenu)
        self.assertIn("ne peut pas donner congé pour reprendre le logement", contenu)
        self.assertNotIn("de l'habiter lui-même", contenu)

    def test_autre_personne_morale(self):
        data = build_lease_data(ligne(), SARL)
        self.assertEqual((landlord_kind(data.landlord), lease_duration_years(data.landlord)), ("personne morale", 6))

    def test_nature_de_sci_non_renseignee_bloque(self):
        result = validate_lease(build_lease_data(ligne(), {**SCI_NON_FAMILIALE, "nature_sci": ""}), "final")
        self.assertTrue(any("nature familiale" in error for error in result.errors))


class PreneursTests(unittest.TestCase):
    def test_locataire_unique(self):
        pdf, _, _, _ = final(ligne())
        self.assertIn("seul preneur", texte(pdf))

    def test_couple_marie(self):
        pdf, validation, _, _ = final(ligne(autres_preneurs="Alex Essai", relation_preneurs="Époux"))
        self.assertIsNotNone(pdf, validation.errors)
        self.assertIn("article 220", texte(pdf))

    def test_pacs_non_assimile_sans_signature(self):
        pdf, _, _, _ = final(ligne(autres_preneurs="Alex Essai", relation_preneurs="Partenaires de PACS"))
        self.assertIn("515-4", texte(pdf))
        seul, _, _, _ = final(ligne())
        self.assertIn("demande conjointe", texte(seul))

    def test_colocation(self):
        pdf, _, _, _ = final(ligne(autres_preneurs="Alex Essai\nSam Test", relation_preneurs="Concubins ou colocataires"))
        contenu = texte(pdf)
        self.assertIn("article 8-1", contenu)
        self.assertIn("six mois", contenu)

    def test_plusieurs_preneurs_sans_lien_bloque(self):
        result = validate_lease(build_lease_data(ligne(autres_preneurs="Alex Essai"), SCI_NON_FAMILIALE), "final")
        self.assertTrue(any("Lien entre les preneurs" in error for error in result.errors))


class PrecedentLocataireEtTravauxTests(unittest.TestCase):
    def test_logement_precedemment_loue(self):
        row = ligne(logement_vacant_18_mois=None, precedent_etat="précédent", precedent_loyer=480.0, precedent_date=date(2026, 11, 5),
                    precedent_revision=date(2026, 6, 1), precedent_fin=date(2026, 11, 18))
        pdf, validation, _, _ = final(row)
        contenu = texte(pdf)
        self.assertIn("480,00 €", contenu)
        self.assertIn("05/11/2026", contenu)
        self.assertIn("01/06/2026", contenu)
        self.assertNotIn("sans objet", contenu.split("4° Information")[1][:200])

    def test_logement_vacant_depuis_plus_de_18_mois(self):
        pdf, _, _, _ = final(ligne(logement_vacant_18_mois=None, precedent_etat="vacant", precedent_fin=date(2024, 1, 31)))
        self.assertIn("sans objet", texte(pdf))

    def test_historique_inconnu_bloque(self):
        result = validate_lease(build_lease_data(ligne(logement_vacant_18_mois=None), SCI_NON_FAMILIALE), "final")
        self.assertTrue(any("Précédent locataire" in error for error in result.errors))
        brouillon, validation, _, _ = generate_lease_document(ligne(logement_vacant_18_mois=None), SCI_NON_FAMILIALE, ANNEXES, "brouillon")
        self.assertIn("[à compléter]", texte(brouillon))

    def test_travaux_enregistres_ou_inconnus(self):
        pdf, _, _, _ = final(ligne(travaux_depuis_dernier_bail="Remplacement du chauffe-eau (850 €)"))
        self.assertIn("Remplacement du chauffe-eau (850 €)", texte(pdf))
        result = validate_lease(build_lease_data(ligne(travaux_depuis_dernier_bail=None), SCI_NON_FAMILIALE), "final")
        self.assertTrue(any("Travaux" in error for error in result.errors))


class LogementEtAnnexesTests(unittest.TestCase):
    def test_adresse_sans_repetition(self):
        data = build_lease_data(ligne(numero_voie="4 "), SCI_NON_FAMILIALE)
        self.assertEqual(format_address(data.property), "4 rue de l'Essai, bâtiment 1, escalier 1, 1er étage, porte 1, 66000 Perpignan")
        rdc = build_lease_data(ligne(batiment="", escalier="0", floor="0", porte_lot=""), SCI_NON_FAMILIALE)
        self.assertEqual(format_address(rdc.property), "4 rue de l'Essai, rez-de-chaussée, 66000 Perpignan")

    def test_equipements_obligatoires(self):
        result = validate_lease(build_lease_data(ligne(equipements_cuisine=None), SCI_NON_FAMILIALE), "final")
        self.assertTrue(any("cuisine" in error for error in result.errors))
        pdf, _, _, _ = final(ligne())
        self.assertIn("Évier, Plaques de cuisson", texte(pdf))

    def test_encadrement_des_loyers(self):
        result = validate_lease(build_lease_data(ligne(encadrement_loyer=1), SCI_NON_FAMILIALE), "final")
        self.assertTrue(any("Encadrement" in error for error in result.errors))
        result = validate_lease(build_lease_data(ligne(encadrement_loyer=1, loyer_reference=400, loyer_reference_majore=480), SCI_NON_FAMILIALE), "final")
        self.assertTrue(any("loyer de référence majoré" in error for error in result.errors))

    def test_permis_de_louer(self):
        attendues = {a.nom: a for a in annexes_attendues({"permis_de_louer": "Autorisation préalable de mise en location"})}
        permis = next(a for nom, a in attendues.items() if AUTORISATION.split()[0] in nom)
        self.assertTrue(permis.requise)
        attendues = annexes_attendues({"permis_de_louer": "Non concerné"})
        self.assertFalse(next(a for a in attendues if a.nom.startswith("Autorisation")).requise)

    def test_diagnostics_manquants_ou_expires(self):
        annexes = ANNEXES + [AnnexData("État des risques (ERP)", "expirée")]
        pdf, validation, _, _ = final(ligne(), annexes=annexes)
        self.assertIsNone(pdf)
        self.assertTrue(any("expirée" in error for error in validation.errors))
        brouillon, _, _, _ = generate_lease_document(ligne(), SCI_NON_FAMILIALE, annexes, "brouillon")
        contenu = texte(brouillon)
        remises = contenu.split("reconnaît avoir reçu")[1].split("Sont établies")[0]
        self.assertNotIn("État des risques", remises)
        self.assertIn("à régulariser avant signature", contenu)

    def test_classes_energetiques(self):
        self.assertTrue(any("classé G" in e for e in validate_lease(build_lease_data(ligne(dpe="G"), SCI_NON_FAMILIALE), "final").errors))
        self.assertTrue(any("classé F" in w for w in validate_lease(build_lease_data(ligne(dpe="F"), SCI_NON_FAMILIALE), "final").warnings))
        self.assertTrue(any("classé E" in i for i in validate_lease(build_lease_data(ligne(dpe="E"), SCI_NON_FAMILIALE), "final").infos))
        pdf, _, _, _ = final(ligne(dpe="B"))
        self.assertIsNotNone(pdf)


class ConditionsFinancieresTests(unittest.TestCase):
    def test_premiere_echeance_au_prorata(self):
        echeance = premiere_echeance(date(2026, 12, 12), 500, 20)
        self.assertEqual((echeance["jours"], echeance["jours_mois"], echeance["loyer"], echeance["charges"], echeance["total"]), (20, 31, 322.58, 12.9, 335.48))
        self.assertEqual(echeance["exigible"], date(2026, 12, 12))
        echu = premiere_echeance(date(2026, 12, 12), 500, 20, "À terme échu", 5)
        self.assertEqual(echu["exigible"], date(2027, 1, 5))
        pdf, _, _, _ = final(ligne(monthly_charges=20))
        contenu = texte(pdf)
        self.assertIn("20 jours sur 31", contenu)
        self.assertIn("Total dû à l'entrée dans les lieux", contenu)

    def test_annee_bissextile(self):
        self.assertEqual(premiere_echeance(date(2028, 2, 15), 580, 0)["jours_mois"], 29)
        self.assertEqual(premiere_echeance(date(2028, 2, 15), 580, 0)["loyer"], 300.0)
        self.assertEqual(premiere_echeance(date(2027, 2, 15), 560, 0)["loyer"], 280.0)

    def test_charges_recuperables(self):
        pdf, _, _, _ = final(ligne(monthly_charges=20))
        self.assertIn("frais de gestion", texte(pdf))
        result = validate_lease(build_lease_data(ligne(mode_charges="Forfait de charges"), SCI_NON_FAMILIALE), "final")
        self.assertTrue(any("Forfait de charges" in error for error in result.errors))
        colocation = ligne(mode_charges="Forfait de charges", autres_preneurs="Alex Essai", relation_preneurs="Concubins ou colocataires")
        self.assertFalse(any("Forfait" in e for e in validate_lease(build_lease_data(colocation, SCI_NON_FAMILIALE), "final").errors))

    def test_revision_non_cumulative(self):
        pdf, _, _, _ = final(ligne())
        contenu = texte(pdf)
        self.assertIn("même trimestre de l'année précédente", contenu)
        self.assertNotIn("indice de référence. Le bailleur", contenu)

    def test_lieu_de_signature_par_defaut(self):
        data = build_lease_data(ligne(lieu_signature=None), SCI_NON_FAMILIALE)
        self.assertEqual(data.signature_place, "Perpignan")


class GarantiesTests(unittest.TestCase):
    def test_caution_et_assurance_loyers_impayes(self):
        row = ligne(garantie_type="Caution personne physique", garant="Dominique Garant", assurance_loyers_impayes=1)
        self.assertTrue(any("assurance loyers impayés" in e.lower() for e in validate_lease(build_lease_data(row, PERSONNE_PHYSIQUE), "final").errors))
        etudiant = dict(row, statut_locataire="Apprenti")
        self.assertFalse(any("impayés" in e for e in validate_lease(build_lease_data(etudiant, PERSONNE_PHYSIQUE), "final").errors))

    def test_caution_et_personne_morale(self):
        row = ligne(garantie_type="Caution personne physique", garant="Dominique Garant")
        self.assertTrue(any("étudiant non boursier" in e for e in validate_lease(build_lease_data(row, SCI_NON_FAMILIALE), "final").errors))
        etudiant = dict(row, statut_locataire="Étudiant non boursier")
        self.assertFalse(validate_lease(build_lease_data(etudiant, SCI_NON_FAMILIALE), "final").errors)
        self.assertFalse(validate_lease(build_lease_data(row, SCI_FAMILIALE), "final").errors)

    def test_depot_plafonne_et_retenue_immeuble_collectif(self):
        self.assertTrue(any("dépôt" in e for e in validate_lease(build_lease_data(ligne(deposit=600), SCI_NON_FAMILIALE), "final").errors))
        pdf, _, _, _ = final(ligne())
        self.assertIn("immeuble collectif", texte(pdf))
        maison, _, _, _ = final(ligne(type_habitat="Maison individuelle"))
        self.assertNotIn("20 %", texte(maison))


class ClauseResolutoireTests(unittest.TestCase):
    def test_delai_selon_la_date_de_signature(self):
        pdf, _, _, _ = final(ligne())
        self.assertIn("six semaines", texte(pdf))
        ancien, _, _, _ = generate_lease_document(ligne(start_date=date(2023, 3, 1), date_signature=date(2023, 3, 1), date_revision_loyer=date(2023, 3, 1)),
                                                  SCI_NON_FAMILIALE, ANNEXES, "brouillon")
        contenu = texte(ancien)
        self.assertIn("deux mois", contenu)
        self.assertNotIn("six semaines", contenu)

    def test_assurance_pour_compte_vaut_renonciation(self):
        self.assertIn("renonce à se prévaloir de la clause résolutoire pour défaut d'assurance", texte(final(ligne())[0]))


class GenerationEtVersionsTests(unittest.TestCase):
    def test_brouillon_et_final(self):
        brouillon, validation, rapport, _ = generate_lease_document(ligne(equipements_sanitaires=None), SCI_NON_FAMILIALE, ANNEXES, "brouillon")
        self.assertIsNotNone(brouillon)
        self.assertTrue(validation.blocking)
        self.assertIn("BROUILLON", texte(brouillon))
        pdf, validation, rapport, _ = final(ligne())
        self.assertIsNotNone(pdf, validation.errors)
        self.assertFalse(rapport["forbidden"])
        self.assertNotIn("BROUILLON", texte(pdf))

    def test_version_juridique_selon_la_date(self):
        self.assertEqual(legal_template_for(date(2026, 9, 30)).identifier, "bail_nu_2025")
        self.assertEqual(legal_template_for(date(2026, 10, 1)).identifier, "bail_nu_2026")
        pdf, _, _, _ = final(ligne())
        self.assertIn("décret n° 2026-596", texte(pdf))

    def test_rendu_deterministe_pour_l_archive(self):
        premier, _, rapport1, _ = final(ligne())
        self.assertEqual(len(rapport1["hash"]), 64)
        self.assertTrue(texte(premier))


class ReglementInterieurTests(unittest.TestCase):
    def test_contenu_et_absence_de_sanction(self):
        donnees = DonneesReglement("SCI Essai", "4 rue de l'Essai, 66000 Perpignan", exterieurs=True, caves=True)
        intitules = [intitule for intitule, _ in articles(donnees)]
        for attendu in ("Tranquillité du voisinage", "Animaux domestiques", "Gestion des déchets", "Sécurité incendie",
                        "Prévention des nuisibles", "Signalement des incidents", "Caves et celliers"):
            self.assertIn(attendu, intitules)
        contenu = texte(generer_reglement_interieur(donnees)).lower()
        self.assertIn("aucune amende", contenu)
        self.assertNotIn("interdite la détention d'animaux", contenu)
        self.assertIn("chiens de première catégorie", contenu)


if __name__ == "__main__":
    unittest.main()
