from __future__ import annotations

import os
import re
import hmac
from datetime import date
from hashlib import sha256
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile
from pathlib import Path

import pandas as pd
import streamlit as st

from metier.database import (
    active_leases, ajuster_allocations_caf, allocations_caf_mensuelles, comptes_locatifs, creer_echeances_locatives, ecritures_compte_bail, execute, execute_insert_id, first_day, historique_baux, initialise_database, leases_for_month, transaction_deja_importee,
    baux_caf, enregistrer_prevision_caf, enregistrer_reglements, previsions_caf, supprimer_prevision_caf, versements_caf_annee,
    abandonner_revision_loyer, ajouter_ecriture_manuelle, depots_a_restituer, ecritures_manuelles, modifier_bail, modifier_reglement,
    reglements_du_bail, restituer_depot, supprimer_ecriture_manuelle, supprimer_reglement,
    appliquer_revision_loyer, enregistrer_revision_loyer, historique_revisions_loyer, indices_irl,
    assurances_des_baux_actifs, choix_annexes_bail, documents_bien, documents_bien_actuels, documents_du_bail, enregistrer_document_bien,
    importer_indices_irl, indice_irl_publie_au, loyer_du_precedent_locataire, modifier_contrat_bail, modifier_document_bien, supprimer_document_bien,
    supprimer_document_locatif, tous_les_baux,
    archiver_bail_final, archives_du_bail, pdf_archive_bail, etat_des_lieux_enregistre, enregistrer_etat_des_lieux, modifier_equipements_bien, situation_precedent_locataire, marquer_lettre_preparee, organisation, property_options, query, sauvegarder_annexe_bail, sauvegarder_organisation, scalar, terminer_bail, tenant_options, enregistrer_document_locataire, enregistrer_document_locatif, documents_du_locataire, enregistrer_releve_bancaire, releves_bancaires_enregistres,
)
from metier.bail import (FORMES_BAILLEUR, GARANTIES, MODES_PAIEMENT, RELATIONS_PRENEURS, STATUTS_LOCATAIRE, AnnexData, LandlordData, build_lease_data,
                         calculer_premiere_echeance_prorata, format_address, generate_lease_document, landlord_identity)
from metier.alertes import alertes_caf, alertes_depots, alertes_documents, alertes_fins_de_bail, alertes_impayes, alertes_revisions
from metier.authentification import NOM_COOKIE_SESSION, LimiteurTentatives, creer_jeton_souvenir, jeton_session_valide
from metier.diagnostics import (AIDE_VALIDITE, ASSURANCE, DPE, ERP, PERMIS_DE_LOUER, REGLEMENT_INTERIEUR, URL_ETAT_DES_RISQUES, TYPES_DOCUMENTS_BAIL, TYPES_DOCUMENTS_BIEN, TYPES_DOCUMENTS_COMMUNS,
                                annexes_attendues, date_expiration_document, statut_annexes, statut_validite)
from metier.documents import (assembler_pdf, chemin_document, chemin_relatif, deplacer_document_bien, effacer_document, lire_document,
                              sauvegarder_document_bien,
                              sauvegarder_document_locatif, sauvegarder_releve_bancaire)
from metier.reglement_interieur import DonneesReglement, generer_reglement_interieur
from metier.etat_des_lieux import (ETATS, TYPES_PIECES, DonneesEtatDesLieux, ElementEtat, PhotoEtatDesLieux, Piece, compteurs_par_defaut,
                                   elements_par_defaut, generer_etat_des_lieux, piece_vers_dict, pieces_par_defaut)
from metier.irl_insee import SERIES_IRL, telecharger_indices
from metier.quittances import make_receipt, make_revision_letter
from metier.caf import bail_caf_individuel, mois_concerne_par_defaut, mois_precedent, mois_proposables, mois_suivant, repartition_caf_collective, suivi_caf_annuel
from metier.rapprochement import est_virement_caf, identifiant_transaction, lire_dates, lire_operations_positives, normalise, proposition_bail
from metier.releves_bancaires import lire_releve_csv
from metier.revision_loyer import ZONES_IRL, calculer_loyer_revise, en_date, situation_revision, verifier_revision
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


@st.cache_resource
def limiteur_connexion() -> LimiteurTentatives:
    """Compteur partagé par toutes les sessions du serveur : 5 essais par quart d'heure et par adresse."""
    return LimiteurTentatives(maximum=5, fenetre_secondes=900)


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
        ip_address = getattr(st.context, "ip_address", None)
        origin = ip_address if isinstance(ip_address, str) and ip_address else "inconnue"
        wait = limiteur_connexion().attente_restante(origin)
        if wait:
            st.error(f"Trop de tentatives. Réessayez dans {max(1, wait // 60)} minute(s).")
            st.stop()
        if hmac.compare_digest(submitted_password, password):
            limiteur_connexion().reussite(origin)
            st.session_state["authenticated"] = True
            if remember:
                st.session_state["remember_grant"] = creer_jeton_souvenir()
            st.rerun()
        limiteur_connexion().echec(origin)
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
                             mime_type: str = "application/pdf", date_expiration: date | None = None,
                             notes: str | None = None) -> str:
    """Classe un document par locataire et en conserve la référence en base."""
    chemin = sauvegarder_document_locatif(locataire_id, prenom, nom, categorie, nom_fichier, contenu)
    relatif = chemin_relatif(chemin)
    enregistrer_document_locatif(bail_id, locataire_id, categorie, nom_fichier, relatif, mime_type, len(contenu), date_expiration, notes)
    return relatif


def classer_document_bien(bien_id: int | None, nom_bien: str, type_document: str, fichier, date_realisation: date | None,
                          date_expiration: date | None, notes: str = "") -> None:
    """Enregistre un document de logement (DPE, diagnostics…) ou commun à tous les logements."""
    contenu = fichier.getvalue()
    chemin = sauvegarder_document_bien(bien_id, nom_bien, type_document, fichier.name, contenu,
                                       date_realisation.isoformat() if date_realisation else "")
    enregistrer_document_bien(bien_id, type_document, fichier.name, chemin_relatif(chemin), fichier.type or "application/octet-stream",
                              len(contenu), date_realisation, date_expiration, notes or None)


def nom_fichier_sur(texte: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "_", str(texte)).strip("_") or "document"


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


@st.cache_resource
def echeances_du_jour(jour: date) -> int:
    """Crée les échéances devenues exigibles, une seule fois par jour et par serveur.

    Les créations de bail et les clôtures appellent directement la mise à jour.
    """
    return creer_echeances_locatives(jour)


exiger_authentification()

try:
    setup()
    # Clé = date du jour : un nouveau jour (ou mois) déclenche une nouvelle
    # vérification même si le serveur reste ouvert plusieurs jours.
    echeances_du_jour(date.today())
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


def afficher_points_attention() -> None:
    """Rappels utiles : révisions possibles, impayés, CAF manquante, dépôts et fins de bail."""
    today = date.today()
    leases_df = active_leases()
    labelled = leases_df.assign(label=leases_df.property_name + " — " + leases_df.first_name + " " + leases_df.last_name) if not leases_df.empty else leases_df
    previous_month = mois_precedent(first_day(today))
    alerts = []
    if not labelled.empty:
        alerts += alertes_revisions(labelled, historique_revisions_loyer(), today)
        alerts += alertes_fins_de_bail(labelled, today)
    alerts += alertes_impayes(comptes_locatifs())
    alerts += alertes_caf(allocations_caf_mensuelles(previous_month), previous_month, today)
    alerts += alertes_depots(depots_a_restituer(), today)
    alerts += alertes_documents(documents_bien_actuels(), assurances_des_baux_actifs(), today)
    if not alerts:
        st.success("Aucun point d'attention.")
        return
    order = {"erreur": 0, "avertissement": 1, "info": 2}
    with st.expander(f"Points d'attention ({len(alerts)})", expanded=True):
        for alert in sorted(alerts, key=lambda item: order.get(item.niveau, 3)):
            icon = {"erreur": ":red[●]", "avertissement": ":orange[●]"}.get(alert.niveau, ":blue[●]")
            st.markdown(f"{icon} {alert.message}")


def choix_mois_recents(key: str, label: str = "Mois concerné", help_text: str | None = None) -> date:
    current_month = first_day(date.today())
    month_choices = [current_month]
    for _ in range(24):
        month_choices.insert(0, mois_precedent(month_choices[0]))
    month_choices.append(mois_suivant(current_month))
    return st.selectbox(label, month_choices, index=month_choices.index(current_month), format_func=month_label, key=key, help=help_text)


TYPES_ECRITURES = {
    "Régularisation de charges (complément dû)": 1,
    "Régularisation de charges (trop-perçu rendu)": -1,
    "Réparations locatives / remise en état": 1,
    "Frais divers": 1,
    "Avoir / remise accordée": -1,
}


def gestion_ecritures_compte(accounts: pd.DataFrame) -> None:
    if accounts.empty:
        st.info("Aucun compte locatif.")
        return
    ordered = accounts.sort_values("active", ascending=False)
    labels = {int(row.id): f"{row.property_name} — {row.first_name} {row.last_name}" + ("" if bool(row.active) else " (bail terminé)")
              for _, row in ordered.iterrows()}
    lease_id = int(st.selectbox("Compte locatif", list(labels), format_func=labels.get, key="dashboard_payment_lease"))
    account = accounts[accounts.id == lease_id].iloc[0]
    st.metric("Solde du compte", euro(account.balance), help="Négatif : somme due par le locataire ; positif : avance ou trop-perçu.")
    confirmation = st.session_state.pop("dashboard_payment_confirmation", None)
    if confirmation:
        st.success(confirmation)

    credit_tab, debit_tab, fix_tab = st.tabs(["Enregistrer un règlement", "Ajouter une écriture", "Corriger"])
    with credit_tab:
        with st.form("manual_payment", clear_on_submit=True, enter_to_submit=False):
            col1, col2, col3 = st.columns(3)
            payment_date = col1.date_input("Date", value=date.today())
            amount = col2.number_input("Montant à créditer (€)", min_value=0.01, step=10.0)
            source = col3.selectbox("Origine", ["Locataire", "CAF", "Autre"])
            covered_month = choix_mois_recents("manual_payment_month", help_text="Pour un versement CAF, choisissez le mois couvert par l'aide : en général le mois qui précède le versement.")
            reference = st.text_input("Référence / commentaire")
            if st.form_submit_button("Créditer le compte", type="primary"):
                execute("""INSERT INTO paiements (bail_id,date_paiement,montant,origine_paiement,reference,mois_concerne)
                           VALUES (:lease_id,:payment_date,:amount,:source,:reference,:month)""",
                        {"lease_id": lease_id, "payment_date": payment_date, "amount": amount, "source": source, "reference": reference, "month": covered_month})
                st.session_state["dashboard_payment_confirmation"] = "Compte crédité."
                st.rerun()

    with debit_tab:
        st.caption("Régularisation annuelle des charges, frais de remise en état, avoir… Les loyers mensuels restent automatiques.")
        with st.form("manual_debit", clear_on_submit=True, enter_to_submit=False):
            c1, c2, c3 = st.columns([2, 1, 1])
            entry_type = c1.selectbox("Nature", list(TYPES_ECRITURES))
            entry_date = c2.date_input("Date", value=date.today(), key="manual_debit_date")
            entry_amount = c3.number_input("Montant (€)", min_value=0.01, step=10.0, key="manual_debit_amount")
            entry_month = choix_mois_recents("manual_debit_month")
            detail = st.text_input("Précision", placeholder="Ex. régularisation 2025 : 1 240 € réels pour 1 080 € de provisions")
            if st.form_submit_button("Ajouter l'écriture", type="primary"):
                sign = TYPES_ECRITURES[entry_type]
                label = entry_type.split(" (")[0] + (f" — {detail}" if detail else "")
                ajouter_ecriture_manuelle(lease_id, entry_date, entry_month, label, sign * entry_amount)
                st.session_state["dashboard_payment_confirmation"] = f"Écriture ajoutée : {label} ({euro(sign * entry_amount)})."
                st.rerun()
        manual = ecritures_manuelles(lease_id)
        if not manual.empty:
            st.caption("Écritures saisies à la main")
            afficher_tableau(manual.rename(columns={"date_echeance": "Date", "libelle": "Libellé", "montant": "Montant"})[["Date", "Libellé", "Montant"]],
                             hide_index=True, width="stretch", column_config={"Montant": st.column_config.NumberColumn(format="%.2f €")})
            to_delete = st.selectbox("Écriture à supprimer", manual.id.tolist(), key=f"manual_delete_{lease_id}",
                                     format_func=lambda value: f"{manual.loc[manual.id == value, 'date_echeance'].iloc[0].strftime('%d/%m/%Y')} — {manual.loc[manual.id == value, 'libelle'].iloc[0]} ({euro(manual.loc[manual.id == value, 'montant'].iloc[0])})")
            if st.button("Supprimer cette écriture", key=f"manual_delete_button_{lease_id}"):
                supprimer_ecriture_manuelle(int(to_delete))
                st.session_state["dashboard_payment_confirmation"] = "Écriture supprimée."
                st.rerun()

    with fix_tab:
        payments = reglements_du_bail(lease_id)
        if payments.empty:
            st.info("Aucun règlement sur ce compte.")
        else:
            st.caption("Réaffectez un règlement mal rapproché (autre compte ou autre mois), ou supprimez-le. Une opération bancaire supprimée peut être réimportée depuis son relevé.")
            payment_id = st.selectbox(
                "Règlement", payments.id.tolist(), key=f"fix_payment_{lease_id}",
                format_func=lambda value: (lambda row: f"{row.date_paiement.strftime('%d/%m/%Y')} — {euro(row.montant)} — {row.origine_paiement} — "
                                                       f"{month_label(row.mois_concerne) if row.mois_concerne else 'sans mois'} — {str(row.reference or '')[:50]}")(payments[payments.id == value].iloc[0]),
            )
            payment = payments[payments.id == payment_id].iloc[0]
            is_caf_split = "-caf-" in str(payment.identifiant_transaction or "")
            with st.form(f"fix_payment_form_{payment_id}"):
                c1, c2 = st.columns(2)
                target_ids = list(labels)
                new_lease = c1.selectbox("Compte", target_ids, index=target_ids.index(lease_id), format_func=labels.get)
                month_choices = sorted({first_day(payment.date_paiement)} | {mois_precedent(first_day(payment.date_paiement))} | {mois_suivant(first_day(payment.date_paiement))}
                                       | ({payment.mois_concerne} if payment.mois_concerne else set()))
                current = payment.mois_concerne if payment.mois_concerne in month_choices else first_day(payment.date_paiement)
                new_month = c2.selectbox("Mois concerné", month_choices, index=month_choices.index(current), format_func=month_label)
                if st.form_submit_button("Enregistrer la correction"):
                    modifier_reglement(int(payment_id), int(new_lease), new_month)
                    st.session_state["dashboard_payment_confirmation"] = "Règlement corrigé."
                    st.rerun()
            confirm = st.checkbox(
                "Je confirme la suppression" + (" de toutes les parts de ce virement CAF réparti" if is_caf_split else " de ce règlement"),
                key=f"fix_payment_confirm_{payment_id}",
            )
            if st.button("Supprimer", disabled=not confirm, key=f"fix_payment_delete_{payment_id}"):
                removed = supprimer_reglement(int(payment_id))
                st.session_state["dashboard_payment_confirmation"] = f"{removed} écriture(s) de règlement supprimée(s)."
                st.rerun()

    st.caption("Historique complet du compte — les plus anciennes écritures figurent en bas.")
    afficher_ecritures_compte(lease_id, "payment")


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
    accounts = comptes_locatifs()
    afficher_points_attention()
    general_tab, property_tab, outstanding_tab, payment_tab = st.tabs(["Suivi général", "Par appartement", "À relancer", "Écritures du compte"])

    with general_tab:
        if data.empty:
            st.info("Aucune échéance de loyer n'est enregistrée pour ce mois.")
        else:
            with st.container(horizontal=True):
                st.metric("Loyers et charges appelés", euro(data.due_amount.sum()), border=True)
                st.metric("Reçu pour le mois", euro(data.paid_amount.sum()), border=True, help="Règlements affectés au mois sélectionné, CAF comprise.")
                st.metric("À recevoir des locataires", euro(data.locataire_a_recevoir.sum()), border=True)
                st.metric("À couvrir par la CAF", euro(data.caf_a_recevoir.sum()), border=True)

            st.subheader("Situation du mois et solde des baux")
            st.caption(
                "Le solde actuel du bail cumule toutes ses écritures, quel que soit le mois affiché. "
                "Un solde négatif est à régulariser, un solde positif indique une avance ou un trop-perçu. "
                "Les montants à recevoir concernent le mois sélectionné."
            )
            view = pd.DataFrame({
                "Bien": data.property_name,
                "Locataire": data.first_name + " " + data.last_name,
                "Solde actuel du bail": data.id.map(accounts.set_index("id")["balance"]).round(2),
                "Loyer et charges": data.due_amount,
                "Reçu": data.paid_amount,
                "Versé par le locataire": data.tenant_paid,
                "À recevoir du locataire": data.locataire_a_recevoir,
                "À couvrir par la CAF": data.caf_a_recevoir,
                "État du mois": data.statut,
                "CAF perçue": data.caf_paid,
                "CAF prévue": data.caf_planned,
            })
            colonnes_montants = {
                "Solde actuel du bail": "Total des crédits moins total des débits du bail, dépôt de garantie et autres écritures compris.",
                "Loyer et charges": "Montant appelé pour le mois sélectionné.",
                "Reçu": "Total des règlements affectés à ce mois, y compris la CAF reçue.",
                "Versé par le locataire": "Règlements d’origine « Locataire » affectés au mois sélectionné.",
                "À recevoir du locataire": "Part de l’échéance mensuelle encore à régler après déduction des paiements et de la CAF encore attendue.",
                "À couvrir par la CAF": "CAF prévue moins CAF reçue, dans la limite de ce qu’il reste à encaisser pour l’échéance.",
                "CAF perçue": "Montant de CAF crédité pour le mois sélectionné.",
                "CAF prévue": "Aide prévue pour le bail et le mois sélectionné.",
            }
            afficher_tableau(
                view, hide_index=True, width="stretch",
                column_order=(
                    "Bien", "Locataire", "Loyer et charges", "CAF prévue", "CAF perçue",
                    "Versé par le locataire", "État du mois", "Solde actuel du bail",
                ),
                column_config={
                    nom: st.column_config.NumberColumn(format="%.2f €", help=aide)
                    for nom, aide in colonnes_montants.items()
                },
            )
            if (data.statut == "CAF en attente").any():
                st.caption("« CAF en attente » indique que la CAF attendue suffit à couvrir le reste de l’échéance du mois.")

    with property_tab:
        if accounts.empty:
            st.info("Aucun compte locatif n'est encore disponible.")
        else:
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
            st.caption("Les montants correspondent au solde cumulé à régulariser par bail et peuvent inclure de la CAF attendue.")
            afficher_tableau(outstanding[["Appartement", "Locataire", "Débits", "Crédits", "À relancer"]], hide_index=True, width="stretch", column_config={
                "Débits": st.column_config.NumberColumn(format="%.2f €"), "Crédits": st.column_config.NumberColumn(format="%.2f €"), "À relancer": st.column_config.NumberColumn(format="%.2f €"),
            })

    with payment_tab:
        gestion_ecritures_compte(accounts)


