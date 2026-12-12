# Contexte du gestionnaire locatif

## Architecture

- Application privée Streamlit pour un bailleur ou une SCI. `asgi_app.py` sert l’application et les routes de session. `app.py` réunit les écrans. Les règles métier, les accès à MariaDB et les migrations de démarrage se trouvent dans `metier/`.
- Les documents sont gérés dans `metier/documents.py` (stockage sous `DATA_DIR/documents/`, lecture limitée aux dossiers de données, assemblage PDF) et `metier/database.py`. Trois niveaux sont distingués :
  - logement : table `documents_bien`, avec `bien_id` NULL pour les documents communs comme la notice d’information ;
  - bail : table `documents_locatifs`, avec expiration et notes ;
  - locataire : table `documents_locataire`.

  Les règles de validité et d’annexes sont dans `metier/diagnostics.py`. L’ancienne table `diagnostics_logement` n’est plus lue : ses DPE ont été repris une fois (migration `dpe_vers_documents_bien`). Les PDF de baux finaux archivés restent en base (`archives_baux`).
- Le [README](README.md) documente l’installation, l’utilisation et les sauvegardes. Les essais utilisent une configuration de test et des données fictives.

## Tableau de bord

- **Suivi général** affiche le bien et le nom du locataire, puis le loyer et les charges, la CAF prévue et perçue, les règlements du locataire affectés au mois choisi et l'état du mois. La dernière colonne affiche le solde actuel du bail, fondé sur toutes ses écritures. Le menu des colonnes donne accès au total reçu et au reste ventilé entre locataire et CAF. Les écritures détaillées restent accessibles dans **Par appartement**.

## Baux, documents et IRL

- **Baux** — `metier/bail.py` génère un contrat complet selon les rubriques I à XI du contrat type. La version juridique dépend de la date de signature : `bail_nu_2015`, `bail_nu_2025`, puis `bail_nu_2026` à partir du 1er octobre 2026 (décret n° 2026-596). La nature du bailleur (`landlord_kind` : personne physique, SCI familiale, personne morale) règle la durée, la reprise et la caution. `validate_lease` classe les contrôles en trois niveaux : bloquant pour la version finale (`blocking` : erreurs et informations manquantes, dont les annexes « à annexer » requises), avertissements et informations. Le brouillon reste toujours disponible avec le filigrane « BROUILLON — NE PAS SIGNER ». Rien n’est inventé : une donnée absente reste « [à compléter] » dans le brouillon et bloque la version finale. Les clauses propres à chaque bail sont dans les colonnes de `baux` (`lieu_signature`, `autres_preneurs`, `garantie_type`, `loyer_precedent`, `relation_preneurs`, `statut_locataire`, `assurance_loyers_impayes`, `logement_vacant_18_mois`, `date_revision_precedent`…). Les équipements détaillés sont dans `biens` (`equipements_cuisine`, `equipements_sanitaires`, `parties_communes`, `permis_de_louer`). Le précédent locataire est lu dans l’historique par `situation_precedent_locataire`, et `contexte_du_bail` (app.py) le transmet au générateur. Les versions finales archivées (`archives_baux`) ne sont jamais régénérées. `metier/reglement_interieur.py` produit le règlement intérieur de l’immeuble, enregistré comme document du logement. L’onglet `Locations → Contrat et documents` réunit les clauses, les annexes, l’édition du bail, l’état des lieux et les documents signés.
- **État des lieux** — `metier/etat_des_lieux.py` produit un formulaire imprimable d’entrée ou de sortie (décret n° 2016-382). Les pièces sont proposées d’après le logement et restent modifiables. Chaque élément porte une cotation (`ETATS`) et un commentaire (`ElementEtat`) ; un élément non coté reste à cocher à la main. La saisie est enregistrée dans la table `etats_des_lieux` (une ligne par bail et par type, contenu JSON : `piece_vers_dict` / `piece_depuis_dict`) ; la sortie reprend les pièces de l’entrée enregistrée. Les photos ne sont pas conservées. Le tableau des compteurs est omis si aucun compteur n’est retenu. Le document signé est déposé ensuite comme pièce du bail.
- **IRL** — `metier/revision_loyer.py` (`periodes_pour_revision`, `situation_revision`) compare l’indice du trimestre du bail publié à la date de révision à celui de l’année précédente. `metier/irl_insee.py` interroge l’API SDMX publique de l’INSEE pour les séries Métropole, Corse et Outre-mer. Le courrier de révision (`metier/quittances.py`) se télécharge dès l’enregistrement. L’application au bail recalcule les loyers déjà appelés à partir du mois qui suit la date d’effet, ou du mois même si l’effet tombe le 1er.
- **Rappels** — `metier/alertes.py` signale les attestations d’assurance manquantes ou expirées et les diagnostics expirés.

