"""Bail complet, diagnostics, état des lieux, IRL INSEE et courrier de révision (données fictives)."""
from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import fitz
import pandas as pd

from metier.bail import AnnexData, build_lease_data, generate_lease_document, lease_duration_years, legal_template_for, validate_lease
from metier.diagnostics import (DPE, ERP, PLOMB, annexes_attendues, date_expiration_document, statut_annexes, statut_validite)
from metier import documents
from metier.documents import assembler_pdf
from metier.etat_des_lieux import DonneesEtatDesLieux, generer_etat_des_lieux, pieces_par_defaut
from metier.irl_insee import lire_observations
from metier.quittances import make_revision_letter
from metier.revision_loyer import periodes_pour_revision, situation_revision


def texte_pdf(pdf: bytes) -> str:
    return "\n".join(page.get_text("text") for page in fitz.open(stream=pdf, filetype="pdf"))


def ligne_bail(**changes):
    row = {
        "id": 3, "start_date": date(2026, 12, 15), "date_signature": date(2026, 12, 10), "property_name": "T3 Test",
        "address": "4 rue de l'Essai", "numero_voie": "4", "voie": "rue de l'Essai", "floor": "2e étage", "postal_code": "66000",
        "city": "Perpignan", "identifiant_fiscal": "000000000000", "property_type": "Appartement", "type_habitat": "Immeuble collectif",
        "regime_juridique": "Mono-propriété", "periode_construction": "Avant 1949", "surface": 50, "rooms": 3, "dpe": "D",
        "depenses_energie_min": 900, "depenses_energie_max": 1300, "annee_reference_energie": 2025, "monthly_rent": 520,
        "monthly_charges": 20, "mode_charges": "Provision avec régularisation annuelle", "payment_day": 5, "terme_paiement": "À échoir",
        "deposit": 520, "premiere_echeance": 285.16, "periode_premiere_echeance": "décembre 2026", "periode_irl_reference": "T3 2026",
        "indice_irl_reference": 148.06, "date_revision_loyer": date(2026, 12, 15), "first_name": "Camille", "last_name": "Essai",
        "lieu_signature": "Perpignan", "chauffage": "Individuel électrique", "eau_chaude": "Individuelle électrique",
        "equipements_cuisine": "Évier, Plaques de cuisson, Hotte", "equipements_sanitaires": "Douche, Lavabo, WC séparé",
        "travaux_depuis_dernier_bail": "Néant", "logement_vacant_18_mois": True, "premiere_echeance": 285.16,
    }
    row.update(changes)
    return row


ORGANISATION = {"legal_name": "SCI Essai", "address": "1 place du Test\n66000 Perpignan", "legal_form": "SCI", "nature_sci": "non familiale"}