def properties() -> None:
    st.header("Appartements, meublés et garages")
    existing = property_options()
    history_tab, documents_tab, create_tab, edit_tab = st.tabs(["Parc et historique", "Documents du logement", "Créer", "Modifier"])

    with documents_tab:
        documents_logement(existing)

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
            dpe_date = st.date_input("Date de réalisation du DPE", value=None, key="new_property_dpe_date", format="DD/MM/YYYY",
                                     help="La validité est calculée automatiquement. Les autres diagnostics se déposent dans « Documents du logement ».")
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
                        classer_document_bien(new_property_id, name, DPE, dpe_document, dpe_date, date_expiration_document(DPE, dpe_date))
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
                                st.success("Bien mis à jour.")
                                st.rerun()

                        equipements_du_logement(row)
                        st.caption("Le DPE et les autres diagnostics se déposent dans l'onglet « Documents du logement ».")


EQUIPEMENTS_CUISINE = ["Évier", "Plaques de cuisson", "Four", "Four à micro-ondes", "Hotte", "Réfrigérateur", "Congélateur",
                       "Lave-vaisselle", "Placards de rangement", "Plan de travail", "Arrivée et évacuation pour lave-linge"]
EQUIPEMENTS_SANITAIRES = ["Douche", "Baignoire", "Lavabo", "WC séparé", "WC dans la salle d'eau", "Chauffe-eau électrique",
                          "Sèche-serviettes", "Ventilation mécanique (VMC)", "Meuble vasque", "Miroir"]


def _liste_et_precisions(texte: str, catalogue: list[str]) -> tuple[list[str], str]:
    liste, _, precisions = (texte or "").partition(" ; ")
    choisis = [element.strip() for element in liste.split(",") if element.strip()]
    hors_catalogue = [element for element in choisis if element not in catalogue]
    return [element for element in choisis if element in catalogue], " ; ".join(part for part in (", ".join(hors_catalogue), precisions) if part)


def equipements_du_logement(row) -> None:
    """Description détaillée des équipements (rubrique II du contrat type), parties communes et permis de louer."""
    with st.form(f"property_equipment_{int(row['id'])}"):
        st.markdown("**Équipements détaillés et permis de louer** (repris dans le bail)")
        cuisine_liste, cuisine_plus = _liste_et_precisions(texte_ou_vide(row.get("equipements_cuisine")), EQUIPEMENTS_CUISINE)
        sanitaires_liste, sanitaires_plus = _liste_et_precisions(texte_ou_vide(row.get("equipements_sanitaires")), EQUIPEMENTS_SANITAIRES)
        e1, e2 = st.columns(2)
        cuisine = e1.multiselect("Cuisine", EQUIPEMENTS_CUISINE, default=cuisine_liste)
        cuisine_precisions = e1.text_input("Précisions cuisine", value=cuisine_plus, placeholder="Ex. plaques vitrocéramiques 2 feux")
        sanitaires = e2.multiselect("Sanitaires", EQUIPEMENTS_SANITAIRES, default=sanitaires_liste)
        sanitaires_precisions = e2.text_input("Précisions sanitaires", value=sanitaires_plus, placeholder="Ex. ballon d'eau chaude 100 L")
        communes = st.text_area("Parties et équipements communs", value=texte_ou_vide(row.get("parties_communes")),
                                placeholder="Ex. entrée, escalier, local poubelles, boîte aux lettres. Vide = texte standard selon le type d'habitat.")
        permis_actuel = texte_ou_vide(row.get("permis_de_louer"))
        permis = st.selectbox("Permis de louer (commune)", PERMIS_DE_LOUER, index=PERMIS_DE_LOUER.index(permis_actuel) if permis_actuel in PERMIS_DE_LOUER else 0,
                              help="Si la commune impose une déclaration ou une autorisation préalable de mise en location, sa copie est annexée au bail.")
        if st.form_submit_button("Enregistrer les équipements"):
            def composer(liste, precisions):
                return " ; ".join(part for part in (", ".join(liste), precisions.strip()) if part) or None
            modifier_equipements_bien(int(row["id"]), composer(cuisine, cuisine_precisions), composer(sanitaires, sanitaires_precisions),
                                      communes.strip() or None, permis)
            st.success("Équipements enregistrés : ils figurent dans le prochain bail généré.")
            st.rerun()


def lien_etat_des_risques(bien=None) -> None:
    """Renvoie vers Géorisques pour générer l'état des risques, puis le déposer dans les documents du logement."""
    st.link_button("Générer l'état des risques sur Géorisques", URL_ETAT_DES_RISQUES, icon=":material/open_in_new:")
    adresse = ""
    if bien is not None:
        morceaux = [str(bien.get(cle)).strip() for cle in ("address", "postal_code", "city") if pd.notna(bien.get(cle)) and str(bien.get(cle)).strip()]
        adresse = morceaux[0] if morceaux else ""
        ville = " ".join(morceaux[1:])
        if ville and ville not in adresse:
            adresse = f"{adresse}, {ville}" if adresse else ville
    st.caption((f"Adresse à saisir : {adresse}. " if adresse else "")
               + "Téléchargez le PDF produit par Géorisques, puis déposez-le ici avec sa date du jour.")


def documents_logement(existing: pd.DataFrame) -> None:
    """Diagnostics et documents déposés une fois par logement, réutilisés à chaque bail tant qu'ils sont valides."""
    st.caption("Déposez ici le DPE, le CREP, les états électricité/gaz, l'ERP… une seule fois par logement. "
               "Ils sont repris automatiquement dans les annexes de chaque bail tant qu'ils sont valides. "
               "La notice d'information et la grille de vétusté se déposent une fois pour tous les logements.")
    options = {0: "Documents communs à tous les logements"}
    options.update({int(row.id): f"{row['name']}" for _, row in existing.iterrows()})
    choice = st.selectbox("Logement", list(options), format_func=options.get, index=1 if len(options) > 1 else 0, key="property_documents_target")
    bien_id = None if choice == 0 else int(choice)
    nom_bien = options[choice]
    today = date.today()
    documents = documents_bien(bien_id, inclure_communs=False)

    if bien_id is not None:
        bien = existing[existing.id == bien_id].iloc[0]
        attendus = [annexe for annexe in annexes_attendues(bien) if annexe.source == "bien"]
        lignes = statut_annexes(attendus, documents, {}, today)
        resume = pd.DataFrame([{"Document": ligne["annexe"], "Obligatoire": "Oui" if ligne["requise"] else "Selon le cas",
                                "État": {"présente": "✅ valide", "expirée": "❌ expiré", "manquante": "⚠️ à déposer"}.get(ligne["statut"], "—"),
                                "Fichier": ligne["fichier"] or "", "Expire le": ligne["expiration"], "Pourquoi": ligne["raison"]} for ligne in lignes])
        st.markdown("**Diagnostics de ce logement**")
        afficher_tableau(resume, hide_index=True, width="stretch")

    with st.container(border=True):
        st.markdown("**Déposer un document**")
        types = TYPES_DOCUMENTS_COMMUNS if bien_id is None else TYPES_DOCUMENTS_BIEN
        type_document = st.selectbox("Type de document", types, key=f"property_document_type_{choice}")
        if type_document in AIDE_VALIDITE:
            st.caption("Validité : " + AIDE_VALIDITE[type_document])
        if type_document == ERP:
            lien_etat_des_risques(bien if bien_id is not None else None)
        with st.form(f"property_document_upload_{choice}", clear_on_submit=True):
            fichier = st.file_uploader("Fichier (PDF ou image)", type=["pdf", "png", "jpg", "jpeg"])
            c1, c2 = st.columns(2)
            realisation = c1.date_input("Date de réalisation / du document", value=None, format="DD/MM/YYYY")
            expiration_saisie = c2.date_input("Date d'expiration (sinon calculée)", value=None, format="DD/MM/YYYY")
            plomb = st.checkbox("Le constat révèle du plomb (validité limitée à 6 ans)") if type_document == "Plomb (CREP)" else False
            notes = st.text_input("Notes", placeholder="Ex. classe D, 250 kWh/m²/an, diagnostiqueur…")
            if st.form_submit_button("Enregistrer le document", type="primary"):
                if fichier is None:
                    st.warning("Choisissez un fichier.")
                else:
                    expiration = expiration_saisie or date_expiration_document(type_document, realisation, plomb)
                    classer_document_bien(bien_id, nom_bien, type_document, fichier, realisation, expiration, notes)
                    st.session_state["property_document_message"] = f"{type_document} enregistré" + (
                        f", valable jusqu'au {expiration.strftime('%d/%m/%Y')}." if expiration else " (sans limite de validité).")
                    st.rerun()
    if bien_id is not None:
        reglement_interieur_logement(bien, existing, nom_bien)
    message = st.session_state.pop("property_document_message", None)
    if message:
        st.success(message)

    if documents.empty:
        st.info("Aucun document enregistré.")
        return
    st.markdown("**Documents enregistrés** (le plus récent de chaque type est utilisé)")
    for _, document in documents.iterrows():
        validite = statut_validite(document.date_expiration, today)
        expiration = "" if pd.isna(document.date_expiration) else f" — expire le {en_date(document.date_expiration).strftime('%d/%m/%Y')}"
        c1, c2, c3, c4 = st.columns([5, 1.4, 1.2, 1])
        c1.markdown(f"**{document.type_document}** · {document.nom_fichier} · {validite}{expiration}"
                    + (f"  \n:gray[{document.notes}]" if isinstance(document.notes, str) and document.notes else ""))
        contenu = lire_document(document.chemin_fichier)
        if contenu is not None:
            c2.download_button("Télécharger", data=contenu, file_name=document.nom_fichier, mime=document.mime_type or "application/octet-stream",
                               key=f"property_document_download_{document.id}")
        else:
            c2.caption("Fichier introuvable")
        with c3.popover("Modifier"):
            modifier_document_logement(document, options)
        if c4.button("Supprimer", key=f"property_document_delete_{document.id}"):
            effacer_document(supprimer_document_bien(int(document.id)))
            st.rerun()


