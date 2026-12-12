# Contexte du gestionnaire locatif

## Architecture

- Application privée Streamlit pour un bailleur ou une SCI. `asgi_app.py` sert l’application et les routes de session. `app.py` réunit les écrans. Les règles métier, les accès à MariaDB et les migrations de démarrage se trouvent dans `metier/`.
- Les documents sont gérés dans `metier/documents.py` et `metier/database.py`. Les fichiers sont conservés dans `DATA_DIR`. Le DPE est rattaché au bien et est également stocké en base, avec une date d’expiration facultative. Les archives de baux générés sont conservées en base.
- Le [README](README.md) documente l’installation, l’utilisation et les sauvegardes. Les essais utilisent une configuration de test et des données fictives.

## Tableau de bord

- **Suivi général** affiche le solde actuel par bail, fondé sur toutes ses écritures, ainsi que l'échéance du mois sélectionné, les règlements affectés à ce mois et son reste ventilé entre locataire et CAF. La part à couvrir par la CAF est limitée au reste de l'échéance. Les écritures détaillées restent accessibles dans **Par appartement**.

## Baux, documents et IRL

- **Baux** — `metier/bail.py` valide les données et génère des PDF brouillon ou final avec un modèle juridique versionné. `Locations` gère les baux et le suivi de leurs annexes. `Appartements` permet déjà de déposer, remplacer et télécharger un DPE par logement.
- **IRL** — `metier/revision_loyer.py` calcule et vérifie la révision. La page `Révisions de loyer` prépare la révision, permet de télécharger le courrier PDF depuis l’historique, puis applique la révision sur action explicite.
- **Travaux fonctionnels en cours** — Comparer le bail et l’état des lieux aux anciens modèles fournis, vérifier les exigences françaises applicables, prévoir le dépôt du bail signé et la réutilisation des documents du logement, rendre l’état des lieux éditable et imprimable et fiabiliser le parcours de révision IRL et son courrier.

## Dernière mise à jour

- 12 décembre 2026 — Ajout du solde actuel et de la ventilation mensuelle locataire / CAF au tableau de bord. README actualisé en français et en anglais. Les 50 tests unitaires passent. Le parcours et les chiffres ont été vérifiés avec Streamlit AppTest et dans Edge sur données fictives. Le chantier fonctionnel sur les baux, les documents et l’IRL se poursuit en parallèle.
