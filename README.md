# Gestion Location / Rental Manager

Application Streamlit personnelle pour gérer des biens locatifs, baux, règlements, CAF, relevés bancaires, quittances et révisions de loyer. Elle stocke des données très sensibles (coordonnées, CNI, relevés bancaires et documents). Elle est conçue pour un propriétaire ou une SCI, sur un poste ou un réseau privé ; ce n'est pas un service public multi-utilisateur.

> **Sécurité.** Ne publiez jamais `.env`, `data/`, les exports ou les sauvegardes. Le dépôt n'en contient pas et les ignore avec Git. Le mot de passe `APP_PASSWORD` est obligatoire pour ouvrir l'interface.

## Français

### Pré-requis

- Git.
- Soit Python 3.13 (ou une version compatible avec les dépendances), soit Docker Compose.
- Une instance MariaDB accessible depuis la machine ou le conteneur. Créez une **base dédiée**, par exemple `location` : l'application crée et fait évoluer ses propres tables au démarrage.

### Installation locale (Windows, macOS ou Linux)

```powershell
git clone https://github.com/Lafeeleonie/gestionnaire_location.git
cd gestionnaire_location
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Sous macOS ou Linux, remplacez les deux dernières commandes Python par `python3 -m venv .venv` puis `.venv/bin/python -m pip install -r requirements.txt`, et `Copy-Item` par `cp`.

Éditez ensuite `.env`. Remplacez impérativement les deux mots de passe d'exemple par des valeurs longues, uniques et différentes. Pour MariaDB installé sur la même machine, utilisez `DB_HOST=127.0.0.1`. Exemple minimal :

```dotenv
DB_HOST=127.0.0.1
DB_PORT=3306
DB_NAME=location
DB_USER=location_user
DB_PASSWORD=un-mot-de-passe-mariadb-fort-et-unique
APP_PASSWORD=un-mot-de-passe-application-long-et-unique
APP_SESSION_SECRET=une-cle-de-session-longue-et-unique
APP_PORT=8501
```

Créez au préalable un utilisateur MariaDB limité à cette seule base. Depuis un compte administrateur MariaDB :

```sql
CREATE DATABASE location CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'location_user'@'localhost' IDENTIFIED BY 'un-mot-de-passe-mariadb-fort-et-unique';
GRANT ALL PRIVILEGES ON location.* TO 'location_user'@'localhost';
FLUSH PRIVILEGES;
```

Adaptez l'hôte de l'utilisateur (`localhost`, une IP précise ou le sous-réseau Docker) à votre installation. La base doit rester dédiée : l'application crée et migre ses propres tables.

Lancez l'application avec `run_location.bat` sous Windows, ou :

```powershell
.\.venv\Scripts\python.exe -m streamlit run asgi_app.py --server.port 8501
```

Ouvrez `http://localhost:8501`, puis saisissez `APP_PASSWORD`. Au premier démarrage, les tables et les indices IRL initiaux sont créés. Les coordonnées de la SCI se renseignent dans **Paramètres SCI**.

### Déploiement Docker / Dockge

Le conteneur contient seulement l'application. MariaDB reste un service séparé. Copiez le dépôt sur le serveur, puis :

```bash
git clone https://github.com/Lafeeleonie/gestionnaire_location.git /opt/stacks/gestionnaire-location
cd /opt/stacks/gestionnaire-location
cp .env.example .env
# éditez .env avec les paramètres MariaDB et APP_PASSWORD
docker compose up -d --build
```

Pour une base MariaDB sur l'hôte Docker, utilisez `DB_HOST=host.docker.internal`. Le fichier `compose.yaml` fournit cette résolution. Pour une base distante, utilisez son nom DNS ou son adresse IP et autorisez le sous-réseau Docker configuré (`DOCKER_SUBNET`, par défaut `172.30.10.0/24`) dans MariaDB. Exemple :

```sql
CREATE USER 'location_user'@'172.30.10.%' IDENTIFIED BY 'un-mot-de-passe-mariadb-fort-et-unique';
GRANT ALL PRIVILEGES ON location.* TO 'location_user'@'172.30.10.%';
FLUSH PRIVILEGES;
```

`DATA_DIR=./data` conserve localement les documents, relevés et sauvegardes à côté de la pile. Pour un emplacement distinct, indiquez un chemin absolu accessible en écriture par Docker. Dans Dockge, ouvrez ce dossier comme stack, vérifiez `.env`, puis construisez et déployez `compose.yaml`.

La pile crée un dump MariaDB compressé au démarrage puis toutes les 24 h dans `DATA_DIR/sauvegardes_bdd/`. Les variables `DB_BACKUP_INTERVAL_SECONDS` et `DB_BACKUP_RETENTION_DAYS` sont optionnelles. Vérifiez régulièrement une restauration sur une base de test : une sauvegarde non testée n'est pas une garantie.

### Utilisation et sécurité

