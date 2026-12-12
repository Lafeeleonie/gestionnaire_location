"""Accès MariaDB et modèle de données de Gestion Location."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from calendar import monthrange
from datetime import date
from functools import lru_cache

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import URL, create_engine, text
from sqlalchemy.engine import Engine

from metier.caf import reventiler_virements
from metier.revision_loyer import calculer_loyer_revise, en_date, periodes_pour_revision, trimestre_de, verifier_revision

load_dotenv()


def _database_url() -> URL:
    host = os.getenv("DB_HOST", "").strip()
    port = os.getenv("DB_PORT", "3306")
    name = os.getenv("DB_NAME", "").strip()
    user = os.getenv("DB_USER", "").strip()
    password = os.getenv("DB_PASSWORD", "")
    missing = [key for key, value in (("DB_HOST", host), ("DB_NAME", name), ("DB_USER", user), ("DB_PASSWORD", password)) if not value]
    if missing:
        raise RuntimeError(f"Variables .env manquantes : {', '.join(missing)}")
    try:
        port_number = int(port)
    except ValueError as exc:
        raise RuntimeError("DB_PORT doit être un nombre entier.") from exc
    return URL.create(
        "mysql+pymysql", username=user, password=password, host=host,
        port=port_number, database=name, query={"charset": "utf8mb4"},
    )


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    return create_engine(_database_url(), pool_pre_ping=True, future=True)


def _migrer_noms_anglophones(conn) -> None:
    """Renomme les tables/colonnes des premières versions sans perdre les données."""
    tables = set(conn.execute(text("SELECT table_name FROM information_schema.tables WHERE table_schema = DATABASE()")).scalars())
    for ancien, nouveau in [("properties", "biens"), ("tenants", "locataires"), ("leases", "baux"), ("payments", "paiements"), ("organization_settings", "parametres_sci")]:
        if ancien in tables and nouveau not in tables:
            conn.execute(text(f"RENAME TABLE `{ancien}` TO `{nouveau}`"))

    changements = {
        "biens": [("name", "nom", "VARCHAR(150) NOT NULL"), ("property_type", "type_bien", "ENUM('Appartement','Meublé','Garage') NOT NULL DEFAULT 'Appartement'"), ("address", "adresse", "VARCHAR(255) NOT NULL"), ("postal_code", "code_postal", "VARCHAR(12)"), ("city", "ville", "VARCHAR(100)"), ("rooms", "nombre_pieces", "DECIMAL(4,1)"), ("active", "actif", "BOOLEAN NOT NULL DEFAULT TRUE"), ("created_at", "cree_le", "TIMESTAMP DEFAULT CURRENT_TIMESTAMP")],
        "locataires": [("first_name", "prenom", "VARCHAR(100) NOT NULL"), ("last_name", "nom", "VARCHAR(100) NOT NULL"), ("phone", "telephone", "VARCHAR(50)"), ("current_address", "adresse_actuelle", "VARCHAR(255)"), ("active", "actif", "BOOLEAN NOT NULL DEFAULT TRUE"), ("created_at", "cree_le", "TIMESTAMP DEFAULT CURRENT_TIMESTAMP")],
        "baux": [("property_id", "bien_id", "INT NOT NULL"), ("tenant_id", "locataire_id", "INT NOT NULL"), ("start_date", "date_debut", "DATE NOT NULL"), ("end_date", "date_fin", "DATE NULL"), ("monthly_rent", "loyer_mensuel", "DECIMAL(10,2) NOT NULL"), ("monthly_charges", "charges_mensuelles", "DECIMAL(10,2) NOT NULL DEFAULT 0"), ("payment_day", "jour_paiement", "TINYINT NOT NULL DEFAULT 5"), ("deposit", "depot_garantie", "DECIMAL(10,2) NOT NULL DEFAULT 0"), ("caf_reference", "reference_caf", "VARCHAR(100)"), ("active", "actif", "BOOLEAN NOT NULL DEFAULT TRUE"), ("created_at", "cree_le", "TIMESTAMP DEFAULT CURRENT_TIMESTAMP")],
        "paiements": [("lease_id", "bail_id", "INT NOT NULL"), ("payment_date", "date_paiement", "DATE NOT NULL"), ("amount", "montant", "DECIMAL(10,2) NOT NULL"), ("payment_source", "origine_paiement", "ENUM('Locataire','CAF','Autre') NOT NULL DEFAULT 'Locataire'"), ("bank_transaction_id", "identifiant_transaction", "VARCHAR(180) NULL"), ("covered_month", "mois_concerne", "DATE NULL"), ("created_at", "cree_le", "TIMESTAMP DEFAULT CURRENT_TIMESTAMP")],
        "parametres_sci": [("legal_name", "denomination_sociale", "VARCHAR(180) NOT NULL"), ("legal_form", "forme_juridique", "VARCHAR(80) NOT NULL DEFAULT 'SCI'"), ("capital", "capital_social", "VARCHAR(80)"), ("address", "adresse_siege", "TEXT"), ("phone", "telephone", "VARCHAR(50)"), ("updated_at", "mis_a_jour_le", "TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP")],
    }
    for table, colonnes in changements.items():
        existe = set(conn.execute(text("SELECT column_name FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name=:table"), {"table": table}).scalars())
        for ancien, nouveau, definition in colonnes:
            if ancien in existe and nouveau not in existe:
                conn.execute(text(f"ALTER TABLE `{table}` CHANGE COLUMN `{ancien}` `{nouveau}` {definition}"))

    colonnes_biens = set(conn.execute(text("SELECT column_name FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name='biens'")).scalars())
    if "etage" not in colonnes_biens and colonnes_biens:
        conn.execute(text("ALTER TABLE biens ADD COLUMN etage VARCHAR(50) NULL AFTER adresse"))

    ajouts = [
        ("biens", "dpe", "CHAR(1) NULL AFTER etage"),
        ("biens", "loyer_base", "DECIMAL(10,2) NULL AFTER dpe"),
        ("biens", "identifiant_fiscal", "VARCHAR(30) NULL AFTER loyer_base"),
        ("biens", "type_habitat", "VARCHAR(80) NULL AFTER identifiant_fiscal"),
        ("biens", "regime_juridique", "VARCHAR(80) NULL AFTER type_habitat"),
        ("biens", "periode_construction", "VARCHAR(80) NULL AFTER regime_juridique"),
        ("biens", "parties_annexes", "TEXT NULL AFTER periode_construction"),
        ("biens", "equipements", "TEXT NULL AFTER parties_annexes"),
        ("biens", "chauffage", "VARCHAR(100) NULL AFTER equipements"),
        ("biens", "eau_chaude", "VARCHAR(100) NULL AFTER chauffage"),
        ("biens", "acces_communication", "TEXT NULL AFTER eau_chaude"),
        ("biens", "destination_locative", "VARCHAR(150) NULL AFTER acces_communication"),
        ("biens", "numero_voie", "VARCHAR(20) NULL AFTER adresse"),
        ("biens", "voie", "VARCHAR(200) NULL AFTER numero_voie"),
        ("biens", "complement_adresse", "VARCHAR(200) NULL AFTER voie"),
        ("biens", "batiment", "VARCHAR(50) NULL AFTER complement_adresse"),
        ("biens", "escalier", "VARCHAR(50) NULL AFTER batiment"),
        ("biens", "porte_lot", "VARCHAR(50) NULL AFTER escalier"),
        ("biens", "depenses_energie_min", "DECIMAL(10,2) NULL AFTER dpe"),
        ("biens", "depenses_energie_max", "DECIMAL(10,2) NULL AFTER depenses_energie_min"),
        ("biens", "annee_reference_energie", "SMALLINT NULL AFTER depenses_energie_max"),
        ("locataires", "date_naissance", "DATE NULL AFTER nom"),
        ("locataires", "pays_naissance", "VARCHAR(100) NULL AFTER date_naissance"),
        ("locataires", "montant_caf_mensuel", "DECIMAL(10,2) NULL AFTER pays_naissance"),
        ("baux", "date_signature", "DATE NULL AFTER date_debut"),
        ("baux", "mode_charges", "VARCHAR(80) NULL AFTER charges_mensuelles"),
        ("baux", "periodicite_paiement", "VARCHAR(40) NULL AFTER jour_paiement"),
        ("baux", "terme_paiement", "VARCHAR(40) NULL AFTER periodicite_paiement"),
        ("baux", "premiere_echeance", "DECIMAL(10,2) NULL AFTER depot_garantie"),
        ("baux", "periode_premiere_echeance", "VARCHAR(100) NULL AFTER premiere_echeance"),
        ("baux", "conditions_particulieres", "TEXT NULL AFTER notes"),
        ("baux", "zone_tendue", "BOOLEAN NOT NULL DEFAULT FALSE AFTER conditions_particulieres"),
        ("baux", "encadrement_loyer", "BOOLEAN NOT NULL DEFAULT FALSE AFTER zone_tendue"),
        ("baux", "loyer_reference", "DECIMAL(10,2) NULL AFTER encadrement_loyer"),
        ("baux", "loyer_reference_majore", "DECIMAL(10,2) NULL AFTER loyer_reference"),
        ("baux", "complement_loyer", "DECIMAL(10,2) NULL AFTER loyer_reference_majore"),
        ("baux", "justification_complement", "TEXT NULL AFTER complement_loyer"),
        ("parametres_sci", "nature_sci", "VARCHAR(30) NULL AFTER forme_juridique"),
        ("parametres_sci", "representant_legal", "VARCHAR(180) NULL AFTER nature_sci"),
        ("diagnostics_logement", "chemin_fichier", "VARCHAR(500) NULL AFTER nom_fichier"),
        ("baux", "clause_revision_loyer", "BOOLEAN NOT NULL DEFAULT FALSE AFTER reference_caf"),
        ("baux", "date_revision_loyer", "DATE NULL AFTER clause_revision_loyer"),
        ("baux", "date_dernier_renouvellement", "DATE NULL AFTER date_revision_loyer"),
        ("baux", "zone_irl", "VARCHAR(20) NOT NULL DEFAULT 'Métropole' AFTER date_revision_loyer"),
        ("baux", "indice_irl_reference", "DECIMAL(8,2) NULL AFTER zone_irl"),
        ("baux", "periode_irl_reference", "VARCHAR(20) NULL AFTER indice_irl_reference"),
        ("baux", "date_reception_preavis", "DATE NULL AFTER date_fin"),
        ("baux", "mode_reception_preavis", "VARCHAR(80) NULL AFTER date_reception_preavis"),
        ("baux", "auteur_preavis", "VARCHAR(80) NULL AFTER mode_reception_preavis"),
        ("baux", "date_fin_preavis", "DATE NULL AFTER auteur_preavis"),
        ("baux", "motif_fin", "VARCHAR(150) NULL AFTER date_fin_preavis"),
        ("baux", "notes_fin", "TEXT NULL AFTER motif_fin"),
        ("revisions_loyer", "periode_indice_ancien", "VARCHAR(20) NULL AFTER indice_ancien"),
        ("revisions_loyer", "periode_indice_nouveau", "VARCHAR(20) NULL AFTER indice_nouveau"),
        ("echeances_locatives", "montant_loyer", "DECIMAL(10,2) NULL AFTER montant"),
        ("echeances_locatives", "montant_charges", "DECIMAL(10,2) NULL AFTER montant_loyer"),
    ]
    for table, colonne, definition in ajouts:
        colonnes = set(conn.execute(text("SELECT column_name FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name=:table"), {"table": table}).scalars())
        if colonnes and colonne not in colonnes:
            conn.execute(text(f"ALTER TABLE `{table}` ADD COLUMN `{colonne}` {definition}"))


COLONNES_CONTRAT = [
    ("baux", "lieu_signature", "VARCHAR(120) NULL"),
    ("baux", "mode_paiement", "VARCHAR(80) NULL"),
    ("baux", "autres_preneurs", "TEXT NULL"),
    ("baux", "travaux_depuis_dernier_bail", "TEXT NULL"),
    ("baux", "garantie_type", "VARCHAR(80) NULL"),
    ("baux", "garant", "VARCHAR(255) NULL"),
    ("baux", "servitude_residence_principale", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("baux", "loyer_precedent", "DECIMAL(10,2) NULL"),
    ("baux", "date_loyer_precedent", "DATE NULL"),
    # Consolidation juridique du bail (12/12/2026)
    ("baux", "relation_preneurs", "VARCHAR(40) NULL"),
    ("baux", "statut_locataire", "VARCHAR(40) NULL"),
    ("baux", "assurance_loyers_impayes", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("baux", "logement_vacant_18_mois", "BOOLEAN NULL"),
    ("baux", "date_revision_precedent", "DATE NULL"),
    ("biens", "equipements_cuisine", "TEXT NULL"),
    ("biens", "equipements_sanitaires", "TEXT NULL"),
    ("biens", "parties_communes", "TEXT NULL"),
    ("biens", "permis_de_louer", "VARCHAR(40) NULL"),
    ("documents_locatifs", "date_expiration", "DATE NULL"),
    ("documents_locatifs", "notes", "VARCHAR(255) NULL"),
]


def _ajouter_colonnes(conn, colonnes_a_ajouter) -> None:
    """Ajoute les colonnes manquantes (idempotent)."""
    for table, colonne, definition in colonnes_a_ajouter:
        colonnes = set(conn.execute(text("SELECT column_name FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name=:table"), {"table": table}).scalars())
        if colonnes and colonne not in colonnes:
            conn.execute(text(f"ALTER TABLE `{table}` ADD COLUMN `{colonne}` {definition}"))


def _migrer_dpe_vers_documents_bien(conn) -> None:
    """Reprend une seule fois les DPE déposés sur les fiches des biens dans les documents du logement."""
    nom = "dpe_vers_documents_bien"
    if conn.execute(text("SELECT COUNT(*) FROM migrations_appliquees WHERE nom=:nom"), {"nom": nom}).scalar():
        return
    racine = Path(__file__).resolve().parents[1]
    anciens = conn.execute(text(
        "SELECT bien_id, nom_fichier, chemin_fichier, contenu, mime_type, date_expiration, depose_le FROM diagnostics_logement WHERE type_diagnostic='DPE'"
    )).mappings().all()
    for ancien in anciens:
        chemin = (ancien["chemin_fichier"] or "").replace("\\", "/") or f"data/diagnostics/bien_{ancien['bien_id']}_dpe_{re.sub(r'[^a-zA-Z0-9._-]', '_', ancien['nom_fichier'])}"
        fichier = racine / chemin
        if not fichier.is_file():
            fichier.parent.mkdir(parents=True, exist_ok=True)
            fichier.write_bytes(ancien["contenu"])
        conn.execute(text(
            """INSERT INTO documents_bien (bien_id,type_document,nom_fichier,chemin_fichier,mime_type,taille_octets,date_expiration,notes,cree_le)
               VALUES (:bien_id,'DPE',:nom,:chemin,:mime,:taille,:expiration,'Repris de la fiche du bien',:cree_le)"""
        ), {"bien_id": ancien["bien_id"], "nom": ancien["nom_fichier"], "chemin": chemin, "mime": ancien["mime_type"],
            "taille": len(ancien["contenu"] or b""), "expiration": ancien["date_expiration"], "cree_le": ancien["depose_le"]})
    conn.execute(text("INSERT INTO migrations_appliquees (nom) VALUES (:nom)"), {"nom": nom})


def _migrer_caf_vers_previsions(conn) -> None:
    """Reprend une seule fois le montant CAF des fiches locataires dans l'historique par bail.

    L'ancien champ ``locataires.montant_caf_mensuel`` est conservé tel quel
    (aucune donnée supprimée) mais n'est plus utilisé par l'application.
    """
    nom = "caf_previsions_depuis_locataires"
    if conn.execute(text("SELECT COUNT(*) FROM migrations_appliquees WHERE nom=:nom"), {"nom": nom}).scalar():
        return
    conn.execute(text(
        """INSERT IGNORE INTO caf_previsions (bail_id, mois_effet, montant, notes)
           SELECT b.id, DATE_SUB(b.date_debut, INTERVAL DAYOFMONTH(b.date_debut) - 1 DAY),
                  t.montant_caf_mensuel, 'Reprise du montant de la fiche locataire'
           FROM baux b JOIN locataires t ON t.id=b.locataire_id
           WHERE t.montant_caf_mensuel > 0"""
    ))
    conn.execute(text("INSERT INTO migrations_appliquees (nom) VALUES (:nom)"), {"nom": nom})


def _migrer_ventilation_echeances(conn) -> None:
    """Ventile une seule fois les anciennes échéances entre loyer et charges.

    Le premier mois (souvent au prorata) est ventilé proportionnellement ; les
    autres mois reprennent les charges du bail, le reste étant le loyer.
    """
    nom = "echeances_ventilation_loyer_charges"
    if conn.execute(text("SELECT COUNT(*) FROM migrations_appliquees WHERE nom=:nom"), {"nom": nom}).scalar():
        return
    conn.execute(text(
        """UPDATE echeances_locatives e JOIN baux b ON b.id=e.bail_id
           SET e.montant_charges = CASE
                 WHEN e.mois_concerne = DATE_SUB(b.date_debut, INTERVAL DAYOFMONTH(b.date_debut) - 1 DAY)
                      AND (b.loyer_mensuel + b.charges_mensuelles) > 0
                   THEN ROUND(e.montant * b.charges_mensuelles / (b.loyer_mensuel + b.charges_mensuelles), 2)
                 ELSE LEAST(b.charges_mensuelles, e.montant) END
           WHERE e.type_echeance='Loyer' AND e.montant_charges IS NULL"""
    ))
    conn.execute(text(
        """UPDATE echeances_locatives SET montant_loyer = montant - montant_charges
           WHERE type_echeance='Loyer' AND montant_loyer IS NULL AND montant_charges IS NOT NULL"""
    ))
    conn.execute(text("INSERT INTO migrations_appliquees (nom) VALUES (:nom)"), {"nom": nom})


def _sql_caf_prevue(alias_bail: str, parametre_mois: str) -> str:
    """Sous-requête du montant CAF prévu d'un bail pour un mois (dernière valeur en vigueur)."""
    return f"""COALESCE((SELECT cp.montant FROM caf_previsions cp
                 WHERE cp.bail_id={alias_bail}.id AND cp.mois_effet <= {parametre_mois}
                 ORDER BY cp.mois_effet DESC LIMIT 1), 0)"""