class BailCompletTests(unittest.TestCase):
    def test_bail_final_contient_les_clauses_protectrices(self):
        pdf, validation, report, template = generate_lease_document(ligne_bail(autres_preneurs="Alex Durand", relation_preneurs="Concubins ou colocataires"),
                                                                    ORGANISATION, [], "final")
        self.assertTrue(validation.valid, validation.errors)
        self.assertEqual(template.identifier, "bail_nu_2026")
        texte = texte_pdf(pdf).replace("\n", " ")
        for attendu in ("VIII. Clause résolutoire", "six semaines", "VII. Clause de solidarité", "Alex Durand", "Lu et approuvé",
                        "assurance pour le compte du locataire", "majoré de 10 %", "six (6) ans", "Paraphes", "148,06"):
            self.assertIn(attendu, texte, attendu)
        self.assertFalse(report["forbidden"])

    def test_duree_selon_nature_de_la_sci(self):
        familiale = build_lease_data(ligne_bail(), {**ORGANISATION, "nature_sci": "familiale"})
        self.assertEqual(lease_duration_years(familiale.landlord), 3)
        sarl = build_lease_data(ligne_bail(), {**ORGANISATION, "legal_form": "SARL de famille"})
        self.assertEqual(lease_duration_years(sarl.landlord), 6)

    def test_valeurs_a_completer_et_dpe_g_bloquent_le_final(self):
        result = validate_lease(build_lease_data(ligne_bail(type_habitat="À compléter"), ORGANISATION), "final")
        self.assertTrue(any("type d'habitat" in error for error in result.errors))
        result = validate_lease(build_lease_data(ligne_bail(dpe="G"), ORGANISATION), "final")
        self.assertTrue(any("classé G" in error for error in result.errors))

    def test_pieces_de_remise_des_cles_ne_bloquent_pas(self):
        annexes = [AnnexData("État des lieux d'entrée", "manquante", nature="à la remise des clés"),
                   AnnexData("Attestation d'assurance du locataire", "manquante", nature="à la remise des clés")]
        pdf, validation, _, _ = generate_lease_document(ligne_bail(), ORGANISATION, annexes, "final")
        self.assertIsNotNone(pdf, validation.errors)
        self.assertTrue(any("remise des clés" in info for info in validation.infos))

    def test_annexe_obligatoire_manquante_bloque_le_final(self):
        pdf, validation, _, _ = generate_lease_document(ligne_bail(), ORGANISATION, [AnnexData("État des risques (ERP)", "manquante")], "final")
        self.assertIsNone(pdf)
        self.assertTrue(any("ERP" in error for error in validation.errors))

    def test_bail_ancien_reste_editable(self):
        self.assertEqual(legal_template_for(date(2014, 3, 1)).identifier, "bail_nu_2015")
        pdf, validation, _, _ = generate_lease_document(ligne_bail(start_date=date(2014, 3, 1), date_signature=date(2014, 3, 1)), ORGANISATION, [], "brouillon")
        self.assertIsNotNone(pdf)
        self.assertTrue(any("réédition" in warning for warning in validation.warnings))