- Conservez le port sur `127.0.0.1` ou une IP LAN choisie. Ne publiez pas l'application directement sur Internet.
- Pour un accès distant, privilégiez un VPN ou un reverse proxy avec HTTPS et une authentification supplémentaire. Le mot de passe intégré est une protection minimale, pas une gestion complète d'utilisateurs ou de rôles.
- L'option « Se souvenir de moi » crée un cookie de session signé, `HttpOnly`, valable 30 jours. Définissez une `APP_SESSION_SECRET` longue et unique ; activez `APP_COOKIE_SECURE=true` dès que le reverse proxy utilise HTTPS.
- Limitez les droits du dossier `data/` au compte qui exécute l'application/Docker ; chiffrez le disque et les sauvegardes si elles quittent le poste.
- Les fichiers téléversés sont stockés dans `data/`, les DPE sont aussi stockés en base. Ne partagez pas ce dossier ni un dump MariaDB.
- `APP_DEBUG` reste désactivé par défaut : ne le passez à `true` que temporairement pendant un diagnostic local.
- Avant chaque publication : `git status --ignored` et vérifiez qu'aucun fichier personnel, `.env`, export ou sauvegarde n'est listé comme fichier à ajouter.

### Gestion de la CAF

L'aide au logement versée au bailleur (tiers payant) se gère **par bail**, avec un historique :

- **Montants prévus** (page CAF) : chaque montant s'applique à partir de son mois d'effet, jusqu'au montant suivant. Saisissez 0 € pour une fin de droits. Le montant initial peut être saisi à la création du bail.
- **Mois couvert** : la CAF d'un mois est versée début du mois suivant. À l'import d'un relevé, un virement CAF est donc affecté par défaut au mois précédent.
- **Virement groupé** : il est réparti selon les montants prévus du mois couvert (répartition exacte si le total correspond, sinon au prorata avec un avertissement).
- **Ventilation du mois** : contrôle et correction bail par bail. Corriger la répartition d'un virement groupé modifie directement ses parts (chaque virement garde son montant bancaire exact) : une seule écriture par locataire et par virement. Un « Ajustement CAF » n'est créé que pour un écart réel avec la banque, au plus un par bail et par mois. Les montants prévus ne changent que si vous le demandez, et uniquement à partir du mois corrigé.
- **Fin de bail** : si la CAF ne verse pas le mois de départ, laissez décochée la case correspondante : la CAF prévue passe à 0 € dès ce mois.
- **Suivi annuel** : CAF versée par mois, avec en rouge les mois échus où elle est inférieure au prévu ; export CSV.
- Le tableau de bord distingue « CAF en attente » (part du locataire réglée, aide pas encore reçue) et les quittances indiquent la part CAF et la part du locataire.

Au premier démarrage de cette version, les montants CAF des fiches locataires sont repris une fois dans l'historique de chaque bail, à partir de son mois de début. L'ancienne colonne est conservée en base mais n'est plus utilisée.

### Comptes locatifs, fins de bail et rappels

- **Suivi général** (tableau de bord) : pour le mois choisi, « Loyer et charges » indique le total appelé et « Reçu » les règlements affectés à ce mois, CAF comprise. Le montant encore à encaisser est ventilé entre « À recevoir du locataire » et « À couvrir par la CAF ». La part CAF est plafonnée au montant restant sur l'échéance. Le « Solde actuel du bail » cumule toutes les écritures du bail, y compris les autres mois et le dépôt de garantie. Un solde négatif est à régulariser, un solde positif indique une avance ou un trop-perçu, et zéro signifie que le compte est soldé. Retrouvez le détail des écritures dans **Par appartement**.
- **Points d'attention** (tableau de bord) : révisions IRL possibles, impayés, CAF non reçue (à partir du 10 du mois), dépôts de garantie à restituer, fins de bail proches ou dépassées.
- **Écritures du compte** (tableau de bord) : enregistrer un règlement (y compris sur un bail terminé), ajouter une régularisation de charges, des frais ou un avoir, et corriger un règlement mal affecté (autre compte, autre mois) ou le supprimer. Une opération bancaire supprimée peut être réimportée ; pour une CAF répartie, toutes ses parts sont supprimées ensemble.
- **Échéances** : créées automatiquement une fois par jour. Elles distinguent loyer et charges ; le premier et le dernier mois sont au prorata. Les quittances reprennent les montants réellement appelés pour le mois (avant révision, prorata).
- **Fin de bail** : les loyers générés après la date de fin sont retirés et le dernier mois est calculé au prorata. La restitution du dépôt de garantie (montant rendu, frais de remise en état justifiés) solde le compte ; le délai légal est rappelé.
- **Modifier un bail** (Locations) : charges, mode de charges, jour de paiement, référence CAF et notes ; seules les échéances à venir changent.
- **Révisions** : la date proposée est l'anniversaire le plus récent de la date prévue au bail, les IRL proposés sont celui du bail et le même trimestre un an plus tard. Une révision ne s'applique qu'à partir de sa date d'effet et met à jour l'IRL de référence du bail.
- **Quittances** : toutes les quittances d'un mois peuvent être téléchargées en une archive ZIP.
- **Relevés** : deux opérations identiques (même date, montant et libellé) dans un relevé sont importées comme deux règlements distincts.
- **Connexion** : 5 essais de mot de passe par quart d'heure et par adresse IP.

