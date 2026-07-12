# Gestion Location

Application Streamlit en français pour piloter un parc locatif : appartements nus, meublés et garages.

## Fonctions

- Tableau de bord : la période mensuelle est réservée au suivi général ; les vues par appartement, relances et encaissements présentent le récapitulatif complet des comptes, avec les écritures les plus anciennes en bas.
- Sélecteur d'année du suivi général de 2016 à l'année en cours + 1.
- Gestion complète des biens (numéro de voie, voie, étage et loyer de base), locataires et baux, avec historique conservé. L'adresse libre est facultative lorsque le numéro et la voie sont renseignés.
- Gestion des locations par onglets : récapitulatif, création, préparation du préavis et fin de bail, puis historique filtrable par logement ou locataire.
- À la création d'un bail, la date de signature, la date de renouvellement, la date de révision et le libellé de la première échéance reprennent automatiquement la date de début du bail.
- Le montant de la première échéance est recalculé automatiquement dès que la date de début du bail est modifiée.
- Le formulaire de création d'un bail ne se soumet que par le bouton « Créer le bail » ; la touche Entrée ne déclenche pas d'enregistrement.
- Les baux, quittances, lettres de révision et préavis téléversés sont classés localement par locataire dans `data/documents/locataires/`.
- Fiche locataire : date et pays de naissance, dépôt de CNI et consultation des documents enregistrés.
- Chaque relevé bancaire téléversé est conservé sur le serveur dans `data/releves_bancaires/année/mois/`, avec déduplication par empreinte, période lue, données consultables et téléchargement depuis l'interface.
- Compte locatif par bail : les échéances de loyer et le dépôt de garantie sont débités automatiquement quand leur date d'exigibilité est atteinte ; tout règlement locataire, CAF ou autre crédite librement le compte.
- Menu CAF dédié : consultation mensuelle du total versé et ventilation modifiable par locataire, sans effacer les rapprochements bancaires déjà réalisés.
- Import de relevés bancaires CSV, proposition de rapprochement, affectation automatique par mois de l'opération (modifiable ligne par ligne), validation manuelle et détection de doublons.
- Un relevé bancaire enregistré peut être rouvert pour poursuivre ou reprendre son rapprochement, sans nouveau téléversement.
- Les échéances de prêt, frais, abonnements, Optimex, Engie, arrêtés de compte et assurances sont automatiquement exclus des opérations proposées au rapprochement.
- Le montant CAF mensuel déclaré sur chaque locataire permet de détecter les virements CAF collectifs et de les répartir automatiquement entre les baux concernés, au prorata en cas d'écart.
- Quittances PDF proposées seulement pour les mois réglés intégralement.
- Fiche SCI : dénomination, siège social, SIREN/SIRET, capital, RCS et coordonnées, reportés sur les quittances.
- Navigation par menu vertical ; la page courante est conservée dans l'URL après un rechargement.
- Révisions de loyer : indices IRL par zone, contrôle des éléments du bail et du DPE, calcul hors charges, lettre PDF et historique des révisions appliquées.
- Génération d'un projet de bail PDF : données de la SCI, du bien, du locataire, conditions financières, clause IRL et clauses essentielles du bail d'habitation.
- Paramètres de bail du logement : identifiant fiscal, type d'habitat, régime juridique, période de construction, annexes, équipements, chauffage, eau chaude, accès TV/internet et destination.
- DPE du logement : classe, estimation basse/haute, année de référence, date d'expiration et dépôt du PDF directement dans MariaDB.
- Génération de bail en deux modes : **brouillon** (filigrane et liste des données manquantes) ou **final** (validation bloquante, contrôle PDF, version juridique et archivage horodaté avec hash).

## Installation (une seule fois)

Dans PowerShell, depuis ce dossier :

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Le fichier `.env` contient les paramètres MariaDB. Il est ignoré par Git afin de ne pas versionner le mot de passe. Les coordonnées de la SCI se renseignent ensuite dans l'entrée **Paramètres SCI** de l'application.

Le port du serveur local se règle avec `APP_PORT` dans `.env` (par défaut : `8501`).

## Déploiement Docker / Dockge

Le projet contient une pile prête pour Dockge : `compose.yaml`, `Dockerfile` et `.dockerignore`. Seule l'application est conteneurisée ; MariaDB reste le service externe déjà utilisé par l'application.