class DiagnosticsTests(unittest.TestCase):
    def test_validites(self):
        self.assertEqual(date_expiration_document(DPE, date(2017, 5, 1)), date(2022, 12, 31))
        self.assertEqual(date_expiration_document(DPE, date(2020, 5, 1)), date(2024, 12, 31))
        self.assertEqual(date_expiration_document(DPE, date(2022, 3, 10)), date(2032, 3, 9))
        self.assertIsNone(date_expiration_document(PLOMB, date(2020, 1, 1)))
        self.assertEqual(date_expiration_document(PLOMB, date(2020, 1, 1), plomb_detecte=True), date(2025, 12, 31))
        self.assertEqual(date_expiration_document(ERP, date(2026, 8, 31)), date(2027, 2, 27))
        self.assertEqual(statut_validite(date(2026, 1, 1), date(2026, 6, 1)), "Expiré")
        self.assertEqual(statut_validite(None, date(2026, 6, 1)), "Sans limite")

    def test_statut_des_annexes(self):
        bien = pd.Series({"periode_construction": "Avant 1949", "regime_juridique": "Mono-propriété", "chauffage": "Individuel électrique", "eau_chaude": ""})
        documents = pd.DataFrame([
            {"type_document": DPE, "nom_fichier": "dpe.pdf", "chemin_fichier": "x", "date_expiration": date(2032, 1, 1), "cree_le": pd.Timestamp("2026-01-01")},
            {"type_document": ERP, "nom_fichier": "erp.pdf", "chemin_fichier": "y", "date_expiration": date(2026, 1, 1), "cree_le": pd.Timestamp("2025-07-01")},
        ])
        lignes = {ligne["annexe"]: ligne for ligne in statut_annexes(annexes_attendues(bien), documents, {"Diagnostic bruit": "non applicable"}, date(2026, 12, 1))}
        self.assertEqual(lignes["Diagnostic de performance énergétique (DPE)"]["statut"], "présente")
        self.assertEqual(lignes["État des risques (ERP)"]["statut"], "expirée")
        self.assertEqual(lignes["Constat de risque d'exposition au plomb (CREP)"]["statut"], "manquante")
        self.assertEqual(lignes["État de l'installation intérieure de gaz"]["statut"], "non applicable")
        self.assertEqual(lignes["Extrait du règlement de copropriété"]["statut"], "non applicable")

    def test_assemblage_du_dossier(self):
        principal = generate_lease_document(ligne_bail(), ORGANISATION, [], "brouillon")[0]
        with tempfile.TemporaryDirectory() as dossier:
            annexe = Path(dossier) / "annexe.pdf"
            document = fitz.open()
            document.new_page()
            document.save(annexe)
            illisible = Path(dossier) / "illisible.pdf"
            illisible.write_bytes(b"pas un pdf")
            resultat, ignorees = assembler_pdf(principal, [("DPE", annexe), ("ERP", illisible)])
        self.assertEqual(len(fitz.open(stream=resultat, filetype="pdf")), len(fitz.open(stream=principal, filetype="pdf")) + 1)
        self.assertEqual(ignorees, ["ERP"])

    def test_chemins_enregistres_sous_windows(self):
        with tempfile.TemporaryDirectory() as dossier:
            racine = Path(dossier)
            fichier = racine / "data" / "diagnostics" / "bien_1_dpe.pdf"
            fichier.parent.mkdir(parents=True)
            fichier.write_bytes(b"%PDF")
            (racine / "secret.txt").write_text("x")
            with mock.patch.object(documents, "RACINE_PROJET", racine), \
                    mock.patch.object(documents, "RACINES_AUTORISEES", (racine / "data" / "documents", racine / "data" / "diagnostics")):
                self.assertEqual(documents.lire_document("data\\diagnostics\\bien_1_dpe.pdf"), b"%PDF")
                self.assertEqual(documents.lire_document("data/diagnostics/bien_1_dpe.pdf"), b"%PDF")
                self.assertIsNone(documents.chemin_document("data\\diagnostics\\..\\..\\secret.txt"))

    def test_deplacer_un_document_vers_un_autre_logement(self):
        with tempfile.TemporaryDirectory() as dossier:
            racine = Path(dossier)
            ancien = racine / "data" / "diagnostics" / "bien_1_dpe.pdf"
            ancien.parent.mkdir(parents=True)
            ancien.write_bytes(b"%PDF-1")
            with mock.patch.object(documents, "RACINE_PROJET", racine), \
                    mock.patch.object(documents, "RACINE_DOCUMENTS_BIENS", racine / "data" / "documents" / "biens"), \
                    mock.patch.object(documents, "RACINES_AUTORISEES", (racine / "data" / "documents", racine / "data" / "diagnostics")):
                nouveau = documents.deplacer_document_bien("data\\diagnostics\\bien_1_dpe.pdf", 3, "4 rue Test - 1er", "DPE")
                self.assertEqual(nouveau, "data/documents/biens/0003_4_rue_Test_-_1er/DPE/bien_1_dpe.pdf")
                self.assertFalse(ancien.exists())
                self.assertEqual(documents.lire_document(nouveau), b"%PDF-1")
                # Même nom, contenu différent : rien n'est écrasé.
                autre = racine / "data" / "documents" / "biens" / "0001_Studio" / "DPE" / "bien_1_dpe.pdf"
                autre.parent.mkdir(parents=True)
                autre.write_bytes(b"%PDF-2")
                renomme = documents.deplacer_document_bien(nouveau, 1, "Studio", "DPE")
                self.assertNotEqual(renomme, "data/documents/biens/0001_Studio/DPE/bien_1_dpe.pdf")
                self.assertEqual(documents.lire_document(renomme), b"%PDF-1")
                self.assertEqual(autre.read_bytes(), b"%PDF-2")
                self.assertEqual(documents.deplacer_document_bien("data/documents/absent.pdf", 1, "Studio", "DPE"), "data/documents/absent.pdf")


class EtatDesLieuxTests(unittest.TestCase):
    def test_pieces_par_defaut(self):
        noms = [piece.nom for piece in pieces_par_defaut(3, "balcon, cave")]
        self.assertEqual(noms[:4], ["Entrée", "Séjour / cuisine", "Chambre 1", "Chambre 2"])
        self.assertIn("Balcon", noms)
        self.assertEqual(noms[-1], "Équipements généraux")

    def test_entree_et_sortie(self):
        base = dict(date_etat=date(2026, 12, 15), bailleur="SCI Essai", adresse_bailleur="1 place du Test", locataires=["Camille Essai"],
                    adresse_logement="4 rue de l'Essai", type_logement="Appartement", surface="50", pieces_principales="3", pieces=pieces_par_defaut(3))
        entree = texte_pdf(generer_etat_des_lieux(DonneesEtatDesLieux(sortie=False, **base)))
        self.assertIn("dix jours", entree)
        self.assertIn("Chambre 2", entree)
        sortie = texte_pdf(generer_etat_des_lieux(DonneesEtatDesLieux(sortie=True, date_entree=date(2025, 11, 28), **base)))
        self.assertIn("Nouvelle adresse du locataire", sortie)
        self.assertIn("28/11/2025", sortie)