def reglement_interieur_logement(bien, existing: pd.DataFrame, nom_bien: str) -> None:
    """Génère le règlement intérieur de l'immeuble et l'enregistre pour ce logement et, au choix, les autres logements de l'immeuble."""
    with st.expander("Générer le règlement intérieur de l'immeuble"):
        details = organisation()
        adresse = ", ".join(part for part in (" ".join(p for p in (texte_ou_vide(bien.get("numero_voie")).strip(), texte_ou_vide(bien.get("voie"))) if p)
                                                  or texte_ou_vide(bien.get("address")),
                                              " ".join(p for p in (texte_ou_vide(bien.get("postal_code")), texte_ou_vide(bien.get("city"))) if p)) if part)
        meme_immeuble = existing[(existing.id != bien.id) & (existing.city == bien.get("city"))
                                 & (existing.voie.fillna("").str.strip().str.lower() == texte_ou_vide(bien.get("voie")).strip().lower())]
        with st.form(f"house_rules_{int(bien.id)}"):
            adresse_immeuble = st.text_input("Adresse de l'immeuble", value=adresse)
            r1, r2, r3, r4 = st.columns(4)
            communes = r1.checkbox("Parties communes", value=texte_ou_vide(bien.get("type_habitat")) == "Immeuble collectif")
            exterieurs = r2.checkbox("Balcons, terrasse, cour ou jardin", value=bool(texte_ou_vide(bien.get("parties_annexes"))))
            caves = r3.checkbox("Caves ou celliers")
            stationnement = r4.checkbox("Stationnement")
            dechets = st.text_input("Gestion des déchets", placeholder="Ex. conteneurs individuels sortis la veille de la collecte")
            contact = st.text_input("Contact du bailleur pour les incidents", value=" — ".join(v for v in (details.get("phone") or "", details.get("email") or "") if v))
            consignes = st.text_area("Consignes particulières à l'immeuble", placeholder="Facultatif. Aucune amende ni pénalité : elles sont interdites.")
            autres = st.multiselect("Enregistrer aussi pour", meme_immeuble.id.tolist(), default=meme_immeuble.id.tolist(),
                                    format_func=lambda value: existing.loc[existing.id == value, "name"].iloc[0],
                                    help="Logements de la même rue et de la même ville : le règlement vaut pour tout l'immeuble.")
            generer = st.form_submit_button("Générer et enregistrer le règlement intérieur", type="primary")
        if generer:
            pdf = generer_reglement_interieur(DonneesReglement(
                bailleur=landlord_identity(LandlordData(texte_ou_vide(details.get("legal_name")), "", texte_ou_vide(details.get("legal_form")), ""))
                or "Le bailleur",
                adresse_immeuble=adresse_immeuble, contact=contact, parties_communes=communes, exterieurs=exterieurs, caves=caves,
                stationnement=stationnement, gestion_dechets=dechets.strip(), consignes_particulieres=consignes.strip()))
            nom = f"reglement_interieur_{date.today().isoformat()}.pdf"
            for cible in [int(bien.id)] + [int(valeur) for valeur in autres]:
                nom_cible = existing.loc[existing.id == cible, "name"].iloc[0]
                chemin = sauvegarder_document_bien(cible, nom_cible, REGLEMENT_INTERIEUR, nom, pdf, date.today().isoformat())
                enregistrer_document_bien(cible, REGLEMENT_INTERIEUR, nom, chemin_relatif(chemin), "application/pdf", len(pdf), date.today(), None,
                                          "Généré par l'application")
            st.session_state["property_document_message"] = (f"Règlement intérieur enregistré pour {1 + len(autres)} logement(s) : "
                                                             "il sera annexé aux prochains baux. Faites-le signer avec le bail.")
            st.rerun()


