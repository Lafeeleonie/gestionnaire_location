from __future__ import annotations

import os
import re
import hmac
from calendar import monthrange
from datetime import date
from hashlib import sha256
from pathlib import Path

import pandas as pd
import streamlit as st

from metier.database import (
    active_leases, ajuster_allocations_caf, allocations_caf_mensuelles, comptes_locatifs, creer_echeances_locatives, diagnostic_dpe, ecritures_compte_bail, execute, execute_insert_id, first_day, historique_baux, initialise_database, leases_for_month, montant_caf_bancaire, transaction_deja_importee,
    appliquer_revision_loyer, enregistrer_revision_loyer, historique_revisions_loyer, indices_irl,
    annexes_du_bail, archiver_bail_final, dernier_indice_irl, marquer_lettre_preparee, organisation, property_options, query, sauvegarder_annexe_bail, sauvegarder_diagnostic_dpe, sauvegarder_organisation, scalar, terminer_bail, tenant_options, enregistrer_document_locataire, enregistrer_document_locatif, documents_du_locataire, enregistrer_releve_bancaire, releves_bancaires_enregistres,
)
from metier.bail import AnnexData, calculer_premiere_echeance_prorata, generate_lease_document
from metier.authentification import NOM_COOKIE_SESSION, creer_jeton_souvenir, jeton_session_valide
from metier.documents import sauvegarder_document_locatif, sauvegarder_releve_bancaire
from metier.quittances import make_receipt, make_revision_letter
from metier.rapprochement import est_virement_caf, identifiant_transaction, lire_dates, lire_operations_positives, normalise, proposition_bail, repartition_caf_collective
from metier.releves_bancaires import lire_releve_csv, premier_jour_mois
from metier.revision_loyer import ZONES_IRL, calculer_loyer_revise, en_date, verifier_revision
from metier.suivi import enrichir_suivi_mensuel, preparer_grand_livre

st.set_page_config(page_title="Gestion Location", page_icon="🏠", layout="wide")

_SESSION_BROWSER = st.components.v2.component(
    "gestion_location_session_browser",
    js="""
export default function(component) {
  const { data, setTriggerValue } = component
  const action = data?.action
  if (!action) return
  const options = { method: action === "remember" ? "POST" : "DELETE", credentials: "same-origin" }
  if (action === "remember") {
    options.headers = { "Content-Type": "application/json" }
    options.body = JSON.stringify({ grant: data.grant })
  }
  fetch("/auth/session", options)
    .then(response => {
      if (!response.ok) throw new Error("Session non enregistrée")
      setTriggerValue("completed", action)
    })
    .catch(() => setTriggerValue("completed", "error"))
}
""",
)


def synchroniser_session_navigateur(action: str, grant: str = "") -> str | None:
    """Demande au point d'entrée ASGI de créer ou supprimer le cookie HttpOnly."""
    result = _SESSION_BROWSER(
        key="browser_session",
        data={"action": action, "grant": grant},
        height=0,
        on_completed_change=lambda: None,
    )
    return getattr(result, "completed", None)


def exiger_authentification() -> None:
    """Protège les données personnelles lorsque l'application est accessible en réseau."""
    password = os.getenv("APP_PASSWORD", "")
    if not password:
        st.error("APP_PASSWORD est obligatoire. Définissez un mot de passe fort dans le fichier .env avant de démarrer l'application.")
        st.stop()
    session_cookie = st.context.cookies.get(NOM_COOKIE_SESSION, "")
    if session_cookie and jeton_session_valide(session_cookie):
        st.session_state["authenticated"] = True

    if st.session_state.get("logout_pending"):
        completed = synchroniser_session_navigateur("logout")
        if completed == "logout":
            st.session_state.clear()
            st.rerun()
        if completed == "error":
            st.error("La fermeture de session a échoué. Réessayez.")
        else:
            st.info("Fermeture de session en cours…")
        st.stop()

    if st.session_state.get("authenticated"):
        grant = st.session_state.get("remember_grant", "")
        if grant:
            completed = synchroniser_session_navigateur("remember", grant)
            if completed == "remember":
                st.session_state.pop("remember_grant", None)
            elif completed == "error":
                st.session_state.pop("remember_grant", None)
                st.warning("La session n'a pas pu être mémorisée dans ce navigateur.")
        return
    st.title("Gestion Location")
    st.info("Authentification requise")
    with st.form("login"):
        submitted_password = st.text_input("Mot de passe", type="password", key="login_password")
        remember = st.checkbox("Se souvenir de moi pendant 30 jours", value=True)
        submitted = st.form_submit_button("Ouvrir l'application", type="primary")
    if submitted:
        if hmac.compare_digest(submitted_password, password):
            st.session_state["authenticated"] = True
            if remember:
                st.session_state["remember_grant"] = creer_jeton_souvenir()
            st.rerun()
        st.error("Mot de passe incorrect.")
    st.stop()


def euro(value) -> str:
    return f"{float(value or 0):,.2f} €".replace(",", " ").replace(".", ",")


def texte_ou_vide(value) -> str:
    """Évite d'afficher ou d'envoyer la valeur pandas NaN dans les formulaires."""
    return "" if pd.isna(value) else str(value)


def nombre_ou_zero(value) -> float:
    """Transforme une valeur numérique absente de MariaDB en zéro pour Streamlit."""
    return 0.0 if pd.isna(value) else float(value)


def classer_document_locatif(bail_id: int, locataire_id: int, prenom: str, nom: str,
                             categorie: str, nom_fichier: str, contenu: bytes,
                             mime_type: str = "application/pdf") -> str:
    """Classe un document par locataire et en conserve la référence en base."""
    chemin = sauvegarder_document_locatif(locataire_id, prenom, nom, categorie, nom_fichier, contenu)
    relatif = str(chemin.relative_to(Path(__file__).resolve().parent))
    enregistrer_document_locatif(bail_id, locataire_id, categorie, nom_fichier, relatif, mime_type, len(contenu))
    return relatif


def classer_document_locataire(locataire_id: int, prenom: str, nom: str, categorie: str,
                               nom_fichier: str, contenu: bytes, mime_type: str) -> str:
    chemin = sauvegarder_document_locatif(locataire_id, prenom, nom, categorie, nom_fichier, contenu)
    relatif = str(chemin.relative_to(Path(__file__).resolve().parent))
    enregistrer_document_locataire(locataire_id, categorie, nom_fichier, relatif, mime_type, len(contenu))
    return relatif