## Dernière mise à jour

- 12 décembre 2026 (Claude) — État des lieux éditable : cotation et commentaire par élément, éléments modifiables par pièce, saisie enregistrée et reprise (table `etats_des_lieux`, migration rejouable), sortie préremplie depuis l’entrée avec la cotation d’entrée en regard, compteurs facultatifs, PDF imprimé rempli. Vérifications : 112 tests `unittest` (dont `tests/test_etat_des_lieux_saisie.py`), `initialise_database` deux fois sur MariaDB de test, AppTest de l’étape « 4. État des lieux » (saisie vierge, enregistrement, reprise, sortie préremplie), rendu PDF relu en image. Point ouvert : AppTest ne simule pas la saisie dans les tableaux ; les cotations ont été injectées en base pour vérifier la reprise.

- 12 décembre 2026 (Codex) — [Audit du bail nu](docs/audit-bail-habitation.md) à partir du brouillon fourni et des textes officiels. Contrôle serveur des révisions IRL d’après les dates de publication, la date de demande, le trimestre contractuel et le gel F/G. Référence contractuelle conservée et dates d’amorçage JO des trois zones harmonisées. L’état des lieux accepte les notes par pièce, le mandataire, la grille convenue et les photos datées. Vérifications : 106 tests unitaires, AppTest IRL et état des lieux, SQL sur base fictive et brouillon de démonstration vérifié localement. Le prorata du mois où une révision prend effet en cours de mois reste manuel.

- 12 décembre 2026 (Claude) — Consolidation juridique du générateur de baux nus, à partir de l’audit d’un brouillon réel :
  - corrigé : adresse répétée, équipements de cuisine et sanitaires absents, affirmation de non-location sur 18 mois sans vérification, travaux « néant » par défaut, annexes reconnues comme remises alors qu’elles manquaient ;
  - ajouté : nature du bailleur (personne physique, SCI familiale ou personne morale), solidarité selon le lien entre preneurs, contrôles de caution (article 22-1), première échéance au prorata avec date d’exigibilité et total d’entrée, provision de 20 % en immeuble collectif, délai de la clause résolutoire selon la date de signature, hygiène, nuisibles, animaux, signalement et visite d’entretien avec accord, règlement intérieur, nature des annexes, trois niveaux de contrôle, versions archivées ;
  - lieu de signature : ville du logement par défaut ;
  - migrations rejouables : 5 colonnes dans `baux`, 4 dans `biens`, et alignement des dates de publication des IRL métropolitains amorcés sur les dates du Journal officiel (tableau ANIL), sans toucher aux dates importées de l’INSEE ;
  - vérifications : 101 tests `unittest` (dont `tests/test_bail_juridique.py`), `initialise_database` lancée deux fois sur une base vide et sur une base existante, AppTest de « Paramètres SCI », du formulaire des équipements, de la génération du règlement intérieur, des étapes 1 à 3 du contrat et des 9 pages, et rendu des PDF relu en image ;
  - points ouverts : les règles IRL et l’état des lieux sont traités par Codex. Trois points sont à faire valider par un juriste, car leur texte n’a pas pu être relu sur Légifrance : délai d’un mois de la clause résolutoire pour défaut d’assurance (article 24), forfait de charges limité à la colocation (article 8-1), logement « exempt de toute infestation » (article 6). Le navigateur n’a pas été lancé, conformément à `instruction.txt`.

