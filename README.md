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
- Les fichiers téléversés (diagnostics, baux signés, états des lieux, attestations, pièces d'identité) sont stockés dans `data/documents/` ; seuls les PDF de baux archivés sont aussi en base. Ne partagez pas ce dossier ni un dump MariaDB.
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

- **Suivi général** (tableau de bord) : après le bien et le nom du locataire, le tableau affiche « Loyer et charges », « CAF prévue », « CAF perçue », « Versé par le locataire », « État du mois » puis « Solde actuel du bail ». « Versé par le locataire » additionne les règlements d'origine « Locataire » affectés au mois sélectionné. Le menu des colonnes permet d'afficher « Reçu » (CAF comprise), « À recevoir du locataire » et « À couvrir par la CAF ». La part CAF est plafonnée au montant restant sur l'échéance. Le solde actuel cumule toutes les écritures du bail, y compris les autres mois et le dépôt de garantie. Un solde négatif est à régulariser, un solde positif indique une avance ou un trop-perçu, et zéro signifie que le compte est soldé. Retrouvez le détail des écritures dans **Par appartement**.
- **Points d'attention** (tableau de bord) : révisions IRL possibles, impayés, CAF non reçue (à partir du 10 du mois), dépôts de garantie à restituer, fins de bail proches ou dépassées.
- **Écritures du compte** (tableau de bord) : enregistrer un règlement (y compris sur un bail terminé), ajouter une régularisation de charges, des frais ou un avoir, et corriger un règlement mal affecté (autre compte, autre mois) ou le supprimer. Une opération bancaire supprimée peut être réimportée ; pour une CAF répartie, toutes ses parts sont supprimées ensemble.
- **Échéances** : créées automatiquement une fois par jour. Elles distinguent loyer et charges ; le premier et le dernier mois sont au prorata. Les quittances reprennent les montants réellement appelés pour le mois (avant révision, prorata).
- **Fin de bail** : les loyers générés après la date de fin sont retirés et le dernier mois est calculé au prorata. La restitution du dépôt de garantie (montant rendu, frais de remise en état justifiés) solde le compte ; le délai légal est rappelé.
- **Modifier un bail** (Locations) : charges, mode de charges, jour de paiement, référence CAF et notes ; seules les échéances à venir changent.
- **Révisions** : voir ci-dessous.
- **Quittances** : toutes les quittances d'un mois peuvent être téléchargées en une archive ZIP.
- **Relevés** : deux opérations identiques (même date, montant et libellé) dans un relevé sont importées comme deux règlements distincts.
- **Connexion** : 5 essais de mot de passe par quart d'heure et par adresse IP.

Les sauvegardes automatiques couvrent la base MariaDB ; les documents, relevés et DPE déposés sont dans `DATA_DIR` : sauvegardez aussi ce dossier.

### Baux, documents et états des lieux

- **Documents du logement** (Appartements → *Documents du logement*) : déposez une seule fois le DPE, le constat plomb (CREP), les états électricité et gaz, l'état des risques (ERP), l'amiante, le bruit, la surface ou l'extrait du règlement de copropriété. La validité est calculée à partir de la date de réalisation : DPE 10 ans (DPE antérieurs au 1er juillet 2021 : fin 2022 ou fin 2024), CREP 6 ans s'il révèle du plomb, électricité et gaz 6 ans, ERP 6 mois. Le tableau indique les diagnostics attendus pour le logement (CREP si construit avant 1949, règlement si copropriété, gaz si le chauffage ou l'eau chaude est au gaz). La notice d'information et la grille de vétusté se déposent dans *Documents communs à tous les logements*. Les DPE déposés avec l'ancienne version sont repris automatiquement. Pour l'état des risques, le bouton *Générer l'état des risques sur Géorisques* ouvre le service officiel ERRIAL (errial.georisques.gouv.fr) et rappelle l'adresse du logement. Téléchargez le PDF obtenu, puis déposez-le ici. Le même bouton apparaît dans l'étape *2. Annexes* du bail lorsque ce document manque ou a plus de 6 mois. Il est obligatoire si le logement se trouve dans une zone à risque réglementée : plan de prévention des risques, sismicité 2 à 5, radon niveau 3, recul du trait de côte ou débroussaillement obligatoire.
- **Équipements du logement** (Appartements → *Modifier* → *Équipements détaillés et permis de louer*) : cochez les équipements de la cuisine et des sanitaires, complétez-les si besoin (*Précisions*), décrivez les parties communes et indiquez si la commune impose une déclaration ou une autorisation préalable de mise en location (« permis de louer »). Ces informations sont reprises dans la rubrique II du bail ; sans elles, la version à signer est bloquée. Le chauffage et l'eau chaude se renseignent dans le formulaire du bien.
- **Règlement intérieur de l'immeuble** (Appartements → *Documents du logement* → *Générer le règlement intérieur de l'immeuble*) : tranquillité, animaux, parties communes, déchets, sécurité incendie, nuisibles et signalement des désordres, sans amende ni pénalité (clauses interdites). Le PDF est enregistré pour le logement choisi et, par défaut, pour les autres logements de la même rue et de la même ville. Il est ensuite annexé aux baux suivants et se signe avec eux.
- **Corriger un document déposé** : dans la liste *Documents enregistrés*, le bouton *Modifier* permet de changer le logement, le type, la date de réalisation, la date d'expiration et les notes. Laissez la date d'expiration vide pour qu'elle soit recalculée. Changer de logement ou de type déplace aussi le fichier vers le bon dossier ; les annexes des baux suivent automatiquement. *Supprimer* efface le document et son fichier.
- **Contrat et documents** (Locations), par bail :
  1. *Clauses du contrat* :
     - date et lieu de signature (par défaut, la ville du logement), mode et terme de paiement ;
     - autres preneurs et *Lien entre les preneurs* (locataire seul, époux, partenaires de PACS, concubins ou colocataires), qui adapte la clause de solidarité ;
     - garantie (caution ou Visale), *Situation du locataire* et *Assurance loyers impayés souscrite* : une SCI non familiale ne peut exiger une caution personne physique que d'un étudiant non boursier, et aucune caution n'est possible avec une assurance loyers impayés, sauf pour un étudiant ou un apprenti ;
     - travaux depuis le dernier bail : décrivez-les (nature et montant) ou cochez *Aucuns travaux* pour la mention « Néant » ;
     - précédent locataire : l'application reprend de l'historique le dernier loyer, la date du dernier versement et de la dernière révision. Ne saisissez ces champs que pour les corriger. Sans bail antérieur enregistré, indiquez le dernier loyer ou cochez *Je confirme que le logement n'a pas été loué dans les 18 mois* : rien n'est affirmé à votre place ;
     - date de révision et IRL de référence (le dernier IRL publié à la date de signature est proposé), zone tendue, servitude de résidence principale, conditions particulières.
  2. *Annexes* : statut de chaque annexe à la date de signature, d'après les documents du logement et du bail. La colonne *Nature* distingue les pièces à annexer, celles remises lors de la remise des clés (état des lieux d'entrée, attestation d'assurance) et celles à tenir à disposition (dossier amiante des parties privatives). Réglage manuel possible : « Non applicable » ou « Remise sur papier ».
  3. *Bail à imprimer* : brouillon ou final. Le contrat suit les rubriques I à XI du contrat type et s'adapte au bailleur : personne physique, SCI familiale (bail de 3 ans, reprise possible pour un associé) ou personne morale (bail de 6 ans, sans congé pour reprise). Il contient notamment :
     - la clause résolutoire (six semaines après un commandement de payer pour un bail signé depuis le 29 juillet 2023, deux mois avant) ;
     - la révision IRL non cumulative, le loyer du précédent locataire et un tableau de la première échéance au prorata (période, nombre de jours, date d'exigibilité, total à l'entrée) ;
     - les charges récupérables (dont la taxe d'enlèvement des ordures ménagères hors frais de gestion), le dépôt de garantie, la vétusté et la provision de 20 % en immeuble collectif ;
     - l'hygiène, les nuisibles, les animaux, le signalement des désordres, la visite d'entretien uniquement avec l'accord du locataire et l'assurance pour le compte du locataire.

     Les contrôles sont classés en trois niveaux. *Bloquant pour la version à signer* : information manquante (équipements, travaux, nature de la SCI, précédent locataire…), annexe obligatoire absente ou expirée, ou règle légale non respectée. Tant qu'un point bloquant subsiste, seul le brouillon est produit, marqué « BROUILLON — NE PAS SIGNER » sur chaque page, avec la liste des pièces à régulariser et des repères « [à compléter] ». *À vérifier* signale les points à contrôler sans bloquer, par exemple un IRL qui n'est pas le dernier publié. *Informations* rappelle notamment les pièces à remettre avec les clés.

     Les paraphes figurent sur chaque page. Le bouton *Bail + annexes en un seul PDF* assemble le bail et les annexes déposées (PDF ou images). *Archiver cette version* conserve en base le PDF final et son empreinte. *Versions archivées* permet de retélécharger chaque version telle qu'elle a été générée, sans jamais la recalculer.
  4. *État des lieux* : entrée ou sortie, rempli dans l'application. Adaptez la liste des pièces, puis ouvrez chaque pièce : cotez chaque élément (Mauvais, Moyen, Bon, Très bon) et décrivez les défauts. Vous pouvez ajouter ou retirer des éléments et saisir un commentaire global sur la pièce. Renseignez les clés remises, les observations générales et, si besoin, le mandataire et la grille de vétusté. *Enregistrer la saisie* conserve l'état des lieux pour le reprendre plus tard (une saisie par bail pour l'entrée, une pour la sortie). L'état des lieux de sortie reprend les pièces et les éléments de l'entrée enregistrée, avec une colonne *À l'entrée* pour comparer. Les compteurs sont facultatifs : videz *Compteurs à relever* pour retirer leur tableau du document. Le PDF téléchargé est imprimé déjà rempli ; un élément non coté reste à cocher à la main. Les photos (JPEG ou PNG, avec la pièce, l'élément et la date de prise de vue) sont intégrées au PDF sans être conservées. Signez l'état des lieux ensemble, remettez un exemplaire à chaque partie, puis déposez le scan dans l'étape 5.
  5. *Documents signés* : bail signé, états des lieux signés, attestation d'assurance (valable 1 an par défaut, rappel sur le tableau de bord), acte de cautionnement, avenant…
- **Révisions de loyer** : l'onglet *À faire* indique le délai de demande et les deux IRL du trimestre prévu au bail, espacés d'un an et publiés à la date annuelle de révision. L'import INSEE actualise les valeurs et dates connues. Dans *Préparer une révision*, vérifiez la clause et la date du dernier renouvellement ou de la reconduction, puis renseignez la date d'effet de la demande. Le bailleur peut préparer et télécharger le courrier dans *Historique et courriers*. Confirmez la date réelle de la demande avant *Appliquer au bail*. Si la date change, abandonnez le projet et préparez un nouveau courrier. Le contrôle de la règle F/G et le calcul sont revérifiés côté serveur. Le loyer est mis à jour en conservant l'IRL contractuel. Les échéances déjà appelées sont recalculées à partir du premier mois plein à loyer révisé. Le prorata du mois de prise d'effet reste à traiter séparément si nécessaire.

L'[audit du bail d’habitation vide](docs/audit-bail-habitation.md) détaille les écarts du brouillon et les contrôles à faire avant signature.

Sources juridiques, vérifiées le 12/12/2026 :
- loi n° 89-462 du 6 juillet 1989 (articles 3, 3-2, 4, 6, 7, 8-1, 10, 13, 15, 17-1, 22, 22-1 et 24) et code civil, article 1751 (cotitularité du bail des époux et des partenaires de PACS) ;
- décret n° 2015-587 du 29 mai 2015 (contrat type), modifié par le décret n° 2026-596 du 6 juillet 2026 pour les baux signés à partir du 1er octobre 2026 ;
- décret n° 2016-382 du 30 mars 2016 (état des lieux) ;
- décrets n° 87-712 et 87-713 du 26 août 1987 (réparations locatives, charges) ;
- décret n° 2002-120 du 30 janvier 2002 (décence) ;
- loi n° 2023-668 du 27 juillet 2023 (clause résolutoire, délai de six semaines pour les baux conclus à partir du 29 juillet 2023 ; avis de la Cour de cassation du 13 juin 2024, n° 24-70.002) ;
- Service-Public.fr, consulté le 12/12/2026 : F920 (loyer du précédent locataire et travaux, mis à jour le 01/10/2026), F31269 (dépôt de garantie, 09/06/2026), F22730 (taxe d'enlèvement des ordures ménagères), F1686 (clauses interdites) et F2693 (animaux) ;
- code de l'environnement, articles L125-5 et R125-23 à R125-27 (état des risques), d'après Service-Public.fr F12239 (vérifiée le 28/09/2026) ;
- IRL : séries INSEE 001515333 (Métropole), 010760507 (Corse) et 010760509 (Outre-mer).

Faites relire le modèle par un professionnel en cas de situation particulière : colocation, meublé, logement conventionné, zone d'encadrement des loyers.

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

The **Suivi général** dashboard shows the property and tenant name first, followed by rent and charges, expected CAF, received CAF, the amount paid by the tenant, the month's status and the current lease balance. The tenant amount sums payments recorded as coming from the tenant and allocated to the selected month. Use the column visibility menu to display total payments and the amounts still to collect from the tenant and CAF. The current balance includes all entries for the lease, including its deposit and other months. A negative balance needs settlement and a positive balance is a credit or overpayment. **Par appartement** shows the underlying entries.

The dashboard lists reminders (rent reviews due, arrears, missing CAF, deposits to return, lease endings) and lets you record payments, add charge adjustments, fees or credits, and fix or delete a mismatched payment. Monthly dues are generated once a day, split between rent and charges, with first and last months prorated. Ending a lease removes dues generated after the end date; returning the deposit settles the account. Receipts use the amounts actually due for the month and can be downloaded as a monthly ZIP. Login is limited to 5 attempts per 15 minutes per IP address. Back up `DATA_DIR` as well as the database.

### Leases, documents, and inventories

- **Property equipment** (*Appartements → Modifier*): kitchen and bathroom equipment, common areas, and rental permit (*permis de louer*). They appear in section II of the lease and are required for the version to sign.
- **Building rules** (*Documents du logement → Générer le règlement intérieur de l'immeuble*): generates the house rules (no fines or penalties) and saves them for this property and, by default, for the other properties at the same street and town. They are then attached to the next leases.
- **Property documents** (*Appartements → Documents du logement*): upload the DPE and other diagnostics once per property. Their validity is computed from the survey date. The list shows which diagnostics the property needs. The tenant information notice and wear grid are uploaded once for all properties. DPE files from earlier versions are migrated automatically. For the risk statement (*État des risques*), the *Générer l'état des risques sur Géorisques* button opens the official ERRIAL service (errial.georisques.gouv.fr) and shows the property address. Download the PDF it produces and upload it here. The same button appears in step *2. Annexes* of a lease when the statement is missing or older than 6 months. It is required when the property lies in a regulated risk zone.
- **Fixing an uploaded document**: in *Documents enregistrés*, the *Modifier* button changes the property, type, survey date, expiry date and notes. Leave the expiry date empty to recompute it. Changing the property or type also moves the file; lease annexes follow automatically. *Supprimer* deletes the document and its file.
- **Contract and documents** (*Locations → Contrat et documents*), per lease:
  1. lease clauses: signature date and place (defaults to the property's town), co-tenants and their relationship (spouses, PACS partners, cohabitants or flatmates), tenant status and rent-guarantee insurance (they limit which guarantor may be required), payment method, guarantee, works since the last lease (or an explicit "Néant"), previous tenant's rent (taken from the lease history, or confirmed by you when the property was empty for 18 months), IRL reference, special conditions;
  2. annex status, with a *Nature* column: to attach, to hand over with the keys, or to keep available;
  3. printable lease following the official template (sections I–XI), adapted to the landlord (individual, family SCI, or company), with the termination clause, non-cumulative IRL review, a first-payment table (pro rata, due date, total at move-in), deposit rules, hygiene, pests, pets, insurance on the tenant's behalf, and initials on every page, plus a single PDF bundling the uploaded annexes. Checks have three levels: *Bloquant* (missing data, missing mandatory annex or legal error: only a draft watermarked "BROUILLON — NE PAS SIGNER" is produced), *À vérifier* (warnings) and *Informations*. Archived versions can be downloaded again exactly as generated;
  4. entry or exit inventory filled in on screen: grade each item of each room (Mauvais to Très bon) with a comment, save it to resume later (the exit inventory starts from the saved entry one, with an *À l'entrée* column), meters optional, optional dated photos; the PDF is printed already filled in;
  5. signed documents (signed lease, inventories, yearly insurance certificate with reminder, guarantee deed).
- **Rent reviews**: *À faire* lists the review date, deadline and published indices for the same quarter one year apart. INSEE imports refresh the values and publication dates. Download the letter after saving the review and confirm the actual effective date before applying it. The original lease index is preserved. Already generated dues are recalculated from the first full month at the new rent. Handle any partial-month adjustment separately.

### Security, backup, and updates

- Never commit or share `.env`, `data/`, exports, or database dumps. Check `git status --ignored` before publishing.
- Keep the app private: localhost/LAN only, or VPN/reverse proxy with HTTPS and additional authentication. The built-in password is deliberately simple and does not provide user roles.
- Restrict and encrypt `data/` and backups. Test restores on a separate database.
- To update Docker: `git pull --ff-only && docker compose up -d --build --remove-orphans`.
- To run automated checks: `.venv/Scripts/python -m unittest discover -s tests -v` (use `.venv/bin/python` on macOS/Linux).

If MariaDB connection fails, check `DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, firewall rules, and database grants. Do not send the contents of `.env` to support channels.