def modifier_document_logement(document, options: dict[int, str]) -> None:
    """Corrige un document déjà déposé : logement (le fichier suit), type, dates et notes."""
    actuel = 0 if pd.isna(document.bien_id) else int(document.bien_id)
    types = list(dict.fromkeys(TYPES_DOCUMENTS_BIEN + TYPES_DOCUMENTS_COMMUNS + [document.type_document]))
    with st.form(f"property_document_edit_{document.id}"):
        st.caption(document.nom_fichier)
        cible = st.selectbox("Logement", list(options), index=list(options).index(actuel) if actuel in options else 0, format_func=options.get)
        type_document = st.selectbox("Type de document", types, index=types.index(document.type_document))
        realisation = st.date_input("Date de réalisation / du document", value=None if pd.isna(document.date_realisation) else en_date(document.date_realisation),
                                    format="DD/MM/YYYY")
        expiration = st.date_input("Date d'expiration", value=None if pd.isna(document.date_expiration) else en_date(document.date_expiration),
                                   format="DD/MM/YYYY", help="Laissez vide pour la recalculer d'après le type et la date de réalisation.")
        notes = st.text_input("Notes", value=document.notes if isinstance(document.notes, str) else "")
        if not st.form_submit_button("Enregistrer les modifications", type="primary"):
            return
    bien_id = None if cible == 0 else int(cible)
    if expiration is None:
        expiration = date_expiration_document(type_document, realisation)
    chemin, origine = document.chemin_fichier, chemin_document(document.chemin_fichier)
    if cible != actuel or type_document != document.type_document:
        chemin = deplacer_document_bien(document.chemin_fichier, bien_id, options[cible], type_document)
    try:
        modifier_document_bien(int(document.id), bien_id, type_document, chemin, realisation, expiration, notes.strip() or None)
    except Exception:
        deplace = chemin_document(chemin)
        if origine is not None and deplace is not None and deplace != origine:
            deplace.replace(origine)
        raise
    st.session_state["property_document_message"] = (
        f"{document.nom_fichier} déplacé vers « {options[cible]} »." if cible != actuel else f"{document.nom_fichier} mis à jour.")
    st.rerun()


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
                for index, document in documents.iterrows():
                    contenu = lire_document(document.chemin_fichier)
                    if contenu is not None:
                        st.download_button(
                            f"Télécharger — {document.type_document} : {document.nom_fichier}",
                            data=contenu, file_name=document.nom_fichier,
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
            st.caption("Le montant de l'aide CAF se renseigne sur le bail (création de la location, puis page CAF).")
            address = st.text_input("Adresse actuelle")
            notes = st.text_area("Notes")
            identity_file = st.file_uploader("Carte nationale d'identité (CNI)", type=["pdf", "png", "jpg", "jpeg"], key="tenant_identity_new")
            if st.form_submit_button("Créer le locataire", type="primary"):
                if not first_name or not last_name:
                    st.warning("Le prénom et le nom sont obligatoires.")
                else:
                    tenant_id = execute_insert_id(
                        """INSERT INTO locataires (prenom,nom,date_naissance,pays_naissance,email,telephone,adresse_actuelle,notes)
                           VALUES (:first_name,:last_name,:birth_date,:birth_country,:email,:phone,:address,:notes)""",
                        {"first_name": first_name, "last_name": last_name, "email": email, "phone": phone,
                         "birth_date": birth_date, "birth_country": birth_country, "address": address, "notes": notes},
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
                st.caption("Le montant de l'aide CAF et son historique se gèrent par bail dans la page CAF.")
                address = st.text_input("Adresse actuelle", value=texte_ou_vide(row["current_address"]))
                notes = st.text_area("Notes", value=texte_ou_vide(row["notes"]))
                identity_file = st.file_uploader("Remplacer la CNI", type=["pdf", "png", "jpg", "jpeg"], key=f"tenant_identity_{target}")
                active = st.checkbox("Locataire actif", value=bool(row["active"]))
                if st.form_submit_button("Enregistrer les modifications"):
                    execute(
                        """UPDATE locataires SET prenom=:first_name,nom=:last_name,date_naissance=:birth_date,pays_naissance=:birth_country,email=:email,
                           telephone=:phone,adresse_actuelle=:address,notes=:notes,actif=:active WHERE id=:id""",
                        {"id": int(target), "first_name": first_name, "last_name": last_name, "email": email,
                         "birth_date": birth_date, "birth_country": birth_country, "phone": phone, "address": address, "notes": notes, "active": active},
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

    summary_tab, create_tab, contract_tab, edit_tab, end_tab, history_tab = st.tabs(
        ["Récapitulatif", "Créer une location", "Contrat et documents", "Modifier un bail", "Terminer un bail", "Historique"])

    with contract_tab:
        contrat_et_documents()

    with summary_tab:
        st.subheader("État de toutes les locations")
        if all_leases.empty:
            st.info("Aucun bail enregistré.")
        else:
            display = all_leases.assign(
                Locataire=(all_leases.first_name.fillna("") + " " + all_leases.last_name.fillna("")).str.strip(),
                Statut=all_leases.active.fillna(0).astype(bool).map({True: "Actif", False: "Terminé"}),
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
            revision_date = start_date
            renewal_date = start_date
            s1, s2 = st.columns(2)
            signature_date = s1.date_input("Date de signature", value=start_date, format="DD/MM/YYYY",
                                           help="Elle détermine la version du contrat type et l'IRL de référence (dernier publié à cette date).")
            signature_place = s2.text_input("Lieu de signature", value=texte_ou_vide(selected_property["city"]))
            st.caption(f"Date annuelle de révision du loyer : {start_date.strftime('%d/%m')} (date de prise d'effet).")
            first_payment = st.number_input("Première échéance (€)", min_value=0.0, value=calculer_premiere_echeance_prorata(start_date, monthly_rent, monthly_charges), step=10.0, key=f"first_payment_{property_id}_{start_date.isoformat()}", help="Prérempli au prorata des jours d'occupation du mois de prise d'effet et actualisé au changement de la date de début.")
            first_period = month_label(start_date)
            st.caption(f"Période de la première échéance : {first_period}.")
            prorata_auto = st.checkbox("Calculer automatiquement la première échéance au prorata", value=True)
            caf_c1, caf_c2, caf_c3 = st.columns(3)
            caf_reference = caf_c1.text_input("N° allocataire / référence CAF (facultatif)")
            caf_amount = caf_c2.number_input("Aide CAF mensuelle versée au bailleur (€)", min_value=0.0, step=10.0)
            caf_months = [first_day(start_date)]
            for _ in range(6):
                caf_months.append(mois_suivant(caf_months[-1]))
            caf_start = caf_c3.selectbox(
                "Aide due à partir de", caf_months, index=1, format_func=month_label,
                help="L'aide au logement est en général due à partir du mois suivant l'entrée dans le logement.",
            )
            st.caption("Une clause de révision annuelle selon l'IRL INSEE sera systématiquement intégrée au bail.")
            zone_irl = st.selectbox("Zone IRL", ["Métropole", "Corse", "Outre-mer"])
            with st.expander("Clauses du contrat (modifiables ensuite dans « Contrat et documents »)"):
                k1, k2 = st.columns(2)
                payment_method = k1.selectbox("Mode de paiement", MODES_PAIEMENT)
                guarantee_type = k2.selectbox("Garantie complémentaire", GARANTIES)
                guarantor = st.text_input("Garant ou n° de visa Visale", help="Nom et adresse de la caution, ou numéro de visa Visale.")
                other_tenants = st.text_area("Autres preneurs (un par ligne : Prénom Nom)", help="Conjoint, partenaire ou colocataire signataire du bail : ils sont solidaires.")
                works = st.text_area("Travaux réalisés depuis le précédent locataire", placeholder="Ex. peinture du séjour (2026), remplacement du chauffe-eau")
                special_conditions = st.text_area("Conditions particulières", placeholder="Clauses propres à ce logement, sans contredire la loi.")
            notes = st.text_area("Notes du bail (internes, non imprimées)")
            if st.form_submit_button("Créer le bail", type="primary"):
                overlap = scalar("SELECT COUNT(*) FROM baux WHERE bien_id=:property_id AND actif=TRUE",
                                 {"property_id": property_id})
                if monthly_rent <= 0:
                    st.warning("Le loyer doit être supérieur à zéro.")
                elif overlap:
                    st.warning("Ce bien a déjà une location active. Clôturez-la avant d'en créer une autre.")
                else:
                    irl = indice_irl_publie_au(zone_irl, signature_date)
                    previous = loyer_du_precedent_locataire(int(property_id), 0, signature_date)
                    new_lease_id = execute_insert_id(
                        """INSERT INTO baux (bien_id,locataire_id,date_debut,date_signature,date_fin,loyer_mensuel,charges_mensuelles,mode_charges,
                           jour_paiement,periodicite_paiement,terme_paiement,depot_garantie,premiere_echeance,periode_premiere_echeance,reference_caf,clause_revision_loyer,date_revision_loyer,date_dernier_renouvellement,zone_irl,indice_irl_reference,periode_irl_reference,notes,
                           lieu_signature,mode_paiement,autres_preneurs,travaux_depuis_dernier_bail,garantie_type,garant,conditions_particulieres,loyer_precedent,date_loyer_precedent)
                           VALUES (:property_id,:tenant_id,:start_date,:signature,:end_date,:monthly_rent,:monthly_charges,:charges_mode,
                           :payment_day,:periodicity,:payment_term,:deposit,:first_payment,:first_period,:caf_reference,TRUE,:revision_date,:renewal_date,:zone_irl,:irl_value,:irl_period,:notes,
                           :signature_place,:payment_method,:other_tenants,:works,:guarantee_type,:guarantor,:special_conditions,:previous_rent,:previous_date)""",
                        {"property_id": property_id, "tenant_id": tenant_id, "start_date": start_date,
                         "end_date": end_date, "monthly_rent": monthly_rent, "monthly_charges": monthly_charges,
                         "signature": signature_date, "charges_mode": charges_mode, "payment_day": payment_day, "periodicity": periodicity, "payment_term": payment_term,
                         "deposit": deposit, "first_payment": calculer_premiere_echeance_prorata(start_date, monthly_rent, monthly_charges) if prorata_auto else first_payment, "first_period": first_period, "caf_reference": caf_reference,
                         "revision_date": revision_date, "renewal_date": renewal_date, "zone_irl": zone_irl,
                         "irl_value": float(irl["valeur"]) if irl else None,
                         "irl_period": f"T{irl['trimestre']} {irl['annee']}" if irl else None, "notes": notes,
                         "signature_place": signature_place or None, "payment_method": payment_method, "other_tenants": other_tenants or None,
                         "works": works or None, "guarantee_type": guarantee_type, "guarantor": guarantor or None,
                         "special_conditions": special_conditions or None, "previous_rent": previous["loyer"] if previous else None,
                         "previous_date": previous["date"] if previous else None},
                    )
                    if caf_amount > 0:
                        enregistrer_prevision_caf(new_lease_id, caf_start, caf_amount, "Saisi à la création du bail")
                    creer_echeances_locatives()
                    st.session_state["confirmation_creation_bail"] = "Bail créé. Éditez le contrat, l'état des lieux et déposez les pièces dans l'onglet « Contrat et documents »."
                    st.rerun()



    with edit_tab:
        st.subheader("Modifier les conditions d'un bail")
        if current.empty:
            st.info("Aucun bail actif.")
        else:
            edit_labels = {int(row.id): f"{row.property_name} — {row.first_name} {row.last_name}" for _, row in current.iterrows()}
            edit_id = st.selectbox("Bail", list(edit_labels), format_func=edit_labels.get, key="lease_to_edit")
            lease_row = current[current.id == edit_id].iloc[0]
            details_row = query("SELECT reference_caf, notes FROM baux WHERE id=:id", {"id": int(edit_id)}).iloc[0]
            st.caption(f"Loyer hors charges : {euro(lease_row.monthly_rent)} — il évolue par la page « Révisions de loyer ».")
            with st.form(f"lease_edit_{edit_id}"):
                c1, c2, c3 = st.columns(3)
                new_charges = c1.number_input("Provision / forfait de charges mensuel (€)", min_value=0.0, value=nombre_ou_zero(lease_row.monthly_charges), step=5.0)
                charges_modes = ["Provision avec régularisation annuelle", "Forfait de charges"]
                current_mode = texte_ou_vide(lease_row.mode_charges)
                new_mode = c2.selectbox("Mode de charges", charges_modes, index=charges_modes.index(current_mode) if current_mode in charges_modes else 0)
                new_day = c3.number_input("Jour habituel de paiement", min_value=1, max_value=28, value=int(nombre_ou_zero(lease_row.payment_day) or 5))
                new_caf_reference = st.text_input("N° allocataire / référence CAF", value=texte_ou_vide(details_row.reference_caf))
                new_notes = st.text_area("Notes du bail", value=texte_ou_vide(details_row.notes))
                st.caption("Les changements s'appliquent aux échéances à venir ; celles déjà créées ne sont pas modifiées. Pour l'écart de charges de l'année écoulée, ajoutez une régularisation depuis le tableau de bord (« Écritures du compte »).")
                if st.form_submit_button("Enregistrer", type="primary"):
                    modifier_bail(int(edit_id), {"charges": new_charges, "charges_mode": new_mode, "payment_day": int(new_day),
                                                 "caf_reference": new_caf_reference or None, "notes": new_notes})
                    st.session_state["confirmation_creation_bail"] = "Bail mis à jour."
                    st.rerun()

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
                end_date = st.date_input(
                    "Date de fin du bail", value=date.today(),
                    help="Le loyer est dû jusqu'à cette date, au prorata du dernier mois : en principe la fin du préavis, ou la remise des clés si elle est plus tardive.",
                )
                end_reason = st.selectbox("Motif de fin", ["Congé du locataire", "Congé du bailleur", "Accord amiable", "Fin de bail", "Autre"])
                end_notes = st.text_area("Observations de fin de bail", placeholder="Ex. état des lieux de sortie et remise des clés à prévoir.")
                notice_file = st.file_uploader("Lettre de préavis", type=["pdf", "png", "jpg", "jpeg"], key=f"notice_file_{target}")
                caf_departure = st.checkbox(
                    "La CAF du mois de départ est encore versée au bailleur", value=False,
                    help="Décochée : la CAF prévue passe à 0 € à partir du mois de départ, pour ne pas attendre un versement qui ne viendra pas.",
                ) if float(selected_lease.caf_monthly_amount or 0) > 0 else True
                confirmation = st.checkbox("Je confirme la clôture du bail à cette date.")
                if st.form_submit_button("Terminer le bail", type="primary"):
                    if end_date < selected_lease.start_date:
                        st.warning("La date de fin ne peut pas précéder le début du bail.")
                    elif not confirmation:
                        st.warning("Cochez la confirmation avant de terminer le bail.")
                    else:
                        removed = terminer_bail(int(target), end_date, notice_received, notice_method, notice_author, notice_end, end_reason, end_notes)
                        if not caf_departure:
                            enregistrer_prevision_caf(int(target), end_date, 0, f"Fin de bail le {end_date.strftime('%d/%m/%Y')} : plus de CAF à partir de ce mois")
                        if notice_file is not None:
                            extension = Path(notice_file.name).suffix.lower()
                            document_filename = f"preavis_{notice_received.strftime('%Y-%m-%d')}_{Path(notice_file.name).stem}{extension}"
                            classer_document_locatif(
                                int(target), int(selected_lease.locataire_id), selected_lease.first_name,
                                selected_lease.last_name, "preavis", document_filename, notice_file.getvalue(),
                                notice_file.type or "application/octet-stream",
                            )
                        message = "Bail terminé : dernier mois calculé au prorata, dernier loyer conservé comme loyer de base du bien."
                        if removed:
                            message += f" {removed} échéance(s) postérieure(s) à la fin ont été retirées du compte."
                        st.session_state["confirmation_creation_bail"] = message + " Pensez à restituer le dépôt de garantie ci-dessous."
                        st.rerun()

        st.divider()
        st.subheader("Restituer un dépôt de garantie")
        deposits = depots_a_restituer()
        if deposits.empty:
            st.info("Aucun dépôt de garantie en attente de restitution.")
        else:
            deposit_labels = {int(row.id): f"{row.label} — {euro(row.deposit)} (fin le {row.end_date.strftime('%d/%m/%Y')})" for _, row in deposits.iterrows()}
            deposit_lease = st.selectbox("Bail terminé", list(deposit_labels), format_func=deposit_labels.get, key="deposit_lease")
            deposit_row = deposits[deposits.id == deposit_lease].iloc[0]
            balance = float(comptes_locatifs().set_index("id").loc[int(deposit_lease), "balance"])
            st.caption(
                f"Solde actuel du compte : {euro(balance)}. Délai légal : 1 mois après la remise des clés si l'état des lieux de sortie est conforme, 2 mois sinon. "
                "Pour retenir des loyers impayés, rendez simplement moins que le dépôt ; pour des réparations, indiquez leur montant."
            )
            with st.container(border=True):
                c1, c2, c3 = st.columns(3)
                refund_date = c1.date_input("Date de restitution", value=date.today(), key=f"deposit_date_{deposit_lease}")
                repairs = c3.number_input("Frais de remise en état imputés (€)", min_value=0.0, step=10.0, key=f"deposit_repairs_{deposit_lease}")
                refund = c2.number_input("Montant rendu au locataire (€)", min_value=0.0, value=max(float(deposit_row.deposit) + min(balance, 0.0), 0.0), step=10.0,
                                         help="Proposé : dépôt diminué des sommes encore dues ; retirez aussi les frais de remise en état.", key=f"deposit_refund_{deposit_lease}")
                reason = st.text_input("Justification des frais", placeholder="Ex. devis peinture chambre, facture du 12/01", key=f"deposit_reason_{deposit_lease}")
                st.caption(f"Solde du compte après restitution : {euro(balance + float(deposit_row.deposit) - refund - repairs)} (0 € = compte soldé).")
                if st.button("Enregistrer la restitution", type="primary", key=f"deposit_submit_{deposit_lease}"):
                    try:
                        restituer_depot(int(deposit_lease), refund_date, refund, repairs, reason)
                        st.session_state["confirmation_creation_bail"] = f"Restitution enregistrée : {euro(refund)} rendus au locataire."
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))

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
                Statut=filtered.active.fillna(0).astype(bool).map({True: "Actif", False: "Terminé"}),
            ).rename(columns={
                "property_name": "Logement", "address": "Adresse", "start_date": "Début", "end_date": "Fin effective",
                "monthly_rent": "Loyer", "monthly_charges": "Charges", "notice_received_date": "Préavis reçu",
                "notice_end_date": "Fin théorique préavis", "notice_author": "Auteur préavis", "end_reason": "Motif de fin",
            })
            afficher_tableau(display[["Statut", "Logement", "Adresse", "Locataire", "Début", "Fin effective", "Loyer", "Charges", "Préavis reçu", "Fin théorique préavis", "Auteur préavis", "Motif de fin"]], hide_index=True, width="stretch")


CHOIX_ANNEXE = {"Automatique": "requise", "Non applicable": "non applicable", "Remise sur papier": "présente"}
ICONES_ANNEXE = {"présente": "✅ jointe", "présente (papier)": "📄 sur papier", "expirée": "❌ expirée", "manquante": "⚠️ manquante", "non applicable": "— non applicable"}


def annexes_du_contrat(bail, signature: date) -> list[dict]:
    """Statut des annexes du bail, à partir des documents du logement et du bail."""
    colonnes = ["type_document", "nom_fichier", "chemin_fichier", "date_expiration", "cree_le"]
    documents = pd.concat([documents_bien(int(bail.bien_id))[colonnes], documents_du_bail(int(bail.id))[colonnes]], ignore_index=True)
    attendues = annexes_attendues(bail, texte_ou_vide(bail.garantie_type))
    return statut_annexes(attendues, documents, choix_annexes_bail(int(bail.id)), signature)


def contexte_du_bail(bail, signature: date) -> dict:
    """Ligne du bail complétée par l'historique (précédent locataire) et le dernier IRL publié à la signature."""
    ligne = bail.to_dict()
    situation = situation_precedent_locataire(int(bail.bien_id), int(bail.id), signature)
    ligne.update({"precedent_etat": situation["etat"], "precedent_loyer": situation.get("loyer"), "precedent_date": situation.get("date"),
                  "precedent_revision": situation.get("revision"), "precedent_fin": situation.get("fin")})
    publie = indice_irl_publie_au(bail.zone_irl, signature)
    if publie:
        ligne.update({"irl_publie_periode": f"T{int(publie['trimestre'])} {int(publie['annee'])}", "irl_publie_valeur": float(publie["valeur"])})
    return ligne


def annexes_pour_bail(lignes: list[dict]) -> list[AnnexData]:
    return [AnnexData(ligne["annexe"], ligne["statut"], ligne["expiration"], ligne["fichier"] or "", ligne["nature"], bool(ligne["requise"]))
            for ligne in lignes if ligne["statut"] != "non applicable"]


def index_ou_zero(options: list, value) -> int:
    return options.index(value) if value in options else 0


def _cle_unique(vues: dict, base: str) -> str:
    vues[base] = vues.get(base, 0) + 1
    return base if vues[base] == 1 else f"{base}_{vues[base]}"


def etat_des_lieux_du_bail(bail, bail_id: int, details_sci: dict, start: date) -> None:
    """Saisie de l'état des lieux pièce par pièce (cotation et commentaire par élément), enregistrée et imprimable remplie."""
    sortie = st.radio("État des lieux", ["Entrée", "Sortie"], horizontal=True, index=0 if bool(bail.active) else 1, key=f"edl_type_{bail_id}") == "Sortie"
    base = f"edl_{bail_id}_{int(sortie)}"
    k = f"{base}_v{st.session_state.get(f'{base}_version', 0)}"
    message = st.session_state.pop(f"{base}_message", None)
    if message:
        st.success(message)
    enregistre = etat_des_lieux_enregistre(bail_id, sortie)
    entree = etat_des_lieux_enregistre(bail_id, False) if sortie else None
    if enregistre:
        st.caption(f"Saisie enregistrée le {pd.Timestamp(enregistre['modifie_le']).strftime('%d/%m/%Y à %H:%M')} : vous pouvez la reprendre et la modifier.")
    elif entree:
        st.caption("Les pièces et les éléments sont repris de l'état des lieux d'entrée enregistré ; la colonne « À l'entrée » rappelle sa cotation.")
    source = enregistre or ({"pieces": [{**piece, "observations": "", "elements": [{"nom": e["nom"]} for e in piece.get("elements", [])]}
                                        for piece in entree.get("pieces", [])]} if entree else {})

    fin = None if pd.isna(bail.end_date) else en_date(bail.end_date)
    date_saisie = en_date(source["date_etat"]) if source.get("date_etat") else None
    c1, c2, c3 = st.columns(3)
    date_edl = c1.date_input("Date de l'état des lieux", value=date_saisie or ((fin or date.today()) if sortie else start), format="DD/MM/YYYY", key=f"{k}_date")
    date_vide = c2.checkbox("Laisser la date en blanc", value=bool(source.get("date_vide")), key=f"{k}_blank")
    date_entree = c3.date_input("Date de l'état des lieux d'entrée", value=en_date(source["date_entree"]) if source.get("date_entree") else start,
                                format="DD/MM/YYYY", key=f"{k}_entry") if sortie else None

    st.markdown("**Pièces** — ajoutez, renommez ou supprimez des lignes ; le type propose la liste d'éléments à examiner.")
    pieces_source = source.get("pieces") or [piece_vers_dict(piece) for piece in
                                              pieces_par_defaut(None if pd.isna(bail.rooms) else float(bail.rooms), texte_ou_vide(bail.parties_annexes))]
    liste = st.data_editor(pd.DataFrame([{"Pièce": piece["nom"], "Type": piece["type"]} for piece in pieces_source]), num_rows="dynamic",
                           hide_index=True, width="stretch", key=f"{k}_rooms", column_config={
                               "Pièce": st.column_config.TextColumn(required=True), "Type": st.column_config.SelectboxColumn(options=list(TYPES_PIECES), required=True)})
    par_piece = {(piece["nom"], piece["type"]): piece for piece in pieces_source}
    cotes_entree = {(piece["nom"], element["nom"]): element.get("etat", "") for piece in (entree or {}).get("pieces", [])
                    for element in piece.get("elements", [])} if sortie else {}

    st.markdown("**État de chaque pièce** — cotez chaque élément et décrivez les défauts (nature, emplacement, étendue). "
                "Un élément non coté reste à cocher à la main sur le document imprimé.")
    pieces_remplies, vues = [], {}
    for _, ligne in liste.iterrows():
        nom, type_piece = ligne["Pièce"], ligne["Type"]
        if not (isinstance(nom, str) and nom.strip() and type_piece in TYPES_PIECES):
            continue
        nom = nom.strip()
        enregistree = par_piece.get((nom, type_piece))
        elements = (enregistree or {}).get("elements") or [{"nom": element} for element in elements_par_defaut(type_piece)]
        tableau = pd.DataFrame([{"Élément": e["nom"], **({"À l'entrée": cotes_entree.get((nom, e["nom"]), "")} if sortie else {}),
                                 "État": e.get("etat") or None, "Commentaire": e.get("commentaire", "")} for e in elements])
        cotes = sum(bool(e.get("etat")) for e in elements)
        with st.expander(f"{nom} — {cotes} / {len(elements)} éléments cotés"):
            cle = _cle_unique(vues, f"{k}_piece_{nom}_{type_piece}")
            saisi = st.data_editor(tableau, num_rows="dynamic", hide_index=True, width="stretch", key=cle, column_config={
                "Élément": st.column_config.TextColumn(required=True), "À l'entrée": st.column_config.TextColumn(disabled=True),
                "État": st.column_config.SelectboxColumn(options=ETATS), "Commentaire": st.column_config.TextColumn(width="large")})
            observations_piece = st.text_area("Commentaire global sur la pièce", value=(enregistree or {}).get("observations", ""), key=f"{cle}_obs")
        pieces_remplies.append(Piece(nom, type_piece, observations_piece.strip(), [
            ElementEtat(str(row["Élément"]).strip(), row["État"] if row["État"] in ETATS else "", texte_ou_vide(row["Commentaire"]).strip())
            for _, row in saisi.iterrows() if isinstance(row["Élément"], str) and row["Élément"].strip()]))

    cles_source = source.get("cles") or [[nom, ""] for nom in ("Logement", "Boîte aux lettres", "Badge / bip / digicode", "Cave / garage / local", "Autres")]
    cles = st.data_editor(pd.DataFrame([{"Clé / accès": nom, "Nombre": nombre} for nom, nombre in cles_source]),
                          num_rows="dynamic", hide_index=True, width="stretch", key=f"{k}_keys",
                          column_config={"Clé / accès": st.column_config.TextColumn(required=True), "Nombre": st.column_config.TextColumn()})
    compteurs_possibles = ["Électricité (n° PDL)", "Eau froide", "Eau chaude", "Gaz (n° PCE)", "Chauffage collectif (répartiteurs)"]
    compteurs = st.multiselect("Compteurs à relever (facultatif)", compteurs_possibles, key=f"{k}_meters",
                               default=[c for c in source["compteurs"] if c in compteurs_possibles] if "compteurs" in source
                               else compteurs_par_defaut(texte_ou_vide(bail.chauffage), texte_ou_vide(bail.eau_chaude)),
                               help="Videz la liste pour retirer le tableau des compteurs du document. La loi prévoit leur relevé lorsque "
                                    "le logement a des compteurs individuels (article 3-2 de la loi de 1989), mais aucune sanction "
                                    "ne frappe un état des lieux qui ne les mentionne pas.")
    observations = st.text_area("Observations générales", value=source.get("observations", ""), key=f"{k}_observations")
    c1, c2 = st.columns(2)
    mandataire = c1.text_input("Mandataire éventuel (nom et adresse)", value=source.get("mandataire", ""), key=f"{k}_mandataire")
    grille_vetuste = c2.text_input("Grille de vétusté convenue au bail", value=source.get("grille_vetuste", ""), key=f"{k}_vetuste")
    liste_cles = [[str(row["Clé / accès"]), texte_ou_vide(row["Nombre"])] for _, row in cles.iterrows()
                  if isinstance(row["Clé / accès"], str) and row["Clé / accès"].strip()]

    if st.button("Enregistrer la saisie", type="primary", key=f"{k}_save"):
        enregistrer_etat_des_lieux(bail_id, sortie, None if date_vide else date_edl, {
            "date_etat": None if date_vide else date_edl, "date_vide": date_vide, "date_entree": date_entree,
            "pieces": [piece_vers_dict(piece) for piece in pieces_remplies], "cles": liste_cles, "compteurs": compteurs,
            "observations": observations, "mandataire": mandataire, "grille_vetuste": grille_vetuste})
        st.session_state[f"{base}_version"] = st.session_state.get(f"{base}_version", 0) + 1
        st.session_state[f"{base}_message"] = "État des lieux enregistré : vous pouvez le reprendre plus tard."
        st.rerun()

    with st.expander("Photographies"):
        fichiers = st.file_uploader("Photographies à intégrer", type=["jpg", "jpeg", "png"], accept_multiple_files=True,
                                     disabled=not pieces_remplies, key=f"edl_photos_{bail_id}_{sortie}")
        photos = []
        for index, fichier in enumerate(fichiers):
            st.text(fichier.name)
            c1, c2, c3 = st.columns(3)
            cle = f"edl_photo_{bail_id}_{sortie}_{fichier.file_id}_{index}"
            position = c1.selectbox("Pièce photographiée", list(range(len(pieces_remplies))),
                                     index=None, format_func=lambda value: pieces_remplies[value].nom, key=f"{cle}_piece")
            if position is None:
                continue
            piece = pieces_remplies[position]
            element = c2.selectbox("Élément photographié", ["Vue générale", *[e.nom for e in piece.elements_examines()]], key=f"{cle}_element_{position}")
            prise = c3.date_input("Date de prise de vue", value=None, format="DD/MM/YYYY", key=f"{cle}_date")
            if prise is not None:
                photos.append(PhotoEtatDesLieux(piece.nom, element, prise, fichier.getvalue()))
        st.caption("Les photographies ne sont pas conservées par l'application : elles sont seulement intégrées au PDF téléchargé.")
    if len(photos) < len(fichiers):
        st.warning("Renseignez la date et la pièce de chaque photo avant de télécharger l'état des lieux.")
        return
    donnees = build_lease_data(bail, details_sci)
    donnees_edl = DonneesEtatDesLieux(
        sortie=sortie, date_etat=None if date_vide else date_edl, bailleur=details_sci["legal_name"] or "",
        adresse_bailleur=str(details_sci["address"] or "").replace("\n", ", "), locataires=[tenant.full_name for tenant in donnees.tenants],
        adresse_logement=format_address(donnees.property), type_logement=donnees.property.property_type,
        surface=texte_ou_vide(bail.surface), pieces_principales="" if pd.isna(bail.rooms) else str(int(float(bail.rooms))),
        pieces=pieces_remplies, compteurs=compteurs, cles=[tuple(cle) for cle in liste_cles],
        date_entree=date_entree, observations=observations, mandataire=mandataire, grille_vetuste=grille_vetuste, photos=photos)
    try:
        pdf = generer_etat_des_lieux(donnees_edl)
    except ValueError as exc:
        st.error(str(exc))
        return
    type_nom = "sortie" if sortie else "entree"
    st.download_button(f"Télécharger l'état des lieux {'de sortie' if sortie else 'd’entrée'} (PDF)", data=pdf,
                       file_name=f"etat_des_lieux_{type_nom}_{nom_fichier_sur(bail.property_name)}_{nom_fichier_sur(bail.last_name)}.pdf",
                       mime="application/pdf", key=f"edl_pdf_{bail_id}")
    st.caption("Le PDF reprend la saisie affichée, même non enregistrée. Relisez-le ensemble, signez-le, remettez un exemplaire "
               "à chaque partie, puis déposez le scan dans l'étape 5.")


def contrat_et_documents() -> None:
    baux = tous_les_baux()
    if baux.empty:
        st.info("Aucun bail enregistré.")
        return
    labels = {int(row.id): f"{'' if row.active else '[Terminé] '}{row.property_name} — {row.first_name} {row.last_name} "
                           f"(début {en_date(row.start_date).strftime('%d/%m/%Y')})" for _, row in baux.iterrows()}
    bail_id = st.selectbox("Bail", list(labels), format_func=labels.get, key="contract_lease")
    bail = baux[baux.id == bail_id].iloc[0]
    details_sci = organisation()
    start = en_date(bail.start_date)
    signature = en_date(bail.date_signature) if not pd.isna(bail.date_signature) else start
    message = st.session_state.pop("contract_message", None)
    if message:
        st.success(message)
    if not details_sci["legal_name"] or not details_sci["address"]:
        st.warning("Renseignez d'abord la SCI (dénomination, siège, nature) dans « Paramètres SCI » : elle figure sur tous les documents.")
    sections = ["1. Clauses du contrat", "2. Annexes", "3. Bail à imprimer", "4. État des lieux", "5. Documents signés"]
    section = st.segmented_control("Étape", sections, default=sections[2], key=f"contract_section_{bail_id}", label_visibility="collapsed") or sections[2]

    if section == sections[0]:
        indices = indices_irl()
        zone = indices[indices.zone_irl == bail.zone_irl]
        valeurs = {f"T{row.trimestre} {row.annee}": float(row.valeur) for _, row in zone.iterrows()}
        reference = texte_ou_vide(bail.periode_irl_reference)
        if reference and reference not in valeurs and not pd.isna(bail.indice_irl_reference):
            valeurs[reference] = float(bail.indice_irl_reference)
        if not reference:
            publie = indice_irl_publie_au(bail.zone_irl, signature)
            reference = f"T{publie['trimestre']} {publie['annee']}" if publie else ""
        situation = situation_precedent_locataire(int(bail.bien_id), int(bail.id), signature)
        with st.form(f"contract_clauses_{bail_id}"):
            c1, c2, c3 = st.columns(3)
            date_signature = c1.date_input("Date de signature", value=signature, format="DD/MM/YYYY")
            lieu = c2.text_input("Lieu de signature", value=texte_ou_vide(bail.lieu_signature) or texte_ou_vide(bail.city))
            termes = ["À échoir", "À terme échu"]
            terme = c3.selectbox("Paiement", termes, index=index_ou_zero(termes, texte_ou_vide(bail.terme_paiement)))
            c4, c5 = st.columns(2)
            mode_paiement = c4.selectbox("Mode de paiement", MODES_PAIEMENT, index=index_ou_zero(MODES_PAIEMENT, texte_ou_vide(bail.mode_paiement)))
            garantie = c5.selectbox("Garantie complémentaire", GARANTIES, index=index_ou_zero(GARANTIES, texte_ou_vide(bail.garantie_type)))
            garant = st.text_input("Garant (nom et adresse) ou n° de visa Visale", value=texte_ou_vide(bail.garant))
            autres = st.text_area("Autres preneurs (un par ligne : Prénom Nom)", value=texte_ou_vide(bail.autres_preneurs),
                                  help="Conjoint, partenaire de PACS ou colocataire signataire : tous sont tenus solidairement.")
            g1, g2, g3 = st.columns(3)
            relation = g1.selectbox("Lien entre les preneurs", RELATIONS_PRENEURS, index=index_ou_zero(RELATIONS_PRENEURS, texte_ou_vide(bail.relation_preneurs)),
                                    help="Adapte la clause de solidarité : époux (cotitulaires de plein droit), partenaires de PACS, colocation (article 8-1).")
            statut_locataire = g2.selectbox("Situation du locataire", STATUTS_LOCATAIRE, index=index_ou_zero(STATUTS_LOCATAIRE, texte_ou_vide(bail.statut_locataire)),
                                            help="Utile pour la caution : un bailleur personne morale ne peut exiger une caution personne physique "
                                                 "que d'un étudiant non boursier (article 22-1).")
            gli = g3.checkbox("Assurance loyers impayés souscrite", value=bool(nombre_ou_zero(bail.assurance_loyers_impayes)),
                              help="Avec une assurance loyers impayés, aucune caution ne peut être demandée, sauf étudiant ou apprenti.")
            travaux_actuels = texte_ou_vide(bail.travaux_depuis_dernier_bail)
            aucun_travaux = st.checkbox("Aucuns travaux depuis le dernier bail (mention « Néant »)", value=travaux_actuels.lower() == "néant")
            travaux = st.text_area("Travaux réalisés depuis le précédent locataire (nature et montant)",
                                   value="" if travaux_actuels.lower() == "néant" else travaux_actuels,
                                   placeholder="Ex. remplacement du chauffe-eau (850 €). Laisser vide si la case « Néant » est cochée.")
            st.markdown("**Loyer et révision**")
            r1, r2 = st.columns(2)
            date_revision = r1.date_input("Date annuelle de révision", value=en_date(bail.date_revision_loyer) if not pd.isna(bail.date_revision_loyer) else start, format="DD/MM/YYYY")
            periodes = list(valeurs)
            periode = r2.selectbox(f"IRL de référence ({bail.zone_irl})", periodes, index=index_ou_zero(periodes, reference),
                                   format_func=lambda value: f"{value} — {valeurs[value]:.2f}".replace(".", ","),
                                   help="Le dernier IRL publié à la date de signature du bail.") if periodes else None
            st.markdown("**Précédent locataire** (mention obligatoire s'il est parti moins de 18 mois avant la signature)")
            if situation["etat"] == "précédent":
                st.caption("D'après l'historique : précédent bail " + (f"terminé le {situation['fin'].strftime('%d/%m/%Y')}" if situation.get("fin") else "sans date de fin")
                           + f", dernier loyer {euro(situation['loyer'])}" + (f", dernier versement le {situation['date'].strftime('%d/%m/%Y')}" if situation.get("date") else "")
                           + (f", dernière révision le {situation['revision'].strftime('%d/%m/%Y')}" if situation.get("revision") else "")
                           + ". Ces valeurs sont reprises automatiquement ; ne saisissez ci-dessous que pour les corriger.")
            elif situation["etat"] == "vacant":
                st.caption(f"D'après l'historique : le précédent bail s'est terminé le {situation['fin'].strftime('%d/%m/%Y')}, plus de 18 mois avant la signature : mention « sans objet ».")
            else:
                st.caption("Aucun bail antérieur n'est enregistré pour ce logement : indiquez le dernier loyer du précédent locataire, "
                           "ou confirmez que le logement n'a pas été loué dans les 18 mois.")
            p1, p2, p3 = st.columns(3)
            loyer_stocke = None if pd.isna(bail.loyer_precedent) else float(bail.loyer_precedent)
            loyer_prec = p1.number_input("Dernier loyer (correction, €)", min_value=0.0, step=10.0, value=loyer_stocke or 0.0,
                                         help="0 = reprendre l'historique (ou sans objet).")
            date_stockee = None if pd.isna(bail.date_loyer_precedent) else en_date(bail.date_loyer_precedent)
            date_prec = p2.date_input("Date de son dernier versement", value=date_stockee, format="DD/MM/YYYY")
            revision_stockee = None if pd.isna(bail.date_revision_precedent) else en_date(bail.date_revision_precedent)
            revision_prec = p3.date_input("Date de sa dernière révision", value=revision_stockee, format="DD/MM/YYYY")
            vacant = st.checkbox("Je confirme que le logement n'a pas été loué dans les 18 mois précédant la signature",
                                 value=bool(nombre_ou_zero(bail.logement_vacant_18_mois)), disabled=situation["etat"] != "inconnu")
            z1, z2 = st.columns(2)
            zone_tendue = z1.checkbox("Logement situé en zone tendue", value=bool(nombre_ou_zero(bail.zone_tendue)),
                                      help="Préavis du locataire réduit à un mois ; hausse de loyer encadrée à la relocation.")
            servitude = z2.checkbox("Servitude de résidence principale (PLU)", value=bool(nombre_ou_zero(bail.servitude_residence_principale)),
                                    help="Rare : seulement si le plan local d'urbanisme l'impose à ce logement.")
            conditions = st.text_area("Conditions particulières", value=texte_ou_vide(bail.conditions_particulieres), height=120,
                                      help="Ajoutées telles quelles au contrat. Une clause contraire à la loi de 1989 serait réputée non écrite.")
            if st.form_submit_button("Enregistrer les clauses", type="primary"):
                modifier_contrat_bail(int(bail_id), {
                    "date_signature": date_signature, "lieu_signature": lieu or None, "mode_paiement": mode_paiement, "autres_preneurs": autres or None,
                    "travaux": "Néant" if aucun_travaux else (travaux.strip() or None), "garantie_type": garantie, "garant": garant or None, "servitude": servitude, "zone_tendue": zone_tendue,
                    "loyer_precedent": loyer_prec or None, "date_loyer_precedent": date_prec if loyer_prec else None,
                    "conditions_particulieres": conditions or None, "terme_paiement": terme, "date_revision_loyer": date_revision,
                    "indice_irl_reference": valeurs[periode] if periode else None, "periode_irl_reference": periode,
                    "relation_preneurs": relation, "statut_locataire": statut_locataire, "assurance_loyers_impayes": gli,
                    "logement_vacant_18_mois": vacant if situation["etat"] == "inconnu" else None,
                    "date_revision_precedent": revision_prec if loyer_prec else None,
                })
                st.session_state["contract_message"] = "Clauses enregistrées : elles figurent dans le prochain bail généré."
                st.rerun()
        st.caption("Le loyer, les charges et le dépôt se modifient dans « Modifier un bail » et « Révisions de loyer ».")

    elif section == sections[1]:
        lignes = annexes_du_contrat(bail, signature)
        st.caption(f"Statut à la date de signature ({signature.strftime('%d/%m/%Y')}). Les diagnostics se déposent une fois dans "
                   "Appartements → Documents du logement ; la notice d'information dans les documents communs ; l'assurance et "
                   "l'état des lieux signé dans l'étape 5.")
        afficher_tableau(pd.DataFrame([{"Annexe": ligne["annexe"], "Statut": ICONES_ANNEXE.get(ligne["statut"], ligne["statut"]),
                                        "Nature": ligne["nature"], "Fichier": ligne["fichier"] or "", "Expire le": ligne["expiration"],
                                        "Règle": ligne["raison"]} for ligne in lignes]),
                         hide_index=True, width="stretch")
        if any(ligne["annexe"] == "État des risques (ERP)" and ligne["statut"] in ("manquante", "expirée") for ligne in lignes):
            st.markdown("**État des risques manquant ou trop ancien** : générez-le, puis déposez-le dans Appartements → Documents du logement.")
            lien_etat_des_risques(bail)
        choix = choix_annexes_bail(int(bail_id))
        inverse = {valeur: cle for cle, valeur in CHOIX_ANNEXE.items()}
        with st.form(f"contract_annexes_{bail_id}"):
            st.markdown("**Réglages manuels** — « Non applicable » (ex. pas de gaz, logement récent) ou « Remise sur papier » (pièce remise sans fichier).")
            reglages = {}
            for ligne in lignes:
                a1, a2 = st.columns([3, 2])
                a1.write(ligne["annexe"])
                options = list(CHOIX_ANNEXE)
                reglages[ligne["annexe"]] = a2.selectbox("Réglage", options, index=options.index(inverse.get(choix.get(ligne["annexe"], ""), "Automatique")),
                                                          key=f"annex_choice_{bail_id}_{ligne['annexe']}", label_visibility="collapsed")
            if st.form_submit_button("Enregistrer les réglages"):
                for annexe, valeur in reglages.items():
                    sauvegarder_annexe_bail(int(bail_id), annexe, CHOIX_ANNEXE[valeur])
                st.session_state["contract_message"] = "Réglages des annexes enregistrés."
                st.rerun()

    elif section == sections[2]:
        lignes = annexes_du_contrat(bail, signature)
        mode_label = st.radio("Version", ["Brouillon (à relire)", "Final (à signer)"], horizontal=True, key=f"lease_mode_{bail_id}")
        mode = "final" if mode_label.startswith("Final") else "brouillon"
        pdf, validation, report, template = generate_lease_document(contexte_du_bail(bail, signature), details_sci, annexes_pour_bail(lignes), mode)
        bloquants = validation.blocking
        if bloquants:
            st.error(f"**Bloquant pour la version à signer ({len(bloquants)})** — le brouillon reste disponible et marqué « BROUILLON ».\n\n"
                     + "\n".join(f"- {point}" for point in bloquants))
        else:
            st.success("Aucun point bloquant : la version à signer peut être éditée.")
        if validation.warnings:
            with st.expander(f"À vérifier ({len(validation.warnings)})", expanded=True):
                for warning in validation.warnings:
                    st.markdown(f"- {warning}")
        if validation.infos:
            with st.expander(f"Informations ({len(validation.infos)})"):
                for info in validation.infos:
                    st.markdown(f"- {info}")
        if pdf:
            st.caption(f"{report.get('pages', 0)} pages — contrat type {template.identifier} ({template.source}).")
            nom = f"bail_{nom_fichier_sur(bail.property_name)}_{nom_fichier_sur(bail.last_name)}_{mode}"
            c1, c2, c3 = st.columns(3)
            c1.download_button("Télécharger le bail (PDF)", data=pdf, file_name=f"{nom}.pdf", mime="application/pdf", type="primary", key=f"lease_pdf_{bail_id}_{mode}")
            fichiers = [(ligne["annexe"], chemin_document(ligne["chemin"])) for ligne in lignes if ligne["statut"] == "présente" and chemin_document(ligne["chemin"])]
            if fichiers:
                dossier, ignorees = assembler_pdf(pdf, fichiers)
                c2.download_button(f"Bail + {len(fichiers) - len(ignorees)} annexe(s) en un seul PDF", data=dossier, file_name=f"{nom}_avec_annexes.pdf",
                                   mime="application/pdf", key=f"lease_bundle_{bail_id}_{mode}")
                if ignorees:
                    st.caption("Annexes non intégrées (format illisible) : " + ", ".join(ignorees))
            if mode == "final" and c3.button("Archiver cette version", key=f"lease_archive_{bail_id}",
                                             help="Conserve en base le PDF exact remis à la signature, avec son empreinte."):
                archiver_bail_final(int(bail_id), template.identifier, mode, report["hash"], pdf, report)
                st.success("Bail archivé avec son empreinte et sa version juridique.")
            st.caption("Après signature, déposez le bail signé (scan) dans l'étape 5.")
        archives = archives_du_bail(int(bail_id))
        if not archives.empty:
            with st.expander(f"Versions archivées ({len(archives)}) — contenu exact conservé, jamais régénéré"):
                for _, archive in archives.iterrows():
                    a1, a2 = st.columns([4, 1.4])
                    a1.markdown(f"{pd.Timestamp(archive.genere_le).strftime('%d/%m/%Y %H:%M')} · {archive.version_juridique} · {archive.mode_generation} "
                                f"· empreinte `{archive.hash_contenu[:12]}…`")
                    contenu = pdf_archive_bail(int(archive.id))
                    if contenu:
                        a2.download_button("Télécharger", data=bytes(contenu), file_name=f"bail_archive_{int(archive.id)}.pdf", mime="application/pdf",
                                           key=f"lease_archive_dl_{int(archive.id)}")

    elif section == sections[3]:
        etat_des_lieux_du_bail(bail, int(bail_id), details_sci, start)

    else:
        with st.form(f"lease_files_{bail_id}", clear_on_submit=True):
            c1, c2 = st.columns(2)
            type_document = c1.selectbox("Type de document", TYPES_DOCUMENTS_BAIL)
            fichier = c2.file_uploader("Fichier (PDF ou image)", type=["pdf", "png", "jpg", "jpeg"])
            c3, c4 = st.columns(2)
            date_document = c3.date_input("Date du document (assurance : début de validité)", value=None, format="DD/MM/YYYY")
            expiration_saisie = c4.date_input("Date d'expiration (assurance : 1 an si vide)", value=None, format="DD/MM/YYYY")
            notes = st.text_input("Notes", placeholder="Ex. assureur, numéro de contrat")
            if st.form_submit_button("Enregistrer le document", type="primary"):
                if fichier is None:
                    st.warning("Choisissez un fichier.")
                else:
                    expiration = expiration_saisie or (date_expiration_document(ASSURANCE, date_document or date.today()) if type_document == ASSURANCE else None)
                    prefixe = (date_document or date.today()).isoformat()
                    classer_document_locatif(int(bail_id), int(bail.locataire_id), bail.first_name, bail.last_name, type_document,
                                             f"{prefixe}_{fichier.name}", fichier.getvalue(), fichier.type or "application/octet-stream",
                                             expiration, notes or None)
                    st.session_state["contract_message"] = f"{type_document} enregistré."
                    st.rerun()
        documents = documents_du_bail(int(bail_id))
        if documents.empty:
            st.info("Aucun document pour ce bail.")
        for _, document in documents.iterrows():
            c1, c2, c3 = st.columns([5, 1.4, 1])
            expiration = "" if pd.isna(document.date_expiration) else f" — {statut_validite(document.date_expiration, date.today()).lower()} (expire le {en_date(document.date_expiration).strftime('%d/%m/%Y')})"
            c1.markdown(f"**{document.type_document}** · {document.nom_fichier}{expiration}"
                        + (f"  \n:gray[{document.notes}]" if isinstance(document.notes, str) and document.notes else ""))
            contenu = lire_document(document.chemin_fichier)
            if contenu is not None:
                c2.download_button("Télécharger", data=contenu, file_name=document.nom_fichier, mime=document.mime_type or "application/octet-stream",
                                   key=f"lease_file_download_{document.id}")
            else:
                c2.caption("Fichier introuvable")
            if c3.button("Supprimer", key=f"lease_file_delete_{document.id}"):
                effacer_document(supprimer_document_locatif(int(document.id)))
                st.rerun()


def importer_irl_insee() -> None:
    """Met à jour les indices IRL des trois zones depuis l'API publique de l'INSEE."""
    resultats, erreurs = [], []
    for zone in SERIES_IRL:
        try:
            nouveaux = importer_indices_irl(zone, telecharger_indices(zone))
            resultats.append(f"{zone} : {nouveaux} nouvel(s) indice(s)")
        except Exception as exc:  # réseau indisponible, réponse inattendue
            erreurs.append(f"{zone} : {exc}")
    st.session_state["revision_confirmation"] = "Indices INSEE à jour — " + " ; ".join(resultats) if resultats else None
    if erreurs:
        st.session_state["revision_erreur"] = "Import INSEE impossible pour " + " ; ".join(erreurs) + ". Saisissez l'indice à la main dans « Indices IRL »."


def actions_revision(revision, details_sci: dict, key: str) -> None:
    """Courrier à télécharger, puis application au bail ou abandon."""
    effet = en_date(revision.date_effet)
    signe = "+" if float(revision.variation) >= 0 else ""
    st.markdown(f"**{revision.property_name} — {revision.first_name} {revision.last_name}** : {euro(revision.loyer_avant)} → "
                f"**{euro(revision.loyer_apres)}** ({signe}{euro(revision.variation)} / mois), IRL {revision.periode_indice_ancien} → "
                f"{revision.periode_indice_nouveau}, effet au {effet.strftime('%d/%m/%Y')}. Statut : *{revision.statut}*.")
    c1, c2 = st.columns([1, 2])
    letter_date = c1.date_input("Date du courrier", value=min(date.today(), effet), format="DD/MM/YYYY", key=f"{key}_letter_date")
    if not details_sci["legal_name"] or not details_sci["address"]:
        c2.warning("Renseignez la SCI dans « Paramètres SCI » pour éditer le courrier.")
    elif letter_date > effet:
        c2.warning("La date du courrier doit précéder ou coïncider avec la date d'effet prévue.")
    else:
        try:
            pdf = make_revision_letter(revision, revision, details_sci, letter_date)
        except Exception as exc:  # donnée inattendue : le reste de la page reste utilisable
            pdf = None
            c2.error(f"Le courrier n'a pas pu être généré : {exc}")
        if pdf:
            filename = f"revision_loyer_{nom_fichier_sur(revision.property_name)}_{effet.strftime('%Y_%m_%d')}.pdf"
            c2.write("")
            if c2.download_button("Télécharger le courrier de révision (PDF)", data=pdf, file_name=filename, mime="application/pdf",
                                  type="primary", key=f"{key}_download"):
                classer_document_locatif(int(revision.bail_id), int(revision.locataire_id), revision.first_name, revision.last_name,
                                         "Révision de loyer", filename, pdf)
                marquer_lettre_preparee(int(revision.id))
    if revision.statut in ("Brouillon", "Lettre préparée"):
        demande_confirmee = st.checkbox(f"La demande a bien pris effet le {effet.strftime('%d/%m/%Y')}", key=f"{key}_demande")
        b1, b2, _ = st.columns([1.3, 1, 2])
        if b1.button("Appliquer au bail", key=f"{key}_apply", type="primary" if revision.statut == "Lettre préparée" else "secondary",
                     disabled=not demande_confirmee or effet > date.today(),
                     help="Confirmez la date réelle de la demande avant d'appliquer la révision. Si elle a changé, préparez un nouveau courrier."):
            try:
                updated = appliquer_revision_loyer(int(revision.id))
                st.session_state["revision_confirmation"] = (
                    f"Révision appliquée : nouveau loyer {euro(revision.loyer_apres)}, référence contractuelle conservée"
                    + (f", {updated} loyer(s) déjà appelé(s) recalculé(s)." if updated else "."))
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
        if b2.button("Abandonner", key=f"{key}_abandon"):
            abandonner_revision_loyer(int(revision.id))
            st.rerun()


def rent_revisions() -> None:
    st.header("Révisions de loyer")
    st.caption("Chaque année à la date prévue au bail : comparer l'IRL du trimestre de référence à celui de l'année précédente, "
               "envoyer le courrier, puis appliquer la révision. La demande doit être faite dans l'année qui suit la date de révision ; "
               "elle prend effet à la date de la demande, sans rétroactivité (article 17-1 de la loi du 6 juillet 1989).")
    for key, show in (("revision_confirmation", st.success), ("revision_erreur", st.error)):
        message = st.session_state.pop(key, None)
        if message:
            show(message)
    today = date.today()
    leases_df = active_leases()
    revisions = historique_revisions_loyer()
    indices = indices_irl()
    details_sci = organisation()
    todo_tab, prepare_tab, history_tab, index_tab = st.tabs(["À faire", "Préparer une révision", "Historique et courriers", "Indices IRL"])

    with todo_tab:
        if leases_df.empty:
            st.info("Aucun bail actif.")
        else:
            lignes = []
            for _, bail in leases_df.iterrows():
                publications = {f"T{row.trimestre} {row.annee}": row.date_publication
                                for row in indices[indices.zone_irl == bail.zone_irl].itertuples()}
                situation = situation_revision(bail, revisions[revisions.bail_id == bail.id] if not revisions.empty else revisions, publications, today)
                lignes.append({"Bail": f"{bail.property_name} — {bail.first_name} {bail.last_name}", "Situation": situation["etat"],
                               "Date de révision": situation["anniversaire"], "À demander avant": situation["limite"],
                               "IRL à comparer": f"{situation['periode_ancienne']} → {situation['periode_nouvelle']}" if situation["periode_nouvelle"] else "",
                               "Loyer hors charges": float(bail.monthly_rent)})
            afficher_tableau(pd.DataFrame(lignes), hide_index=True, width="stretch",
                             column_config={"Loyer hors charges": st.column_config.NumberColumn(format="%.2f €")})
            if any("importer" in ligne["Situation"] for ligne in lignes):
                st.warning("Un indice nécessaire n'est pas encore enregistré.")
                if st.button("Importer les derniers IRL depuis l'INSEE", key="insee_todo"):
                    importer_irl_insee()
                    st.rerun()
            st.caption("Pour réviser un loyer, ouvrez l'onglet « Préparer une révision ».")

    with prepare_tab:
        if leases_df.empty:
            st.info("Aucun bail actif à réviser.")
        else:
            preparer_revision(leases_df, revisions, indices, details_sci, today)

    with history_tab:
        if revisions.empty:
            st.info("Aucune révision enregistrée.")
        else:
            display = revisions.rename(columns={"property_name": "Bien", "first_name": "Prénom", "last_name": "Nom", "date_revision": "Date de révision", "date_effet": "Date d'effet", "loyer_avant": "Loyer avant", "loyer_apres": "Loyer après", "variation": "Variation", "statut": "Statut"})
            afficher_tableau(display[["Bien", "Prénom", "Nom", "Date de révision", "Date d'effet", "Loyer avant", "Loyer après", "Variation", "Statut"]], hide_index=True, width="stretch", column_config={"Loyer avant": st.column_config.NumberColumn(format="%.2f €"), "Loyer après": st.column_config.NumberColumn(format="%.2f €"), "Variation": st.column_config.NumberColumn(format="%.2f €")})
            revision_id = st.selectbox("Courrier et actions pour la révision", revisions.id.tolist(), format_func=lambda value: f"{revisions.loc[revisions.id == value, 'property_name'].iloc[0]} — effet au {en_date(revisions.loc[revisions.id == value, 'date_effet'].iloc[0]).strftime('%d/%m/%Y')} ({revisions.loc[revisions.id == value, 'statut'].iloc[0]})", key="revision_history")
            with st.container(border=True):
                actions_revision(revisions[revisions.id == revision_id].iloc[0], details_sci, f"history_{revision_id}")

    with index_tab:
        c1, c2 = st.columns([1, 2])
        if c1.button("Importer les derniers IRL depuis l'INSEE", type="primary", key="insee_index"):
            importer_irl_insee()
            st.rerun()
        c2.caption("Interroge l'API publique de l'INSEE (séries Métropole, Corse et Outre-mer). Aucune donnée personnelle n'est envoyée. "
                   "Sans accès internet, saisissez l'indice ci-dessous.")
        afficher_tableau(indices, hide_index=True, width="stretch", column_config={"valeur": st.column_config.NumberColumn("Valeur IRL", format="%.2f")})
        with st.form("new_irl"):
            c1, c2, c3, c4 = st.columns(4)
            zone = c1.selectbox("Zone", ZONES_IRL)
            year = c2.number_input("Année", min_value=1990, max_value=2100, value=date.today().year)
            quarter = c3.selectbox("Trimestre", [1, 2, 3, 4])
            value = c4.number_input("Valeur IRL", min_value=0.01, step=0.01, format="%.2f")
            publication = st.date_input("Date de publication INSEE", value=date.today(), format="DD/MM/YYYY")
            if st.form_submit_button("Ajouter / mettre à jour l'indice"):
                importer_indices_irl(zone, [{"annee": int(year), "trimestre": int(quarter), "valeur": value, "date_publication": publication}], "INSEE (saisie)")
                st.session_state["revision_confirmation"] = "Indice IRL enregistré."
                st.rerun()


def preparer_revision(leases_df: pd.DataFrame, revisions: pd.DataFrame, indices: pd.DataFrame, details_sci: dict, today: date) -> None:
    labels = {int(row.id): f"{row.property_name} — {row.first_name} {row.last_name}" for _, row in leases_df.iterrows()}
    bail_id = st.selectbox("Bail concerné", list(labels), format_func=labels.get, key="revision_bail")
    bail = leases_df[leases_df.id == bail_id].iloc[0]
    revisions_bail = revisions[revisions.bail_id == bail_id] if not revisions.empty else revisions
    zone = indices[indices.zone_irl == bail.zone_irl]
    publications = {f"T{row.trimestre} {row.annee}": row.date_publication for row in zone.itertuples()}
    valeurs = {f"T{row.trimestre} {row.annee}": float(row.valeur) for row in zone.itertuples()}
    situation = situation_revision(bail, revisions_bail, publications, today)

    with st.expander("Paramètres de révision inscrits au bail", expanded=not bool(bail["clause_revision_loyer"]) or not texte_ou_vide(bail.periode_irl_reference)):
        zone_bail = st.selectbox("Zone IRL", ZONES_IRL, index=ZONES_IRL.index(bail["zone_irl"]) if bail["zone_irl"] in ZONES_IRL else None,
                                 key=f"revision_zone_{bail_id}")
        choix_irl = {f"T{row.trimestre} {row.annee}": float(row.valeur)
                     for row in indices[indices.zone_irl == zone_bail].itertuples()}
        with st.form(f"revision_bail_settings_{bail_id}"):
            c1, c2 = st.columns(2)
            contract_date = en_date(bail["date_revision_loyer"]) if not pd.isna(bail["date_revision_loyer"]) else en_date(bail["start_date"])
            date_bail = c1.date_input("Date annuelle prévue au bail", value=contract_date, format="DD/MM/YYYY")
            renewal_default = en_date(bail["date_dernier_renouvellement"]) if not pd.isna(bail["date_dernier_renouvellement"]) else None
            renewal_date = c2.date_input("Dernier renouvellement ou reconduction", value=renewal_default, format="DD/MM/YYYY")
            periodes_zone = list(choix_irl)
            reference = texte_ou_vide(bail.periode_irl_reference) if zone_bail == bail.zone_irl else ""
            periode = st.selectbox("Trimestre de l'IRL de référence inscrit au bail", periodes_zone, index=periodes_zone.index(reference) if reference in periodes_zone else None,
                                   format_func=lambda value: f"{value} — {choix_irl[value]:.2f}".replace(".", ","),
                                   help="Seul le trimestre compte pour les révisions suivantes (ex. T3).") if periodes_zone else None
            clause = st.checkbox("Le bail contient une clause de révision annuelle", value=bool(bail.clause_revision_loyer))
            if st.form_submit_button("Enregistrer les paramètres du bail"):
                if not zone_bail or (zone_bail != bail.zone_irl and not periode):
                    st.error("Choisissez la zone et son indice contractuel pour enregistrer un changement de zone.")
                    return
                execute("""UPDATE baux SET clause_revision_loyer=:clause,date_revision_loyer=:date_revision,date_dernier_renouvellement=:renewal_date,
                           zone_irl=:zone, periode_irl_reference=COALESCE(:periode, periode_irl_reference),
                           indice_irl_reference=COALESCE(:valeur, indice_irl_reference) WHERE id=:id""",
                        {"id": int(bail_id), "clause": clause, "date_revision": date_bail, "renewal_date": renewal_date, "zone": zone_bail,
                         "periode": periode, "valeur": choix_irl.get(periode) if periode else None})
                st.session_state["revision_confirmation"] = "Paramètres de révision enregistrés."
                st.rerun()

    niveau = {"a_faire": st.info, "ok": st.success, "avertissement": st.warning}.get(situation["niveau"], st.info)
    niveau(f"**{situation['etat']}** — date de révision : {situation['anniversaire'].strftime('%d/%m/%Y')}, "
           f"demande possible jusqu'au {situation['limite'].strftime('%d/%m/%Y')}."
           + (f" IRL à comparer : {situation['periode_ancienne']} → {situation['periode_nouvelle']}." if situation["periode_nouvelle"] else ""))
    if "importer" in situation["etat"] and st.button("Importer les derniers IRL depuis l'INSEE", key="insee_prepare"):
        importer_irl_insee()
        st.rerun()

    en_cours = revisions_bail[revisions_bail.statut.isin(["Brouillon", "Lettre préparée"])] if not revisions_bail.empty else revisions_bail
    for _, revision in en_cours.iterrows():
        with st.container(border=True):
            st.markdown("**Révision en cours** — 1. téléchargez et envoyez le courrier ; 2. appliquez-la au bail.")
            actions_revision(revision, details_sci, f"prepare_{revision.id}")

    if not en_cours.empty:
        st.caption("Une révision est déjà en cours pour ce bail : appliquez-la ou abandonnez-la avant d'en préparer une autre.")
        return
    if situation["niveau"] != "a_faire":
        return

    st.markdown("**Nouvelle révision**")
    old_period, new_period = situation["periode_ancienne"], situation["periode_nouvelle"]
    revision_date = situation["anniversaire"]
    effective_date = st.date_input("Date d'effet (date de la demande)", value=today, format="DD/MM/YYYY", key=f"rev_effect_{bail_id}",
                                   help="La révision s'applique à partir de la date à laquelle le locataire reçoit la demande, jamais avant la date anniversaire.")
    new_rent, variation = calculer_loyer_revise(bail.monthly_rent, valeurs[old_period], valeurs[new_period])
    charges = nombre_ou_zero(bail.monthly_charges)
    m1, m2, m3 = st.columns(3)
    m1.metric("Loyer hors charges actuel", euro(bail.monthly_rent), border=True)
    m2.metric("Nouveau loyer hors charges", euro(new_rent), delta=f"{variation:+.2f} € / mois".replace(".", ","), border=True)
    m3.metric("Nouveau total mensuel", euro(new_rent + charges), border=True)
    blocages, avertissements = verifier_revision(bail, revision_date, effective_date)
    if variation < 0:
        avertissements.append("L'IRL a baissé : la révision diminuerait le loyer.")
    for message in blocages:
        st.error(message)
    with st.expander(f"Points de vigilance ({len(avertissements)})"):
        for message in avertissements:
            st.markdown(f"- {message}")
    notes = st.text_input("Notes internes", key=f"rev_notes_{bail_id}")
    if st.button("Enregistrer la révision et préparer le courrier", type="primary", disabled=bool(blocages), key=f"rev_save_{bail_id}"):
        try:
            enregistrer_revision_loyer({"bail_id": int(bail_id), "date_revision": revision_date, "date_effet": effective_date,
                                        "periode_indice_ancien": old_period, "periode_indice_nouveau": new_period, "notes": notes})
        except ValueError as exc:
            st.error(str(exc))
            return
        st.session_state["revision_confirmation"] = f"Révision enregistrée : {euro(bail.monthly_rent)} → {euro(new_rent)}. Téléchargez le courrier ci-dessous."
        st.rerun()


MOIS_COURTS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]


