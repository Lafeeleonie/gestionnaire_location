# Consignes pour les agents

## Architecture du gestionnaire locatif

- Application personnelle de gestion locative pour un bailleur ou une SCI, écrite en Python et Streamlit. `asgi_app.py` est le point d’entrée habituel et gère les routes du cookie de session. `app.py` contient l’interface et `metier/` contient les règles métier, les accès aux données et les générateurs de PDF.
- MariaDB est la base de l’application, via SQLAlchemy et PyMySQL. Centraliser les accès et les migrations de démarrage dans `metier/database.py`. Conserver les données existantes et rendre les migrations rejouables. Vérifier une base vide et une base de test représentative de l’existant pour toute évolution de schéma.
- Réutiliser ReportLab pour produire les PDF et PyMuPDF pour les contrôler. Utiliser le vocabulaire français de l’interface dans les libellés et les nouvelles règles métier, en respectant les conventions du module modifié.
- Utiliser des données fictives pour les essais. Garder hors du dépôt `.env`, `data/`, `exports/`, les sauvegardes et tout dossier réel contenant des baux, diagnostics, pièces d’identité ou relevés bancaires. Utiliser une base de test dédiée pour les essais qui écrivent des données. Préserver l’authentification des parcours et la confidentialité des fichiers servis par l’application.

## Tenir à jour le contexte du projet

Lire [CONTEXTE.md](CONTEXTE.md) au début de chaque tâche. Si le dépôt change, actualiser les sections concernées et la rubrique **Dernière mise à jour** dans le même ensemble de modifications. Noter la date, le résultat, les vérifications effectuées et les points ouverts. Confirmer l’état dans le code ou les tests et retirer les informations devenues obsolètes. Garder les procédures utilisateur dans le README et les données personnelles hors du contexte.

## Règles métier et documents

- Pour toute modification juridique, vérifier les textes français en vigueur à la date et pour le cas concernés. S’appuyer sur Légifrance pour les textes, Service-Public.fr pour les démarches et l’Insee pour les valeurs de l’IRL. Documenter les sources datées et les conditions d’application dans la partie concernée. Comparer les modèles historiques fournis par l’utilisateur au contrat ou au document réglementaire applicable avant d’en reprendre des clauses ou des rubriques.
- Distinguer les documents du logement, du bail et du locataire. Réutiliser le dossier de diagnostics existant du logement, notamment le DPE lorsque sa validité est établie. Conserver le rattachement au bail et l’intégrité des exemplaires signés. Vérifier les PDF destinés à l’impression avec des données représentatives, y compris les sauts de page et les zones à compléter ou à signer.
- Pour les révisions IRL, distinguer la préparation du courrier, son téléchargement et l’application au compte. Vérifier le loyer hors charges, la zone, le trimestre de référence, les dates de révision et d’effet, et les restrictions applicables. Préserver les échéances et pièces historiques.
- Pour les comptes et la CAF, distinguer loyer, charges, montants appelés, règlements et aide prévue ou versée. Tenir compte du mois couvert et de la date du versement. Vérifier les totaux bancaires et éviter les doubles écritures lors d’un rapprochement ou d’une correction.

## Documentation et vérifications

Mettre à jour les sections concernées du [README bilingue](README.md) lorsque l’installation, la configuration ou un parcours évolue. Reprendre les libellés visibles dans l’application et préciser les données concernées, les effets de l’action et les prérequis. Vérifier les liens modifiés et indiquer dans le compte rendu les vérifications effectuées et celles qui restent à faire.

- Suite automatisée depuis la racine du dépôt sous Windows avec `./.venv/Scripts/python.exe -m unittest discover -s tests -v`. Sous macOS ou Linux, utiliser `./.venv/bin/python`.
- Pour une modification d’interface, vérifier le parcours concerné dans le navigateur en lançant `streamlit run asgi_app.py` depuis l’environnement virtuel avec une configuration de test. Vérifier les erreurs de l’interface et de la console, ainsi que l’ouverture des fichiers téléchargés s’ils sont concernés.
- Relire le diff et vérifier que les seuls fichiers à committer appartiennent à la tâche. Retirer le code mort introduit.

## Travailler dans le dépôt

Inspecter l’implémentation avant d’éditer. Privilégier le plus petit changement correct et réutiliser les composants existants. Pour un bug, corriger la cause et préserver les autres parcours.

Lorsque plusieurs agents travaillent en parallèle, lire `COMM.md` avant d’éditer. Y annoncer le périmètre, les fichiers et les migrations concernés, puis signaler les chevauchements et mettre à jour le message à la fin. Garder `COMM.md` local et respecter les changements des autres agents, en markdown.

Pour chaque tâche qui modifie le dépôt, créer un commit ciblé pour les modifications vérifiées. Préfixer les messages de commit par `CO:` pour Codex et `CL:` pour Claude. Pousser `master` sur `origin` après chaque commit de la tâche, sauf consigne explicite de garder le travail en local. Vérifier le résultat de la poussée et signaler tout blocage.

Ne jamais créer de nouvelle branche, locale ou distante, ni de worktree sur une autre branche. Travailler directement sur `master`. Avant d’éditer, récupérer `origin/master` et partir de son dernier état. Si un autre agent a poussé entre-temps, intégrer ses commits avant de pousser, sans écraser son travail.

Fusionner, rebaser, forcer une poussée ou supprimer une branche distante uniquement sur demande explicite.

## Tenir le serveur à jour

Le serveur de production (pile Docker gérée par Dockge) doit refléter `master` au fur et à mesure. Après chaque commit vérifié et poussé, déployer sans attendre de demande, dans cet ordre :

1. Sauvegarder la base avec le conteneur de sauvegarde.
2. Archiver le code en place.
3. Copier les fichiers modifiés, sans jamais écraser `compose.yaml` ni `.env` du serveur.
4. Reconstruire et relancer la pile.
5. Laisser les migrations de démarrage s’appliquer.
6. Contrôler la santé de l’application.

Noter le déploiement dans `COMM.md`. En cas d’échec, revenir à l’archive et prévenir l’utilisateur. Demander l’accord de l’utilisateur avant toute modification directe des données de production : correction en base, suppression ou décalage d’écritures.