- 12 décembre 2026 (Codex) — Le nom du locataire revient en tête du suivi général et « Versé par le locataire » affiche ses règlements affectés au mois sélectionné, après la CAF perçue. README français et anglais actualisé. Les 66 tests unitaires passent. La requête et l’affichage ont été vérifiés avec des données fictives comprenant des versements de différentes origines et de différents mois.

- 12 décembre 2026 (Claude) — Documents du logement : bouton « Modifier » pour changer le logement, le type, les dates et les notes d'un document déposé. Le fichier est déplacé avec `deplacer_document_bien`, sans jamais écraser un fichier existant. Aucune migration. Vérifications : 66 tests `unittest`, parcours AppTest de déplacement sur MariaDB de test avec des fichiers dans un dossier temporaire.

- 12 décembre 2026 (Codex) — Colonnes du suivi général réordonnées avec le solde du bail en dernier. README actualisé en français et en anglais. AppTest vérifie l’ordre et les montants sur données fictives. Les 65 tests unitaires passent.

- 12 décembre 2026 (Claude) — Lien vers le service ERRIAL de Géorisques pour générer l'état des risques. Il figure dans Appartements → Documents du logement et dans l'étape « 2. Annexes » quand ce document manque ou a expiré. L'aide précise les zones où il est obligatoire (L125-5 du code de l'environnement, Service-Public.fr F12239). Vérifications : tests `unittest` et AppTest des deux écrans. Point ouvert : l'application réclame encore l'état des risques pour tout logement, sans contrôler si la commune est exposée.

- 12 décembre 2026 (Codex) — Suivi général enrichi du solde actuel par bail et de la ventilation mensuelle locataire / CAF. README actualisé en français et en anglais. Le tableau de bord a été contrôlé dans Edge sur données fictives dans une copie isolée, puis avec AppTest sur la version qui inclut le chantier de Claude. Les 64 tests unitaires de la version commune passent.

- 12 décembre 2026 (Claude), déploiement en production de `master` :
  - le code de `80b0087` tourne sur le serveur ; les migrations ont repris les 3 DPE et ajouté les colonnes du contrat ;
  - les chemins de fichiers enregistrés sous Windows (`data\diagnostics\…`) sont désormais lus en remplaçant `\` par `/` ; les DPE repris redeviennent téléchargeables ;
  - `.gitattributes` force les fins de ligne LF pour `*.sh`, `Dockerfile` et `.dockerignore` : une archive produite sous Windows avait cassé le conteneur de sauvegarde ;
  - `AGENTS.md` impose de travailler sur `master` sans nouvelle branche et de déployer après chaque commit poussé.

  Vérifications effectuées : suite `unittest` complète réussie après intégration du tableau de bord de Codex `unittest` réussis, fichiers DPE présents sur le serveur aux chemins normalisés, sauvegarde de la base relancée avec succès.

- 12 décembre 2026 (Claude) — Le chantier « bail, documents, état des lieux et IRL » est terminé :
  - contrat complet ;
  - documents par logement avec validité ;
  - annexes automatiques ;
  - dossier PDF unique ;
  - état des lieux imprimable ;
  - pièces signées par bail ;
  - parcours de révision refait, avec import des IRL depuis l’INSEE.

  Vérifications effectuées :
  - 63 tests `unittest` réussis à cette date ;
  - intégration sur MariaDB de test, avec une base vide et une base existante, `initialise_database` lancée deux fois, reprise des DPE et révision appliquée aux échéances ;
  - parcours testés avec `streamlit.testing` (AppTest) : tableau de bord, Appartements, les 5 étapes de « Contrat et documents », révision complète, import INSEE ;
  - rendu PDF relu en image.

  Points ouverts :
  - Streamlit n’a pas été lancé dans un navigateur, car `instruction.txt` l’interdit sur ce poste ;
  - les dépôts de fichiers n’ont été testés qu’au niveau de la base ;
  - la colocation reste gérée avec un seul compte locatif par bail : les autres preneurs figurent uniquement au contrat.