def selecteur_mois(label: str, key: str, default: date | None = None) -> date:
    """Choix d'un mois et d'une année, au format des autres pages."""
    default = default or first_day(date.today())
    month_names = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
    month_selector, year_selector = st.columns([2, 1])
    month_number = month_selector.selectbox(
        label, list(range(1, 13)), index=default.month - 1,
        format_func=lambda value: f"{value:02d} — {month_names[value - 1]}", key=f"{key}_month",
    )
    years = list(range(2016, date.today().year + 2))
    year = year_selector.selectbox("Année", years, index=years.index(default.year), key=f"{key}_year")
    return date(year, month_number, 1)


def caf_management() -> None:
    st.header("CAF")
    st.caption("L'aide d'un mois est versée par la CAF début du mois suivant : un virement reçu en février couvre janvier.")
    ventilation_tab, planned_tab, annual_tab = st.tabs(["Ventilation du mois", "Montants prévus", "Suivi annuel"])
    with ventilation_tab:
        caf_ventilation()
    with planned_tab:
        caf_montants_prevus()
    with annual_tab:
        caf_suivi_annuel()


def caf_ventilation() -> None:
    st.write("Contrôlez, bail par bail, la CAF reçue pour le mois couvert et corrigez-la si besoin. Corriger la répartition d'un virement groupé modifie directement ses parts (une seule écriture par locataire) ; un « Ajustement CAF » n'est créé que pour un écart avec le montant reçu en banque.")
    month = selecteur_mois("Mois couvert par la CAF", "caf", mois_precedent(first_day(date.today())))
    allocations = allocations_caf_mensuelles(month)
    if allocations.empty:
        st.info("Aucun bail ne couvre ce mois.")
        return
    show_all = st.checkbox("Afficher aussi les baux sans CAF", key="caf_show_all")
    concerned = (allocations.caf_planned.astype(float) != 0) | (allocations.caf_paid.astype(float) != 0)
    if not show_all:
        allocations = allocations[concerned]
    if allocations.empty:
        st.info("Aucune CAF n'est prévue ni reçue pour ce mois. Renseignez les montants dans l'onglet « Montants prévus ».")
        return

    summary = st.empty()
    allocation_view = allocations.assign(
        Locataire=allocations.first_name + " " + allocations.last_name,
        Appartement=allocations.property_name,
        **{
            "CAF prévue (€)": allocations.caf_planned.astype(float),
            "Reçue en banque (€)": allocations.caf_bank.astype(float),
            "Ajustements (€)": allocations.caf_other.astype(float),
            "CAF retenue (€)": allocations.caf_paid.astype(float),
        },
    )[["bail_id", "Locataire", "Appartement", "CAF prévue (€)", "Reçue en banque (€)", "Ajustements (€)", "CAF retenue (€)"]]
    revision = st.session_state.get("caf_editor_revision", 0)
    edited = st.data_editor(
        allocation_view, hide_index=True, width="stretch", key=f"caf_allocations_{month.isoformat()}_{show_all}_{revision}",
        disabled=["bail_id", "Locataire", "Appartement", "CAF prévue (€)", "Reçue en banque (€)", "Ajustements (€)"],
        column_config={
            "bail_id": None,
            "CAF prévue (€)": st.column_config.NumberColumn(format="%.2f €"),
            "Reçue en banque (€)": st.column_config.NumberColumn(format="%.2f €"),
            "Ajustements (€)": st.column_config.NumberColumn(format="%.2f €", help="Saisies manuelles et ajustements CAF déjà enregistrés."),
            "CAF retenue (€)": st.column_config.NumberColumn(min_value=0.0, step=0.01, format="%.2f €", help="Montant de CAF à retenir pour ce mois. Modifiez-le pour enregistrer un ajustement."),
        },
    )
    planned_total = float(edited["CAF prévue (€)"].astype(float).sum())
    bank_total = float(edited["Reçue en banque (€)"].astype(float).sum())
    target_total = float(edited["CAF retenue (€)"].astype(float).sum())
    with summary.container(horizontal=True):
        st.metric("CAF prévue", euro(planned_total), border=True)
        st.metric("Reçue en banque", euro(bank_total), border=True)
        st.metric("CAF retenue", euro(target_total), delta=euro(target_total - planned_total) if abs(target_total - planned_total) >= 0.005 else None, delta_color="normal", border=True)

    missing = edited[(edited["CAF prévue (€)"].astype(float) - edited["CAF retenue (€)"].astype(float)) > 0.005]
    if not missing.empty and month < first_day(date.today()):
        st.warning("CAF inférieure au montant prévu : " + ", ".join(
            f"{row.Locataire} ({euro(row['CAF retenue (€)'])} reçus sur {euro(row['CAF prévue (€)'])})" for _, row in missing.iterrows()
        ) + ". Vérifiez l'avis de paiement CAF : changement de droits, suspension ou virement non encore importé.")
    if abs(target_total - bank_total) >= 0.005 and bank_total:
        st.caption(f"La CAF retenue diffère de {euro(target_total - bank_total)} du montant importé depuis la banque pour {month_label(month)}.")

    c1, c2 = st.columns(2)
    payment_date = c1.date_input(
        "Date de l'ajustement", value=min(date.today(), mois_suivant(month)), key=f"caf_payment_date_{month.isoformat()}",
    )
    update_planned = c2.checkbox(
        "Retenir aussi ces montants comme CAF prévue à partir de ce mois", key=f"caf_update_planned_{month.isoformat()}",
        help="À cocher quand la CAF a changé durablement (nouveaux droits). Les mois antérieurs gardent leur montant prévu.",
    )
    if st.button("Enregistrer la ventilation CAF", type="primary"):
        amounts = {int(row.bail_id): float(row["CAF retenue (€)"]) for _, row in edited.iterrows()}
        changes, planned_updates = ajuster_allocations_caf(month, amounts, payment_date, update_planned)
        st.session_state["caf_editor_revision"] = revision + 1
        if changes or planned_updates:
            st.session_state["caf_confirmation"] = f"Ventilation CAF enregistrée : {changes} locataire(s) modifié(s), {planned_updates} montant(s) prévu(s) mis à jour."
        else:
            st.session_state["caf_confirmation"] = "Aucun ajustement n'était nécessaire."
        st.rerun()
    confirmation = st.session_state.pop("caf_confirmation", None)
    if confirmation:
        st.success(confirmation)