class RevisionTests(unittest.TestCase):
    def test_periodes_a_comparer(self):
        publications = {"T3 2025": date(2025, 10, 17), "T3 2026": date(2026, 10, 16),
                        "T4 2025": date(2026, 1, 16), "T3 2027": None}
        self.assertEqual(periodes_pour_revision(3, date(2026, 11, 28), publications), ("T3 2025", "T3 2026"))
        self.assertEqual(periodes_pour_revision(3, date(2026, 10, 15), publications), ("T3 2024", "T3 2025"))
        self.assertEqual(periodes_pour_revision(3, date(2026, 10, 16), publications), ("T3 2025", "T3 2026"))
        self.assertEqual(periodes_pour_revision(4, date(2026, 2, 1), publications), ("T4 2024", "T4 2025"))
        self.assertEqual(periodes_pour_revision(3, date(2028, 2, 1), publications), (None, None))

    def test_situation(self):
        bail = pd.Series({"id": 1, "start_date": date(2025, 11, 28), "date_revision_loyer": date(2025, 11, 28), "periode_irl_reference": "T3 2025",
                          "clause_revision_loyer": 1})
        vide = pd.DataFrame(columns=["id", "date_revision", "statut"])
        publications = {"T3 2025": date(2025, 10, 17), "T3 2026": date(2026, 10, 16)}
        situation = situation_revision(bail, vide, publications, date(2026, 12, 12))
        self.assertTrue(situation["etat"].startswith("À faire avant le 28/11/2027"))
        self.assertIn("importer", situation_revision(bail, vide, {"T3 2025": publications["T3 2025"]}, date(2026, 12, 12))["etat"])
        avant = situation_revision(bail, vide, publications, date(2026, 3, 1))
        self.assertTrue(avant["etat"].startswith("Première révision possible le 28/11/2026"))
        faite = pd.DataFrame([{"id": 5, "date_revision": date(2026, 11, 28), "statut": "Appliquée"}])
        self.assertEqual(situation_revision(bail, faite, publications, date(2026, 12, 12))["etat"], "Révisée")

    def test_lecture_api_insee(self):
        xml = ('<m:Data xmlns:m="urn:x"><Series IDBANK="001515333"><Obs TIME_PERIOD="2026-Q3" OBS_VALUE="148.06" DATE_JO="2026-10-16"/>'
               '<Obs TIME_PERIOD="2026-Q2" OBS_VALUE="148.37"/></Series></m:Data>')
        self.assertEqual(lire_observations(xml), [
            {"annee": 2026, "trimestre": 3, "valeur": 148.06, "date_publication": date(2026, 10, 16)},
            {"annee": 2026, "trimestre": 2, "valeur": 148.37, "date_publication": None},
        ])

    def test_courrier_de_revision(self):
        revision = pd.Series({"date_effet": pd.Timestamp("2026-12-12"), "date_revision": date(2026, 11, 28), "loyer_avant": 500.0, "loyer_apres": 508.15,
                              "indice_ancien": 145.77, "indice_nouveau": 148.06, "periode_indice_ancien": "T3 2025", "periode_indice_nouveau": "T3 2026",
                              "first_name": "Camille", "last_name": "Essai", "address": "4 rue de l'Essai", "postal_code": "66000", "city": "Perpignan",
                              "monthly_charges": 20.0, "autres_preneurs": None})
        texte = texte_pdf(make_revision_letter(revision, revision, ORGANISATION, date(2026, 12, 12))).replace("\n", " ")
        for attendu in ("À Perpignan, le 12/12/2026", "T3 2026", "148,06", "508,15 €", "528,15 €", "sans effet rétroactif", "SCI Essai"):
            self.assertIn(attendu, texte, attendu)


if __name__ == "__main__":
    unittest.main()