Les sauvegardes automatiques couvrent la base MariaDB ; les documents, relevés et DPE déposés sont dans `DATA_DIR` : sauvegardez aussi ce dossier.

### Mise à jour et vérifications

```bash
git pull --ff-only
docker compose up -d --build --remove-orphans
docker compose logs -f gestion-location
```

Pour une installation Python, récupérez le code puis réinstallez les dépendances : `git pull --ff-only` et `.venv/Scripts/python -m pip install -r requirements.txt` (adaptez le chemin sous macOS/Linux). Lancez les tests avec :

```bash
.venv/Scripts/python -m unittest discover -s tests -v
```

En cas d'échec de connexion, vérifiez les quatre variables `DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, puis le pare-feu et les privilèges MariaDB. Ne copiez pas le contenu de `.env` dans une demande d'assistance.

## English

### Requirements

- Git.
- Either Python 3.13 (or a dependency-compatible version) or Docker Compose.
- A reachable MariaDB instance. Create a **dedicated database**, for example `location`; the app creates and evolves only its own tables at startup.

### Local setup (Windows, macOS, or Linux)

```powershell
git clone https://github.com/Lafeeleonie/gestionnaire_location.git
cd gestionnaire_location
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

On macOS/Linux, use `python3 -m venv .venv`, `.venv/bin/python -m pip install -r requirements.txt`, and `cp .env.example .env` instead. Edit `.env` and replace both example passwords with long, unique, different values. For a local MariaDB server, set `DB_HOST=127.0.0.1`.

Create the database account first from a MariaDB administrator account:

```sql
CREATE DATABASE location CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'location_user'@'localhost' IDENTIFIED BY 'a-strong-unique-mariadb-password';
GRANT ALL PRIVILEGES ON location.* TO 'location_user'@'localhost';
FLUSH PRIVILEGES;
```

Start the app with `run_location.bat` on Windows or:

```powershell
.\.venv\Scripts\python.exe -m streamlit run asgi_app.py --server.port 8501
```

Visit `http://localhost:8501` and enter `APP_PASSWORD`. Configure the landlord details in **Paramètres SCI** after the first start.

### Docker / Dockge deployment

```bash
git clone https://github.com/Lafeeleonie/gestionnaire_location.git /opt/stacks/gestionnaire-location
cd /opt/stacks/gestionnaire-location
cp .env.example .env
# edit .env: MariaDB settings and APP_PASSWORD are mandatory
docker compose up -d --build
```

Use `DB_HOST=host.docker.internal` for MariaDB running on the Docker host, or the remote database DNS name/IP otherwise. Grant access only to the required host or Docker subnet. `DATA_DIR=./data` persists documents, bank statements, and database backups; choose a protected writable absolute host path if you move it. Dockge can deploy the same `compose.yaml` from this folder. Set a long, unique `APP_SESSION_SECRET`; the optional “Remember me” session lasts 30 days and uses an `HttpOnly` signed cookie. Set `APP_COOKIE_SECURE=true` when serving the app over HTTPS.

### CAF (housing benefit) handling

Housing benefit paid directly to the landlord is tracked **per lease** with an effective-month history (CAF page → *Montants prévus*). Benefit for a month is paid early the following month, so bank imports assign CAF transfers to the previous month by default. Grouped transfers are split using the planned amounts of the covered month. The *Suivi annuel* tab flags months where less than planned was received. On first start, existing per-tenant amounts are copied once into each lease's history.

### Accounts, lease endings, and reminders

The **Suivi général** dashboard shows the selected month's rent and charges, payments including CAF, and how much is still expected from the tenant and from CAF. **Solde actuel du bail** is the current balance of all entries for the lease, including its deposit and other months. A negative balance needs settlement and a positive balance is a credit or overpayment. **Par appartement** shows the underlying entries.

The dashboard lists reminders (rent reviews due, arrears, missing CAF, deposits to return, lease endings) and lets you record payments, add charge adjustments, fees or credits, and fix or delete a mismatched payment. Monthly dues are generated once a day, split between rent and charges, with first and last months prorated. Ending a lease removes dues generated after the end date; returning the deposit settles the account. Rent reviews default to the latest anniversary, apply only from their effective date, and update the lease's IRL reference. Receipts use the amounts actually due for the month and can be downloaded as a monthly ZIP. Login is limited to 5 attempts per 15 minutes per IP address. Back up `DATA_DIR` as well as the database.

### Security, backup, and updates

- Never commit or share `.env`, `data/`, exports, or database dumps. Check `git status --ignored` before publishing.
- Keep the app private: localhost/LAN only, or VPN/reverse proxy with HTTPS and additional authentication. The built-in password is deliberately simple and does not provide user roles.
- Restrict and encrypt `data/` and backups. Test restores on a separate database.
- To update Docker: `git pull --ff-only && docker compose up -d --build --remove-orphans`.
- To run automated checks: `.venv/Scripts/python -m unittest discover -s tests -v` (use `.venv/bin/python` on macOS/Linux).

If MariaDB connection fails, check `DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, firewall rules, and database grants. Do not send the contents of `.env` to support channels.