def caf_montants_prevus() -> None:
    st.write("Le montant prévu s'applique à partir de son mois d'effet et jusqu'au montant suivant. Saisissez 0 € pour une fin de droits.")
    leases_df = historique_baux()
    if leases_df.empty:
        st.info("Aucun bail enregistré.")
        return
    labels = {
        int(row.id): f"{row.property_name} — {row.first_name} {row.last_name}" + ("" if bool(row.active) else " (terminé)")
        for _, row in leases_df.iterrows()
    }
    lease_id = st.selectbox("Bail", list(labels), format_func=labels.get, key="caf_planned_lease")
    history = previsions_caf(int(lease_id))
    if history.empty:
        st.info("Aucun montant CAF prévu pour ce bail.")
    else:
        afficher_tableau(
            history.rename(columns={"mois_effet": "À partir de", "montant": "Montant mensuel", "notes": "Notes"})[["À partir de", "Montant mensuel", "Notes"]],
            hide_index=True, width="stretch",
            column_config={"À partir de": st.column_config.DateColumn(format="MM/YYYY"), "Montant mensuel": st.column_config.NumberColumn(format="%.2f €")},
        )

    with st.form(f"caf_planned_form_{lease_id}", clear_on_submit=True):
        st.markdown("**Nouveau montant**")
        effect_month = selecteur_mois("À partir du mois", f"caf_planned_effect_{lease_id}")
        c1, c2 = st.columns([1, 2])
        amount = c1.number_input("Aide mensuelle (€)", min_value=0.0, step=1.0)
        notes = c2.text_input("Notes", placeholder="Ex. avis CAF du 12/01, réévaluation annuelle")
        if st.form_submit_button("Enregistrer le montant prévu", type="primary"):
            enregistrer_prevision_caf(int(lease_id), effect_month, amount, notes)
            st.session_state["caf_planned_confirmation"] = f"CAF prévue de {euro(amount)} à partir de {month_label(effect_month)}."
            st.rerun()
    confirmation = st.session_state.pop("caf_planned_confirmation", None)
    if confirmation:
        st.success(confirmation)

    if not history.empty:
        with st.expander("Supprimer un montant prévu"):
            to_delete = st.selectbox(
                "Montant à supprimer", history.id.tolist(),
                format_func=lambda value: f"{month_label(history.loc[history.id == value, 'mois_effet'].iloc[0])} — {euro(history.loc[history.id == value, 'montant'].iloc[0])}",
                key=f"caf_planned_delete_{lease_id}",
            )
            if st.button("Supprimer", key=f"caf_planned_delete_button_{lease_id}"):
                supprimer_prevision_caf(int(to_delete))
                st.rerun()