def initialise_database() -> None:
    """Crée les tables au premier démarrage, sans écraser les données."""
    statements = [
        """CREATE TABLE IF NOT EXISTS biens (
            id INT AUTO_INCREMENT PRIMARY KEY,
            nom VARCHAR(150) NOT NULL,
            type_bien ENUM('Appartement','Meublé','Garage') NOT NULL DEFAULT 'Appartement',
            adresse VARCHAR(255) NOT NULL,
            numero_voie VARCHAR(20), voie VARCHAR(200), complement_adresse VARCHAR(200),
            batiment VARCHAR(50), escalier VARCHAR(50), porte_lot VARCHAR(50),
            etage VARCHAR(50),
            dpe CHAR(1),
            depenses_energie_min DECIMAL(10,2), depenses_energie_max DECIMAL(10,2), annee_reference_energie SMALLINT,
            loyer_base DECIMAL(10,2),
            identifiant_fiscal VARCHAR(30), type_habitat VARCHAR(80), regime_juridique VARCHAR(80),
            periode_construction VARCHAR(80), parties_annexes TEXT, equipements TEXT,
            chauffage VARCHAR(100), eau_chaude VARCHAR(100), acces_communication TEXT,
            destination_locative VARCHAR(150),
            code_postal VARCHAR(12), ville VARCHAR(100),
            nombre_pieces DECIMAL(4,1), surface DECIMAL(8,2),
            notes TEXT, actif BOOLEAN NOT NULL DEFAULT TRUE,
            cree_le TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS locataires (
            id INT AUTO_INCREMENT PRIMARY KEY,
            prenom VARCHAR(100) NOT NULL, nom VARCHAR(100) NOT NULL,
            date_naissance DATE NULL, pays_naissance VARCHAR(100) NULL, montant_caf_mensuel DECIMAL(10,2) NULL,
            email VARCHAR(150), telephone VARCHAR(50),
            adresse_actuelle VARCHAR(255), notes TEXT,
            actif BOOLEAN NOT NULL DEFAULT TRUE,
            cree_le TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS baux (
            id INT AUTO_INCREMENT PRIMARY KEY,
            bien_id INT NOT NULL, locataire_id INT NOT NULL,
            date_debut DATE NOT NULL, date_signature DATE NULL, date_fin DATE NULL,
            date_reception_preavis DATE NULL, mode_reception_preavis VARCHAR(80), auteur_preavis VARCHAR(80),
            date_fin_preavis DATE NULL, motif_fin VARCHAR(150), notes_fin TEXT,
            loyer_mensuel DECIMAL(10,2) NOT NULL,
            charges_mensuelles DECIMAL(10,2) NOT NULL DEFAULT 0, mode_charges VARCHAR(80),
            jour_paiement TINYINT NOT NULL DEFAULT 5, periodicite_paiement VARCHAR(40), terme_paiement VARCHAR(40),
            depot_garantie DECIMAL(10,2) NOT NULL DEFAULT 0, premiere_echeance DECIMAL(10,2), periode_premiere_echeance VARCHAR(100),
            reference_caf VARCHAR(100), notes TEXT, conditions_particulieres TEXT,
            zone_tendue BOOLEAN NOT NULL DEFAULT FALSE, encadrement_loyer BOOLEAN NOT NULL DEFAULT FALSE,
            loyer_reference DECIMAL(10,2), loyer_reference_majore DECIMAL(10,2), complement_loyer DECIMAL(10,2), justification_complement TEXT,
            clause_revision_loyer BOOLEAN NOT NULL DEFAULT FALSE,
            date_revision_loyer DATE NULL,
            date_dernier_renouvellement DATE NULL,
            zone_irl VARCHAR(20) NOT NULL DEFAULT 'Métropole',
            indice_irl_reference DECIMAL(8,2) NULL,
            periode_irl_reference VARCHAR(20) NULL,
            actif BOOLEAN NOT NULL DEFAULT TRUE,
            cree_le TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT fk_bail_bien FOREIGN KEY (bien_id) REFERENCES biens(id),
            CONSTRAINT fk_bail_locataire FOREIGN KEY (locataire_id) REFERENCES locataires(id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS paiements (
            id INT AUTO_INCREMENT PRIMARY KEY,
            bail_id INT NOT NULL, date_paiement DATE NOT NULL,
            montant DECIMAL(10,2) NOT NULL,
            origine_paiement ENUM('Locataire','CAF','Autre') NOT NULL DEFAULT 'Locataire',
            reference VARCHAR(255), identifiant_transaction VARCHAR(180) NULL UNIQUE,
            mois_concerne DATE NULL, notes TEXT,
            cree_le TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT fk_paiement_bail FOREIGN KEY (bail_id) REFERENCES baux(id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS echeances_locatives (
            id INT AUTO_INCREMENT PRIMARY KEY,
            bail_id INT NOT NULL,
            date_echeance DATE NOT NULL,
            mois_concerne DATE NOT NULL,
            type_echeance VARCHAR(40) NOT NULL,
            montant DECIMAL(10,2) NOT NULL,
            montant_loyer DECIMAL(10,2) NULL, montant_charges DECIMAL(10,2) NULL,
            libelle VARCHAR(255) NULL,
            cree_le TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE KEY uq_echeance_bail (bail_id, type_echeance, mois_concerne),
            CONSTRAINT fk_echeance_bail FOREIGN KEY (bail_id) REFERENCES baux(id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS parametres_sci (
            id TINYINT PRIMARY KEY,
            denomination_sociale VARCHAR(180) NOT NULL,
            forme_juridique VARCHAR(80) NOT NULL DEFAULT 'SCI', nature_sci VARCHAR(30), representant_legal VARCHAR(180),
            siren VARCHAR(14), siret VARCHAR(20), capital_social VARCHAR(80), rcs VARCHAR(150),
            adresse_siege TEXT, email VARCHAR(150), telephone VARCHAR(50),
            mis_a_jour_le TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS indices_irl (
            id INT AUTO_INCREMENT PRIMARY KEY,
            zone_irl VARCHAR(20) NOT NULL,
            annee SMALLINT NOT NULL,
            trimestre TINYINT NOT NULL,
            valeur DECIMAL(8,2) NOT NULL,
            date_publication DATE NULL,
            source VARCHAR(255),
            cree_le TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE KEY uq_indice_irl (zone_irl, annee, trimestre)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS revisions_loyer (
            id INT AUTO_INCREMENT PRIMARY KEY,
            bail_id INT NOT NULL,
            date_revision DATE NOT NULL,
            date_effet DATE NOT NULL,
            indice_ancien DECIMAL(8,2) NOT NULL,
            indice_nouveau DECIMAL(8,2) NOT NULL,
            periode_indice_ancien VARCHAR(20) NULL,
            periode_indice_nouveau VARCHAR(20) NULL,
            loyer_avant DECIMAL(10,2) NOT NULL,
            loyer_apres DECIMAL(10,2) NOT NULL,
            variation DECIMAL(10,2) NOT NULL,
            statut ENUM('Brouillon','Lettre préparée','Appliquée','Abandonnée') NOT NULL DEFAULT 'Brouillon',
            lettre_generee_le TIMESTAMP NULL,
            notes TEXT,
            cree_le TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT fk_revision_bail FOREIGN KEY (bail_id) REFERENCES baux(id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS annexes_bail (
            id INT AUTO_INCREMENT PRIMARY KEY, bail_id INT NOT NULL,
            type_annexe VARCHAR(100) NOT NULL, statut ENUM('requise','non applicable','présente','manquante','expirée') NOT NULL DEFAULT 'manquante',
            date_expiration DATE NULL, nom_fichier VARCHAR(255) NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE KEY uq_annexe_bail (bail_id,type_annexe),
            CONSTRAINT fk_annexe_bail FOREIGN KEY (bail_id) REFERENCES baux(id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS archives_baux (
            id INT AUTO_INCREMENT PRIMARY KEY, bail_id INT NOT NULL, version_juridique VARCHAR(80) NOT NULL,
            mode_generation ENUM('brouillon','final') NOT NULL, hash_contenu CHAR(64) NOT NULL,
            pdf LONGBLOB NOT NULL, rapport_controle TEXT, genere_le TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT fk_archive_bail FOREIGN KEY (bail_id) REFERENCES baux(id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS etats_des_lieux (
            id INT AUTO_INCREMENT PRIMARY KEY, bail_id INT NOT NULL, sortie BOOLEAN NOT NULL DEFAULT FALSE,
            date_etat DATE NULL, contenu LONGTEXT NOT NULL, modifie_le TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            UNIQUE KEY uq_etat_des_lieux (bail_id,sortie),
            CONSTRAINT fk_etat_des_lieux_bail FOREIGN KEY (bail_id) REFERENCES baux(id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS documents_locatifs (
            id INT AUTO_INCREMENT PRIMARY KEY, bail_id INT NOT NULL, locataire_id INT NOT NULL,
            type_document VARCHAR(80) NOT NULL, nom_fichier VARCHAR(255) NOT NULL,
            chemin_fichier VARCHAR(500) NOT NULL, mime_type VARCHAR(120), taille_octets INT,
            cree_le TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE KEY uq_document_classement (bail_id,type_document,nom_fichier),
            CONSTRAINT fk_document_bail FOREIGN KEY (bail_id) REFERENCES baux(id),
            CONSTRAINT fk_document_locataire FOREIGN KEY (locataire_id) REFERENCES locataires(id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS documents_locataire (
            id INT AUTO_INCREMENT PRIMARY KEY, locataire_id INT NOT NULL,
            type_document VARCHAR(80) NOT NULL, nom_fichier VARCHAR(255) NOT NULL,
            chemin_fichier VARCHAR(500) NOT NULL, mime_type VARCHAR(120), taille_octets INT,
            cree_le TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE KEY uq_document_locataire (locataire_id,type_document,nom_fichier),
            CONSTRAINT fk_document_identite_locataire FOREIGN KEY (locataire_id) REFERENCES locataires(id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS releves_bancaires (
            id INT AUTO_INCREMENT PRIMARY KEY, empreinte CHAR(64) NOT NULL UNIQUE,
            nom_fichier VARCHAR(255) NOT NULL, chemin_fichier VARCHAR(500) NOT NULL,
            date_debut DATE NULL, date_fin DATE NULL, nombre_operations INT NOT NULL DEFAULT 0,
            total_credits DECIMAL(12,2) NOT NULL DEFAULT 0, colonnes TEXT,
            cree_le TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS caf_previsions (
            id INT AUTO_INCREMENT PRIMARY KEY, bail_id INT NOT NULL,
            mois_effet DATE NOT NULL, montant DECIMAL(10,2) NOT NULL, notes VARCHAR(255) NULL,
            cree_le TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE KEY uq_caf_prevision (bail_id, mois_effet),
            CONSTRAINT fk_caf_prevision_bail FOREIGN KEY (bail_id) REFERENCES baux(id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS migrations_appliquees (
            nom VARCHAR(100) PRIMARY KEY, appliquee_le TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS diagnostics_logement (
            id INT AUTO_INCREMENT PRIMARY KEY, bien_id INT NOT NULL,
            type_diagnostic VARCHAR(50) NOT NULL, nom_fichier VARCHAR(255) NOT NULL,
            chemin_fichier VARCHAR(500), contenu LONGBLOB NOT NULL, mime_type VARCHAR(100), date_expiration DATE NULL,
            depose_le TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE KEY uq_diagnostic_bien (bien_id,type_diagnostic),
            CONSTRAINT fk_diagnostic_bien FOREIGN KEY (bien_id) REFERENCES biens(id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS documents_bien (
            id INT AUTO_INCREMENT PRIMARY KEY, bien_id INT NULL,
            type_document VARCHAR(80) NOT NULL, nom_fichier VARCHAR(255) NOT NULL,
            chemin_fichier VARCHAR(500) NOT NULL, mime_type VARCHAR(120), taille_octets INT,
            date_realisation DATE NULL, date_expiration DATE NULL, notes VARCHAR(255) NULL,
            cree_le TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            KEY idx_documents_bien (bien_id, type_document),
            CONSTRAINT fk_document_bien FOREIGN KEY (bien_id) REFERENCES biens(id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    ]
    with get_engine().begin() as conn:
        _migrer_noms_anglophones(conn)
        for statement in statements:
            conn.execute(text(statement))
        _ajouter_colonnes(conn, COLONNES_CONTRAT)
        _migrer_dpe_vers_documents_bien(conn)
        _migrer_caf_vers_previsions(conn)
        _migrer_ventilation_echeances(conn)
        conn.execute(text("""INSERT IGNORE INTO indices_irl (zone_irl,annee,trimestre,valeur,date_publication,source) VALUES
            ('Métropole',2024,1,143.46,'2024-06-01','INSEE'), ('Métropole',2024,2,145.17,'2024-07-18','INSEE'),
            ('Métropole',2024,3,144.51,'2024-10-16','INSEE'), ('Métropole',2024,4,144.64,'2025-01-16','INSEE'),
            ('Métropole',2025,1,145.47,'2025-04-16','INSEE'), ('Métropole',2025,2,146.68,'2025-07-13','INSEE'),
            ('Métropole',2025,3,145.77,'2025-10-17','INSEE'), ('Métropole',2025,4,145.78,'2026-01-16','INSEE'),
            ('Métropole',2026,1,146.60,'2026-04-16','INSEE'), ('Corse',2026,1,142.38,'2026-04-16','INSEE'),
            ('Outre-mer',2026,1,143.78,'2026-04-16','INSEE'),
            ('Métropole',2026,2,148.37,'2026-07-12','INSEE'), ('Métropole',2026,3,148.06,'2026-10-16','INSEE'),
            ('Corse',2025,3,141.58,'2025-10-17','INSEE'), ('Corse',2026,3,143.80,'2026-10-16','INSEE'),
            ('Outre-mer',2025,3,142.97,'2025-10-17','INSEE'), ('Outre-mer',2026,3,145.21,'2026-10-16','INSEE')"""))
        _aligner_publications_irl_jo(conn)


# Dates de publication au Journal officiel des IRL amorcés (tableau ANIL de l'IRL, relevé le 12/12/2026).
# Seules les lignes portant encore l'ancienne date d'amorçage sont corrigées : un import INSEE (DATE_JO) reste prioritaire.
_PUBLICATIONS_IRL_JO = [
    (2024, 1, "2024-04-12", "2024-06-01"), (2024, 2, "2024-07-12", "2024-07-18"), (2024, 3, "2024-10-15", "2024-10-16"),
    (2024, 4, "2025-01-15", "2025-01-16"), (2025, 1, "2025-04-15", "2025-04-16"), (2025, 2, "2025-07-11", "2025-07-13"),
    (2025, 3, "2025-10-15", "2025-10-17"), (2025, 3, "2025-10-16", "2025-10-17"),
    (2025, 4, "2026-01-15", "2026-01-16"), (2026, 1, "2026-04-15", "2026-04-16"),
]


def _aligner_publications_irl_jo(conn) -> None:
    for annee, trimestre, ancienne, jo in _PUBLICATIONS_IRL_JO:
        conn.execute(text(
            """UPDATE indices_irl SET date_publication=:jo WHERE source='INSEE' AND annee=:annee
               AND trimestre=:trimestre AND date_publication=:ancienne"""
        ), {"jo": jo, "annee": annee, "trimestre": trimestre, "ancienne": ancienne})


def query(sql: str, params: dict | None = None) -> pd.DataFrame:
    return pd.read_sql(text(sql), get_engine(), params=params or {})


def execute(sql: str, params: dict | None = None) -> None:
    with get_engine().begin() as conn:
        conn.execute(text(sql), params or {})


def execute_insert_id(sql: str, params: dict | None = None) -> int:
    with get_engine().begin() as conn:
        result = conn.execute(text(sql), params or {})
        return int(result.lastrowid)


def scalar(sql: str, params: dict | None = None):
    with get_engine().connect() as conn:
        return conn.execute(text(sql), params or {}).scalar()


def transaction_deja_importee(identifiant: str) -> bool:
    """Indique si une opération bancaire, y compris une CAF répartie, existe déjà."""
    return bool(scalar(
        """SELECT COUNT(*) FROM paiements
           WHERE identifiant_transaction=:identifiant
              OR LEFT(identifiant_transaction, CHAR_LENGTH(:prefixe))=:prefixe""",
        {"identifiant": identifiant, "prefixe": f"{identifiant}-caf-"},
    ))


def first_day(value: date) -> date:
    return value.replace(day=1)


def _next_month(value: date) -> date:
    """Retourne le premier jour du mois suivant."""
    return date(value.year + (value.month == 12), (value.month % 12) + 1, 1)


def _payment_due_date(month: date, start_date: date, payment_day: int) -> date:
    """Calcule la date à laquelle une échéance mensuelle devient exigible."""
    day = min(max(int(payment_day or 5), 1), monthrange(month.year, month.month)[1])
    due_date = date(month.year, month.month, day)
    return max(due_date, start_date) if month == first_day(start_date) else due_date


def calculer_echeance(month: date, start_date: date, end_date: date | None, rent: float,
                      charges: float, first_amount: float | None = None) -> tuple[float, float, float]:
    """Montant dû pour un mois (total, loyer, charges).

    - premier mois : première échéance saisie au bail (prorata d'entrée) ;
    - dernier mois : prorata des jours jusqu'à la date de fin du bail ;
    - sinon : loyer et charges du bail.
    """
    full = round(float(rent or 0) + float(charges or 0), 2)
    days_in_month = monthrange(month.year, month.month)[1]
    first_month = month == first_day(start_date)
    last_month = end_date is not None and month == first_day(end_date) and end_date.day < days_in_month
    if first_month and last_month:
        total = round(full * (end_date.day - start_date.day + 1) / days_in_month, 2)
    elif last_month:
        total = round(full * end_date.day / days_in_month, 2)
    elif first_month and first_amount is not None and not pd.isna(first_amount):
        total = round(float(first_amount), 2)
    else:
        total = full
    loyer = round(total * float(rent or 0) / full, 2) if full else total
    return total, loyer, round(total - loyer, 2)


def creer_echeances_locatives(reference_date: date | None = None) -> int:
    """Crée une seule fois les débits devenus exigibles à la date de référence.

    Les paiements restent les crédits du compte. Cette fonction est idempotente :
    elle peut être appelée à chaque ouverture de l'application sans dupliquer une
    échéance déjà créée.
    """
    reference_date = reference_date or date.today()
    baux = query(
        """SELECT id, date_debut, date_fin, loyer_mensuel, charges_mensuelles,
                  jour_paiement, depot_garantie, premiere_echeance
           FROM baux WHERE date_debut <= :reference_date""",
        {"reference_date": reference_date},
    )
    created = 0
    with get_engine().begin() as conn:
        for _, bail in baux.iterrows():
            start_date = bail.date_debut
            end_date = bail.date_fin if not pd.isna(bail.date_fin) else reference_date
            last_date = min(end_date, reference_date)
            if last_date < start_date:
                continue

            deposit = float(bail.depot_garantie or 0)
            if deposit > 0 and start_date <= reference_date:
                result = conn.execute(text(
                    """INSERT IGNORE INTO echeances_locatives
                       (bail_id,date_echeance,mois_concerne,type_echeance,montant,libelle)
                       VALUES (:bail_id,:due_date,:month,'Dépôt de garantie',:amount,'Dépôt de garantie')"""
                ), {"bail_id": int(bail.id), "due_date": start_date,
                    "month": first_day(start_date), "amount": deposit})
                created += result.rowcount

            month = first_day(start_date)
            last_month = first_day(last_date)
            while month <= last_month:
                due_date = _payment_due_date(month, start_date, int(bail.jour_paiement or 5))
                if due_date <= reference_date:
                    amount, rent_part, charges_part = calculer_echeance(
                        month, start_date, None if pd.isna(bail.date_fin) else bail.date_fin,
                        bail.loyer_mensuel, bail.charges_mensuelles, bail.premiere_echeance,
                    )
                    result = conn.execute(text(
                        """INSERT IGNORE INTO echeances_locatives
                           (bail_id,date_echeance,mois_concerne,type_echeance,montant,montant_loyer,montant_charges,libelle)
                           VALUES (:bail_id,:due_date,:month,'Loyer',:amount,:rent,:charges,:label)"""
                    ), {"bail_id": int(bail.id), "due_date": due_date, "month": month,
                        "amount": amount, "rent": rent_part, "charges": charges_part,
                        "label": f"Loyer et charges — {month.strftime('%m/%Y')}"})
                    created += result.rowcount
                month = _next_month(month)
    return created


def property_options(active_only: bool = False) -> pd.DataFrame:
    clause = "WHERE actif = TRUE" if active_only else ""
    return query(f"SELECT id, nom AS name, type_bien AS property_type, adresse AS address, etage AS floor, dpe, loyer_base AS base_rent, identifiant_fiscal, type_habitat, regime_juridique, periode_construction, parties_annexes, equipements, equipements_cuisine, equipements_sanitaires, parties_communes, permis_de_louer, chauffage, eau_chaude, acces_communication, destination_locative, numero_voie, voie, complement_adresse, batiment, escalier, porte_lot, depenses_energie_min, depenses_energie_max, annee_reference_energie, code_postal AS postal_code, ville AS city, nombre_pieces AS rooms, surface, notes, actif AS active FROM biens {clause} ORDER BY nom")


def tenant_options(active_only: bool = False) -> pd.DataFrame:
    clause = "WHERE actif = TRUE" if active_only else ""
    return query(f"SELECT id, prenom AS first_name, nom AS last_name, date_naissance AS birth_date, pays_naissance AS birth_country, montant_caf_mensuel AS caf_monthly_amount, email, telephone AS phone, adresse_actuelle AS current_address, notes, actif AS active FROM locataires {clause} ORDER BY nom, prenom")


def leases_for_month(month: date) -> pd.DataFrame:
    return query(
        """SELECT l.id, l.locataire_id, l.loyer_mensuel AS monthly_rent, l.charges_mensuelles AS monthly_charges,
                  l.jour_paiement AS payment_day, l.date_debut AS start_date, l.date_fin AS end_date,
                  p.nom AS property_name, p.type_bien AS property_type, p.adresse AS address,
                  t.prenom AS first_name, t.nom AS last_name, t.email, t.telephone AS phone,
                  """ + _sql_caf_prevue("l", ":month") + """ AS caf_planned,
                  COALESCE((SELECT SUM(pa.montant) FROM paiements pa
                    WHERE pa.bail_id = l.id AND pa.mois_concerne = :month
                      AND pa.origine_paiement = 'CAF'), 0) AS caf_paid,
                  COALESCE((SELECT SUM(pa.montant) FROM paiements pa
                    WHERE pa.bail_id = l.id AND pa.mois_concerne = :month
                      AND pa.origine_paiement = 'Locataire'), 0) AS tenant_paid,
                  COALESCE((SELECT SUM(e.montant) FROM echeances_locatives e
                    WHERE e.bail_id = l.id AND e.mois_concerne = :month
                      AND e.type_echeance = 'Loyer'), 0) AS due_amount,
                  (SELECT SUM(e.montant_loyer) FROM echeances_locatives e
                    WHERE e.bail_id = l.id AND e.mois_concerne = :month AND e.type_echeance = 'Loyer') AS due_rent,
                  (SELECT SUM(e.montant_charges) FROM echeances_locatives e
                    WHERE e.bail_id = l.id AND e.mois_concerne = :month AND e.type_echeance = 'Loyer') AS due_charges,
                  COALESCE((SELECT SUM(pa.montant) FROM paiements pa
                    WHERE pa.bail_id = l.id AND pa.mois_concerne = :month), 0) AS paid_amount
           FROM baux l JOIN biens p ON p.id=l.bien_id JOIN locataires t ON t.id=l.locataire_id
           WHERE l.date_debut <= LAST_DAY(:month)
             AND (l.date_fin IS NULL OR l.date_fin >= :month)
           ORDER BY p.nom, t.nom""",
        {"month": first_day(month)},
    )


def allocations_caf_mensuelles(month: date) -> pd.DataFrame:
    """Retourne, pour chaque bail couvrant le mois, la CAF prévue et la CAF créditée.

    ``caf_bank`` regroupe les écritures issues d'un relevé bancaire, ``caf_other``
    les saisies manuelles et ajustements ; ``caf_paid`` est leur total.
    """
    return query(
        """SELECT l.id AS bail_id, l.actif AS active, p.nom AS property_name, t.prenom AS first_name, t.nom AS last_name,
                  """ + _sql_caf_prevue("l", ":month") + """ AS caf_planned,
                  COALESCE((SELECT SUM(pa.montant) FROM paiements pa
                            WHERE pa.bail_id=l.id AND pa.origine_paiement='CAF' AND pa.mois_concerne=:month
                              AND pa.identifiant_transaction IS NOT NULL), 0) AS caf_bank,
                  COALESCE((SELECT SUM(pa.montant) FROM paiements pa
                            WHERE pa.bail_id=l.id AND pa.origine_paiement='CAF' AND pa.mois_concerne=:month
                              AND pa.identifiant_transaction IS NULL), 0) AS caf_other
           FROM baux l JOIN biens p ON p.id=l.bien_id JOIN locataires t ON t.id=l.locataire_id
           WHERE l.date_debut <= LAST_DAY(:month)
             AND (l.date_fin IS NULL OR l.date_fin >= :month)
           ORDER BY p.nom, t.nom""",
        {"month": first_day(month)},
    ).assign(caf_paid=lambda data: data["caf_bank"].astype(float) + data["caf_other"].astype(float))


def montant_caf_bancaire(mois: date) -> float:
    """Retourne la CAF issue des écritures importées depuis un relevé bancaire."""
    value = scalar(
        """SELECT COALESCE(SUM(montant), 0) FROM paiements
           WHERE origine_paiement='CAF' AND mois_concerne=:month
             AND identifiant_transaction IS NOT NULL""",
        {"month": first_day(mois)},
    )
    return float(value or 0)


def _est_part_de_virement(row) -> bool:
    return "-caf-" in str(row["identifiant_transaction"] or "")


def _est_ajustement_caf(row) -> bool:
    return row["identifiant_transaction"] is None and str(row["reference"] or "").startswith("Ajustement CAF")


def ajuster_allocations_caf(mois: date, allocations: dict[int, float], date_paiement: date,
                            mettre_a_jour_previsions: bool = False) -> tuple[int, int]:
    """Fixe la CAF retenue pour chaque bail d'un mois, sans multiplier les écritures.

    Les virements CAF groupés du mois sont répartis à nouveau entre les baux
    (chaque virement garde son montant bancaire exact) : une seule écriture par
    locataire et par virement. Une écriture « Ajustement CAF » n'est créée que
    pour un écart réel avec la banque, au plus une par bail et par mois ; les
    anciens ajustements du mois sont remplacés.

    Les montants prévus ne sont modifiés que sur demande explicite, et alors à
    partir du mois ajusté seulement. Retourne (baux modifiés, prévisions mises à jour).
    """
    mois = first_day(mois)
    with get_engine().begin() as conn:
        rows = conn.execute(text(
            """SELECT id, bail_id, montant, identifiant_transaction, reference, date_paiement
               FROM paiements WHERE origine_paiement='CAF' AND mois_concerne=:month ORDER BY id"""
        ), {"month": mois}).mappings().all()
        current: dict[int, float] = {}
        others: dict[int, float] = {}
        transfers: dict[str, dict] = {}
        for row in rows:
            bail_id, amount = int(row["bail_id"]), float(row["montant"])
            current[bail_id] = round(current.get(bail_id, 0.0) + amount, 2)
            if _est_part_de_virement(row):
                prefix = str(row["identifiant_transaction"]).rsplit("-caf-", 1)[0]
                transfer = transfers.setdefault(prefix, {"amount": 0.0, "rows": {}, "date": row["date_paiement"], "reference": row["reference"]})
                transfer["amount"] = round(transfer["amount"] + amount, 2)
                transfer["rows"][bail_id] = row
            elif not _est_ajustement_caf(row):
                others[bail_id] = round(others.get(bail_id, 0.0) + amount, 2)

        targets = {int(bail_id): round(float(value), 2) for bail_id, value in allocations.items()}
        for transfer in transfers.values():
            for bail_id in transfer["rows"]:
                targets.setdefault(bail_id, current.get(bail_id, 0.0))

        wanted = {bail_id: max(round(target - others.get(bail_id, 0.0), 2), 0.0) for bail_id, target in targets.items()}
        edited = sorted((bail_id for bail_id in targets if abs(targets[bail_id] - current.get(bail_id, 0.0)) >= 0.005),
                        key=lambda bail_id: -abs(targets[bail_id] - current.get(bail_id, 0.0)))
        parts, _ = reventiler_virements(wanted, [(prefix, transfer["amount"]) for prefix, transfer in transfers.items()], edited)
        transfer_totals: dict[int, float] = {bail_id: 0.0 for bail_id in targets}
        if parts:
            for prefix, split in parts.items():
                transfer = transfers[prefix]
                for bail_id, amount in split.items():
                    transfer_totals[bail_id] = round(transfer_totals[bail_id] + amount, 2)
                    existing = transfer["rows"].get(bail_id)
                    if existing is not None and amount < 0.005:
                        conn.execute(text("DELETE FROM paiements WHERE id=:id"), {"id": existing["id"]})
                    elif existing is not None and abs(float(existing["montant"]) - amount) >= 0.005:
                        conn.execute(text("UPDATE paiements SET montant=:amount WHERE id=:id"), {"amount": amount, "id": existing["id"]})
                    elif existing is None and amount >= 0.005:
                        conn.execute(text(
                            """INSERT INTO paiements (bail_id,date_paiement,montant,origine_paiement,reference,identifiant_transaction,mois_concerne)
                               VALUES (:bail_id,:payment_date,:amount,'CAF',:reference,:transaction_id,:month)"""
                        ), {"bail_id": bail_id, "payment_date": transfer["date"], "amount": amount, "reference": transfer["reference"],
                            "transaction_id": f"{prefix}-caf-{bail_id}", "month": mois})
        else:
            for transfer in transfers.values():
                for bail_id, row in transfer["rows"].items():
                    transfer_totals[bail_id] = round(transfer_totals.get(bail_id, 0.0) + float(row["montant"]), 2)

        adjustment_ids = [row["id"] for row in rows if _est_ajustement_caf(row) and int(row["bail_id"]) in targets]
        for adjustment_id in adjustment_ids:
            conn.execute(text("DELETE FROM paiements WHERE id=:id"), {"id": adjustment_id})
        for bail_id, target in targets.items():
            gap = round(target - others.get(bail_id, 0.0) - transfer_totals.get(bail_id, 0.0), 2)
            if abs(gap) >= 0.005:
                conn.execute(text(
                    """INSERT INTO paiements (bail_id,date_paiement,montant,origine_paiement,reference,mois_concerne)
                       VALUES (:bail_id,:payment_date,:amount,'CAF',:reference,:month)"""
                ), {"bail_id": bail_id, "payment_date": date_paiement, "amount": gap,
                    "month": mois, "reference": f"Ajustement CAF — {mois.strftime('%m/%Y')}"})
        changes = sum(1 for bail_id, target in targets.items() if abs(target - current.get(bail_id, 0.0)) >= 0.005)

        planned_updates = 0
        if mettre_a_jour_previsions:
            for bail_id, target in targets.items():
                planned = conn.execute(text(
                    "SELECT " + _sql_caf_prevue("b", ":month") + " FROM baux b WHERE b.id=:bail_id"
                ), {"bail_id": bail_id, "month": mois}).scalar()
                if abs(target - float(planned or 0)) >= 0.005:
                    conn.execute(text(
                        """INSERT INTO caf_previsions (bail_id, mois_effet, montant, notes)
                           VALUES (:bail_id, :month, :amount, :notes)
                           ON DUPLICATE KEY UPDATE montant=VALUES(montant), notes=VALUES(notes)"""
                    ), {"bail_id": bail_id, "month": mois, "amount": target,
                        "notes": f"Mis à jour depuis la ventilation de {mois.strftime('%m/%Y')}"})
                    planned_updates += 1
    return changes, planned_updates


def regrouper_ajustements_caf() -> int:
    """Intègre les anciens ajustements CAF aux virements répartis, mois par mois.

    Le total CAF de chaque bail et de chaque mois reste identique ; les
    ajustements devenus inutiles (simples corrections de répartition) sont
    supprimés. Retourne le nombre d'écritures en moins.
    """
    before = int(scalar("SELECT COUNT(*) FROM paiements WHERE origine_paiement='CAF'") or 0)
    months = query("""SELECT DISTINCT mois_concerne FROM paiements
                      WHERE origine_paiement='CAF' AND identifiant_transaction IS NULL
                        AND reference LIKE 'Ajustement CAF%' AND mois_concerne IS NOT NULL""").mois_concerne.tolist()
    for month in months:
        totals = query("""SELECT bail_id, SUM(montant) AS total FROM paiements
                          WHERE origine_paiement='CAF' AND mois_concerne=:month GROUP BY bail_id""", {"month": month})
        allocations = {int(row.bail_id): float(row.total) for _, row in totals.iterrows()}
        last_adjustment = scalar("""SELECT MAX(date_paiement) FROM paiements WHERE origine_paiement='CAF' AND mois_concerne=:month
                                    AND identifiant_transaction IS NULL AND reference LIKE 'Ajustement CAF%'""", {"month": month})
        ajuster_allocations_caf(month, allocations, last_adjustment or month)
    return before - int(scalar("SELECT COUNT(*) FROM paiements WHERE origine_paiement='CAF'") or 0)


def previsions_caf(bail_id: int | None = None) -> pd.DataFrame:
    """Historique des montants CAF prévus (tous les baux ou un seul)."""
    where = "WHERE cp.bail_id=:bail_id" if bail_id is not None else ""
    return query(
        f"""SELECT cp.id, cp.bail_id, cp.mois_effet, cp.montant, cp.notes
            FROM caf_previsions cp {where}
            ORDER BY cp.bail_id, cp.mois_effet DESC""",
        {"bail_id": bail_id} if bail_id is not None else {},
    )


def enregistrer_prevision_caf(bail_id: int, mois_effet: date, montant: float, notes: str = "") -> None:
    """Enregistre le montant CAF prévu à partir d'un mois (remplace une valeur du même mois)."""
    execute(
        """INSERT INTO caf_previsions (bail_id, mois_effet, montant, notes)
           VALUES (:bail_id, :mois_effet, :montant, :notes)
           ON DUPLICATE KEY UPDATE montant=VALUES(montant), notes=VALUES(notes)""",
        {"bail_id": int(bail_id), "mois_effet": first_day(mois_effet), "montant": round(float(montant), 2),
         "notes": notes or None},
    )


def supprimer_prevision_caf(prevision_id: int) -> None:
    execute("DELETE FROM caf_previsions WHERE id=:id", {"id": int(prevision_id)})


def baux_caf() -> pd.DataFrame:
    """Baux concernés par la CAF : ceux ayant une prévision ou un versement CAF."""
    return query(
        """SELECT l.id, l.actif AS active, l.date_debut AS start_date, l.date_fin AS end_date,
                  CONCAT(p.nom, ' — ', t.prenom, ' ', t.nom) AS label
           FROM baux l JOIN biens p ON p.id=l.bien_id JOIN locataires t ON t.id=l.locataire_id
           WHERE EXISTS (SELECT 1 FROM caf_previsions cp WHERE cp.bail_id=l.id)
              OR EXISTS (SELECT 1 FROM paiements pa WHERE pa.bail_id=l.id AND pa.origine_paiement='CAF')
           ORDER BY l.actif DESC, p.nom, t.nom"""
    )


def versements_caf_annee(annee: int) -> pd.DataFrame:
    """CAF créditée par bail et par mois couvert pour une année."""
    return query(
        """SELECT bail_id, mois_concerne AS mois, SUM(montant) AS montant
           FROM paiements
           WHERE origine_paiement='CAF' AND mois_concerne BETWEEN :debut AND :fin
           GROUP BY bail_id, mois_concerne""",
        {"debut": date(annee, 1, 1), "fin": date(annee, 12, 1)},
    )


def enregistrer_reglements(reglements: list[dict]) -> int:
    """Enregistre des règlements importés en une seule transaction.

    Chaque élément contient bail_id, date_paiement, montant, origine,
    reference, identifiant_transaction et mois_concerne. Une opération déjà
    présente (même identifiant) est ignorée : un import interrompu ne laisse
    jamais une répartition CAF à moitié enregistrée.
    """
    ajoutes = 0
    with get_engine().begin() as conn:
        for reglement in reglements:
            existe = conn.execute(text("SELECT COUNT(*) FROM paiements WHERE identifiant_transaction=:id"),
                                  {"id": reglement["identifiant_transaction"]}).scalar()
            if existe:
                continue
            conn.execute(text(
                """INSERT INTO paiements (bail_id,date_paiement,montant,origine_paiement,reference,identifiant_transaction,mois_concerne)
                   VALUES (:bail_id,:date_paiement,:montant,:origine,:reference,:identifiant_transaction,:mois_concerne)"""
            ), reglement)
            ajoutes += 1
    return ajoutes


def comptes_locatifs(locataire_id: int | None = None) -> pd.DataFrame:
    """Retourne le solde complet de chaque compte de bail.

    Un montant négatif correspond à une somme restant à régulariser par le
    locataire ; un montant positif est une avance disponible sur son compte.
    """
    where = "WHERE t.id=:tenant_id" if locataire_id is not None else ""
    params = {"tenant_id": locataire_id} if locataire_id is not None else {}
    return query(
        f"""SELECT l.id, l.locataire_id, l.actif AS active, p.nom AS property_name,
                   p.type_bien AS property_type, t.prenom AS first_name, t.nom AS last_name,
                   COALESCE((SELECT SUM(e.montant) FROM echeances_locatives e WHERE e.bail_id=l.id), 0) AS debits,
                   COALESCE((SELECT SUM(pa.montant) FROM paiements pa WHERE pa.bail_id=l.id), 0) AS credits
            FROM baux l JOIN biens p ON p.id=l.bien_id JOIN locataires t ON t.id=l.locataire_id
            {where}
            ORDER BY p.nom, t.nom, l.date_debut""",
        params,
    ).assign(
        balance=lambda data: data["credits"].astype(float) - data["debits"].astype(float),
        amount_to_receive=lambda data: (data["debits"].astype(float) - data["credits"].astype(float)).clip(lower=0),
    )


def ecritures_compte_bail(bail_id: int) -> pd.DataFrame:
    """Liste les écritures d'un compte dans un ordre comptable déterministe."""
    return query(
        """SELECT date_ecriture AS date, nature, libelle, debit, credit, reference,
                  ordre_type, ordre
           FROM (
                SELECT e.date_echeance AS date_ecriture, 'Débit' AS nature,
                       e.libelle, e.montant AS debit, 0 AS credit, '' AS reference,
                       CASE WHEN e.type_echeance = 'Dépôt de garantie' THEN 0 ELSE 1 END AS ordre_type,
                       e.id AS ordre
                FROM echeances_locatives e WHERE e.bail_id=:bail_id
                UNION ALL
                SELECT p.date_paiement AS date_ecriture, 'Crédit' AS nature,
                       CASE WHEN p.montant < 0 THEN 'Remboursement au locataire'
                            ELSE CONCAT('Règlement ', p.origine_paiement) END, 0 AS debit, p.montant AS credit,
                       COALESCE(p.reference, '') AS reference, 2 AS ordre_type, p.id AS ordre
                FROM paiements p WHERE p.bail_id=:bail_id
           ) AS ecritures
           ORDER BY date_ecriture ASC, ordre_type ASC, ordre ASC""",
        {"bail_id": bail_id},
    )


_SELECT_BAIL = """SELECT l.id, l.locataire_id, l.bien_id, l.actif AS active, l.date_debut AS start_date, l.date_signature, l.date_fin AS end_date,
                  l.loyer_mensuel AS monthly_rent, l.charges_mensuelles AS monthly_charges,
                  l.mode_charges, l.jour_paiement AS payment_day, l.periodicite_paiement, l.terme_paiement,
                  l.depot_garantie AS deposit, l.premiere_echeance, l.periode_premiere_echeance, l.conditions_particulieres,
                  l.zone_tendue, l.encadrement_loyer, l.loyer_reference, l.loyer_reference_majore, l.complement_loyer, l.justification_complement, l.clause_revision_loyer,
                  l.date_revision_loyer, l.date_dernier_renouvellement, l.zone_irl, l.indice_irl_reference,
                  l.periode_irl_reference, l.lieu_signature, l.mode_paiement, l.autres_preneurs, l.travaux_depuis_dernier_bail,
                  l.garantie_type, l.garant, l.servitude_residence_principale, l.loyer_precedent, l.date_loyer_precedent,
                  l.relation_preneurs, l.statut_locataire, l.assurance_loyers_impayes, l.logement_vacant_18_mois, l.date_revision_precedent,
                  l.reference_caf, l.notes, p.dpe, p.type_bien AS property_type,
                  p.nom AS property_name, p.adresse AS address, p.etage AS floor, p.code_postal AS postal_code,
                  p.ville AS city, p.numero_voie, p.voie, p.complement_adresse, p.batiment, p.escalier, p.porte_lot,
                  p.surface, p.nombre_pieces AS rooms, p.identifiant_fiscal, p.type_habitat,
                  p.regime_juridique, p.periode_construction, p.parties_annexes, p.equipements, p.chauffage,
                  p.eau_chaude, p.acces_communication, p.destination_locative, p.depenses_energie_min, p.depenses_energie_max, p.annee_reference_energie,
                  p.equipements_cuisine, p.equipements_sanitaires, p.parties_communes, p.permis_de_louer,
                  t.prenom AS first_name, t.nom AS last_name, t.email, t.telephone AS phone,
                  """ + _sql_caf_prevue("l", ":month") + """ AS caf_monthly_amount,
                  (l.loyer_mensuel + l.charges_mensuelles) AS due_amount
           FROM baux l JOIN biens p ON p.id=l.bien_id JOIN locataires t ON t.id=l.locataire_id"""


def active_leases() -> pd.DataFrame:
    return query(_SELECT_BAIL + " WHERE l.actif=TRUE ORDER BY p.nom, t.nom", {"month": first_day(date.today())})


def tous_les_baux() -> pd.DataFrame:
    """Tous les baux (actifs d'abord) avec les données nécessaires aux documents."""
    return query(_SELECT_BAIL + " ORDER BY l.actif DESC, p.nom, l.date_debut DESC", {"month": first_day(date.today())})


def _plus_mois(jour: date, mois: int) -> date:
    annee, rang = divmod(jour.month - 1 + mois, 12)
    from calendar import monthrange
    return date(jour.year + annee, rang + 1, min(jour.day, monthrange(jour.year + annee, rang + 1)[1]))


def situation_precedent_locataire(bien_id: int, bail_id: int, signature: date) -> dict:
    """Précédent locataire du logement d'après l'historique des baux (article 3 de la loi du 6 juillet 1989).

    Renvoie ``etat`` : « précédent » (parti moins de dix-huit mois avant la signature), « vacant » (parti depuis
    plus de dix-huit mois) ou « inconnu » (aucun bail antérieur enregistré), avec le dernier loyer, la date
    du dernier versement, la date de la dernière révision appliquée et la date de fin du bail précédent.
    """
    data = query(
        """SELECT b.id, b.loyer_mensuel AS loyer, b.date_debut, b.date_fin,
                  (SELECT MAX(p.date_paiement) FROM paiements p WHERE p.bail_id=b.id AND p.montant > 0) AS dernier_versement,
                  (SELECT MAX(r.date_effet) FROM revisions_loyer r WHERE r.bail_id=b.id AND r.statut='Appliquée') AS derniere_revision
           FROM baux b WHERE b.bien_id=:bien_id AND b.id<>:bail_id AND b.date_debut < :signature
           ORDER BY COALESCE(b.date_fin, b.date_debut) DESC, b.id DESC LIMIT 1""",
        {"bien_id": int(bien_id), "bail_id": int(bail_id), "signature": signature})
    if data.empty:
        return {"etat": "inconnu"}
    row = data.iloc[0]
    def jour(valeur):
        return None if valeur is None or pd.isna(valeur) else pd.Timestamp(valeur).date()
    fin = jour(row.date_fin)
    if fin is not None and _plus_mois(fin, 18) < signature:
        return {"etat": "vacant", "fin": fin}
    return {"etat": "précédent", "loyer": float(row.loyer), "date": jour(row.dernier_versement),
            "revision": jour(row.derniere_revision), "fin": fin}


def loyer_du_precedent_locataire(bien_id: int, bail_id: int, signature: date) -> dict | None:
    """Dernier loyer du locataire précédent s'il est parti moins de 18 mois avant la signature."""
    situation = situation_precedent_locataire(bien_id, bail_id, signature)
    return situation if situation["etat"] == "précédent" else None


def modifier_contrat_bail(bail_id: int, details: dict) -> None:
    """Enregistre les clauses et mentions du contrat (sans toucher aux montants comptabilisés)."""
    execute(
        """UPDATE baux SET date_signature=:date_signature, lieu_signature=:lieu_signature, mode_paiement=:mode_paiement,
                  autres_preneurs=:autres_preneurs, travaux_depuis_dernier_bail=:travaux, garantie_type=:garantie_type,
                  garant=:garant, servitude_residence_principale=:servitude, zone_tendue=:zone_tendue,
                  loyer_precedent=:loyer_precedent, date_loyer_precedent=:date_loyer_precedent,
                  conditions_particulieres=:conditions_particulieres, terme_paiement=:terme_paiement,
                  date_revision_loyer=:date_revision_loyer, indice_irl_reference=:indice_irl_reference,
                  periode_irl_reference=:periode_irl_reference, clause_revision_loyer=TRUE,
                  relation_preneurs=:relation_preneurs, statut_locataire=:statut_locataire,
                  assurance_loyers_impayes=:assurance_loyers_impayes, logement_vacant_18_mois=:logement_vacant_18_mois,
                  date_revision_precedent=:date_revision_precedent
           WHERE id=:id""",
        {"relation_preneurs": None, "statut_locataire": None, "assurance_loyers_impayes": False,
         "logement_vacant_18_mois": None, "date_revision_precedent": None, **details, "id": int(bail_id)},
    )


def historique_baux() -> pd.DataFrame:
    """Retourne tous les baux, actifs ou terminés, avec leurs données de préavis."""
    return query(
        """SELECT l.id, l.date_debut AS start_date, l.date_fin AS end_date, l.actif AS active,
                  l.loyer_mensuel AS monthly_rent, l.charges_mensuelles AS monthly_charges,
                  l.date_reception_preavis AS notice_received_date, l.mode_reception_preavis AS notice_delivery_method,
                  l.auteur_preavis AS notice_author, l.date_fin_preavis AS notice_end_date,
                  l.motif_fin AS end_reason, l.notes_fin AS end_notes,
                  p.nom AS property_name, p.adresse AS address,
                  t.prenom AS first_name, t.nom AS last_name
           FROM baux l JOIN biens p ON p.id=l.bien_id JOIN locataires t ON t.id=l.locataire_id
           ORDER BY l.actif DESC, l.date_fin DESC, l.date_debut DESC"""
    )


def terminer_bail(bail_id: int, date_fin: date, date_reception_preavis: date | None,
                  mode_reception_preavis: str | None, auteur_preavis: str | None,
                  date_fin_preavis: date | None, motif_fin: str | None, notes_fin: str | None) -> int:
    """Clôture le bail, corrige ses échéances et conserve le dernier loyer du bien.

    Les loyers déjà générés pour les mois postérieurs à la fin sont supprimés
    (les règlements correspondants restent au crédit du compte) et le dernier
    mois est ramené au prorata des jours. Retourne le nombre d'échéances supprimées.
    """
    with get_engine().begin() as conn:
        conn.execute(text("""UPDATE baux SET actif=FALSE, date_fin=:date_fin,
                            date_reception_preavis=:date_reception_preavis,
                            mode_reception_preavis=:mode_reception_preavis, auteur_preavis=:auteur_preavis,
                            date_fin_preavis=:date_fin_preavis, motif_fin=:motif_fin, notes_fin=:notes_fin
                            WHERE id=:id AND actif=TRUE"""), {
            "id": bail_id, "date_fin": date_fin, "date_reception_preavis": date_reception_preavis,
            "mode_reception_preavis": mode_reception_preavis, "auteur_preavis": auteur_preavis,
            "date_fin_preavis": date_fin_preavis, "motif_fin": motif_fin, "notes_fin": notes_fin,
        })
        conn.execute(text("""UPDATE biens b JOIN baux ba ON ba.bien_id=b.id
                             SET b.loyer_base=ba.loyer_mensuel WHERE ba.id=:id"""), {"id": bail_id})
        removed = conn.execute(text(
            """DELETE FROM echeances_locatives
               WHERE bail_id=:id AND type_echeance='Loyer' AND mois_concerne > :last_month"""
        ), {"id": bail_id, "last_month": first_day(date_fin)}).rowcount
        bail = conn.execute(text(
            "SELECT date_debut, loyer_mensuel, charges_mensuelles, premiere_echeance FROM baux WHERE id=:id"
        ), {"id": bail_id}).mappings().first()
        if bail:
            amount, rent_part, charges_part = calculer_echeance(
                first_day(date_fin), bail["date_debut"], date_fin, bail["loyer_mensuel"],
                bail["charges_mensuelles"], bail["premiere_echeance"],
            )
            conn.execute(text(
                """UPDATE echeances_locatives SET montant=:amount, montant_loyer=:rent, montant_charges=:charges
                   WHERE bail_id=:id AND type_echeance='Loyer' AND mois_concerne=:month"""
            ), {"id": bail_id, "month": first_day(date_fin), "amount": amount, "rent": rent_part, "charges": charges_part})
    return int(removed or 0)


def modifier_bail(bail_id: int, details: dict) -> None:
    """Modifie les conditions courantes d'un bail ; les échéances déjà créées ne changent pas."""
    execute(
        """UPDATE baux SET charges_mensuelles=:charges, mode_charges=:charges_mode, jour_paiement=:payment_day,
                  reference_caf=:caf_reference, notes=:notes WHERE id=:id""",
        {**details, "id": int(bail_id)},
    )


def reglements_du_bail(bail_id: int) -> pd.DataFrame:
    return query(
        """SELECT id, date_paiement, montant, origine_paiement, mois_concerne, reference, identifiant_transaction
           FROM paiements WHERE bail_id=:id ORDER BY date_paiement DESC, id DESC""",
        {"id": int(bail_id)},
    )


def modifier_reglement(reglement_id: int, bail_id: int, mois_concerne: date) -> None:
    """Réaffecte un règlement (autre bail ou autre mois) sans perdre sa trace bancaire."""
    execute("UPDATE paiements SET bail_id=:bail_id, mois_concerne=:month WHERE id=:id",
            {"id": int(reglement_id), "bail_id": int(bail_id), "month": first_day(mois_concerne)})


def supprimer_reglement(reglement_id: int) -> int:
    """Supprime un règlement ; pour une CAF répartie, toutes les parts du virement sont supprimées.

    L'opération bancaire pourra ensuite être réimportée depuis le relevé.
    """
    with get_engine().begin() as conn:
        identifiant = conn.execute(text("SELECT identifiant_transaction FROM paiements WHERE id=:id"),
                                   {"id": int(reglement_id)}).scalar()
        if identifiant and "-caf-" in identifiant:
            prefixe = identifiant.rsplit("-caf-", 1)[0] + "-caf-"
            return conn.execute(text("DELETE FROM paiements WHERE LEFT(identifiant_transaction, CHAR_LENGTH(:p))=:p"),
                                {"p": prefixe}).rowcount
        return conn.execute(text("DELETE FROM paiements WHERE id=:id"), {"id": int(reglement_id)}).rowcount


TYPE_ECRITURE_MANUELLE = "Manuel"
TYPE_RESTITUTION_DEPOT = "Restitution dépôt"


def ajouter_ecriture_manuelle(bail_id: int, date_ecriture: date, mois: date, libelle: str, montant: float) -> None:
    """Ajoute un débit (régularisation, frais…) ou un avoir (montant négatif) au compte."""
    execute(
        """INSERT INTO echeances_locatives (bail_id,date_echeance,mois_concerne,type_echeance,montant,libelle)
           VALUES (:bail_id,:date,:month,:type,:amount,:label)""",
        {"bail_id": int(bail_id), "date": date_ecriture, "month": first_day(mois),
         "type": f"{TYPE_ECRITURE_MANUELLE} {os.urandom(6).hex()}", "amount": round(float(montant), 2), "label": libelle},
    )


def ecritures_manuelles(bail_id: int) -> pd.DataFrame:
    return query(
        """SELECT id, date_echeance, mois_concerne, libelle, montant, type_echeance FROM echeances_locatives
           WHERE bail_id=:id AND (type_echeance LIKE 'Manuel %' OR type_echeance=:restitution)
           ORDER BY date_echeance DESC, id DESC""",
        {"id": int(bail_id), "restitution": TYPE_RESTITUTION_DEPOT},
    )


def supprimer_ecriture_manuelle(ecriture_id: int) -> None:
    """Supprime une écriture saisie à la main (les loyers automatiques ne sont pas concernés)."""
    execute(
        """DELETE FROM echeances_locatives
           WHERE id=:id AND (type_echeance LIKE 'Manuel %' OR type_echeance=:restitution)""",
        {"id": int(ecriture_id), "restitution": TYPE_RESTITUTION_DEPOT},
    )


def depots_a_restituer() -> pd.DataFrame:
    """Baux terminés dont le dépôt de garantie n'a pas encore été restitué."""
    return query(
        """SELECT l.id, l.date_fin AS end_date, CONCAT(p.nom, ' — ', t.prenom, ' ', t.nom) AS label,
                  COALESCE((SELECT SUM(e.montant) FROM echeances_locatives e
                            WHERE e.bail_id=l.id AND e.type_echeance='Dépôt de garantie'), 0) AS deposit
           FROM baux l JOIN biens p ON p.id=l.bien_id JOIN locataires t ON t.id=l.locataire_id
           WHERE l.actif=FALSE
             AND NOT EXISTS (SELECT 1 FROM echeances_locatives e WHERE e.bail_id=l.id AND e.type_echeance=:restitution)
             AND EXISTS (SELECT 1 FROM echeances_locatives e WHERE e.bail_id=l.id AND e.type_echeance='Dépôt de garantie' AND e.montant > 0)
           ORDER BY l.date_fin""",
        {"restitution": TYPE_RESTITUTION_DEPOT},
    )


def restituer_depot(bail_id: int, date_restitution: date, montant_restitue: float,
                    frais_remise_en_etat: float = 0.0, motif: str = "") -> None:
    """Enregistre la restitution du dépôt de garantie.

    Le dépôt cesse d'être dû (écriture inverse au débit), la somme rendue est
    un remboursement au locataire, et les éventuels frais de remise en état
    sont portés au débit. Une retenue pour loyers impayés ne demande aucune
    écriture : il suffit de rendre moins que le dépôt.
    """
    with get_engine().begin() as conn:
        if conn.execute(text("SELECT COUNT(*) FROM echeances_locatives WHERE bail_id=:id AND type_echeance=:type"),
                        {"id": int(bail_id), "type": TYPE_RESTITUTION_DEPOT}).scalar():
            raise ValueError("Le dépôt de garantie de ce bail a déjà été restitué.")
        deposit = float(conn.execute(text(
            "SELECT COALESCE(SUM(montant), 0) FROM echeances_locatives WHERE bail_id=:id AND type_echeance='Dépôt de garantie'"
        ), {"id": int(bail_id)}).scalar() or 0)
        month = first_day(date_restitution)
        conn.execute(text(
            """INSERT INTO echeances_locatives (bail_id,date_echeance,mois_concerne,type_echeance,montant,libelle)
               VALUES (:id,:date,:month,:type,:amount,'Dépôt de garantie — fin de bail')"""
        ), {"id": int(bail_id), "date": date_restitution, "month": month, "type": TYPE_RESTITUTION_DEPOT, "amount": -deposit})
        if frais_remise_en_etat > 0:
            conn.execute(text(
                """INSERT INTO echeances_locatives (bail_id,date_echeance,mois_concerne,type_echeance,montant,libelle)
                   VALUES (:id,:date,:month,:type,:amount,:label)"""
            ), {"id": int(bail_id), "date": date_restitution, "month": month,
                "type": f"{TYPE_ECRITURE_MANUELLE} {os.urandom(6).hex()}", "amount": round(float(frais_remise_en_etat), 2),
                "label": f"Remise en état — {motif}" if motif else "Remise en état"})
        if montant_restitue > 0:
            conn.execute(text(
                """INSERT INTO paiements (bail_id,date_paiement,montant,origine_paiement,reference,mois_concerne)
                   VALUES (:id,:date,:amount,'Autre','Restitution du dépôt de garantie',:month)"""
            ), {"id": int(bail_id), "date": date_restitution, "amount": -round(float(montant_restitue), 2), "month": month})


def organisation() -> dict:
    """Renvoie les informations de la SCI, avec des valeurs sûres si non renseignées."""
    data = query("""SELECT denomination_sociale AS legal_name, forme_juridique AS legal_form, nature_sci, representant_legal,
                          siren, siret, capital_social AS capital, rcs, adresse_siege AS address,
                          email, telephone AS phone FROM parametres_sci WHERE id=1""")
    if data.empty:
        return {"legal_name": "", "legal_form": "SCI", "nature_sci": "", "representant_legal": "", "siren": "", "siret": "", "capital": "", "rcs": "", "address": "", "email": "", "phone": ""}
    return data.iloc[0].fillna("").to_dict()


def sauvegarder_organisation(details: dict) -> None:
    """Crée ou met à jour l'unique fiche de la société bailleresse."""
    execute(
        """INSERT INTO parametres_sci (id,denomination_sociale,forme_juridique,nature_sci,representant_legal,siren,siret,capital_social,rcs,adresse_siege,email,telephone)
           VALUES (1,:legal_name,:legal_form,:nature_sci,:representant_legal,:siren,:siret,:capital,:rcs,:address,:email,:phone)
           ON DUPLICATE KEY UPDATE denomination_sociale=VALUES(denomination_sociale),forme_juridique=VALUES(forme_juridique),nature_sci=VALUES(nature_sci),representant_legal=VALUES(representant_legal),
           siren=VALUES(siren),siret=VALUES(siret),capital_social=VALUES(capital_social),rcs=VALUES(rcs),
           adresse_siege=VALUES(adresse_siege),email=VALUES(email),telephone=VALUES(telephone)""",
        details,
    )


def indices_irl() -> pd.DataFrame:
    return query("SELECT id, zone_irl, annee, trimestre, valeur, date_publication, source FROM indices_irl ORDER BY zone_irl, annee DESC, trimestre DESC")


def historique_revisions_loyer() -> pd.DataFrame:
    return query(
        """SELECT r.*, b.loyer_mensuel AS loyer_actuel, b.date_debut AS start_date, b.locataire_id,
                  b.clause_revision_loyer, b.date_revision_loyer, b.zone_irl, b.charges_mensuelles AS monthly_charges,
                  b.autres_preneurs, p.code_postal AS postal_code, p.ville AS city,
                  p.nom AS property_name, p.adresse AS address, p.type_bien AS property_type, p.dpe,
                  t.prenom AS first_name, t.nom AS last_name
           FROM revisions_loyer r JOIN baux b ON b.id=r.bail_id
           JOIN biens p ON p.id=b.bien_id JOIN locataires t ON t.id=b.locataire_id
           ORDER BY r.date_effet DESC, r.id DESC"""
    )


def _bail_pour_revision(conn, bail_id: int):
    bail = conn.execute(text(
        """SELECT b.*, b.date_debut AS start_date, b.date_fin AS end_date,
                  p.type_bien AS property_type, p.dpe
           FROM baux b JOIN biens p ON p.id=b.bien_id WHERE b.id=:bail_id FOR UPDATE"""
    ), {"bail_id": bail_id}).mappings().first()
    if bail is None:
        raise ValueError("Ce bail est introuvable.")
    return bail


def _calcul_revision_verifie(conn, bail, details) -> dict:
    jour_revision, jour_effet = en_date(details["date_revision"]), en_date(details["date_effet"])
    blocages, _ = verifier_revision(bail, jour_revision, jour_effet)
    if blocages:
        raise ValueError(" ".join(blocages))
    trimestre = trimestre_de(bail["periode_irl_reference"])
    if trimestre is None:
        raise ValueError("Renseignez le trimestre IRL inscrit au bail.")
    indices = conn.execute(text(
        """SELECT annee, valeur, date_publication FROM indices_irl
           WHERE zone_irl=:zone AND trimestre=:trimestre AND date_publication <= :jour"""
    ), {"zone": bail["zone_irl"], "trimestre": trimestre, "jour": jour_revision}).mappings().all()
    par_periode = {f"T{trimestre} {ligne['annee']}": ligne for ligne in indices}
    ancien, nouveau = periodes_pour_revision(
        trimestre, jour_revision, {periode: ligne["date_publication"] for periode, ligne in par_periode.items()}
    )
    if ancien not in par_periode or nouveau not in par_periode or nouveau == bail["periode_irl_reference"]:
        raise ValueError("Deux indices du trimestre prévu au bail, publiés à un an d'écart, sont nécessaires.")
    if (details["periode_indice_ancien"], details["periode_indice_nouveau"]) != (ancien, nouveau):
        raise ValueError("Les indices proposés ont changé. Préparez une nouvelle révision avec les dates de publication à jour.")
    ancien_irl, nouveau_irl = par_periode[ancien]["valeur"], par_periode[nouveau]["valeur"]
    apres, variation = calculer_loyer_revise(bail["loyer_mensuel"], ancien_irl, nouveau_irl)
    return {"indice_ancien": ancien_irl, "indice_nouveau": nouveau_irl, "loyer_avant": bail["loyer_mensuel"],
            "loyer_apres": apres, "variation": variation}


def enregistrer_revision_loyer(details: dict) -> int:
    with get_engine().begin() as conn:
        bail = _bail_pour_revision(conn, int(details["bail_id"]))
        calcule = _calcul_revision_verifie(conn, bail, details)
        existe = conn.execute(text(
            """SELECT id FROM revisions_loyer WHERE bail_id=:bail_id AND
                 (statut IN ('Brouillon','Lettre préparée') OR
                 (statut='Appliquée' AND (date_revision >= :date_revision OR periode_indice_nouveau=:periode_indice_nouveau)))
               LIMIT 1"""
        ), details).first()
        if existe is not None:
            raise ValueError("Une révision est déjà en cours ou a déjà couvert cette période pour ce bail.")
        result = conn.execute(text(
            """INSERT INTO revisions_loyer (bail_id,date_revision,date_effet,indice_ancien,indice_nouveau,
               periode_indice_ancien,periode_indice_nouveau,loyer_avant,loyer_apres,variation,statut,notes)
               VALUES (:bail_id,:date_revision,:date_effet,:indice_ancien,:indice_nouveau,
               :periode_indice_ancien,:periode_indice_nouveau,:loyer_avant,:loyer_apres,:variation,'Brouillon',:notes)"""
        ), {**details, **calcule})
        return int(result.lastrowid)


def marquer_lettre_preparee(revision_id: int) -> None:
    execute("UPDATE revisions_loyer SET statut='Lettre préparée', lettre_generee_le=CURRENT_TIMESTAMP WHERE id=:id AND statut='Brouillon'", {"id": revision_id})


def appliquer_revision_loyer(revision_id: int, today: date | None = None) -> int:
    """Met à jour le loyer à la date d'effet et conserve l'IRL inscrit au contrat.

    Les loyers déjà appelés pour les mois commençant à la date d'effet ou après
    (révision appliquée en retard) sont recalculés. Retourne leur nombre.
    """
    today = today or date.today()
    with get_engine().begin() as conn:
        bail_id = conn.execute(text("SELECT bail_id FROM revisions_loyer WHERE id=:id"), {"id": revision_id}).scalar()
        if bail_id is None:
            raise ValueError("Cette révision est introuvable.")
        bail = _bail_pour_revision(conn, int(bail_id))
        revision = conn.execute(text(
            """SELECT * FROM revisions_loyer WHERE id=:id AND statut IN ('Brouillon','Lettre préparée') FOR UPDATE"""
        ), {"id": revision_id}).mappings().first()
        if revision is None:
            raise ValueError("Cette révision ne peut pas être appliquée.")
        if revision["date_effet"] > today:
            raise ValueError(f"Cette révision prend effet le {revision['date_effet'].strftime('%d/%m/%Y')} : appliquez-la à partir de cette date.")
        montant_verifie = _calcul_revision_verifie(conn, bail, revision)
        if any(float(revision[champ]) != float(valeur) for champ, valeur in montant_verifie.items()):
            raise ValueError("Le loyer ou les indices ont changé depuis le courrier. Abandonnez ce brouillon puis préparez une nouvelle révision.")
        conn.execute(text(
            "UPDATE baux SET loyer_mensuel=:loyer WHERE id=:bail_id"
        ), {"loyer": revision["loyer_apres"], "bail_id": bail_id})
        conn.execute(text("UPDATE revisions_loyer SET statut='Appliquée' WHERE id=:id"), {"id": revision_id})
        effet = revision["date_effet"]
        premier_mois = first_day(effet) if effet.day == 1 else _next_month(effet)
        echeances = conn.execute(text(
            """SELECT id, mois_concerne, montant_charges FROM echeances_locatives
               WHERE bail_id=:id AND type_echeance='Loyer' AND mois_concerne >= :mois"""
        ), {"id": revision["bail_id"], "mois": premier_mois}).mappings().all()
        for echeance in echeances:
            mois = echeance["mois_concerne"]
            if bail["date_fin"] is not None and mois == first_day(bail["date_fin"]):
                total, loyer, charges = calculer_echeance(mois, bail["date_debut"], bail["date_fin"], revision["loyer_apres"],
                                                          bail["charges_mensuelles"], bail["premiere_echeance"])
            else:
                loyer = round(float(revision["loyer_apres"]), 2)
                charges = round(float(echeance["montant_charges"] or 0), 2)
                total = round(loyer + charges, 2)
            conn.execute(text("UPDATE echeances_locatives SET montant=:total, montant_loyer=:loyer, montant_charges=:charges WHERE id=:id"),
                         {"id": echeance["id"], "total": total, "loyer": loyer, "charges": charges})
    return len(echeances)


def abandonner_revision_loyer(revision_id: int) -> None:
    execute("UPDATE revisions_loyer SET statut='Abandonnée' WHERE id=:id AND statut IN ('Brouillon','Lettre préparée')", {"id": revision_id})


def annexes_du_bail(bail_id: int) -> pd.DataFrame:
    return query("SELECT id, type_annexe, statut, date_expiration, nom_fichier FROM annexes_bail WHERE bail_id=:id ORDER BY type_annexe", {"id": bail_id})


def sauvegarder_annexe_bail(bail_id: int, type_annexe: str, statut: str, date_expiration=None, nom_fichier: str = "") -> None:
    execute(
        """INSERT INTO annexes_bail (bail_id,type_annexe,statut,date_expiration,nom_fichier)
           VALUES (:bail_id,:type_annexe,:statut,:date_expiration,:nom_fichier)
           ON DUPLICATE KEY UPDATE statut=VALUES(statut),date_expiration=VALUES(date_expiration),nom_fichier=VALUES(nom_fichier)""",
        {"bail_id": bail_id, "type_annexe": type_annexe, "statut": statut, "date_expiration": date_expiration, "nom_fichier": nom_fichier},
    )


def archiver_bail_final(bail_id: int, version_juridique: str, mode: str, hash_contenu: str, pdf: bytes, rapport: dict) -> None:
    execute(
        """INSERT INTO archives_baux (bail_id,version_juridique,mode_generation,hash_contenu,pdf,rapport_controle)
           VALUES (:bail_id,:version,:mode,:hash,:pdf,:report)""",
        {"bail_id": bail_id, "version": version_juridique, "mode": mode, "hash": hash_contenu, "pdf": pdf, "report": str(rapport)},
    )


def archives_du_bail(bail_id: int) -> pd.DataFrame:
    """Versions du bail archivées (PDF exact remis à la signature, empreinte et version juridique)."""
    return query("""SELECT id, version_juridique, mode_generation, hash_contenu, genere_le FROM archives_baux
                    WHERE bail_id=:bail_id ORDER BY genere_le DESC, id DESC""", {"bail_id": int(bail_id)})


def pdf_archive_bail(archive_id: int) -> bytes | None:
    return scalar("SELECT pdf FROM archives_baux WHERE id=:id", {"id": int(archive_id)})


def etat_des_lieux_enregistre(bail_id: int, sortie: bool) -> dict | None:
    """Saisie enregistrée de l'état des lieux d'entrée ou de sortie du bail (pièces, cotations, clés…), ou None."""
    ligne = query("SELECT contenu, modifie_le FROM etats_des_lieux WHERE bail_id=:bail_id AND sortie=:sortie",
                  {"bail_id": int(bail_id), "sortie": bool(sortie)})
    if ligne.empty:
        return None
    contenu = json.loads(ligne.iloc[0].contenu)
    contenu["modifie_le"] = ligne.iloc[0].modifie_le
    return contenu


def enregistrer_etat_des_lieux(bail_id: int, sortie: bool, date_etat: date | None, contenu: dict) -> None:
    """Une saisie par bail et par type : l'enregistrement remplace la précédente (le PDF signé reste une pièce du bail)."""
    execute("""INSERT INTO etats_des_lieux (bail_id, sortie, date_etat, contenu) VALUES (:bail_id, :sortie, :date_etat, :contenu)
               ON DUPLICATE KEY UPDATE date_etat=VALUES(date_etat), contenu=VALUES(contenu)""",
            {"bail_id": int(bail_id), "sortie": bool(sortie), "date_etat": date_etat,
             "contenu": json.dumps(contenu, ensure_ascii=False, default=str)})


def modifier_equipements_bien(bien_id: int, cuisine: str | None, sanitaires: str | None, parties_communes: str | None,
                              permis_de_louer: str | None) -> None:
    """Description détaillée des équipements (rubrique II du contrat type) et régime du permis de louer."""
    execute("""UPDATE biens SET equipements_cuisine=:cuisine, equipements_sanitaires=:sanitaires,
                      parties_communes=:parties_communes, permis_de_louer=:permis WHERE id=:id""",
            {"id": int(bien_id), "cuisine": cuisine, "sanitaires": sanitaires, "parties_communes": parties_communes,
             "permis": permis_de_louer})


def enregistrer_document_locatif(bail_id: int, locataire_id: int, type_document: str,
                                 nom_fichier: str, chemin_fichier: str, mime_type: str, taille_octets: int,
                                 date_expiration: date | None = None, notes: str | None = None) -> None:
    """Mémorise le classement d'un document locatif conservé sur le disque local."""
    execute(
        """INSERT INTO documents_locatifs (bail_id,locataire_id,type_document,nom_fichier,chemin_fichier,mime_type,taille_octets,date_expiration,notes)
           VALUES (:bail_id,:locataire_id,:type_document,:nom_fichier,:chemin_fichier,:mime_type,:taille_octets,:date_expiration,:notes)
           ON DUPLICATE KEY UPDATE chemin_fichier=VALUES(chemin_fichier),mime_type=VALUES(mime_type),taille_octets=VALUES(taille_octets),
           date_expiration=VALUES(date_expiration),notes=VALUES(notes),cree_le=CURRENT_TIMESTAMP""",
        {"bail_id": bail_id, "locataire_id": locataire_id, "type_document": type_document,
         "nom_fichier": nom_fichier, "chemin_fichier": chemin_fichier, "mime_type": mime_type,
         "taille_octets": taille_octets, "date_expiration": date_expiration, "notes": notes},
    )


def documents_du_bail(bail_id: int) -> pd.DataFrame:
    return query(
        """SELECT id, type_document, nom_fichier, chemin_fichier, mime_type, taille_octets, date_expiration, notes, cree_le
           FROM documents_locatifs WHERE bail_id=:id ORDER BY cree_le DESC, id DESC""", {"id": int(bail_id)})


def supprimer_document_locatif(document_id: int) -> str | None:
    """Supprime la référence d'un document du bail et renvoie le chemin du fichier à effacer."""
    chemin = scalar("SELECT chemin_fichier FROM documents_locatifs WHERE id=:id", {"id": int(document_id)})
    execute("DELETE FROM documents_locatifs WHERE id=:id", {"id": int(document_id)})
    return chemin


def enregistrer_document_bien(bien_id: int | None, type_document: str, nom_fichier: str, chemin_fichier: str,
                              mime_type: str, taille_octets: int, date_realisation: date | None,
                              date_expiration: date | None, notes: str | None = None) -> int:
    """Ajoute un document au logement (ou commun à tous les logements si ``bien_id`` est None)."""
    return execute_insert_id(
        """INSERT INTO documents_bien (bien_id,type_document,nom_fichier,chemin_fichier,mime_type,taille_octets,date_realisation,date_expiration,notes)
           VALUES (:bien_id,:type_document,:nom_fichier,:chemin_fichier,:mime_type,:taille_octets,:date_realisation,:date_expiration,:notes)""",
        {"bien_id": bien_id, "type_document": type_document, "nom_fichier": nom_fichier, "chemin_fichier": chemin_fichier,
         "mime_type": mime_type, "taille_octets": taille_octets, "date_realisation": date_realisation,
         "date_expiration": date_expiration, "notes": notes},
    )


def documents_bien(bien_id: int | None, inclure_communs: bool = True) -> pd.DataFrame:
    """Documents d'un logement, et ceux communs à tous les logements (notice d'information…)."""
    if bien_id is None:
        condition, params = "bien_id IS NULL", {}
    else:
        condition = "(bien_id=:bien_id OR bien_id IS NULL)" if inclure_communs else "bien_id=:bien_id"
        params = {"bien_id": int(bien_id)}
    return query(
        f"""SELECT id, bien_id, type_document, nom_fichier, chemin_fichier, mime_type, taille_octets,
                   date_realisation, date_expiration, notes, cree_le
            FROM documents_bien WHERE {condition} ORDER BY type_document, cree_le DESC, id DESC""", params)


def documents_bien_actuels() -> pd.DataFrame:
    """Dernier document de chaque type pour chaque logement actif (pour les rappels d'expiration)."""
    return query(
        """SELECT d.id, d.bien_id, b.nom AS property_name, d.type_document, d.nom_fichier, d.date_expiration
           FROM documents_bien d JOIN biens b ON b.id=d.bien_id
           WHERE b.actif=TRUE AND d.id = (SELECT d2.id FROM documents_bien d2 WHERE d2.bien_id=d.bien_id
                                          AND d2.type_document=d.type_document ORDER BY d2.cree_le DESC, d2.id DESC LIMIT 1)""")


def assurances_des_baux_actifs() -> pd.DataFrame:
    """Dernière attestation d'assurance de chaque bail actif (NULL si aucune)."""
    return query(
        """SELECT b.id, p.nom AS property_name, t.prenom AS first_name, t.nom AS last_name,
                  (SELECT d.date_expiration FROM documents_locatifs d WHERE d.bail_id=b.id AND d.type_document=:type
                   ORDER BY d.cree_le DESC, d.id DESC LIMIT 1) AS date_expiration,
                  (SELECT COUNT(*) FROM documents_locatifs d WHERE d.bail_id=b.id AND d.type_document=:type) AS nombre
           FROM baux b JOIN biens p ON p.id=b.bien_id JOIN locataires t ON t.id=b.locataire_id
           WHERE b.actif=TRUE""", {"type": "Attestation d'assurance"})


def modifier_document_bien(document_id: int, bien_id: int | None, type_document: str, chemin_fichier: str | None,
                           date_realisation: date | None, date_expiration: date | None, notes: str | None) -> None:
    """Corrige le logement, le type, les dates ou les notes d'un document déjà déposé."""
    execute(
        """UPDATE documents_bien SET bien_id=:bien_id, type_document=:type_document, chemin_fichier=:chemin_fichier,
                  date_realisation=:date_realisation, date_expiration=:date_expiration, notes=:notes WHERE id=:id""",
        {"id": int(document_id), "bien_id": bien_id, "type_document": type_document, "chemin_fichier": chemin_fichier,
         "date_realisation": date_realisation, "date_expiration": date_expiration, "notes": notes},
    )


def supprimer_document_bien(document_id: int) -> str | None:
    chemin = scalar("SELECT chemin_fichier FROM documents_bien WHERE id=:id", {"id": int(document_id)})
    execute("DELETE FROM documents_bien WHERE id=:id", {"id": int(document_id)})
    return chemin


def choix_annexes_bail(bail_id: int) -> dict[str, str]:
    """Réglages manuels des annexes : « non applicable » ou « présente » (remise sur papier)."""
    data = annexes_du_bail(bail_id)
    return {row.type_annexe: row.statut for _, row in data.iterrows() if row.statut in ("non applicable", "présente")}


def importer_indices_irl(zone: str, indices: list[dict], source: str = "INSEE (BDM)") -> int:
    """Ajoute ou met à jour des indices IRL. Retourne le nombre d'indices nouveaux."""
    nouveaux = 0
    with get_engine().begin() as conn:
        for indice in indices:
            existe = conn.execute(text("SELECT valeur FROM indices_irl WHERE zone_irl=:zone AND annee=:annee AND trimestre=:trimestre"),
                                  {"zone": zone, "annee": indice["annee"], "trimestre": indice["trimestre"]}).first()
            nouveaux += existe is None
            conn.execute(text(
                """INSERT INTO indices_irl (zone_irl,annee,trimestre,valeur,date_publication,source)
                   VALUES (:zone,:annee,:trimestre,:valeur,:publication,:source)
                   ON DUPLICATE KEY UPDATE valeur=VALUES(valeur),
                   date_publication=COALESCE(VALUES(date_publication),date_publication),source=VALUES(source)"""
            ), {"zone": zone, "annee": indice["annee"], "trimestre": indice["trimestre"], "valeur": indice["valeur"],
                "publication": indice.get("date_publication"), "source": source})
    return nouveaux


def indice_irl_publie_au(zone_irl: str, jour: date) -> dict | None:
    """Dernier IRL publié à une date (référence d'un nouveau bail)."""
    data = query(
        """SELECT annee, trimestre, valeur, date_publication FROM indices_irl
           WHERE zone_irl=:zone AND date_publication <= :jour
           ORDER BY annee DESC, trimestre DESC LIMIT 1""", {"zone": zone_irl, "jour": jour})
    return None if data.empty else data.iloc[0].to_dict()


def enregistrer_document_locataire(locataire_id: int, type_document: str, nom_fichier: str,
                                   chemin_fichier: str, mime_type: str, taille_octets: int) -> None:
    execute(
        """INSERT INTO documents_locataire (locataire_id,type_document,nom_fichier,chemin_fichier,mime_type,taille_octets)
           VALUES (:locataire_id,:type_document,:nom_fichier,:chemin_fichier,:mime_type,:taille_octets)
           ON DUPLICATE KEY UPDATE chemin_fichier=VALUES(chemin_fichier),mime_type=VALUES(mime_type),taille_octets=VALUES(taille_octets)""",
        {"locataire_id": locataire_id, "type_document": type_document, "nom_fichier": nom_fichier,
         "chemin_fichier": chemin_fichier, "mime_type": mime_type, "taille_octets": taille_octets},
    )


def documents_du_locataire(locataire_id: int) -> pd.DataFrame:
    """Liste les documents d'identité et les documents rattachés aux baux du locataire."""
    return query(
        """SELECT type_document, nom_fichier, chemin_fichier, mime_type, taille_octets, cree_le
           FROM documents_locataire WHERE locataire_id=:id
           UNION ALL
           SELECT type_document, nom_fichier, chemin_fichier, mime_type, taille_octets, cree_le
           FROM documents_locatifs WHERE locataire_id=:id
           ORDER BY cree_le DESC""", {"id": locataire_id}
    )


def enregistrer_releve_bancaire(empreinte: str, nom_fichier: str, chemin_fichier: str,
                                date_debut: date | None, date_fin: date | None,
                                nombre_operations: int, total_credits: float, colonnes: str) -> None:
    execute(
        """INSERT INTO releves_bancaires (empreinte,nom_fichier,chemin_fichier,date_debut,date_fin,nombre_operations,total_credits,colonnes)
           VALUES (:empreinte,:nom_fichier,:chemin_fichier,:date_debut,:date_fin,:nombre_operations,:total_credits,:colonnes)
           ON DUPLICATE KEY UPDATE nom_fichier=VALUES(nom_fichier),chemin_fichier=VALUES(chemin_fichier),date_debut=VALUES(date_debut),date_fin=VALUES(date_fin),nombre_operations=VALUES(nombre_operations),total_credits=VALUES(total_credits),colonnes=VALUES(colonnes)""",
        {"empreinte": empreinte, "nom_fichier": nom_fichier, "chemin_fichier": chemin_fichier,
         "date_debut": date_debut, "date_fin": date_fin, "nombre_operations": nombre_operations,
         "total_credits": total_credits, "colonnes": colonnes},
    )


def releves_bancaires_enregistres() -> pd.DataFrame:
    return query("SELECT id,nom_fichier,chemin_fichier,date_debut,date_fin,nombre_operations,total_credits,colonnes,cree_le FROM releves_bancaires ORDER BY cree_le DESC, id DESC")
