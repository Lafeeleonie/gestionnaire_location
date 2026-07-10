# Gestion Location

Application Streamlit en français pour piloter un parc locatif : appartements nus, meublés et garages.

## Fonctions

- Tableau de bord mensuel : montants dus, encaissés et restants, avec statut par appartement.
- Gestion complète des biens, locataires et baux, avec historique conservé.
- Enregistrement manuel des règlements locataires, CAF ou autres.
- Import de relevés bancaires CSV, proposition de rapprochement, validation manuelle et détection de doublons.
- Quittances PDF proposées seulement pour les mois réglés intégralement.

## Installation (une seule fois)

Dans PowerShell, depuis ce dossier :

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Le fichier `.env` contient les paramètres MariaDB. Il est ignoré par Git afin de ne pas versionner le mot de passe. Complétez aussi `LESSOR_NAME` et `LESSOR_ADDRESS` afin que les quittances PDF comportent vos coordonnées.

Au premier démarrage, l'application crée les tables `properties`, `tenants`, `leases` et `payments` dans la base `location`, sans supprimer ni modifier d'autres tables.

## Lancement

Double-cliquez sur `run_location.bat`, ou lancez manuellement :

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

## Import bancaire

Exportez le relevé de votre banque en CSV, ouvrez **Relevés bancaires**, sélectionnez le fichier et vérifiez les colonnes date, libellé et montant. L'application ne conserve que les crédits positifs et suggère une location à partir du nom présent dans le libellé ou du montant attendu. Vous validez toujours chaque affectation avant import.

Les lignes déjà importées avec les mêmes date, montant et libellé sont ignorées. Affectez au mois concerné les versements reçus, notamment la CAF.

## Structure

- `app.py` : interface Streamlit uniquement.
- `metier/` : accès MariaDB, suivi mensuel, règles de rapprochement bancaire et quittances.
- `run_location.bat` : lance l'application depuis le bon dossier.