def month_label(value: date) -> str:
    months = ["janvier", "février", "mars", "avril", "mai", "juin",
              "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
    return f"{months[value.month - 1]} {value.year}"


def afficher_tableau(data: pd.DataFrame, **kwargs) -> None:
    """Affiche les dates des tableaux au format français sans modifier les données."""
    column_config = dict(kwargs.pop("column_config", {}) or {})
    for column in data.columns:
        values = data[column].dropna()
        is_date = pd.api.types.is_datetime64_any_dtype(data[column]) or (
            not values.empty and values.map(lambda value: isinstance(value, (date, pd.Timestamp))).all()
        )
        if is_date:
            column_config.setdefault(column, st.column_config.DateColumn(format="DD/MM/YYYY"))
    st.dataframe(data, column_config=column_config, **kwargs)


def afficher_ecritures_compte(bail_id: int, key_suffix: str = "") -> None:
    """Affiche le grand livre d'un compte, des écritures récentes aux plus anciennes."""
    ecritures = ecritures_compte_bail(bail_id)
    if ecritures.empty:
        st.info("Aucune écriture sur ce compte.")
        return
    affichage = preparer_grand_livre(ecritures).rename(columns={
        "date": "Date", "nature": "Nature", "libelle": "Libellé", "debit": "Débit",
        "credit": "Crédit", "reference": "Référence",
    })
    afficher_tableau(
        affichage, hide_index=True, width="stretch",
        column_config={
            "Débit": st.column_config.NumberColumn(format="%.2f €"),
            "Crédit": st.column_config.NumberColumn(format="%.2f €"),
            "Solde du compte": st.column_config.NumberColumn(format="%.2f €"),
        }, key=f"ledger_{bail_id}_{key_suffix}",
    )


@st.cache_resource
def setup() -> bool:
    initialise_database()
    return True


exiger_authentification()

try:
    setup()
    # Cette vérification reste hors cache afin de détecter un nouveau mois même
    # si le serveur Streamlit est resté ouvert entre deux journées.
    creer_echeances_locatives()
except Exception as exc:
    st.error("Connexion à MariaDB impossible. Vérifiez le fichier .env, le réseau et les droits MariaDB.")
    if os.getenv("APP_DEBUG", "").lower() == "true":
        st.code(str(exc))
    st.stop()

st.title("🏠 Gestion Location")
st.caption("Locations, règlements, CAF, impayés et quittances.")
PAGES = ["Tableau de bord", "Appartements", "Locataires", "Locations", "Révisions de loyer", "CAF", "Relevés bancaires", "Quittances", "Paramètres SCI"]
page_dans_url = st.query_params.get("page", PAGES[0])
page_dans_url = page_dans_url if page_dans_url in PAGES else PAGES[0]
st.sidebar.markdown("### Navigation")
if st.sidebar.button("Se déconnecter", icon=":material/logout:", width="stretch"):
    st.session_state["logout_pending"] = True
    st.rerun()
page = page_dans_url
for item in PAGES:
    if st.sidebar.button(item, key=f"nav_{item}", width="stretch",
                         type="primary" if item == page else "secondary"):
        st.query_params["page"] = item
        st.rerun()


def dashboard() -> None:
    st.header("Tableau de bord")
    mois_noms = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
    today = date.today()
    selector_month, selector_year = st.columns([2, 1])
    month_number = selector_month.selectbox("Mois suivi", list(range(1, 13)), index=today.month - 1, format_func=lambda value: mois_noms[value - 1], key="dashboard_month")
    years = list(range(2016, today.year + 2))
    year = selector_year.selectbox("Année", years, index=years.index(today.year), key="dashboard_year")
    month = date(year, month_number, 1)
    st.caption(f"Suivi général du mois — {month_label(month)}")

    data = enrichir_suivi_mensuel(leases_for_month(month))
    if not data.empty:
        data["Locataire"] = data.first_name + " " + data.last_name
    accounts = comptes_locatifs()
    general_tab, property_tab, outstanding_tab, payment_tab = st.tabs(["Suivi général", "Par appartement", "À relancer", "Encaissements"])

    with general_tab:
        if data.empty:
            st.info("Aucune échéance de loyer n'est enregistrée pour ce mois.")
        else:
            with st.container(horizontal=True):
                st.metric("Débité ce mois", euro(data.due_amount.sum()), border=True)
                st.metric("Crédité ce mois", euro(data.paid_amount.sum()), border=True)
                st.metric("À recevoir", euro(data.restant.sum()), border=True)
                st.metric("Locations à jour", f"{(data.statut == 'À jour').sum()} / {len(data)}", border=True)
            view = data.rename(columns={
                "property_name": "Appartement", "property_type": "Type", "due_amount": "Débit",
                "paid_amount": "Crédit", "restant": "Reste", "statut": "Statut",
            })
            st.subheader("Situation du mois")
            afficher_tableau(view[["Appartement", "Type", "Locataire", "Débit", "Crédit", "Reste", "Statut"]], hide_index=True, width="stretch", column_config={
                "Débit": st.column_config.NumberColumn(format="%.2f €"), "Crédit": st.column_config.NumberColumn(format="%.2f €"), "Reste": st.column_config.NumberColumn(format="%.2f €"),
            })

    with property_tab:
        if accounts.empty:
            st.info("Aucun compte locatif n'est encore disponible.")
            return
        properties = accounts.property_name.drop_duplicates().tolist()
        selected_property = st.selectbox("Appartement", properties, key="dashboard_property")
        property_data = accounts[accounts.property_name == selected_property]
        total_debits, total_credits, total_balance = property_data.debits.sum(), property_data.credits.sum(), property_data.balance.sum()
        c1, c2, c3 = st.columns(3)
        c1.metric("Débits cumulés", euro(total_debits), border=True)
        c2.metric("Crédits cumulés", euro(total_credits), border=True)
        c3.metric("Solde du compte", euro(total_balance), border=True)
        property_view = property_data.assign(Locataire=property_data.first_name + " " + property_data.last_name).rename(columns={
            "debits": "Débits", "credits": "Crédits", "balance": "Solde", "amount_to_receive": "À recevoir",
        })
        st.caption("Récapitulatif complet des comptes")
        afficher_tableau(property_view[["Locataire", "Débits", "Crédits", "Solde", "À recevoir"]], hide_index=True, width="stretch", column_config={
            "Débits": st.column_config.NumberColumn(format="%.2f €"), "Crédits": st.column_config.NumberColumn(format="%.2f €"), "Solde": st.column_config.NumberColumn(format="%.2f €"), "À recevoir": st.column_config.NumberColumn(format="%.2f €"),
        })
        lease_id = st.selectbox("Voir les écritures du compte", property_data.id.tolist(), format_func=lambda value: f"{property_data.loc[property_data.id == value, 'first_name'].iloc[0]} {property_data.loc[property_data.id == value, 'last_name'].iloc[0]}", key="dashboard_property_ledger")
        st.caption("Écritures complètes — les plus anciennes figurent en bas.")
        afficher_ecritures_compte(int(lease_id), "property")

    with outstanding_tab:
        outstanding = accounts[accounts.amount_to_receive > 0].copy()
        if outstanding.empty:
            st.success("Aucun compte ne présente de solde à régulariser.")
        else:
            outstanding["Locataire"] = outstanding.first_name + " " + outstanding.last_name
            outstanding = outstanding.rename(columns={"property_name": "Appartement", "debits": "Débits", "credits": "Crédits", "amount_to_receive": "À relancer"})
            st.warning(f"{len(outstanding)} location(s) demandent un suivi.")
            afficher_tableau(outstanding[["Appartement", "Locataire", "Débits", "Crédits", "À relancer"]], hide_index=True, width="stretch", column_config={
                "Débits": st.column_config.NumberColumn(format="%.2f €"), "Crédits": st.column_config.NumberColumn(format="%.2f €"), "À relancer": st.column_config.NumberColumn(format="%.2f €"),
            })

    with payment_tab:
        active_accounts = accounts[accounts.active.astype(bool)] if not accounts.empty else accounts
        if active_accounts.empty:
            st.info("Aucun bail actif ne peut être crédité.")
            return
        st.subheader("Créditer un compte locatif")
        labels = {int(row.id): f"{row.property_name} — {row.first_name} {row.last_name}" for _, row in active_accounts.iterrows()}
        lease_id = st.selectbox("Compte à créditer", list(labels), format_func=labels.get, key="dashboard_payment_lease")
        with st.form("manual_payment", clear_on_submit=True, enter_to_submit=False):
            col1, col2, col3 = st.columns(3)
            payment_date = col1.date_input("Date", value=date.today())
            amount = col2.number_input("Montant à créditer (€)", min_value=0.01, step=10.0)
            source = col3.selectbox("Origine", ["Locataire", "CAF", "Autre"])
            reference = st.text_input("Référence / commentaire")
            if st.form_submit_button("Créditer le compte", type="primary"):
                execute("""INSERT INTO paiements (bail_id,date_paiement,montant,origine_paiement,reference,mois_concerne)
                           VALUES (:lease_id,:payment_date,:amount,:source,:reference,:month)""",
                        {"lease_id": lease_id, "payment_date": payment_date, "amount": amount, "source": source, "reference": reference, "month": first_day(payment_date)})
                st.session_state["dashboard_payment_confirmation"] = "Compte crédité."
                st.rerun()
        confirmation = st.session_state.pop("dashboard_payment_confirmation", None)
        if confirmation:
            st.success(confirmation)
        st.caption("Historique complet du compte — les plus anciennes écritures figurent en bas.")
        afficher_ecritures_compte(int(lease_id), "payment")


def properties() -> None:
    st.header("Appartements, meublés et garages")
    existing = property_options()
    history_tab, create_tab, edit_tab = st.tabs(["Parc et historique", "Créer", "Modifier"])

    with history_tab:
        if existing.empty:
            st.info("Aucun bien enregistré.")
        else:
            display = existing.rename(columns={
                "name": "Nom", "property_type": "Type", "address": "Adresse",
                "floor": "Étage", "dpe": "DPE", "base_rent": "Loyer de base", "postal_code": "Code postal", "city": "Ville", "surface": "Surface m²", "active": "Actif",
            })
            afficher_tableau(display, hide_index=True, width="stretch")
            choice = st.selectbox(
                "Voir l'historique d'un appartement", existing.id.tolist(),
                format_func=lambda value: existing.loc[existing.id == value, "name"].iloc[0],
            )
            prop = existing[existing.id == choice].iloc[0]
            st.subheader(f"Historique — {prop['name']}")
            leases_history = query(
                """SELECT CONCAT(t.prenom, ' ', t.nom) AS locataire,
                          b.date_debut AS debut, b.date_fin AS fin, b.loyer_mensuel AS loyer,
                          b.charges_mensuelles AS charges, b.actif AS actif
                   FROM baux b JOIN locataires t ON t.id=b.locataire_id
                   WHERE b.bien_id=:id ORDER BY b.date_debut DESC""", {"id": int(choice)}
            )
            st.caption("Occupations")
            afficher_tableau(leases_history, hide_index=True, width="stretch")
            payments_history = query(
                """SELECT p.date_paiement AS date, CONCAT(t.prenom, ' ', t.nom) AS locataire,
                          p.montant, p.origine_paiement AS origine, p.mois_concerne AS mois, p.reference
                   FROM paiements p JOIN baux b ON b.id=p.bail_id JOIN locataires t ON t.id=b.locataire_id
                   WHERE b.bien_id=:id ORDER BY p.date_paiement DESC""", {"id": int(choice)}
            )
            st.caption("Règlements reçus")
            afficher_tableau(payments_history, hide_index=True, width="stretch")

    with create_tab:
        with st.form("property_create", clear_on_submit=True):
            name = st.text_input("Nom du bien *", placeholder="T2 - rue des Lilas")
            c1, c2 = st.columns(2)
            prop_type = c1.selectbox("Type", ["Appartement", "Meublé", "Garage"])
            address = c2.text_input("Adresse libre (facultative)")
            c3, c4, c5, c6 = st.columns(4)
            floor = c3.text_input("Étage", placeholder="Ex. RDC, 1er, 2e")
            dpe = c4.selectbox("Classe DPE", ["Non renseigné", "A", "B", "C", "D", "E", "F", "G"])
            postal_code = c5.text_input("Code postal")
            city = c6.text_input("Ville")
            surface = st.number_input("Surface (m²)", min_value=0.0, step=1.0)
            rooms = st.number_input("Nombre de pièces", min_value=0.0, step=0.5)
            base_rent = st.number_input("Loyer de base hors charges (€)", min_value=0.0, step=10.0)
            notes = st.text_area("Notes")
            fiscal_id = st.text_input("Identifiant fiscal du logement")
            st.caption("Le numéro de voie, la voie et l'étage permettent d'identifier le logement. L'adresse libre est facultative.")
            a1, a2, a3 = st.columns(3)
            street_number = a1.text_input("Numéro de voie", placeholder="Ex. 4")
            street_name = a2.text_input("Voie", placeholder="Ex. rue Voltaire")
            address_complement = a3.text_input("Complément d'adresse")
            a4, a5, a6 = st.columns(3)
            building = a4.text_input("Bâtiment")
            staircase = a5.text_input("Escalier")
            door = a6.text_input("Porte / lot")
            c7, c8, c9 = st.columns(3)
            habitat_type = c7.selectbox("Type d'habitat", ["Immeuble collectif", "Maison individuelle", "À compléter"])
            legal_regime = c8.selectbox("Régime juridique", ["Copropriété", "Mono-propriété", "À compléter"])
            construction_period = c9.selectbox("Période de construction", ["Avant 1949", "1949 à 1974", "1975 à 1989", "1990 à 2005", "Depuis 2006", "À compléter"])
            annexes = st.text_area("Parties annexes", placeholder="Ex. terrasse, balcon, cave, jardin")
            equipment = st.text_area("Équipements", placeholder="Ex. cuisine équipée, douche, VMC")
            c10, c11 = st.columns(2)
            heating = c10.selectbox("Production de chauffage", ["Individuel électrique", "Individuel gaz", "Individuel autre", "Collectif", "Sans chauffage", "Autre / à préciser"])
            hot_water = c11.selectbox("Production d'eau chaude", ["Individuelle électrique", "Individuelle gaz", "Individuelle autre", "Collective", "Sans eau chaude", "Autre / à préciser"])
            communication = st.text_input("Accès TV / internet", placeholder="Ex. fibre, TNT")
            destination = st.selectbox("Destination des locaux", ["Habitation principale", "Usage mixte professionnel et habitation", "Garage / stationnement", "Autre / à préciser"])
            e1, e2, e3 = st.columns(3)
            energy_min = e1.number_input("Dépenses énergie min. (€)", min_value=0.0, step=10.0)
            energy_max = e2.number_input("Dépenses énergie max. (€)", min_value=0.0, step=10.0)
            energy_year = e3.number_input("Année de référence énergie", min_value=1900, max_value=2100, value=date.today().year)
            dpe_document = st.file_uploader("Fichier DPE (PDF)", type=["pdf"], key="new_property_dpe")
            dpe_expiration = st.date_input("Expiration du DPE (facultative)", value=None, key="new_property_dpe_expiry")
            if st.form_submit_button("Créer le bien", type="primary"):
                adresse_libre = address.strip()
                adresse_complete = adresse_libre or " ".join(
                    partie.strip() for partie in (street_number, street_name) if partie.strip()
                )
                if not name or not (adresse_libre or (street_number.strip() and street_name.strip())):
                    st.warning("Le nom et le numéro et la voie (ou une adresse libre) sont obligatoires.")
                else:
                    new_property_id = execute_insert_id(
                        """INSERT INTO biens (nom,type_bien,adresse,etage,dpe,loyer_base,code_postal,ville,nombre_pieces,surface,notes,
                           identifiant_fiscal,type_habitat,regime_juridique,periode_construction,parties_annexes,equipements,chauffage,eau_chaude,acces_communication,destination_locative,numero_voie,voie,complement_adresse,batiment,escalier,porte_lot,depenses_energie_min,depenses_energie_max,annee_reference_energie)
                           VALUES (:name,:type,:address,:floor,:dpe,:base_rent,:postal_code,:city,:rooms,:surface,:notes,
                           :fiscal_id,:habitat_type,:legal_regime,:construction_period,:annexes,:equipment,:heating,:hot_water,:communication,:destination,:street_number,:street_name,:address_complement,:building,:staircase,:door,:energy_min,:energy_max,:energy_year)""",
                        {"name": name, "type": prop_type, "address": adresse_complete, "postal_code": postal_code,
                         "floor": floor, "dpe": None if dpe == "Non renseigné" else dpe, "base_rent": base_rent or None, "city": city, "rooms": rooms or None, "surface": surface or None, "notes": notes,
                         "fiscal_id": fiscal_id, "habitat_type": habitat_type, "legal_regime": legal_regime, "construction_period": construction_period,
                         "annexes": annexes, "equipment": equipment, "heating": heating, "hot_water": hot_water, "communication": communication, "destination": destination,
                         "street_number": street_number, "street_name": street_name, "address_complement": address_complement, "building": building, "staircase": staircase, "door": door,
                         "energy_min": energy_min or None, "energy_max": energy_max or None, "energy_year": energy_year},
                    )
                    if dpe_document is not None:
                        sauvegarder_diagnostic_dpe(new_property_id, dpe_document.name, dpe_document.getvalue(), dpe_document.type or "application/pdf", dpe_expiration)
                    st.success("Bien créé.")
                    st.rerun()

    with edit_tab:
            if not existing.empty:
                        st.subheader("Modifier ou désactiver un bien")
                        target = st.selectbox(
                            "Bien à gérer", existing.id.tolist(),
                            format_func=lambda value: existing.loc[existing.id == value, "name"].iloc[0],
                            key="property_to_edit",
                        )
                        row = existing[existing.id == target].iloc[0]
                        address_default = (
                            "" if texte_ou_vide(row["numero_voie"]) and texte_ou_vide(row["voie"])
                            else texte_ou_vide(row["address"])
                        )
                        with st.form("property_edit"):
                            name = st.text_input("Nom", value=row["name"])
                            c1, c2 = st.columns(2)
                            prop_type = c1.selectbox("Type", ["Appartement", "Meublé", "Garage"],
                                                     index=["Appartement", "Meublé", "Garage"].index(row["property_type"]))
                            address = c2.text_input("Adresse libre (facultative)", value=address_default)
                            c3, c4, c5, c6 = st.columns(4)
                            floor = c3.text_input("Étage", value=texte_ou_vide(row["floor"]))
                            dpe_options = ["Non renseigné", "A", "B", "C", "D", "E", "F", "G"]
                            dpe_value = texte_ou_vide(row["dpe"])
                            dpe = c4.selectbox("Classe DPE", dpe_options, index=dpe_options.index(dpe_value) if dpe_value in dpe_options else 0)
                            postal_code = c5.text_input("Code postal", value=texte_ou_vide(row["postal_code"]))
                            city = c6.text_input("Ville", value=texte_ou_vide(row["city"]))
                            surface = st.number_input("Surface (m²)", min_value=0.0, value=nombre_ou_zero(row["surface"]))
                            rooms = st.number_input("Nombre de pièces", min_value=0.0, value=nombre_ou_zero(row["rooms"]), step=0.5)
                            base_rent = st.number_input("Loyer de base hors charges (€)", min_value=0.0, value=nombre_ou_zero(row["base_rent"]), step=10.0)
                            notes = st.text_area("Notes", value=texte_ou_vide(row["notes"]))
                            fiscal_id = st.text_input("Identifiant fiscal du logement", value=texte_ou_vide(row["identifiant_fiscal"]))
                            st.caption("Le numéro de voie, la voie et l'étage permettent d'identifier le logement. L'adresse libre est facultative.")
                            a1, a2, a3 = st.columns(3)
                            street_number = a1.text_input("Numéro de voie", value=texte_ou_vide(row["numero_voie"]))
                            street_name = a2.text_input("Voie", value=texte_ou_vide(row["voie"]))
                            address_complement = a3.text_input("Complément d'adresse", value=texte_ou_vide(row["complement_adresse"]))
                            a4, a5, a6 = st.columns(3)
                            building = a4.text_input("Bâtiment", value=texte_ou_vide(row["batiment"]))
                            staircase = a5.text_input("Escalier", value=texte_ou_vide(row["escalier"]))
                            door = a6.text_input("Porte / lot", value=texte_ou_vide(row["porte_lot"]))
                            c7, c8, c9 = st.columns(3)
                            habitat_options = ["Immeuble collectif", "Maison individuelle", "À compléter"]
                            regime_options = ["Copropriété", "Mono-propriété", "À compléter"]
                            construction_options = ["Avant 1949", "1949 à 1974", "1975 à 1989", "1990 à 2005", "Depuis 2006", "À compléter"]
                            habitat_value = texte_ou_vide(row["type_habitat"])
                            regime_value = texte_ou_vide(row["regime_juridique"])
                            construction_value = texte_ou_vide(row["periode_construction"])
                            habitat_type = c7.selectbox("Type d'habitat", habitat_options, index=habitat_options.index(habitat_value) if habitat_value in habitat_options else 2)
                            legal_regime = c8.selectbox("Régime juridique", regime_options, index=regime_options.index(regime_value) if regime_value in regime_options else 2)
                            construction_period = c9.selectbox("Période de construction", construction_options, index=construction_options.index(construction_value) if construction_value in construction_options else 5)
                            annexes = st.text_area("Parties annexes", value=texte_ou_vide(row["parties_annexes"]))
                            equipment = st.text_area("Équipements", value=texte_ou_vide(row["equipements"]))
                            c10, c11 = st.columns(2)
                            heating_options = ["Individuel électrique", "Individuel gaz", "Individuel autre", "Collectif", "Sans chauffage", "Autre / à préciser"]
                            water_options = ["Individuelle électrique", "Individuelle gaz", "Individuelle autre", "Collective", "Sans eau chaude", "Autre / à préciser"]
                            destination_options = ["Habitation principale", "Usage mixte professionnel et habitation", "Garage / stationnement", "Autre / à préciser"]
                            heating_value = texte_ou_vide(row["chauffage"])
                            water_value = texte_ou_vide(row["eau_chaude"])
                            heating = c10.selectbox("Production de chauffage", heating_options, index=heating_options.index(heating_value) if heating_value in heating_options else 5)
                            hot_water = c11.selectbox("Production d'eau chaude", water_options, index=water_options.index(water_value) if water_value in water_options else 5)
                            communication = st.text_input("Accès TV / internet", value=texte_ou_vide(row["acces_communication"]))
                            destination_value = texte_ou_vide(row["destination_locative"]) or "Habitation principale"
                            destination = st.selectbox("Destination des locaux", destination_options, index=destination_options.index(destination_value) if destination_value in destination_options else 3)
                            e1, e2, e3 = st.columns(3)
                            energy_min = e1.number_input("Dépenses énergie min. (€)", min_value=0.0, value=nombre_ou_zero(row["depenses_energie_min"]), step=10.0)
                            energy_max = e2.number_input("Dépenses énergie max. (€)", min_value=0.0, value=nombre_ou_zero(row["depenses_energie_max"]), step=10.0)
                            energy_year = e3.number_input("Année de référence énergie", min_value=1900, max_value=2100, value=int(nombre_ou_zero(row["annee_reference_energie"]) or date.today().year))
                            dpe_document = st.file_uploader("Remplacer le fichier DPE (PDF)", type=["pdf"], key=f"property_dpe_{target}")
                            dpe_expiration = st.date_input("Expiration du DPE (facultative)", value=None, key=f"property_dpe_expiry_{target}")
                            active = st.checkbox("Bien actif", value=bool(row["active"]))
                            if st.form_submit_button("Enregistrer les modifications"):
                                adresse_libre = address.strip()
                                adresse_complete = adresse_libre or " ".join(
                                    partie.strip() for partie in (street_number, street_name) if partie.strip()
                                )
                                if not (adresse_libre or (street_number.strip() and street_name.strip())):
                                    st.warning("Renseignez le numéro et la voie, ou une adresse libre.")
                                    return
                                execute(
                                    """UPDATE biens SET nom=:name,type_bien=:type,adresse=:address,etage=:floor,dpe=:dpe,loyer_base=:base_rent,
                                       code_postal=:postal_code,ville=:city,nombre_pieces=:rooms,surface=:surface,notes=:notes,actif=:active,
                                       identifiant_fiscal=:fiscal_id,type_habitat=:habitat_type,regime_juridique=:legal_regime,periode_construction=:construction_period,
                                       parties_annexes=:annexes,equipements=:equipment,chauffage=:heating,eau_chaude=:hot_water,acces_communication=:communication,destination_locative=:destination,
                                       numero_voie=:street_number,voie=:street_name,complement_adresse=:address_complement,batiment=:building,escalier=:staircase,porte_lot=:door,depenses_energie_min=:energy_min,depenses_energie_max=:energy_max,annee_reference_energie=:energy_year
                                       WHERE id=:id""",
                                    {"id": int(target), "name": name, "type": prop_type, "address": adresse_complete, "floor": floor, "dpe": None if dpe == "Non renseigné" else dpe, "base_rent": base_rent or None,
                                     "postal_code": postal_code, "city": city, "rooms": rooms or None,
                                     "surface": surface or None, "notes": notes, "active": active, "fiscal_id": fiscal_id,
                                     "habitat_type": habitat_type, "legal_regime": legal_regime, "construction_period": construction_period,
                                     "annexes": annexes, "equipment": equipment, "heating": heating, "hot_water": hot_water, "communication": communication, "destination": destination,
                                     "street_number": street_number, "street_name": street_name, "address_complement": address_complement, "building": building, "staircase": staircase, "door": door,
                                     "energy_min": energy_min or None, "energy_max": energy_max or None, "energy_year": energy_year},
                                )
                                if dpe_document is not None:
                                    sauvegarder_diagnostic_dpe(int(target), dpe_document.name, dpe_document.getvalue(), dpe_document.type or "application/pdf", dpe_expiration)
                                st.success("Bien mis à jour.")
                                st.rerun()

                        dpe_enregistre = diagnostic_dpe(int(target))
                        if not dpe_enregistre.empty:
                            dpe_row = dpe_enregistre.iloc[0]
                            st.caption(f"DPE enregistré : {dpe_row['nom_fichier']} — stockage : {dpe_row['chemin_fichier']}")
                            st.download_button("Télécharger le DPE enregistré", data=dpe_row["contenu"], file_name=dpe_row["nom_fichier"], mime=dpe_row["mime_type"] or "application/pdf")


def tenants() -> None:
    st.header("Locataires")
    existing = tenant_options()
    consult_tab, create_tab, edit_tab = st.tabs(["Consulter", "Créer", "Modifier"])

    with consult_tab:
        if existing.empty:
            st.info("Aucun locataire enregistré.")
        else:
            display = existing.rename(columns={
                "first_name": "Prénom", "last_name": "Nom", "birth_date": "Date de naissance",
                "birth_country": "Pays de naissance", "current_address": "Adresse", "active": "Actif",
            })
            afficher_tableau(display, hide_index=True, width="stretch")
            target = st.selectbox(
                "Consulter les documents d'un locataire", existing.id.tolist(),
                format_func=lambda value: f"{existing.loc[existing.id == value, 'first_name'].iloc[0]} {existing.loc[existing.id == value, 'last_name'].iloc[0]}",
                key="tenant_to_consult",
            )
            accounts = comptes_locatifs(int(target))
            st.subheader("Compte locatif")
            if accounts.empty:
                st.info("Ce locataire n'a pas encore de bail associé.")
            else:
                c1, c2, c3 = st.columns(3)
                c1.metric("Débits cumulés", euro(accounts.debits.sum()), border=True)
                c2.metric("Crédits cumulés", euro(accounts.credits.sum()), border=True)
                c3.metric("Solde du compte", euro(accounts.balance.sum()), border=True)
                resume = accounts.rename(columns={"property_name": "Appartement", "debits": "Débits", "credits": "Crédits", "balance": "Solde", "amount_to_receive": "À régulariser"})
                afficher_tableau(resume[["Appartement", "Débits", "Crédits", "Solde", "À régulariser"]], hide_index=True, width="stretch", column_config={
                    "Débits": st.column_config.NumberColumn(format="%.2f €"), "Crédits": st.column_config.NumberColumn(format="%.2f €"), "Solde": st.column_config.NumberColumn(format="%.2f €"), "À régulariser": st.column_config.NumberColumn(format="%.2f €"),
                })
                lease_id = st.selectbox("Voir les écritures du bail", accounts.id.tolist(), format_func=lambda value: accounts.loc[accounts.id == value, "property_name"].iloc[0], key="tenant_account_lease")
                st.caption("Historique complet du compte — les plus anciennes écritures figurent en bas.")
                afficher_ecritures_compte(int(lease_id), "tenant")
            documents = documents_du_locataire(int(target))
            if documents.empty:
                st.info("Aucun document enregistré pour ce locataire.")
            else:
                st.caption("Documents du locataire")
                racine_documents = (Path(__file__).resolve().parent / "data" / "documents").resolve()
                for index, document in documents.iterrows():
                    chemin = (Path(__file__).resolve().parent / str(document.chemin_fichier)).resolve()
                    if racine_documents in chemin.parents and chemin.is_file():
                        st.download_button(
                            f"Télécharger — {document.type_document} : {document.nom_fichier}",
                            data=chemin.read_bytes(), file_name=document.nom_fichier,
                            mime=document.mime_type or "application/octet-stream", key=f"tenant_document_{target}_{index}",
                        )

    with create_tab:
        with st.form("tenant_create", clear_on_submit=True):
            c1, c2 = st.columns(2)
            first_name = c1.text_input("Prénom *")
            last_name = c2.text_input("Nom *")
            c3, c4 = st.columns(2)
            email = c3.text_input("E-mail")
            phone = c4.text_input("Téléphone")
            c5, c6 = st.columns(2)
            birth_date = c5.date_input("Date de naissance", value=None, min_value=date(1900, 1, 1), max_value=date.today())
            birth_country = c6.text_input("Pays de naissance")
            caf_monthly_amount = st.number_input("Montant mensuel CAF versé au bailleur (€)", min_value=0.0, step=10.0)
            address = st.text_input("Adresse actuelle")
            notes = st.text_area("Notes")
            identity_file = st.file_uploader("Carte nationale d'identité (CNI)", type=["pdf", "png", "jpg", "jpeg"], key="tenant_identity_new")
            if st.form_submit_button("Créer le locataire", type="primary"):
                if not first_name or not last_name:
                    st.warning("Le prénom et le nom sont obligatoires.")
                else:
                    tenant_id = execute_insert_id(
                        """INSERT INTO locataires (prenom,nom,date_naissance,pays_naissance,montant_caf_mensuel,email,telephone,adresse_actuelle,notes)
                           VALUES (:first_name,:last_name,:birth_date,:birth_country,:caf_monthly_amount,:email,:phone,:address,:notes)""",
                        {"first_name": first_name, "last_name": last_name, "email": email, "phone": phone,
                         "birth_date": birth_date, "birth_country": birth_country, "caf_monthly_amount": caf_monthly_amount or None, "address": address, "notes": notes},
                    )
                    if identity_file is not None:
                        extension = Path(identity_file.name).suffix.lower()
                        classer_document_locataire(tenant_id, first_name, last_name, "identite", f"cni{extension}", identity_file.getvalue(), identity_file.type or "application/octet-stream")
                    st.success("Locataire créé.")
                    st.rerun()



    with edit_tab:
        if not existing.empty:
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
                email = c3.text_input("E-mail", value=texte_ou_vide(row["email"]))
                phone = c4.text_input("Téléphone", value=texte_ou_vide(row["phone"]))
                c5, c6 = st.columns(2)
                birth_date = c5.date_input("Date de naissance", value=None if pd.isna(row["birth_date"]) else row["birth_date"], min_value=date(1900, 1, 1), max_value=date.today())
                birth_country = c6.text_input("Pays de naissance", value=texte_ou_vide(row["birth_country"]))
                caf_monthly_amount = st.number_input("Montant mensuel CAF versé au bailleur (€)", min_value=0.0, value=nombre_ou_zero(row["caf_monthly_amount"]), step=10.0)
                address = st.text_input("Adresse actuelle", value=texte_ou_vide(row["current_address"]))
                notes = st.text_area("Notes", value=texte_ou_vide(row["notes"]))
                identity_file = st.file_uploader("Remplacer la CNI", type=["pdf", "png", "jpg", "jpeg"], key=f"tenant_identity_{target}")
                active = st.checkbox("Locataire actif", value=bool(row["active"]))
                if st.form_submit_button("Enregistrer les modifications"):
                    execute(
                        """UPDATE locataires SET prenom=:first_name,nom=:last_name,date_naissance=:birth_date,pays_naissance=:birth_country,montant_caf_mensuel=:caf_monthly_amount,email=:email,
                           telephone=:phone,adresse_actuelle=:address,notes=:notes,actif=:active WHERE id=:id""",
                        {"id": int(target), "first_name": first_name, "last_name": last_name, "email": email,
                         "birth_date": birth_date, "birth_country": birth_country, "caf_monthly_amount": caf_monthly_amount or None, "phone": phone, "address": address, "notes": notes, "active": active},
                    )
                    if identity_file is not None:
                        extension = Path(identity_file.name).suffix.lower()
                        classer_document_locataire(int(target), first_name, last_name, "identite", f"cni{extension}", identity_file.getvalue(), identity_file.type or "application/octet-stream")
                    st.success("Locataire mis à jour.")
                    st.rerun()


def leases() -> None:
    st.header("Locations / baux")
    confirmation_creation = st.session_state.pop("confirmation_creation_bail", None)
    if confirmation_creation:
        st.success(confirmation_creation)
    properties_df = property_options(active_only=True)
    tenants_df = tenant_options(active_only=True)
    current = active_leases()
    all_leases = historique_baux()

    summary_tab, create_tab, end_tab, history_tab = st.tabs(["Récapitulatif", "Créer une location", "Terminer un bail", "Historique"])

    with summary_tab:
        st.subheader("État de toutes les locations")
        if all_leases.empty:
            st.info("Aucun bail enregistré.")
        else:
            display = all_leases.assign(
                Locataire=(all_leases.first_name.fillna("") + " " + all_leases.last_name.fillna("")).str.strip(),
                Statut=all_leases.active.map({True: "Actif", False: "Terminé"}),
            ).rename(columns={
                "property_name": "Bien", "start_date": "Début", "end_date": "Fin",
                "monthly_rent": "Loyer", "monthly_charges": "Charges", "notice_received_date": "Préavis reçu",
            })
            afficher_tableau(display[["Statut", "Bien", "Locataire", "Début", "Fin", "Loyer", "Charges", "Préavis reçu"]], hide_index=True, width="stretch")


    with create_tab:
        st.subheader("Créer une location")
        if properties_df.empty or tenants_df.empty:
            st.info("Créez au minimum un bien et un locataire avant d'établir un bail.")
            return

        property_labels = {int(row.id): f"{row['name']} — {row['address']} ({row['property_type']})" for _, row in properties_df.iterrows()}
        tenant_labels = {int(row.id): f"{row.first_name} {row.last_name}" for _, row in tenants_df.iterrows()}
        property_id = st.selectbox("Bien à louer *", list(property_labels), format_func=property_labels.get)
        selected_property = properties_df[properties_df.id == property_id].iloc[0]
        default_rent = nombre_ou_zero(selected_property["base_rent"])
        st.caption(f"Loyer de base enregistré pour ce bien : {euro(default_rent) if default_rent else 'non renseigné'}")
        start_date = st.date_input("Début du bail *", value=date.today(), key=f"lease_start_date_{property_id}")
        with st.form("lease_create", clear_on_submit=True, enter_to_submit=False):
            tenant_id = st.selectbox("Locataire *", list(tenant_labels), format_func=tenant_labels.get)
            end_date = st.date_input("Fin du bail (optionnelle)", value=None)
            c5, c6, c7 = st.columns(3)
            monthly_rent = c5.number_input("Loyer hors charges (€) *", min_value=0.0, value=default_rent, step=10.0, key=f"monthly_rent_{property_id}")
            monthly_charges = c6.number_input("Charges mensuelles (€)", min_value=0.0, step=10.0)
            payment_day = c7.number_input("Jour habituel de paiement", min_value=1, max_value=28, value=5)
            c12, c13, c14 = st.columns(3)
            charges_mode = c12.selectbox("Mode de charges", ["Provision avec régularisation annuelle", "Forfait de charges"])
            periodicity = c13.selectbox("Périodicité", ["Mensuelle"])
            payment_term = c14.selectbox("Terme de paiement", ["À échoir", "À terme échu"])
            deposit = st.number_input("Dépôt de garantie (€)", min_value=0.0, value=monthly_rent, step=10.0, key=f"deposit_{property_id}", help="Prérempli avec un mois de loyer hors charges ; ajustable si nécessaire.")
            signature_date = start_date
            revision_date = start_date
            renewal_date = start_date
            st.caption(f"Date de signature, date annuelle de révision et date de renouvellement : {start_date.strftime('%d/%m/%Y')}.")
            first_payment = st.number_input("Première échéance (€)", min_value=0.0, value=calculer_premiere_echeance_prorata(start_date, monthly_rent, monthly_charges), step=10.0, key=f"first_payment_{property_id}_{start_date.isoformat()}", help="Prérempli au prorata des jours d'occupation du mois de prise d'effet et actualisé au changement de la date de début.")
            first_period = month_label(start_date)
            st.caption(f"Période de la première échéance : {first_period}.")
            prorata_auto = st.checkbox("Calculer automatiquement la première échéance au prorata", value=True)
            caf_reference = st.text_input("Référence CAF (facultative)")
            st.caption("Une clause de révision annuelle selon l'IRL INSEE sera systématiquement intégrée au bail.")
            zone_irl = st.selectbox("Zone IRL", ["Métropole", "Corse", "Outre-mer"])
            notes = st.text_area("Notes du bail")
            if st.form_submit_button("Créer le bail", type="primary"):
                overlap = scalar("SELECT COUNT(*) FROM baux WHERE bien_id=:property_id AND actif=TRUE",
                                 {"property_id": property_id})
                if monthly_rent <= 0:
                    st.warning("Le loyer doit être supérieur à zéro.")
                elif overlap:
                    st.warning("Ce bien a déjà une location active. Clôturez-la avant d'en créer une autre.")
                else:
                    irl = dernier_indice_irl(zone_irl)
                    execute(
                        """INSERT INTO baux (bien_id,locataire_id,date_debut,date_signature,date_fin,loyer_mensuel,charges_mensuelles,mode_charges,
                           jour_paiement,periodicite_paiement,terme_paiement,depot_garantie,premiere_echeance,periode_premiere_echeance,reference_caf,clause_revision_loyer,date_revision_loyer,date_dernier_renouvellement,zone_irl,indice_irl_reference,periode_irl_reference,notes)
                           VALUES (:property_id,:tenant_id,:start_date,:signature,:end_date,:monthly_rent,:monthly_charges,:charges_mode,
                           :payment_day,:periodicity,:payment_term,:deposit,:first_payment,:first_period,:caf_reference,TRUE,:revision_date,:renewal_date,:zone_irl,:irl_value,:irl_period,:notes)""",
                        {"property_id": property_id, "tenant_id": tenant_id, "start_date": start_date,
                         "end_date": end_date, "monthly_rent": monthly_rent, "monthly_charges": monthly_charges,
                         "signature": signature_date, "charges_mode": charges_mode, "payment_day": payment_day, "periodicity": periodicity, "payment_term": payment_term,
                         "deposit": deposit, "first_payment": calculer_premiere_echeance_prorata(start_date, monthly_rent, monthly_charges) if prorata_auto else first_payment, "first_period": first_period, "caf_reference": caf_reference,
                         "revision_date": revision_date, "renewal_date": renewal_date, "zone_irl": zone_irl,
                         "irl_value": float(irl["valeur"]) if irl else None,
                         "irl_period": f"T{irl['trimestre']} {irl['annee']}" if irl else None, "notes": notes},
                    )
                    creer_echeances_locatives()
                    st.session_state["confirmation_creation_bail"] = "Bail créé avec succès."
                    st.rerun()


        if not current.empty:
                st.divider()
                st.subheader("Éditer le document du bail")
                document_bail = st.selectbox(
                    "Bail à éditer", current.id.tolist(),
                    format_func=lambda value: (
                        f"{current.loc[current.id == value, 'property_name'].iloc[0]} — "
                        f"{current.loc[current.id == value, 'address'].iloc[0]} — "
                        f"{current.loc[current.id == value, 'first_name'].iloc[0]} {current.loc[current.id == value, 'last_name'].iloc[0]}"
                    ), key="lease_document",
                )
                bail_document = current[current.id == document_bail].iloc[0]
                irl_actuel = dernier_indice_irl(bail_document.zone_irl)
                st.caption(
                    f"Référence IRL enregistrée : {bail_document.periode_irl_reference or 'non renseignée'} "
                    f"({euro(bail_document.indice_irl_reference) if not pd.isna(bail_document.indice_irl_reference) else 'non renseignée'})."
                )
                if irl_actuel is not None and st.button("Mettre à jour avec le dernier IRL enregistré"):
                    execute("UPDATE baux SET indice_irl_reference=:value,periode_irl_reference=:period WHERE id=:id", {
                        "id": int(document_bail), "value": float(irl_actuel["valeur"]),
                        "period": f"T{irl_actuel['trimestre']} {irl_actuel['annee']}",
                    })
                    st.success("Référence IRL mise à jour.")
                    st.rerun()
                details_sci = organisation()
                annexe_types = ["notice d'information", "état des lieux d'entrée", "dossier de diagnostic technique", "attestation d'assurance", "DPE", "règlement de copropriété", "ERP", "plomb", "électricité", "gaz", "diagnostic bruit", "grille de vétusté", "acte de cautionnement"]
                existing_annexes = annexes_du_bail(int(document_bail))
                with st.expander("Annexes du bail"):
                    with st.form("lease_annexes"):
                        annex_values = {}
                        for annex_type in annexe_types:
                            current_annex = existing_annexes[existing_annexes.type_annexe == annex_type]
                            status = current_annex.statut.iloc[0] if not current_annex.empty else "manquante"
                            expiration = current_annex.date_expiration.iloc[0] if not current_annex.empty else None
                            c1, c2, c3 = st.columns([2.2, 1.5, 2])
                            c1.write(annex_type)
                            annex_values[annex_type] = (
                                c2.selectbox("Statut", ["requise", "non applicable", "présente", "manquante", "expirée"], index=["requise", "non applicable", "présente", "manquante", "expirée"].index(status), key=f"annex_status_{document_bail}_{annex_type}"),
                                c3.date_input("Expiration", value=expiration, key=f"annex_exp_{document_bail}_{annex_type}", label_visibility="collapsed"),
                            )
                        if st.form_submit_button("Enregistrer les annexes"):
                            for annex_type, (status, expiration) in annex_values.items():
                                sauvegarder_annexe_bail(int(document_bail), annex_type, status, expiration)
                            st.success("Annexes enregistrées.")
                            st.rerun()

                mode_label = st.radio("Mode de génération", ["Brouillon", "Final"], horizontal=True)
                mode = "brouillon" if mode_label == "Brouillon" else "final"
                db_annexes = annexes_du_bail(int(document_bail))
                annexes = [AnnexData(row.type_annexe, row.statut, row.date_expiration, row.nom_fichier or "") for _, row in db_annexes.iterrows()]
                pdf, validation, report, template = generate_lease_document(bail_document, details_sci, annexes, mode)
                for warning in validation.warnings:
                    st.warning(warning)
                for error in validation.errors:
                    st.error(error)
                if report:
                    st.caption(f"Contrôle PDF : {report.get('pages', 0)} page(s), version {template.identifier}, hash {report.get('hash', '')[:12]}…")
                if pdf:
                    filename = re.sub(r"[^a-zA-Z0-9_-]", "_", str(bail_document.property_name))
                    document_filename = f"bail_{filename}_{mode}.pdf"
                    if st.download_button(f"Télécharger le bail {mode_label.lower()} PDF", data=pdf, file_name=f"bail_{filename}_{mode}.pdf", mime="application/pdf", type="primary"):
                        classer_document_locatif(
                            int(document_bail), int(bail_document.locataire_id), bail_document.first_name,
                            bail_document.last_name, "baux", document_filename, pdf,
                        )
                    if mode == "final" and st.button("Archiver définitivement ce bail"):
                        archiver_bail_final(int(document_bail), template.identifier, mode, report["hash"], pdf, report)
                        st.success("Bail final archivé avec son hash et sa version juridique.")


    with end_tab:
        st.subheader("Préparer et terminer un bail")
        if current.empty:
            st.info("Aucun bail actif à terminer.")
        else:
            target = st.selectbox(
                "Bail à terminer", current.id.tolist(),
                format_func=lambda value: (
                    f"{current.loc[current.id == value, 'property_name'].iloc[0]} — "
                    f"{current.loc[current.id == value, 'first_name'].iloc[0]} "
                    f"{current.loc[current.id == value, 'last_name'].iloc[0]}"
                ), key="lease_to_end",
            )
            selected_lease = current[current.id == target].iloc[0]
            with st.form("lease_end"):
                st.caption(f"Bail commencé le {selected_lease.start_date.strftime('%d/%m/%Y')}.")
                c1, c2 = st.columns(2)
                notice_received = c1.date_input("Réception du préavis", value=date.today())
                notice_method = c2.selectbox("Mode de réception", ["Lettre recommandée avec AR", "Remise en main propre contre récépissé", "Commissaire de justice", "Accord écrit", "Autre"])
                c3, c4 = st.columns(2)
                notice_author = c3.selectbox("Auteur du préavis", ["Locataire", "Bailleur", "Accord amiable", "Autre"])
                notice_end = c4.date_input("Fin théorique du préavis", value=date.today())
                end_date = st.date_input("Date effective de libération des lieux", value=date.today())
                end_reason = st.selectbox("Motif de fin", ["Congé du locataire", "Congé du bailleur", "Accord amiable", "Fin de bail", "Autre"])
                end_notes = st.text_area("Observations de fin de bail", placeholder="Ex. état des lieux de sortie et remise des clés à prévoir.")
                notice_file = st.file_uploader("Lettre de préavis", type=["pdf", "png", "jpg", "jpeg"], key=f"notice_file_{target}")
                confirmation = st.checkbox("Je confirme la clôture du bail à cette date.")
                if st.form_submit_button("Terminer le bail", type="primary"):
                    if end_date < selected_lease.start_date:
                        st.warning("La date de fin ne peut pas précéder le début du bail.")
                    elif not confirmation:
                        st.warning("Cochez la confirmation avant de terminer le bail.")
                    else:
                        terminer_bail(int(target), end_date, notice_received, notice_method, notice_author, notice_end, end_reason, end_notes)
                        if notice_file is not None:
                            extension = Path(notice_file.name).suffix.lower()
                            document_filename = f"preavis_{notice_received.strftime('%Y-%m-%d')}_{Path(notice_file.name).stem}{extension}"
                            classer_document_locatif(
                                int(target), int(selected_lease.locataire_id), selected_lease.first_name,
                                selected_lease.last_name, "preavis", document_filename, notice_file.getvalue(),
                                notice_file.type or "application/octet-stream",
                            )
                        st.success("Préavis enregistré et bail terminé. Le dernier loyer révisé est conservé comme loyer de base du bien.")
                        st.rerun()

    with history_tab:
        st.subheader("Historique des locations")
        history = historique_baux()
        if history.empty:
            st.info("Aucun bail enregistré.")
        else:
            c1, c2 = st.columns(2)
            property_filter = c1.selectbox("Rechercher par logement", ["Tous"] + sorted(history.property_name.dropna().unique().tolist()), key="lease_history_property")
            tenant_values = (history.first_name.fillna("") + " " + history.last_name.fillna("")).str.strip()
            tenant_filter = c2.selectbox("Rechercher par locataire", ["Tous"] + sorted(tenant_values.unique().tolist()), key="lease_history_tenant")
            filtered = history.copy()
            if property_filter != "Tous":
                filtered = filtered[filtered.property_name == property_filter]
            if tenant_filter != "Tous":
                filtered = filtered[(filtered.first_name.fillna("") + " " + filtered.last_name.fillna("")).str.strip() == tenant_filter]
            display = filtered.assign(
                Locataire=(filtered.first_name.fillna("") + " " + filtered.last_name.fillna("")).str.strip(),
                Statut=filtered.active.map({True: "Actif", False: "Terminé"}),
            ).rename(columns={
                "property_name": "Logement", "address": "Adresse", "start_date": "Début", "end_date": "Fin effective",
                "monthly_rent": "Loyer", "monthly_charges": "Charges", "notice_received_date": "Préavis reçu",
                "notice_end_date": "Fin théorique préavis", "notice_author": "Auteur préavis", "end_reason": "Motif de fin",
            })
            afficher_tableau(display[["Statut", "Logement", "Adresse", "Locataire", "Début", "Fin effective", "Loyer", "Charges", "Préavis reçu", "Fin théorique préavis", "Auteur préavis", "Motif de fin"]], hide_index=True, width="stretch")


def rent_revisions() -> None:
    st.header("Révisions de loyer")
    st.info("Pour un logement d'habitation, la révision annuelle suppose une clause au bail, utilise l'IRL prévu au bail et ne peut pas être réclamée après un an. Elle porte sur le loyer hors charges, sans rétroactivité.")
    leases_df = active_leases()
    if leases_df.empty:
        st.info("Aucun bail actif à réviser.")
        return

    prepare_tab, history_tab, index_tab = st.tabs(["Préparer une révision", "Historique", "Indices IRL"])
    with prepare_tab:
        labels = {int(row.id): f"{row.property_name} — {row.first_name} {row.last_name}" for _, row in leases_df.iterrows()}
        bail_id = st.selectbox("Bail concerné", list(labels), format_func=labels.get, key="revision_bail")
        bail = leases_df[leases_df.id == bail_id].iloc[0]
        default_revision_date = en_date(bail["date_revision_loyer"]) if not pd.isna(bail["date_revision_loyer"]) else en_date(bail["start_date"])

        with st.expander("Paramètres de révision de ce bail", expanded=not bool(bail["clause_revision_loyer"])):
            st.caption("La clause IRL est obligatoire dans les baux générés. Vérifiez la date et la zone inscrites au contrat.")
            with st.form("revision_bail_settings"):
                c1, c2, c3 = st.columns(3)
                date_bail = c1.date_input("Date annuelle prévue au bail", value=default_revision_date)
                zone_bail = c2.selectbox("Zone IRL", ZONES_IRL, index=ZONES_IRL.index(bail["zone_irl"]) if bail["zone_irl"] in ZONES_IRL else 0)
                renewal_default = en_date(bail["date_dernier_renouvellement"]) if not pd.isna(bail["date_dernier_renouvellement"]) else en_date(bail["start_date"])
                renewal_date = c3.date_input("Dernier renouvellement", value=renewal_default)
                if st.form_submit_button("Enregistrer les paramètres du bail"):
                    execute("UPDATE baux SET clause_revision_loyer=TRUE,date_revision_loyer=:date_revision,date_dernier_renouvellement=:renewal_date,zone_irl=:zone WHERE id=:id", {"id": int(bail_id), "date_revision": date_bail, "renewal_date": renewal_date, "zone": zone_bail})
                    st.success("Paramètres de révision enregistrés.")
                    st.rerun()

        st.caption(f"Loyer hors charges actuel : {euro(bail.monthly_rent)} — DPE : {texte_ou_vide(bail.dpe) or 'non renseigné'}")
        indices = indices_irl()
        indices_zone = indices[indices.zone_irl == bail.zone_irl].copy()
        if len(indices_zone) < 2:
            st.warning("Ajoutez au moins deux valeurs IRL pour cette zone dans l'onglet « Indices IRL ».")
            return
        index_labels = {int(row.id): f"T{row.trimestre} {row.annee} — {float(row.valeur):.2f}".replace(".", ",") for _, row in indices_zone.iterrows()}
        ids = list(index_labels)
        with st.form("prepare_revision"):
            c1, c2 = st.columns(2)
            old_id = c1.selectbox("IRL de référence du bail", ids, format_func=index_labels.get, index=min(1, len(ids) - 1))
            new_id = c2.selectbox("Nouvel IRL publié", ids, format_func=index_labels.get, index=0)
            c3, c4 = st.columns(2)
            revision_date = c3.date_input("Date de révision concernée", value=default_revision_date)
            effective_date = c4.date_input("Date d'effet / de demande", value=date.today())
            notes = st.text_area("Notes internes")
            if st.form_submit_button("Créer le projet de révision", type="primary"):
                old_index = indices_zone[indices_zone.id == old_id].iloc[0]
                new_index = indices_zone[indices_zone.id == new_id].iloc[0]
                blocages, avertissements = verifier_revision(bail, revision_date, effective_date)
                if old_id == new_id:
                    blocages.append("L'indice de référence et le nouvel indice doivent être différents.")
                for message in avertissements:
                    st.warning(message)
                if blocages:
                    for message in blocages:
                        st.error(message)
                else:
                    new_rent, variation = calculer_loyer_revise(bail.monthly_rent, old_index.valeur, new_index.valeur)
                    enregistrer_revision_loyer({"bail_id": int(bail_id), "date_revision": revision_date, "date_effet": effective_date, "indice_ancien": float(old_index.valeur), "indice_nouveau": float(new_index.valeur), "periode_indice_ancien": f"T{old_index.trimestre} {old_index.annee}", "periode_indice_nouveau": f"T{new_index.trimestre} {new_index.annee}", "loyer_avant": float(bail.monthly_rent), "loyer_apres": new_rent, "variation": variation, "notes": notes})
                    st.success(f"Projet créé : {euro(bail.monthly_rent)} → {euro(new_rent)} ({euro(variation)} / mois).")
                    st.rerun()

    with history_tab:
        revisions = historique_revisions_loyer()
        if revisions.empty:
            st.info("Aucune révision enregistrée.")
        else:
            display = revisions.rename(columns={"property_name": "Bien", "first_name": "Prénom", "last_name": "Nom", "date_revision": "Date de révision", "date_effet": "Date d'effet", "loyer_avant": "Loyer avant", "loyer_apres": "Loyer après", "variation": "Variation", "statut": "Statut"})
            afficher_tableau(display[["Bien", "Prénom", "Nom", "Date de révision", "Date d'effet", "Loyer avant", "Loyer après", "Variation", "Statut"]], hide_index=True, width="stretch", column_config={"Loyer avant": st.column_config.NumberColumn(format="%.2f €"), "Loyer après": st.column_config.NumberColumn(format="%.2f €"), "Variation": st.column_config.NumberColumn(format="%.2f €")})
            revision_id = st.selectbox("Gérer une révision", revisions.id.tolist(), format_func=lambda value: f"{revisions.loc[revisions.id == value, 'property_name'].iloc[0]} — {revisions.loc[revisions.id == value, 'date_effet'].iloc[0].strftime('%d/%m/%Y')}", key="revision_history")
            revision = revisions[revisions.id == revision_id].iloc[0]
            details_sci = organisation()
            if not details_sci["legal_name"] or not details_sci["address"]:
                st.warning("Renseignez d'abord les coordonnées de la SCI dans « Paramètres SCI » pour éditer la lettre.")
            else:
                pdf = make_revision_letter(revision, revision, details_sci)
                bail_info = query("SELECT locataire_id FROM baux WHERE id=:id", {"id": int(revision.bail_id)}).iloc[0]
                document_filename = f"revision_loyer_{revision_id}.pdf"
                if st.download_button("Télécharger la lettre de révision PDF", data=pdf, file_name=document_filename, mime="application/pdf", type="primary"):
                    classer_document_locatif(int(revision.bail_id), int(bail_info.locataire_id), revision.first_name, revision.last_name, "revisions_loyer", document_filename, pdf)
            c1, c2 = st.columns(2)
            if revision.statut == "Brouillon" and c1.button("Marquer la lettre comme préparée"):
                marquer_lettre_preparee(int(revision_id))
                st.rerun()
            if revision.statut in ("Brouillon", "Lettre préparée") and c2.button("Appliquer cette révision au bail"):
                appliquer_revision_loyer(int(revision_id))
                st.success("Le loyer hors charges du bail a été mis à jour ; l'historique est conservé.")
                st.rerun()

    with index_tab:
        st.caption("Les valeurs initiales proviennent de l'INSEE. Ajoutez chaque nouvelle publication pour préparer les prochaines révisions.")
        values = indices_irl()
        afficher_tableau(values, hide_index=True, width="stretch", column_config={"valeur": st.column_config.NumberColumn("Valeur IRL", format="%.2f")})
        with st.form("new_irl"):
            c1, c2, c3, c4 = st.columns(4)
            zone = c1.selectbox("Zone", ZONES_IRL)
            year = c2.number_input("Année", min_value=1990, max_value=2100, value=date.today().year)
            quarter = c3.selectbox("Trimestre", [1, 2, 3, 4])
            value = c4.number_input("Valeur IRL", min_value=0.01, step=0.01, format="%.2f")
            publication = st.date_input("Date de publication INSEE", value=date.today())
            if st.form_submit_button("Ajouter / mettre à jour l'indice"):
                execute("""INSERT INTO indices_irl (zone_irl,annee,trimestre,valeur,date_publication,source)
                           VALUES (:zone,:year,:quarter,:value,:publication,'INSEE')
                           ON DUPLICATE KEY UPDATE valeur=VALUES(valeur),date_publication=VALUES(date_publication),source='INSEE'""", {"zone": zone, "year": int(year), "quarter": int(quarter), "value": value, "publication": publication})
                st.success("Indice IRL enregistré.")
                st.rerun()


def caf_management() -> None:
    st.header("CAF")
    st.write("Ajustez le montant effectivement versé par la CAF, locataire par locataire. Les rapprochements bancaires existants sont conservés ; seule la différence est ajoutée au compte.")
    today = date.today()
    month_names = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
    month_selector, year_selector = st.columns([2, 1])
    month_number = month_selector.selectbox(
        "Mois de versement CAF", list(range(1, 13)), index=today.month - 1,
        format_func=lambda value: f"{value:02d} — {month_names[value - 1]}", key="caf_month_number",
    )
    years = list(range(2016, today.year + 2))
    year = year_selector.selectbox("Année", years, index=years.index(today.year), key="caf_year")
    month = date(year, month_number, 1)
    allocations = allocations_caf_mensuelles(month)
    if allocations.empty:
        st.info("Aucun bail ne couvre ce mois.")
        return

    summary = st.empty()

    allocation_view = allocations.assign(
        Locataire=allocations.first_name + " " + allocations.last_name,
        Appartement=allocations.property_name,
        **{"CAF prévue (€)": allocations.caf_planned.astype(float), "CAF versée (€)": allocations.caf_paid.astype(float)},
    )[["bail_id", "Locataire", "Appartement", "CAF prévue (€)", "CAF versée (€)"]]
    revision = st.session_state.get("caf_editor_revision", 0)
    editor_key = f"caf_allocations_{month.isoformat()}_{revision}"
    edited = st.data_editor(
        allocation_view, hide_index=True, width="stretch", key=editor_key,
        disabled=["bail_id", "Locataire", "Appartement", "CAF prévue (€)"],
        column_config={
            "bail_id": None,
            "CAF prévue (€)": st.column_config.NumberColumn(format="%.2f €"),
            "CAF versée (€)": st.column_config.NumberColumn(min_value=0.0, step=0.01, format="%.2f €"),
        },
    )
    target_total = float(edited["CAF versée (€)"].astype(float).sum())
    bank_total = montant_caf_bancaire(month)
    with summary.container(horizontal=True):
        st.metric("CAF perçue (écriture bancaire)", euro(bank_total), border=True)
        st.metric("Total CAF versée", euro(target_total), border=True)
        gap = round(bank_total - target_total, 2)
        with st.container(border=True):
            if abs(gap) < 0.005:
                st.metric("Écart", f":green[{euro(gap)}]")
                st.markdown(":green[Équilibre entre le bancaire et la ventilation]")
            elif gap < 0:
                st.metric("Écart", f":red[{euro(gap)}]")
                st.markdown(":red[CAF versée supérieure à la CAF perçue]")
            else:
                st.metric("Écart", euro(gap))
                st.caption("CAF perçue supérieure à la CAF versée")
    st.caption(f"L'écart correspond à la CAF perçue par la banque moins la ventilation CAF pour {month_label(month)}.")
    payment_date = st.date_input(
        "Date du versement / de l'ajustement", value=date(month.year, month.month, monthrange(month.year, month.month)[1]),
        key=f"caf_payment_date_{month.isoformat()}",
    )
    if st.button("Enregistrer la ventilation CAF", type="primary"):
        amounts = {int(row.bail_id): float(row["CAF versée (€)"]) for _, row in edited.iterrows()}
        changes, planned_updates = ajuster_allocations_caf(month, amounts, payment_date)
        st.session_state["caf_editor_revision"] = revision + 1
        if changes or planned_updates:
            st.session_state["caf_confirmation"] = f"Ventilation CAF enregistrée : {changes} ajustement(s) et {planned_updates} CAF prévue(s) mise(s) à jour."
        else:
            st.session_state["caf_confirmation"] = "Aucun ajustement n'était nécessaire."
        st.rerun()
    confirmation = st.session_state.pop("caf_confirmation", None)
    if confirmation:
        st.success(confirmation)


def import_bank() -> None:
    st.header("Import des relevés bancaires")
    import_tab, history_tab = st.tabs(["Importer et rapprocher", "Relevés enregistrés"])

    with import_tab:
        st.write("Importez un CSV bancaire. Chaque crédit est affecté par défaut au mois de sa date d'opération ; un même relevé peut donc couvrir plusieurs mois.")
        uploaded = st.file_uploader("Relevé bancaire CSV", type=["csv", "txt"])
        if uploaded is None:
            st.info("Colonnes reconnues automatiquement : date, libellé / description, montant / crédit.")
        else:
            contenu_releve = uploaded.getvalue()
            try:
                raw = lire_releve_csv(contenu_releve)
            except (UnicodeDecodeError, pd.errors.ParserError) as exc:
                st.error(f"Le fichier ne peut pas être lu : {exc}")
                return
            if raw.empty:
                st.warning("Le fichier ne contient aucune ligne.")
                return
            st.caption("Aperçu du fichier lu")
            afficher_tableau(raw.head(10), hide_index=True, width="stretch")

            columns = list(raw.columns)
            normal_columns = {col: normalise(col) for col in columns}

            def guessed(words: list[str]) -> str:
                return next((col for col in columns if any(word in normal_columns[col] for word in words)), columns[0])

            c1, c2, c3 = st.columns(3)
            date_col = c1.selectbox("Colonne date", columns, index=columns.index(guessed(["date"])))
            description_col = c2.selectbox("Colonne libellé", columns, index=columns.index(guessed(["libelle", "description", "operation", "motif"])))
            amount_col = c3.selectbox("Colonne montant", columns, index=columns.index(guessed(["montant", "credit", "amount", "somme"])))
            dates_document = sorted(lire_dates(raw[date_col]).dropna().dt.date.tolist())
            debut = dates_document[0] if dates_document else date.today()
            fin = dates_document[-1] if dates_document else debut
            chemin_releve = sauvegarder_releve_bancaire(uploaded.name, contenu_releve, debut.year, debut.month)
            chemin_relatif = str(chemin_releve.relative_to(Path(__file__).resolve().parent))
            staged = lire_operations_positives(raw, date_col, description_col, amount_col)
            enregistrer_releve_bancaire(
                sha256(contenu_releve).hexdigest(), uploaded.name, chemin_relatif, debut, fin,
                len(staged), float(staged.amount.sum()), ", ".join(columns),
            )
            st.caption(f"Relevé enregistré : {chemin_relatif} — période lue du {debut.strftime('%d/%m/%Y')} au {fin.strftime('%d/%m/%Y')}.")
            if staged.attrs.get("lignes_filtrees", 0):
                st.caption(f"{staged.attrs['lignes_filtrees']} ligne(s) hors rapprochement ont été filtrées automatiquement (prêts, frais, abonnements, Optimex, Engie, arrêtés de compte et assurances).")
            if staged.empty:
                st.warning("Le relevé est enregistré, mais aucun crédit positif n'a été lu. Vérifiez la colonne montant : les données brutes restent consultables dans l'onglet « Relevés enregistrés ».")
                return

            dates_operations = sorted(staged.date.tolist())

            leases_df = active_leases()
            if leases_df.empty:
                st.warning("Aucun bail actif : le relevé est conservé, mais aucun règlement ne peut être rapproché.")
                return
            labels = {0: "— Ne pas importer —"}
            for _, lease in leases_df.iterrows():
                labels[int(lease.id)] = f"{lease.property_name} — {lease.first_name} {lease.last_name} ({euro(lease.due_amount)})"
            if "caf_monthly_amount" in leases_df and (leases_df["caf_monthly_amount"].fillna(0).astype(float) > 0).any():
                labels[-1] = "CAF collectif — répartir automatiquement"
            mois_disponibles = sorted({premier_jour_mois(value) for value in dates_operations})

            st.subheader("Validation des rapprochements")
            st.caption("Le mois proposé pour chaque ligne provient de la date lue dans le relevé. Les opérations déjà présentes sont signalées et verrouillées.")
            with st.form("bank_import", enter_to_submit=False):
                assignments, covered_months, sources, caf_allocations = {}, {}, {}, {}
                for row_index, row in staged.iterrows():
                    already_imported = transaction_deja_importee(identifiant_transaction(row))
                    caf_allocations[row_index] = repartition_caf_collective(row, leases_df)
                    proposed = -1 if caf_allocations[row_index] else proposition_bail(row, leases_df)
                    a, b, c, d, e, f, g = st.columns([1.1, 3.0, 1.0, 2.6, 1.7, 1.2, 1.4])
                    a.write(row.date.strftime("%d/%m/%Y"))
                    b.write(str(row.reference)[:90])
                    c.write(euro(row.amount))
                    assignments[row_index] = d.selectbox("Affectation", list(labels), index=list(labels).index(0 if already_imported else proposed), format_func=labels.get, key=f"assignment_{row_index}", label_visibility="collapsed", disabled=already_imported)
                    default_month = premier_jour_mois(row.date)
                    covered_months[row_index] = e.selectbox("Mois concerné", mois_disponibles, index=mois_disponibles.index(default_month), format_func=month_label, key=f"covered_month_{row_index}", label_visibility="collapsed", disabled=already_imported)
                    sources[row_index] = f.selectbox("Source", ["Locataire", "CAF", "Autre"], index=1 if caf_allocations[row_index] else 0, key=f"source_{row_index}", label_visibility="collapsed", disabled=already_imported)
                    g.caption("Déjà importé" if already_imported else "À importer")
                if st.form_submit_button("Importer les lignes sélectionnées", type="primary"):
                    added = 0
                    for row_index, lease_id in assignments.items():
                        if not lease_id:
                            continue
                        row = staged.loc[row_index]
                        transaction_id = identifiant_transaction(row)
                        if transaction_deja_importee(transaction_id):
                            continue
                        if lease_id == -1:
                            for caf_bail_id, caf_amount in caf_allocations[row_index]:
                                caf_transaction_id = f"{transaction_id}-caf-{caf_bail_id}"
                                if not scalar("SELECT COUNT(*) FROM paiements WHERE identifiant_transaction=:id", {"id": caf_transaction_id}):
                                    execute("""INSERT INTO paiements (bail_id,date_paiement,montant,origine_paiement,reference,identifiant_transaction,mois_concerne)
                                               VALUES (:lease,:payment_date,:amount,'CAF',:reference,:transaction_id,:month)""",
                                            {"lease": caf_bail_id, "payment_date": row.date, "amount": caf_amount,
                                             "reference": f"{row.reference} — répartition CAF", "transaction_id": caf_transaction_id,
                                             "month": covered_months[row_index]})
                                    added += 1
                            continue
                        if not scalar("SELECT COUNT(*) FROM paiements WHERE identifiant_transaction=:id", {"id": transaction_id}):
                            execute(
                                """INSERT INTO paiements (bail_id,date_paiement,montant,origine_paiement,reference,identifiant_transaction,mois_concerne)
                                   VALUES (:lease,:payment_date,:amount,:source,:reference,:transaction_id,:month)""",
                                {"lease": int(lease_id), "payment_date": row.date, "amount": float(row.amount),
                                 "source": sources[row_index], "reference": str(row.reference),
                                 "transaction_id": transaction_id, "month": covered_months[row_index]},
                            )
                            added += 1
                    st.success(f"{added} règlement(s) importé(s).")
                    st.rerun()

    with history_tab:
        st.subheader("Données des relevés enregistrés")
        saved = releves_bancaires_enregistres()
        if saved.empty:
            st.info("Aucun relevé enregistré.")
        else:
            display = saved.rename(columns={"nom_fichier": "Fichier", "date_debut": "Début", "date_fin": "Fin", "nombre_operations": "Crédits lus", "total_credits": "Total crédits", "cree_le": "Enregistré le"})
            afficher_tableau(display[["Fichier", "Début", "Fin", "Crédits lus", "Total crédits", "Enregistré le"]], hide_index=True, width="stretch")
            selected_id = st.selectbox("Consulter un relevé", saved.id.tolist(), format_func=lambda value: saved.loc[saved.id == value, "nom_fichier"].iloc[0], key="saved_bank_statement")
            selected = saved[saved.id == selected_id].iloc[0]
            racine_releves = (Path(__file__).resolve().parent / "data" / "releves_bancaires").resolve()
            chemin = (Path(__file__).resolve().parent / str(selected.chemin_fichier)).resolve()
            if racine_releves in chemin.parents and chemin.is_file():
                contenu = chemin.read_bytes()
                try:
                    raw = lire_releve_csv(contenu)
                    st.caption(f"Colonnes détectées : {selected.colonnes}")
                    afficher_tableau(raw, hide_index=True, width="stretch")
                    with st.expander("Continuer le rapprochement de ce relevé", expanded=True):
                        columns = list(raw.columns)
                        normal_columns = {col: normalise(col) for col in columns}

                        def guessed_saved(words: list[str]) -> str:
                            return next((col for col in columns if any(word in normal_columns[col] for word in words)), columns[0])

                        c1, c2, c3 = st.columns(3)
                        date_col = c1.selectbox("Colonne date", columns, index=columns.index(guessed_saved(["date"])), key=f"saved_date_{selected_id}")
                        description_col = c2.selectbox("Colonne libellé", columns, index=columns.index(guessed_saved(["libelle", "description", "operation", "motif"])), key=f"saved_description_{selected_id}")
                        amount_col = c3.selectbox("Colonne montant", columns, index=columns.index(guessed_saved(["montant", "credit", "amount", "somme"])), key=f"saved_amount_{selected_id}")
                        staged = lire_operations_positives(raw, date_col, description_col, amount_col)
                        if staged.attrs.get("lignes_filtrees", 0):
                            st.caption(f"{staged.attrs['lignes_filtrees']} ligne(s) ont été filtrées automatiquement.")
                        if staged.empty:
                            st.warning("Aucun crédit positif lisible avec les colonnes sélectionnées.")
                        else:
                            leases_df = active_leases()
                            if leases_df.empty:
                                st.warning("Aucun bail actif : aucun règlement ne peut être rapproché.")
                            else:
                                labels = {0: "— Ne pas importer —"}
                                for _, lease in leases_df.iterrows():
                                    labels[int(lease.id)] = f"{lease.property_name} — {lease.first_name} {lease.last_name} ({euro(lease.due_amount)})"
                                if "caf_monthly_amount" in leases_df and (leases_df["caf_monthly_amount"].fillna(0).astype(float) > 0).any():
                                    labels[-1] = "CAF collectif — répartir automatiquement"
                                mois_disponibles = sorted({premier_jour_mois(value) for value in staged.date.tolist()})
                                st.caption("Les doublons sont signalés comme déjà importés et verrouillés. Les mois proposés viennent de la date de chaque opération.")
                                with st.form(f"bank_reconciliation_saved_{selected_id}", enter_to_submit=False):
                                    assignments, covered_months, sources, caf_allocations = {}, {}, {}, {}
                                    for row_index, row in staged.iterrows():
                                        already_imported = transaction_deja_importee(identifiant_transaction(row))
                                        caf_allocations[row_index] = repartition_caf_collective(row, leases_df)
                                        proposed = -1 if caf_allocations[row_index] else proposition_bail(row, leases_df)
                                        a, b, c, d, e, f, g = st.columns([1.1, 3.0, 1.0, 2.6, 1.7, 1.2, 1.4])
                                        a.write(row.date.strftime("%d/%m/%Y"))
                                        b.write(str(row.reference)[:90])
                                        c.write(euro(row.amount))
                                        assignments[row_index] = d.selectbox("Affectation", list(labels), index=list(labels).index(0 if already_imported else proposed), format_func=labels.get, key=f"saved_assignment_{selected_id}_{row_index}", label_visibility="collapsed", disabled=already_imported)
                                        default_month = premier_jour_mois(row.date)
                                        covered_months[row_index] = e.selectbox("Mois concerné", mois_disponibles, index=mois_disponibles.index(default_month), format_func=month_label, key=f"saved_month_{selected_id}_{row_index}", label_visibility="collapsed", disabled=already_imported)
                                        sources[row_index] = f.selectbox("Source", ["Locataire", "CAF", "Autre"], index=1 if caf_allocations[row_index] else 0, key=f"saved_source_{selected_id}_{row_index}", label_visibility="collapsed", disabled=already_imported)
                                        g.caption("Déjà importé" if already_imported else "À importer")
                                    if st.form_submit_button("Importer les lignes sélectionnées", type="primary"):
                                        added = 0
                                        for row_index, lease_id in assignments.items():
                                            if not lease_id:
                                                continue
                                            row = staged.loc[row_index]
                                            transaction_id = identifiant_transaction(row)
                                            if transaction_deja_importee(transaction_id):
                                                continue
                                            if lease_id == -1:
                                                for caf_bail_id, caf_amount in caf_allocations[row_index]:
                                                    caf_transaction_id = f"{transaction_id}-caf-{caf_bail_id}"
                                                    if not scalar("SELECT COUNT(*) FROM paiements WHERE identifiant_transaction=:id", {"id": caf_transaction_id}):
                                                        execute("""INSERT INTO paiements (bail_id,date_paiement,montant,origine_paiement,reference,identifiant_transaction,mois_concerne)
                                                                   VALUES (:lease,:payment_date,:amount,'CAF',:reference,:transaction_id,:month)""",
                                                                {"lease": caf_bail_id, "payment_date": row.date, "amount": caf_amount,
                                                                 "reference": f"{row.reference} — répartition CAF", "transaction_id": caf_transaction_id,
                                                                 "month": covered_months[row_index]})
                                                        added += 1
                                                continue
                                            if not scalar("SELECT COUNT(*) FROM paiements WHERE identifiant_transaction=:id", {"id": transaction_id}):
                                                execute(
                                                    """INSERT INTO paiements (bail_id,date_paiement,montant,origine_paiement,reference,identifiant_transaction,mois_concerne)
                                                       VALUES (:lease,:payment_date,:amount,:source,:reference,:transaction_id,:month)""",
                                                    {"lease": int(lease_id), "payment_date": row.date, "amount": float(row.amount),
                                                     "source": sources[row_index], "reference": str(row.reference),
                                                     "transaction_id": transaction_id, "month": covered_months[row_index]},
                                                )
                                                added += 1
                                        st.success(f"{added} règlement(s) importé(s).")
                                        st.rerun()
                except (UnicodeDecodeError, pd.errors.ParserError) as exc:
                    st.warning(f"Le fichier enregistré ne peut plus être lu : {exc}")
                st.download_button("Télécharger le relevé", data=contenu, file_name=selected.nom_fichier, mime="text/csv", key=f"download_statement_{selected_id}")
            else:
                st.error("Le fichier du relevé n'est plus disponible sur le serveur.")


def receipts() -> None:
    st.header("Quittances de loyer")
    today = date.today()
    month_names = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
    month_column, year_column = st.columns([2, 1])
    month_number = month_column.selectbox(
        "Mois de la quittance",
        list(range(1, 13)),
        index=today.month - 1,
        format_func=lambda value: f"{value:02d} — {month_names[value - 1]}",
        key="receipt_month_number",
    )
    years = list(range(2016, today.year + 2))
    year = year_column.selectbox("Année", years, index=years.index(today.year), key="receipt_year")
    month = date(year, month_number, 1)
    data = leases_for_month(month)
    if data.empty:
        st.info("Aucune location active pour ce mois.")
        return
    full = data[(data.due_amount.astype(float) > 0) & (data.paid_amount.astype(float) >= data.due_amount.astype(float))]
    if full.empty:
        st.warning("Aucune quittance disponible : un règlement complet est nécessaire pour la période choisie.")
        return
    labels = {int(row.id): f"{row.property_name} — {row.first_name} {row.last_name}" for _, row in full.iterrows()}
    lease_id = st.selectbox("Location réglée", list(labels), format_func=labels.get)
    lease = full[full.id == lease_id].iloc[0]
    st.success("Loyer et charges intégralement réglés pour la période sélectionnée.")
    details_sci = organisation()
    if not details_sci["legal_name"] or not details_sci["address"]:
        st.warning("Renseignez les coordonnées de la SCI dans « Paramètres SCI » avant d'éditer une quittance.")
        return
    pdf = make_receipt(lease, month, details_sci)
    filename = re.sub(r"[^a-zA-Z0-9_-]", "_", str(lease.property_name))
    document_filename = f"quittance_{filename}_{month.strftime('%Y_%m')}.pdf"
    if st.download_button(
        "Télécharger la quittance PDF", data=pdf,
        file_name=document_filename,
        mime="application/pdf", type="primary",
    ):
        classer_document_locatif(int(lease.id), int(lease.locataire_id), lease.first_name, lease.last_name, "quittances", document_filename, pdf)


def settings_sci() -> None:
    st.header("Paramètres de la SCI")
    st.write("Ces informations sont enregistrées dans MariaDB et reprises sur les quittances.")
    details = organisation()
    formes = ["SCI", "SARL de famille", "Autre"]
    with st.form("sci_settings"):
        c1, c2 = st.columns(2)
        legal_name = c1.text_input("Dénomination sociale *", value=details["legal_name"])
        legal_form = c2.selectbox("Forme juridique", formes, index=formes.index(details["legal_form"]) if details["legal_form"] in formes else 0)
        sci_nature = st.selectbox("Nature de la SCI", ["", "familiale", "non familiale"], index=["", "familiale", "non familiale"].index(details["nature_sci"]) if details["nature_sci"] in ["", "familiale", "non familiale"] else 0, help="À renseigner explicitement : elle détermine la durée légale du bail.")
        representative = st.text_input("Représentant légal", value=details["representant_legal"])
        c3, c4 = st.columns(2)
        siren = c3.text_input("SIREN", value=details["siren"], help="9 chiffres. Il identifie la société.")
        siret = c4.text_input("SIRET", value=details["siret"], help="14 chiffres. Il identifie l'établissement.")
        c5, c6 = st.columns(2)
        capital = c5.text_input("Capital social", value=details["capital"], placeholder="Ex. 1 000 €")
        rcs = c6.text_input("Immatriculation RCS", value=details["rcs"], placeholder="Ex. RCS Lyon 123 456 789")
        address = st.text_area("Adresse du siège social *", value=details["address"], height=80)
        c7, c8 = st.columns(2)
        email = c7.text_input("E-mail", value=details["email"])
        phone = c8.text_input("Téléphone", value=details["phone"])
        if st.form_submit_button("Enregistrer les informations SCI", type="primary"):
            siren_clean = "".join(character for character in siren if character.isdigit())
            siret_clean = "".join(character for character in siret if character.isdigit())
            if not legal_name or not address:
                st.warning("La dénomination et l'adresse du siège sont obligatoires.")
            elif siren_clean and len(siren_clean) != 9:
                st.warning("Le SIREN doit contenir 9 chiffres.")
            elif siret_clean and len(siret_clean) != 14:
                st.warning("Le SIRET doit contenir 14 chiffres.")
            else:
                sauvegarder_organisation({"legal_name": legal_name, "legal_form": legal_form, "nature_sci": sci_nature, "representant_legal": representative, "siren": siren_clean, "siret": siret_clean, "capital": capital, "rcs": rcs, "address": address, "email": email, "phone": phone})
                st.success("Informations de la SCI enregistrées.")
                st.rerun()


{
    "Tableau de bord": dashboard,
    "Appartements": properties,
    "Locataires": tenants,
    "Locations": leases,
    "Révisions de loyer": rent_revisions,
    "CAF": caf_management,
    "Relevés bancaires": import_bank,
    "Quittances": receipts,
    "Paramètres SCI": settings_sci,
}[page]()
