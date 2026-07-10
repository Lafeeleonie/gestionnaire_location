from __future__ import annotations

import os
import re
from datetime import date

import pandas as pd
import streamlit as st

from metier.database import (
    active_leases, execute, first_day, initialise_database, leases_for_month,
    property_options, query, scalar, tenant_options,
)
from metier.quittances import make_receipt
from metier.rapprochement import identifiant_transaction, lire_operations_positives, normalise, proposition_bail
from metier.suivi import enrichir_suivi_mensuel

st.set_page_config(page_title="Gestion Location", page_icon="🏠", layout="wide")


def euro(value) -> str:
    return f"{float(value or 0):,.2f} €".replace(",", " ").replace(".", ",")


def month_label(value: date) -> str:
    months = ["janvier", "février", "mars", "avril", "mai", "juin",
              "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
    return f"{months[value.month - 1]} {value.year}"


@st.cache_resource
def setup() -> bool:
    initialise_database()
    return True


try:
    setup()
except Exception as exc:
    st.error("Connexion à MariaDB impossible. Vérifiez le fichier .env, le réseau et les droits MariaDB.")
    st.code(str(exc))
    st.stop()

st.title("🏠 Gestion Location")
st.caption("Locations, règlements, CAF, impayés et quittances.")
page = st.sidebar.radio(
    "Navigation",
    ["Tableau de bord", "Appartements", "Locataires", "Locations", "Relevés bancaires", "Quittances"],
)


def dashboard() -> None:
    st.header("Tableau de bord")
    month = first_day(st.date_input("Mois à suivre", value=first_day(date.today()), format="DD/MM/YYYY"))
    data = leases_for_month(month)
    if data.empty:
        st.info("Aucune location active pour ce mois. Créez d'abord un bien, un locataire puis un bail.")
        return

    data = enrichir_suivi_mensuel(data)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Attendu", euro(data.due_amount.sum()))
    c2.metric("Reçu", euro(data.paid_amount.sum()))
    c3.metric("À recevoir", euro(data.restant.sum()))
    c4.metric("Locations à jour", f"{(data.statut == 'À jour').sum()} / {len(data)}")

    st.subheader(f"Situation par appartement — {month_label(month)}")
    view = data.copy()
    view["Locataire"] = view.first_name + " " + view.last_name
    view = view.rename(columns={
        "property_name": "Appartement", "property_type": "Type",
        "due_amount": "Dû", "paid_amount": "Reçu", "restant": "Reste", "statut": "Statut",
    })
    st.dataframe(
        view[["Appartement", "Type", "Locataire", "Dû", "Reçu", "Reste", "Statut"]],
        hide_index=True, use_container_width=True,
        column_config={
            "Dû": st.column_config.NumberColumn(format="%.2f €"),
            "Reçu": st.column_config.NumberColumn(format="%.2f €"),
            "Reste": st.column_config.NumberColumn(format="%.2f €"),
        },
    )

    st.subheader("Enregistrer un règlement")
    labels = {int(row.id): f"{row.property_name} — {row.first_name} {row.last_name}" for _, row in data.iterrows()}
    with st.form("manual_payment", clear_on_submit=True):
        lease_id = st.selectbox("Location", list(labels), format_func=labels.get)
        col1, col2, col3 = st.columns(3)
        payment_date = col1.date_input("Date", value=date.today())
        amount = col2.number_input("Montant reçu (€)", min_value=0.01, step=10.0)
        source = col3.selectbox("Origine", ["Locataire", "CAF", "Autre"])
        reference = st.text_input("Référence / commentaire")
        if st.form_submit_button("Ajouter le règlement", type="primary"):
            execute(
                """INSERT INTO payments (lease_id,payment_date,amount,payment_source,reference,covered_month)
                   VALUES (:lease_id,:payment_date,:amount,:source,:reference,:month)""",
                {"lease_id": lease_id, "payment_date": payment_date, "amount": amount,
                 "source": source, "reference": reference, "month": month},
            )
            st.success("Règlement enregistré.")
            st.rerun()


def properties() -> None:
    st.header("Appartements, meublés et garages")
    existing = property_options()
    history_tab, manage_tab = st.tabs(["Parc et historique", "Créer / modifier"])

    with history_tab:
        if existing.empty:
            st.info("Aucun bien enregistré.")
        else:
            display = existing.rename(columns={
                "name": "Nom", "property_type": "Type", "address": "Adresse",
                "postal_code": "Code postal", "city": "Ville", "surface": "Surface m²", "active": "Actif",
            })
            st.dataframe(display, hide_index=True, use_container_width=True)
            choice = st.selectbox(
                "Voir l'historique d'un appartement", existing.id.tolist(),
                format_func=lambda value: existing.loc[existing.id == value, "name"].iloc[0],
            )
            prop = existing[existing.id == choice].iloc[0]
            st.subheader(f"Historique — {prop['name']}")
            leases_history = query(
                """SELECT CONCAT(t.first_name, ' ', t.last_name) AS locataire,
                          l.start_date AS debut, l.end_date AS fin, l.monthly_rent AS loyer,
                          l.monthly_charges AS charges, l.active AS actif
                   FROM leases l JOIN tenants t ON t.id=l.tenant_id
                   WHERE l.property_id=:id ORDER BY l.start_date DESC""", {"id": int(choice)}
            )
            st.caption("Occupations")
            st.dataframe(leases_history, hide_index=True, use_container_width=True)
            payments_history = query(
                """SELECT p.payment_date AS date, CONCAT(t.first_name, ' ', t.last_name) AS locataire,
                          p.amount AS montant, p.payment_source AS origine, p.covered_month AS mois, p.reference
                   FROM payments p JOIN leases l ON l.id=p.lease_id JOIN tenants t ON t.id=l.tenant_id
                   WHERE l.property_id=:id ORDER BY p.payment_date DESC""", {"id": int(choice)}
            )
            st.caption("Règlements reçus")
            st.dataframe(payments_history, hide_index=True, use_container_width=True)

    with manage_tab:
        with st.form("property_create", clear_on_submit=True):
            name = st.text_input("Nom du bien *", placeholder="T2 - rue des Lilas")
            c1, c2 = st.columns(2)
            prop_type = c1.selectbox("Type", ["Appartement", "Meublé", "Garage"])
            address = c2.text_input("Adresse *")
            c3, c4, c5 = st.columns(3)
            postal_code = c3.text_input("Code postal")
            city = c4.text_input("Ville")
            surface = c5.number_input("Surface (m²)", min_value=0.0, step=1.0)
            rooms = st.number_input("Nombre de pièces", min_value=0.0, step=0.5)
            notes = st.text_area("Notes")
            if st.form_submit_button("Créer le bien", type="primary"):
                if not name or not address:
                    st.warning("Le nom et l'adresse sont obligatoires.")
                else:
                    execute(
                        """INSERT INTO properties (name,property_type,address,postal_code,city,rooms,surface,notes)
                           VALUES (:name,:type,:address,:postal_code,:city,:rooms,:surface,:notes)""",
                        {"name": name, "type": prop_type, "address": address, "postal_code": postal_code,
                         "city": city, "rooms": rooms or None, "surface": surface or None, "notes": notes},
                    )
                    st.success("Bien créé.")
                    st.rerun()

        if not existing.empty:
            st.divider()
            st.subheader("Modifier ou désactiver un bien")
            target = st.selectbox(
                "Bien à gérer", existing.id.tolist(),
                format_func=lambda value: existing.loc[existing.id == value, "name"].iloc[0],
                key="property_to_edit",
            )
            row = existing[existing.id == target].iloc[0]
            with st.form("property_edit"):
                name = st.text_input("Nom", value=row["name"])
                c1, c2 = st.columns(2)
                prop_type = c1.selectbox("Type", ["Appartement", "Meublé", "Garage"],
                                         index=["Appartement", "Meublé", "Garage"].index(row["property_type"]))
                address = c2.text_input("Adresse", value=row["address"])
                c3, c4, c5 = st.columns(3)
                postal_code = c3.text_input("Code postal", value=row["postal_code"] or "")
                city = c4.text_input("Ville", value=row["city"] or "")
                surface = c5.number_input("Surface (m²)", min_value=0.0, value=float(row["surface"] or 0))
                rooms = st.number_input("Nombre de pièces", min_value=0.0, value=float(row["rooms"] or 0), step=0.5)
                notes = st.text_area("Notes", value=row["notes"] or "")
                active = st.checkbox("Bien actif", value=bool(row["active"]))
                if st.form_submit_button("Enregistrer les modifications"):
                    execute(
                        """UPDATE properties SET name=:name,property_type=:type,address=:address,
                           postal_code=:postal_code,city=:city,rooms=:rooms,surface=:surface,notes=:notes,active=:active
                           WHERE id=:id""",
                        {"id": int(target), "name": name, "type": prop_type, "address": address,
                         "postal_code": postal_code, "city": city, "rooms": rooms or None,
                         "surface": surface or None, "notes": notes, "active": active},
                    )
                    st.success("Bien mis à jour.")
                    st.rerun()


def tenants() -> None:
    st.header("Locataires")
    existing = tenant_options()
    list_tab, manage_tab = st.tabs(["Liste", "Créer / modifier"])

    with list_tab:
        if existing.empty:
            st.info("Aucun locataire enregistré.")
        else:
            display = existing.rename(columns={
                "first_name": "Prénom", "last_name": "Nom", "current_address": "Adresse", "active": "Actif",
            })
            st.dataframe(display, hide_index=True, use_container_width=True)

    with manage_tab:
        with st.form("tenant_create", clear_on_submit=True):
            c1, c2 = st.columns(2)
            first_name = c1.text_input("Prénom *")
            last_name = c2.text_input("Nom *")
            c3, c4 = st.columns(2)
            email = c3.text_input("E-mail")
            phone = c4.text_input("Téléphone")
            address = st.text_input("Adresse actuelle")
            notes = st.text_area("Notes")
            if st.form_submit_button("Créer le locataire", type="primary"):
                if not first_name or not last_name:
                    st.warning("Le prénom et le nom sont obligatoires.")
                else:
                    execute(
                        """INSERT INTO tenants (first_name,last_name,email,phone,current_address,notes)
                           VALUES (:first_name,:last_name,:email,:phone,:address,:notes)""",
                        {"first_name": first_name, "last_name": last_name, "email": email, "phone": phone,
                         "address": address, "notes": notes},
                    )
                    st.success("Locataire créé.")
                    st.rerun()

        if not existing.empty:
            st.divider()
            st.subheader("Modifier ou désactiver un locataire")
            target = st.selectbox(
                "Locataire à gérer", existing.id.tolist(),
                format_func=lambda value: (
                    f"{existing.loc[existing.id == value, 'first_name'].iloc[0]} "
                    f"{existing.loc[existing.id == value, 'last_name'].iloc[0]}"
                ), key="tenant_to_edit",
            )
            row = existing[existing.id == target].iloc[0]
            with st.form("tenant_edit"):
                c1, c2 = st.columns(2)
                first_name = c1.text_input("Prénom", value=row["first_name"])
                last_name = c2.text_input("Nom", value=row["last_name"])
                c3, c4 = st.columns(2)
                email = c3.text_input("E-mail", value=row["email"] or "")
                phone = c4.text_input("Téléphone", value=row["phone"] or "")
                address = st.text_input("Adresse actuelle", value=row["current_address"] or "")
                notes = st.text_area("Notes", value=row["notes"] or "")
                active = st.checkbox("Locataire actif", value=bool(row["active"]))
                if st.form_submit_button("Enregistrer les modifications"):
                    execute(
                        """UPDATE tenants SET first_name=:first_name,last_name=:last_name,email=:email,
                           phone=:phone,current_address=:address,notes=:notes,active=:active WHERE id=:id""",
                        {"id": int(target), "first_name": first_name, "last_name": last_name, "email": email,
                         "phone": phone, "address": address, "notes": notes, "active": active},
                    )
                    st.success("Locataire mis à jour.")
                    st.rerun()


def leases() -> None:
    st.header("Locations / baux")
    properties_df = property_options(active_only=True)
    tenants_df = tenant_options(active_only=True)
    current = active_leases()

    st.subheader("Locations actives")
    if current.empty:
        st.info("Aucun bail actif.")
    else:
        display = current.rename(columns={
            "property_name": "Bien", "first_name": "Prénom", "last_name": "Nom",
            "start_date": "Début", "monthly_rent": "Loyer", "monthly_charges": "Charges", "due_amount": "Total dû",
        })
        st.dataframe(display[["Bien", "Prénom", "Nom", "Début", "Loyer", "Charges", "Total dû", "payment_day"]],
                     hide_index=True, use_container_width=True)

    st.subheader("Créer une location")
    if properties_df.empty or tenants_df.empty:
        st.info("Créez au minimum un bien et un locataire avant d'établir un bail.")
        return

    property_labels = {int(row.id): f"{row.name} ({row.property_type})" for _, row in properties_df.iterrows()}
    tenant_labels = {int(row.id): f"{row.first_name} {row.last_name}" for _, row in tenants_df.iterrows()}
    with st.form("lease_create", clear_on_submit=True):
        c1, c2 = st.columns(2)
        property_id = c1.selectbox("Bien *", list(property_labels), format_func=property_labels.get)
        tenant_id = c2.selectbox("Locataire *", list(tenant_labels), format_func=tenant_labels.get)
        c3, c4 = st.columns(2)
        start_date = c3.date_input("Début du bail *", value=date.today())
        end_date = c4.date_input("Fin du bail (optionnelle)", value=None)
        c5, c6, c7 = st.columns(3)
        monthly_rent = c5.number_input("Loyer hors charges (€) *", min_value=0.0, step=10.0)
        monthly_charges = c6.number_input("Charges mensuelles (€)", min_value=0.0, step=10.0)
        payment_day = c7.number_input("Jour habituel de paiement", min_value=1, max_value=28, value=5)
        deposit = st.number_input("Dépôt de garantie (€)", min_value=0.0, step=10.0)
        caf_reference = st.text_input("Référence CAF (facultative)")
        notes = st.text_area("Notes du bail")
        if st.form_submit_button("Créer le bail", type="primary"):
            overlap = scalar("SELECT COUNT(*) FROM leases WHERE property_id=:property_id AND active=TRUE",
                             {"property_id": property_id})
            if monthly_rent <= 0:
                st.warning("Le loyer doit être supérieur à zéro.")
            elif overlap:
                st.warning("Ce bien a déjà une location active. Clôturez-la avant d'en créer une autre.")
            else:
                execute(
                    """INSERT INTO leases (property_id,tenant_id,start_date,end_date,monthly_rent,monthly_charges,
                       payment_day,deposit,caf_reference,notes)
                       VALUES (:property_id,:tenant_id,:start_date,:end_date,:monthly_rent,:monthly_charges,
                       :payment_day,:deposit,:caf_reference,:notes)""",
                    {"property_id": property_id, "tenant_id": tenant_id, "start_date": start_date,
                     "end_date": end_date, "monthly_rent": monthly_rent, "monthly_charges": monthly_charges,
                     "payment_day": payment_day, "deposit": deposit, "caf_reference": caf_reference, "notes": notes},
                )
                st.success("Bail créé.")
                st.rerun()

    if not current.empty:
        with st.expander("Clôturer une location"):
            target = st.selectbox(
                "Bail", current.id.tolist(),
                format_func=lambda value: (
                    f"{current.loc[current.id == value, 'property_name'].iloc[0]} — "
                    f"{current.loc[current.id == value, 'first_name'].iloc[0]} "
                    f"{current.loc[current.id == value, 'last_name'].iloc[0]}"
                ),
            )
            closing_date = st.date_input("Date de fin", value=date.today())
            if st.button("Clôturer le bail"):
                execute("UPDATE leases SET active=FALSE,end_date=:end_date WHERE id=:id",
                        {"end_date": closing_date, "id": int(target)})
                st.success("Bail clôturé.")
                st.rerun()


def import_bank() -> None:
    st.header("Import des relevés bancaires")
    st.write("Importez un CSV bancaire. L'application propose automatiquement une location selon le libellé et le montant, puis vous validez chaque ligne.")
    month = first_day(st.date_input("Mois auquel affecter les règlements", value=first_day(date.today()), key="bank_month"))
    uploaded = st.file_uploader("Relevé bancaire CSV", type=["csv", "txt"])
    leases_df = active_leases()
    if uploaded is None:
        st.info("Colonnes reconnues automatiquement : date, libellé / description, montant / crédit.")
        return
    if leases_df.empty:
        st.warning("Aucun bail actif : aucun règlement ne peut être rapproché.")
        return

    try:
        raw = pd.read_csv(uploaded, sep=None, engine="python", encoding="utf-8-sig")
    except UnicodeDecodeError:
        uploaded.seek(0)
        raw = pd.read_csv(uploaded, sep=None, engine="python", encoding="latin-1")
    if raw.empty:
        st.warning("Le fichier ne contient aucune ligne.")
        return
    st.caption("Aperçu du fichier importé")
    st.dataframe(raw.head(10), hide_index=True, use_container_width=True)

    columns = list(raw.columns)
    normal_columns = {col: normalise(col) for col in columns}
    def guessed(words: list[str]) -> str:
        return next((col for col in columns if any(word in normal_columns[col] for word in words)), columns[0])

    c1, c2, c3 = st.columns(3)
    date_col = c1.selectbox("Colonne date", columns, index=columns.index(guessed(["date"])))
    description_col = c2.selectbox("Colonne libellé", columns, index=columns.index(guessed(["libelle", "description", "operation", "motif"])))
    amount_col = c3.selectbox("Colonne montant", columns, index=columns.index(guessed(["montant", "credit", "amount", "somme"])))

    staged = lire_operations_positives(raw, date_col, description_col, amount_col)
    if staged.empty:
        st.warning("Aucun crédit positif lisible n'a été trouvé.")
        return

    labels = {0: "— Ne pas importer —"}
    for _, lease in leases_df.iterrows():
        labels[int(lease.id)] = f"{lease.property_name} — {lease.first_name} {lease.last_name} ({euro(lease.due_amount)})"

    st.subheader("Validation des rapprochements")
    st.caption("Pour chaque crédit, choisissez le bail concerné et la source. Les doublons sont ignorés.")
    with st.form("bank_import"):
        assignments, sources = {}, {}
        for row_index, row in staged.iterrows():
            proposed = proposition_bail(row, leases_df)
            a, b, c, d, e = st.columns([1.2, 3.3, 1.1, 2.8, 1.2])
            a.write(row.date.strftime("%d/%m/%Y"))
            b.write(str(row.reference)[:90])
            c.write(euro(row.amount))
            assignments[row_index] = d.selectbox("Affectation", list(labels), index=list(labels).index(proposed),
                                                  format_func=labels.get, key=f"assignment_{row_index}", label_visibility="collapsed")
            sources[row_index] = e.selectbox("Source", ["Locataire", "CAF", "Autre"],
                                              key=f"source_{row_index}", label_visibility="collapsed")
        if st.form_submit_button("Importer les lignes sélectionnées", type="primary"):
            added = 0
            for row_index, lease_id in assignments.items():
                if not lease_id:
                    continue
                row = staged.loc[row_index]
                transaction_id = identifiant_transaction(row)
                if not scalar("SELECT COUNT(*) FROM payments WHERE bank_transaction_id=:id", {"id": transaction_id}):
                    execute(
                        """INSERT INTO payments (lease_id,payment_date,amount,payment_source,reference,bank_transaction_id,covered_month)
                           VALUES (:lease,:payment_date,:amount,:source,:reference,:transaction_id,:month)""",
                        {"lease": int(lease_id), "payment_date": row.date, "amount": float(row.amount),
                         "source": sources[row_index], "reference": str(row.reference),
                         "transaction_id": transaction_id, "month": month},
                    )
                    added += 1
            st.success(f"{added} règlement(s) importé(s).")
            st.rerun()


def receipts() -> None:
    st.header("Quittances de loyer")
    month = first_day(st.date_input("Mois de la quittance", value=first_day(date.today()), key="receipt_month"))
    data = leases_for_month(month)
    if data.empty:
        st.info("Aucune location active pour ce mois.")
        return
    full = data[data.paid_amount.astype(float) >= data.due_amount.astype(float)]
    if full.empty:
        st.warning("Aucune quittance disponible : un règlement complet est nécessaire pour la période choisie.")
        return
    labels = {int(row.id): f"{row.property_name} — {row.first_name} {row.last_name}" for _, row in full.iterrows()}
    lease_id = st.selectbox("Location réglée", list(labels), format_func=labels.get)
    lease = full[full.id == lease_id].iloc[0]
    st.success(f"Règlement complet enregistré : {euro(lease.paid_amount)}.")
    pdf = make_receipt(lease, month, float(lease.paid_amount))
    filename = re.sub(r"[^a-zA-Z0-9_-]", "_", str(lease.property_name))
    st.download_button(
        "Télécharger la quittance PDF", data=pdf,
        file_name=f"quittance_{filename}_{month.strftime('%Y_%m')}.pdf",
        mime="application/pdf", type="primary",
    )


{
    "Tableau de bord": dashboard,
    "Appartements": properties,
    "Locataires": tenants,
    "Locations": leases,
    "Relevés bancaires": import_bank,
    "Quittances": receipts,
}[page]()
