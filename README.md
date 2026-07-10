# Gestion Location

Application Streamlit en français pour piloter un parc locatif : appartements nus, meublés et garages.

## Fonctions

- Tableau de bord mensuel : montants dus, encaissés et restants, avec statut par appartement.
- Gestion complète des biens (dont l'étage), locataires et baux, avec historique conservé.
- Enregistrement manuel des règlements locataires, CAF ou autres.
- Import de relevés bancaires CSV, proposition de rapprochement, validation manuelle et détection de doublons.
- Quittances PDF proposées seulement pour les mois réglés intégralement.
- Fiche SCI : dénomination, siège social, SIREN/SIRET, capital, RCS et coordonnées, reportés sur les quittances.
- Navigation par menu vertical ; la page courante est conservée dans l'URL après un rechargement.
- Révisions de loyer : indices IRL par zone, contrôle des éléments du bail et du DPE, calcul hors charges, lettre PDF et historique des révisions appliquées.
- Génération d'un projet de bail LaTeX : données de la SCI, du bien, du locataire, conditions financières et clause IRL obligatoire.

## Installation (une seule fois)

Dans PowerShell, depuis ce dossier :

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Le fichier `.env` contient les paramètres MariaDB. Il est ignoré par Git afin de ne pas versionner le mot de passe. Les coordonnées de la SCI se renseignent ensuite dans l'entrée **Paramètres SCI** de l'application.

Au premier démarrage, l'application crée les tables `biens`, `locataires`, `baux`, `paiements` et `parametres_sci` dans la base `location`, sans supprimer ni modifier d'autres tables. Les éventuelles tables de la première version, nommées en anglais, sont renommées automatiquement en conservant leurs données.

## Lancement

Double-cliquez sur `run_location.bat`, ou lancez manuellement :

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

## Import bancaire

Exportez le relevé de votre banque en CSV, ouvrez **Relevés bancaires**, sélectionnez le fichier et vérifiez les colonnes date, libellé et montant. L'application ne conserve que les crédits positifs et suggère une location à partir du nom présent dans le libellé ou du montant attendu. Vous validez toujours chaque affectation avant import.

Les lignes déjà importées avec les mêmes date, montant et libellé sont ignorées. Affectez au mois concerné les versements reçus, notamment la CAF.

## Révision annuelle du loyer

Dans **Révisions de loyer**, renseignez la clause du bail, la date annuelle de révision, la date du dernier renouvellement, le DPE et la zone IRL. Le calcul porte sur le loyer hors charges et conserve les deux indices, les périodes IRL, le projet de lettre et l'historique. La mise à jour effective du bail ne se fait qu'en cliquant sur **Appliquer cette révision au bail**.

Le module aide à préparer la démarche, mais ne remplace pas une vérification du bail et des règles particulières (convention Anah, loi de 1948, etc.). Les références officielles sont Service-Public pour les conditions de révision et l'Insee pour les valeurs d'IRL.

## Structure

- `app.py` : interface Streamlit uniquement.
- `metier/` : accès MariaDB, suivi mensuel, règles de rapprochement bancaire et quittances.
- `metier/revision_loyer.py` : calcul et contrôles métier des révisions IRL.
- `run_location.bat` : lance l'application depuis le bon dossier.
