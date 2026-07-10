"""Accès MariaDB et modèle de données de Gestion Location."""
from __future__ import annotations

import os
from datetime import date
from functools import lru_cache

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

load_dotenv()


def _database_url() -> str:
    host = os.getenv("DB_HOST", "192.168.1.250")
    port = os.getenv("DB_PORT", "3306")
    name = os.getenv("DB_NAME", "location")
    user = os.getenv("DB_USER", "location_user")
    password = os.getenv("DB_PASSWORD", "")
    return f"mysql+pymysql://{user}:{password}@{host}:{port}/{name}?charset=utf8mb4"


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    return create_engine(_database_url(), pool_pre_ping=True, future=True)


def initialise_database() -> None:
    """Crée les tables au premier démarrage, sans écraser les données."""
    statements = [
        """CREATE TABLE IF NOT EXISTS properties (
            id INT AUTO_INCREMENT PRIMARY KEY,
            name VARCHAR(150) NOT NULL,
            property_type ENUM('Appartement','Meublé','Garage') NOT NULL DEFAULT 'Appartement',
            address VARCHAR(255) NOT NULL,
            postal_code VARCHAR(12), city VARCHAR(100),
            rooms DECIMAL(4,1), surface DECIMAL(8,2),
            notes TEXT, active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS tenants (
            id INT AUTO_INCREMENT PRIMARY KEY,
            first_name VARCHAR(100) NOT NULL, last_name VARCHAR(100) NOT NULL,
            email VARCHAR(150), phone VARCHAR(50),
            current_address VARCHAR(255), notes TEXT,
            active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS leases (
            id INT AUTO_INCREMENT PRIMARY KEY,
            property_id INT NOT NULL, tenant_id INT NOT NULL,
            start_date DATE NOT NULL, end_date DATE NULL,
            monthly_rent DECIMAL(10,2) NOT NULL,
            monthly_charges DECIMAL(10,2) NOT NULL DEFAULT 0,
            payment_day TINYINT NOT NULL DEFAULT 5,
            deposit DECIMAL(10,2) NOT NULL DEFAULT 0,
            caf_reference VARCHAR(100), notes TEXT,
            active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT fk_lease_property FOREIGN KEY (property_id) REFERENCES properties(id),
            CONSTRAINT fk_lease_tenant FOREIGN KEY (tenant_id) REFERENCES tenants(id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS payments (
            id INT AUTO_INCREMENT PRIMARY KEY,
            lease_id INT NOT NULL, payment_date DATE NOT NULL,
            amount DECIMAL(10,2) NOT NULL,
            payment_source ENUM('Locataire','CAF','Autre') NOT NULL DEFAULT 'Locataire',
            reference VARCHAR(255), bank_transaction_id VARCHAR(180) NULL UNIQUE,
            covered_month DATE NULL, notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT fk_payment_lease FOREIGN KEY (lease_id) REFERENCES leases(id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    ]
    with get_engine().begin() as conn:
        for statement in statements:
            conn.execute(text(statement))


def query(sql: str, params: dict | None = None) -> pd.DataFrame:
    return pd.read_sql(text(sql), get_engine(), params=params or {})


def execute(sql: str, params: dict | None = None) -> None:
    with get_engine().begin() as conn:
        conn.execute(text(sql), params or {})


def scalar(sql: str, params: dict | None = None):
    with get_engine().connect() as conn:
        return conn.execute(text(sql), params or {}).scalar()


def first_day(value: date) -> date:
    return value.replace(day=1)


def property_options(active_only: bool = False) -> pd.DataFrame:
    clause = "WHERE active = TRUE" if active_only else ""
    return query(f"SELECT id, name, property_type, address, postal_code, city, rooms, surface, notes, active FROM properties {clause} ORDER BY name")


def tenant_options(active_only: bool = False) -> pd.DataFrame:
    clause = "WHERE active = TRUE" if active_only else ""
    return query(f"SELECT id, first_name, last_name, email, phone, current_address, notes, active FROM tenants {clause} ORDER BY last_name, first_name")


def leases_for_month(month: date) -> pd.DataFrame:
    return query(
        """SELECT l.*, p.name AS property_name, p.property_type, p.address,
                  t.first_name, t.last_name, t.email, t.phone,
                  (l.monthly_rent + l.monthly_charges) AS due_amount,
                  COALESCE((SELECT SUM(pa.amount) FROM payments pa
                    WHERE pa.lease_id = l.id AND pa.covered_month = :month), 0) AS paid_amount
           FROM leases l JOIN properties p ON p.id=l.property_id JOIN tenants t ON t.id=l.tenant_id
           WHERE l.active=TRUE AND l.start_date <= LAST_DAY(:month)
             AND (l.end_date IS NULL OR l.end_date >= :month)
           ORDER BY p.name, t.last_name""",
        {"month": first_day(month)},
    )


def active_leases() -> pd.DataFrame:
    return query(
        """SELECT l.*, p.name AS property_name, t.first_name, t.last_name,
                  (l.monthly_rent + l.monthly_charges) AS due_amount
           FROM leases l JOIN properties p ON p.id=l.property_id JOIN tenants t ON t.id=l.tenant_id
           WHERE l.active=TRUE ORDER BY p.name, t.last_name"""
    )