1. Copiez ou clonez ce dossier dans le répertoire de stacks de Dockge, par exemple `/opt/stacks/gestion-location/`. Le dossier doit contenir `compose.yaml`, `Dockerfile`, `app.py`, `metier/` et `requirements.txt` : Dockge construit toujours l'image depuis ce dossier de stack.
2. Dans ce dossier, créez `.env` à partir de `.env.example` et renseignez `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `APP_PORT`, `SERVER_IP` et `DATA_DIR`.
3. Copiez également le dossier `data/` existant dans ce même dossier de stack : il contient les documents, diagnostics et relevés déjà référencés par la base.
4. Dans Dockge, créez ou ouvrez la stack **gestion-location** et déployez le fichier `compose.yaml`.

Pour une base MariaDB installée sur le même serveur Docker, utilisez `DB_HOST=host.docker.internal`. Pour une base sur un NAS ou une autre machine, indiquez son adresse réseau. Définissez `SERVER_IP=192.168.1.250` pour publier l'application uniquement sur cette interface réseau, ou `SERVER_IP=0.0.0.0` pour toutes les interfaces. `DATA_DIR` ne sert qu'au stockage persistant : renseignez par exemple `DATA_DIR=/media/unshrouded/stockage_bonzoms/gestionnaire_location/data` si vous souhaitez l'isoler du dossier de stack. Les documents, diagnostics, relevés bancaires et sauvegardes de base y survivent aux reconstructions et mises à jour de l'image.

La stack utilise le réseau Docker fixe `172.30.10.0/24` et l'adresse applicative `172.30.10.10`, configurables avec `DOCKER_SUBNET` et `DOCKER_APP_IP` dans `.env`. Autorisez cette plage dans MariaDB, par exemple :

```sql
CREATE USER IF NOT EXISTS 'location_user'@'172.30.10.%' IDENTIFIED BY 'votre_mot_de_passe';
GRANT ALL PRIVILEGES ON location.* TO 'location_user'@'172.30.10.%';
FLUSH PRIVILEGES;
```

### Sauvegarde automatique de MariaDB

Le service `sauvegarde-bdd` crée un dump complet compressé au démarrage, puis toutes les 24 heures dans `DATA_DIR/sauvegardes_bdd/`. Les fichiers de plus de 30 jours sont supprimés ; la sauvegarde quotidienne du serveur protège ensuite ce dossier comme le reste de `DATA_DIR`.

Les réglages suivants sont facultatifs dans `.env` : `DB_BACKUP_INTERVAL_SECONDS=86400`, `DB_BACKUP_RETENTION_DAYS=30` et `DOCKER_BACKUP_IP=172.30.10.11`. Après le premier déploiement, vérifiez la création d'un fichier `location_YYYY-MM-DD_HH-MM-SS.sql.gz` dans le dossier de sauvegardes ou consultez les journaux avec `docker compose logs sauvegarde-bdd`.

### Mettre le code à jour depuis GitHub

Dockge gère les stacks Compose, mais ne clone pas directement un dépôt GitHub. Sur le serveur, clonez le dépôt dans un sous-dossier du répertoire de stacks Dockge, puis créez la stack à partir de son `compose.yaml` :

```bash
git clone https://github.com/Lafeeleonie/gestionnaire_location.git /opt/stacks/gestionnaire-location
cd /opt/stacks/gestionnaire-location
cp .env.example .env
```

Conservez `.env` et `data/` hors Git. Pour mettre l'application à jour depuis GitHub, exécutez sur le serveur, dans le dossier du projet :

```bash
git pull --ff-only
docker compose up -d --build --remove-orphans
```

La seconde commande reconstruit l'image avec le nouveau code, redémarre l'application et retire les anciens conteneurs éventuels. Elle ne supprime ni la base MariaDB externe ni le contenu du dossier `DATA_DIR`.

Dans Dockge, l'équivalent consiste à reconstruire puis redéployer la stack après le `git pull`.

Au premier démarrage, l'application crée les tables `biens`, `locataires`, `baux`, `paiements`, `echeances_locatives` et `parametres_sci` dans la base `location`, sans supprimer ni modifier d'autres tables. Les éventuelles tables de la première version, nommées en anglais, sont renommées automatiquement en conservant leurs données.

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

Lors de la clôture d'un bail, le dernier loyer hors charges est reporté automatiquement comme **loyer de base** du bien. Le bail suivant le propose par défaut et il reste ajustable avant sa création.

Le dépôt de garantie est prérempli à un mois de loyer hors charges lors de la création d'un bail, tout en restant modifiable.

La première échéance est calculée au prorata du mois de prise d'effet : `(loyer + charges) × jours d'occupation / jours du mois`. Vous pouvez désactiver ce calcul pour saisir une échéance manuelle.

Le module aide à préparer la démarche, mais ne remplace pas une vérification du bail et des règles particulières (convention Anah, loi de 1948, etc.). Les références officielles sont Service-Public pour les conditions de révision et l'Insee pour les valeurs d'IRL.

## Bail d'habitation

Le générateur choisit automatiquement la version juridique selon la date de signature : `bail_nu_2025` jusqu'au 30 septembre 2026, puis `bail_nu_2026`. Les annexes se gèrent par bail et la version finale est bloquée lorsque les données ou annexes obligatoires sont manquantes.

## Structure

- `app.py` : interface Streamlit uniquement.
- `metier/` : accès MariaDB, suivi mensuel, règles de rapprochement bancaire et quittances.
- `metier/revision_loyer.py` : calcul et contrôles métier des révisions IRL.
- `run_location.bat` : lance l'application depuis le bon dossier.