def caf_suivi_annuel() -> None:
    today = date.today()
    years = list(range(2016, today.year + 1))
    year = st.selectbox("Année", years, index=len(years) - 1, key="caf_annual_year")
    leases_df = baux_caf()
    if leases_df.empty:
        st.info("Aucun bail n'a de CAF prévue ou reçue.")
        return
    # La CAF d'un mois n'est attendue qu'une fois ce mois écoulé.
    last_due_month = mois_precedent(first_day(today))
    table = suivi_caf_annuel(leases_df, previsions_caf(), versements_caf_annee(year), year, last_due_month)
    if table.empty:
        st.info(f"Aucune CAF prévue ou reçue en {year}.")
        return
    month_columns = list(range(1, 13))
    display = table[["Location"] + month_columns + ["Total prévu", "Total versé", "Écart"]].rename(
        columns={numero: MOIS_COURTS[numero - 1] for numero in month_columns}
    )

    def highlight(_: pd.DataFrame) -> pd.DataFrame:
        styles = pd.DataFrame("", index=display.index, columns=display.columns)
        for numero in month_columns:
            styles.loc[table[f"_manque_{numero}"].values, MOIS_COURTS[numero - 1]] = "background-color: rgba(255, 80, 80, 0.25)"
        styles.loc[(table["Écart"] < -0.005).values, "Écart"] = "color: #d33; font-weight: 600"
        return styles

    with st.container(horizontal=True):
        st.metric("CAF prévue (mois échus)", euro(table["Total prévu"].sum()), border=True)
        st.metric(f"CAF versée {year}", euro(table["Total versé"].sum()), border=True)
        st.metric("Écart", euro(table["Écart"].sum()), border=True)
    st.dataframe(
        display.style.apply(highlight, axis=None).format({column: "{:.2f}" for column in display.columns if column != "Location"}),
        hide_index=True, width="stretch",
    )
    st.caption("Montants par mois couvert. En rouge : CAF reçue inférieure à la CAF prévue pour un mois échu.")
    csv = display.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig")
    st.download_button("Exporter le suivi CAF (CSV)", data=csv, file_name=f"suivi_caf_{year}.csv", mime="text/csv")


