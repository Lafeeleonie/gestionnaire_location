"""Génération d'un projet de bail d'habitation en LaTeX et PDF."""
from __future__ import annotations

from datetime import date
from pathlib import Path
import subprocess
from uuid import uuid4


def _tex(value) -> str:
    text = "" if value is None else str(value)
    replacements = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_", "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}
    return "".join(replacements.get(character, character) for character in text).replace("\n", r"\\")


def _date(value) -> str:
    return value.strftime("%d/%m/%Y") if hasattr(value, "strftime") else str(value)


def _euro(value) -> str:
    return f"{float(value or 0):,.2f}".replace(",", " ").replace(".", ",")


def make_lease_tex(bail, organisation: dict) -> bytes:
    """Produit un projet de bail résidentiel avec les données déjà connues."""
    type_bien = str(bail.get("property_type", "Appartement"))
    titre = "CONTRAT DE LOCATION DE LOGEMENT MEUBLÉ" if type_bien == "Meublé" else "CONTRAT DE LOCATION DE LOGEMENT NU"
    duree = "un an, reconductible tacitement" if type_bien == "Meublé" else "six ans, sauf dispositions particulières applicables"
    adresse = " ".join(filter(None, [str(bail.get("address", "")), str(bail.get("floor", "")), str(bail.get("postal_code", "")), str(bail.get("city", ""))]))
    irl = _euro(bail.get("indice_irl_reference"))
    periode = _tex(bail.get("periode_irl_reference") or "à compléter")
    tex = rf"""\documentclass[11pt,a4paper]{{article}}
\usepackage[T1]{{fontenc}}
\usepackage[utf8]{{inputenc}}
\usepackage[french]{{babel}}
\usepackage{{geometry,tabularx,eurosym,hyperref}}
\geometry{{left=2cm,right=2cm,top=1.7cm,bottom=2cm}}
\setlength{{\parindent}}{{0pt}}
\begin{{document}}
\begin{{center}}\Large\textbf{{{titre}}}\\[0.2cm]
\small Projet préparé le {_date(date.today())} -- à relire, compléter et signer en autant d'exemplaires que de parties.
\end{{center}}
\section*{{1. Désignation des parties}}
\textbf{{Bailleur :}} {_tex(organisation.get("legal_form") or "SCI")} {_tex(organisation.get("legal_name") or "À compléter")}, siège social : {_tex(organisation.get("address") or "À compléter")}.\\
\textbf{{Locataire :}} {_tex(bail.get("first_name"))} {_tex(bail.get("last_name"))}, téléphone : {_tex(bail.get("phone") or "à compléter")}, courriel : {_tex(bail.get("email") or "à compléter")}.

\section*{{2. Désignation du logement}}
\begin{{tabularx}}{{\textwidth}}{{@{{}}lX@{{}}}}
Bien & {_tex(bail.get("property_name"))} \\
Adresse & {_tex(adresse)} \\
Nature & {_tex(type_bien)} \\
DPE & {_tex(bail.get("dpe") or "à compléter")} \\
Surface habitable & {_tex(bail.get("surface") or "à compléter")} m\textsuperscript{{2}} \\
Nombre de pièces & {_tex(bail.get("rooms") or "à compléter")} \\
\end{{tabularx}}
Les équipements, annexes, moyens d'accès aux technologies de l'information, régime de copropriété et diagnostics sont à compléter et, le cas échéant, à annexer.

\section*{{3. Date et durée}}
Le contrat prend effet le {_date(bail.get("start_date"))}. Il est conclu pour une durée de {duree}. Toute durée ou condition particulière doit être vérifiée avant signature.

\section*{{4. Conditions financières}}
Loyer mensuel hors charges : \textbf{{{_euro(bail.get("monthly_rent"))} \euro}}.\\
Provision ou forfait de charges mensuelles : \textbf{{{_euro(bail.get("monthly_charges"))} \euro}}.\\
Dépôt de garantie : \textbf{{{_euro(bail.get("deposit"))} \euro}}.\\
Paiement mensuel, le {_tex(bail.get("payment_day"))} de chaque mois.

\section*{{5. Révision annuelle du loyer}}
Le loyer hors charges est révisable chaque année à la date du {_date(bail.get("date_revision_loyer") or bail.get("start_date"))}, selon l'indice de référence des loyers (IRL) publié par l'Insee. L'indice de référence indiqué au présent bail est {_tex(periode)}, valeur {irl}. La révision s'effectue selon la formule : loyer hors charges $\times$ nouvel IRL / IRL de référence.

\section*{{6. Annexes et vérifications avant signature}}
\begin{{itemize}}
\item État des lieux d'entrée, notice d'information et attestation d'assurance ;
\item Dossier de diagnostic technique (DPE, ERNMT/ERP, plomb si applicable) ;
\item Extrait du règlement de copropriété si applicable ;
\item Pour un meublé : inventaire et état détaillé du mobilier ;
\item Toute autorisation ou convention particulière applicable au logement.
\end{{itemize}}
\vfill
Fait à \dotfill, le \dotfill, en \dotfill originaux.\\[1.5cm]
\begin{{tabularx}}{{\textwidth}}{{X X}}Le locataire, précédé de la mention « lu et approuvé » & Le bailleur, précédé de la mention « lu et approuvé »\\[2cm]\end{{tabularx}}
\end{{document}}
"""
    return tex.encode("utf-8")


def make_lease_pdf(tex: bytes) -> bytes:
    """Compile le projet LaTeX localement avec pdflatex."""
    export_directory = Path.cwd() / "exports"
    export_directory.mkdir(exist_ok=True)
    stem = f"_bail_{uuid4().hex}"
    source = export_directory / f"{stem}.tex"
    pdf = export_directory / f"{stem}.pdf"
    try:
        source.write_bytes(tex)
        result = subprocess.run(["pdflatex", "-interaction=nonstopmode", "-halt-on-error", source.name], cwd=export_directory, capture_output=True, timeout=30)
        if result.returncode != 0 or not pdf.exists():
            message = (result.stdout + result.stderr).decode("utf-8", errors="replace")[-1200:]
            raise RuntimeError(f"Compilation LaTeX impossible : {message}")
        return pdf.read_bytes()
    finally:
        for suffix in (".tex", ".aux", ".log", ".out", ".pdf"):
            (export_directory / f"{stem}{suffix}").unlink(missing_ok=True)