def formulaire_rapprochement(staged: pd.DataFrame, form_key: str, key_prefix: str) -> None:
    """Formulaire de validation des crédits d'un relevé, commun à l'import et aux relevés enregistrés."""
    leases_df = active_leases()
    if leases_df.empty:
        st.warning("Aucun bail actif : aucun règlement ne peut être rapproché.")
        return
    labels = {0: "— Ne pas importer —"}
    for _, lease in leases_df.iterrows():
        caf = float(lease.caf_monthly_amount or 0)
        detail = f"{euro(lease.due_amount)}" + (f", dont CAF {euro(caf)}" if caf > 0 else "")
        labels[int(lease.id)] = f"{lease.property_name} — {lease.first_name} {lease.last_name} ({detail})"
    labels[-1] = "CAF collectif — répartir selon les montants prévus"
    months = mois_proposables(staged.date.tolist())
    planned_by_month: dict[date, pd.DataFrame] = {}

    def planned_for(month: date) -> pd.DataFrame:
        if month not in planned_by_month:
            planned_by_month[month] = allocations_caf_mensuelles(month)
        return planned_by_month[month]

    st.caption("Le mois proposé vient de la date de l'opération ; pour un virement CAF, c'est le mois précédent (aide versée à terme échu). Les doublons sont signalés et verrouillés.")
    with st.form(form_key, enter_to_submit=False):
        assignments, covered_months, sources = {}, {}, {}
        for row_index, row in staged.iterrows():
            already_imported = transaction_deja_importee(identifiant_transaction(row))
            is_caf = est_virement_caf(row)
            default_month = mois_concerne_par_defaut(row.date, is_caf)
            proposed = 0
            preview = ""
            if not already_imported:
                if is_caf:
                    planned = planned_for(default_month)
                    individual = bail_caf_individuel(row.amount, planned)
                    if individual in labels and individual > 0:
                        proposed = individual
                    else:
                        split, exact = repartition_caf_collective(row.amount, planned)
                        if split:
                            proposed = -1
                            names = {int(item.bail_id): f"{item.first_name} {item.last_name}" for _, item in planned.iterrows()}
                            preview = ("Répartition exacte" if exact else "Répartition au prorata, à vérifier") + " : " + ", ".join(
                                f"{names.get(bail_id, bail_id)} {euro(amount)}" for bail_id, amount in split)
                else:
                    proposed = proposition_bail(row, leases_df)
            a, b, c, d, e, f, g = st.columns([1.1, 3.0, 1.0, 2.6, 1.7, 1.2, 1.4])
            a.write(row.date.strftime("%d/%m/%Y"))
            b.write(str(row.reference)[:90])
            if preview:
                b.caption(preview)
            c.write(euro(row.amount))
            assignments[row_index] = d.selectbox("Affectation", list(labels), index=list(labels).index(proposed), format_func=labels.get, key=f"{key_prefix}_assignment_{row_index}", label_visibility="collapsed", disabled=already_imported)
            covered_months[row_index] = e.selectbox("Mois concerné", months, index=months.index(default_month), format_func=month_label, key=f"{key_prefix}_month_{row_index}", label_visibility="collapsed", disabled=already_imported)
            sources[row_index] = f.selectbox("Source", ["Locataire", "CAF", "Autre"], index=1 if is_caf else 0, key=f"{key_prefix}_source_{row_index}", label_visibility="collapsed", disabled=already_imported)
            g.caption("Déjà importé" if already_imported else ("CAF" if is_caf else "À importer"))
        submitted = st.form_submit_button("Importer les lignes sélectionnées", type="primary")

    if submitted:
        payments, warnings = [], []
        for row_index, lease_id in assignments.items():
            if not lease_id:
                continue
            row = staged.loc[row_index]
            transaction_id = identifiant_transaction(row)
            if transaction_deja_importee(transaction_id):
                continue
            month = covered_months[row_index]
            if lease_id == -1:
                split, exact = repartition_caf_collective(row.amount, planned_for(month))
                if not split:
                    warnings.append(f"{euro(row.amount)} du {row.date.strftime('%d/%m/%Y')} non importé : aucune CAF prévue pour {month_label(month)}.")
                    continue
                if not exact:
                    warnings.append(f"Le virement CAF de {euro(row.amount)} ne correspond pas aux montants prévus pour {month_label(month)} : il a été réparti au prorata. Contrôlez la ventilation dans la page CAF.")
                for caf_bail_id, caf_amount in split:
                    payments.append({
                        "bail_id": caf_bail_id, "date_paiement": row.date, "montant": caf_amount, "origine": "CAF",
                        "reference": f"{row.reference} — répartition CAF", "identifiant_transaction": f"{transaction_id}-caf-{caf_bail_id}",
                        "mois_concerne": month,
                    })
                continue
            payments.append({
                "bail_id": int(lease_id), "date_paiement": row.date, "montant": float(row.amount), "origine": sources[row_index],
                "reference": str(row.reference), "identifiant_transaction": transaction_id, "mois_concerne": month,
            })
        added = enregistrer_reglements(payments)
        st.session_state[f"{key_prefix}_import_result"] = (added, warnings)
        st.rerun()

    result = st.session_state.pop(f"{key_prefix}_import_result", None)
    if result:
        added, warnings = result
        st.success(f"{added} règlement(s) importé(s).")
        for message in warnings:
            st.warning(message)


def import_bank() -> None:
    st.header("Import des relevés bancaires")
    import_tab, history_tab = st.tabs(["Importer et rapprocher", "Relevés enregistrés"])

    with import_tab:
        st.write("Importez un CSV bancaire. Chaque crédit est affecté par défaut au mois de sa date d'opération (au mois précédent pour la CAF) ; un même relevé peut donc couvrir plusieurs mois.")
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
            date_col, description_col, amount_col = choisir_colonnes_releve(raw, "upload")
            dates_document = sorted(lire_dates(raw[date_col]).dropna().dt.date.tolist())
            debut = dates_document[0] if dates_document else date.today()
            fin = dates_document[-1] if dates_document else debut
            chemin_releve = sauvegarder_releve_bancaire(uploaded.name, contenu_releve, debut.year, debut.month)
            chemin_relatif = str(chemin_releve.relative_to(Path(__file__).resolve().parent))
            staged = lire_operations_positives(raw, date_col, description_col, amount_col)
            enregistrer_releve_bancaire(
                sha256(contenu_releve).hexdigest(), uploaded.name, chemin_relatif, debut, fin,
                len(staged), float(staged.amount.sum()), ", ".join(raw.columns),
            )
            st.caption(f"Relevé enregistré : {chemin_relatif} — période lue du {debut.strftime('%d/%m/%Y')} au {fin.strftime('%d/%m/%Y')}.")
            if staged.attrs.get("lignes_filtrees", 0):
                st.caption(f"{staged.attrs['lignes_filtrees']} ligne(s) hors rapprochement ont été filtrées automatiquement (prêts, frais, abonnements, Optimex, Engie, arrêtés de compte et assurances).")
            if staged.empty:
                st.warning("Le relevé est enregistré, mais aucun crédit positif n'a été lu. Vérifiez la colonne montant : les données brutes restent consultables dans l'onglet « Relevés enregistrés ».")
                return
            st.subheader("Validation des rapprochements")
            formulaire_rapprochement(staged, "bank_import", "upload")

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
                        date_col, description_col, amount_col = choisir_colonnes_releve(raw, f"saved_{selected_id}")
                        staged = lire_operations_positives(raw, date_col, description_col, amount_col)
                        if staged.attrs.get("lignes_filtrees", 0):
                            st.caption(f"{staged.attrs['lignes_filtrees']} ligne(s) ont été filtrées automatiquement.")
                        if staged.empty:
                            st.warning("Aucun crédit positif lisible avec les colonnes sélectionnées.")
                        else:
                            formulaire_rapprochement(staged, f"bank_reconciliation_saved_{selected_id}", f"saved_{selected_id}")
                except (UnicodeDecodeError, pd.errors.ParserError) as exc:
                    st.warning(f"Le fichier enregistré ne peut plus être lu : {exc}")
                st.download_button("Télécharger le relevé", data=contenu, file_name=selected.nom_fichier, mime="text/csv", key=f"download_statement_{selected_id}")
            else:
                st.error("Le fichier du relevé n'est plus disponible sur le serveur.")


def choisir_colonnes_releve(raw: pd.DataFrame, key_prefix: str) -> tuple[str, str, str]:
    """Propose les colonnes date, libellé et montant d'un relevé, modifiables par l'utilisateur."""
    columns = list(raw.columns)
    normal_columns = {col: normalise(col) for col in columns}

    def guessed(words: list[str]) -> str:
        return next((col for col in columns if any(word in normal_columns[col] for word in words)), columns[0])

    c1, c2, c3 = st.columns(3)
    date_col = c1.selectbox("Colonne date", columns, index=columns.index(guessed(["date"])), key=f"{key_prefix}_date_col")
    description_col = c2.selectbox("Colonne libellé", columns, index=columns.index(guessed(["libelle", "description", "operation", "motif"])), key=f"{key_prefix}_description_col")
    amount_col = c3.selectbox("Colonne montant", columns, index=columns.index(guessed(["montant", "credit", "amount", "somme"])), key=f"{key_prefix}_amount_col")
    return date_col, description_col, amount_col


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
    full = data[(data.due_amount.astype(float) > 0) & (data.paid_amount.astype(float) >= data.due_amount.astype(float) - 0.005)]
    pending = data[(data.due_amount.astype(float) > 0) & (data.paid_amount.astype(float) < data.due_amount.astype(float) - 0.005)]
    if not pending.empty:
        st.caption("Pas encore de quittance (règlement incomplet) : " + ", ".join(
            f"{row.first_name} {row.last_name} ({euro(row.paid_amount)} / {euro(row.due_amount)})" for _, row in pending.iterrows()))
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

    if len(full) > 1:
        archive = BytesIO()
        with ZipFile(archive, "w", ZIP_DEFLATED) as bundle:
            for _, row in full.iterrows():
                name = re.sub(r"[^a-zA-Z0-9_-]", "_", f"{row.property_name}_{row.last_name}")
                bundle.writestr(f"quittance_{name}_{month.strftime('%Y_%m')}.pdf", make_receipt(row, month, details_sci))
        st.download_button(f"Télécharger les {len(full)} quittances du mois (ZIP)", data=archive.getvalue(),
                           file_name=f"quittances_{month.strftime('%Y_%m')}.zip", mime="application/zip")


def settings_sci() -> None:
    st.header("Paramètres de la SCI")
    st.write("Ces informations sont enregistrées dans MariaDB et reprises sur les quittances.")
    details = organisation()
    formes = FORMES_BAILLEUR
    with st.form("sci_settings"):
        c1, c2 = st.columns(2)
        legal_name = c1.text_input("Dénomination sociale *", value=details["legal_name"])
        forme_actuelle = "Autre personne morale" if details["legal_form"] == "Autre" else details["legal_form"]
        legal_form = c2.selectbox("Forme juridique du bailleur", formes, index=formes.index(forme_actuelle) if forme_actuelle in formes else 0,
                                  help="Personne physique ou indivision : bail de 3 ans. SCI familiale : 3 ans. SCI non familiale, SARL de famille "
                                       "et autres personnes morales : 6 ans, sans congé pour reprise et caution limitée (article 22-1).")
        sci_nature = st.selectbox("Nature de la SCI", ["", "familiale", "non familiale"], index=["", "familiale", "non familiale"].index(details["nature_sci"]) if details["nature_sci"] in ["", "familiale", "non familiale"] else 0, help="SCI familiale : associés exclusivement parents ou alliés jusqu'au 4e degré inclus (article 13 de la loi de 1989). "
                                 "À renseigner explicitement : elle détermine la durée du bail, la reprise et la caution. Sans objet hors SCI.")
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
