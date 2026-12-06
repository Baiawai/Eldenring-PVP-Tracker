# Contenu prévu du package Store 1.0.14.0

Ce document décrit le candidat 1.0.14.0 construit localement. Les exclusions et les ressources essentielles ont été contrôlées dans son MSIX ; l'installation et la mise à jour via Microsoft Store restent à vérifier avant toute soumission.

## Fonctionnalités et ressources conservées

- Suivi et overlay, modes de combat pris en charge, personnages et historique, détection des joueurs Steam et recherche de l'hôte.
- Mesure avancée du ping demandée automatiquement, avec repli sur le ping Steam lorsqu'il est disponible. La demande peut nécessiter une autorisation Windows.
- Classement sur le site public, partage des détails du personnage et des rencontres lié à la participation, et synchronisation des observations compatibles avec le serveur.
- Interface et traductions, modèles OCR des langues du jeu, données géographiques, drapeaux, sons et polices nécessaires, ressources visuelles utilisées et licences et attributions associées.
- Les lecteurs Steam nécessaires et le contrat réseau privé compilé dans l'application. Les sources privées ne sont pas publiées dans le dépôt.

## Exclusions et différences par rapport au développement

- Tests, fixtures, utilitaires et scripts de construction ou de diagnostic du projet. Le mode de diagnostic interne est réservé à une compilation de diagnostic séparée ; le package de distribution doit le refuser.
- Réglages, bases de données, journaux, captures, copies de sauvegardes, identifiants, secrets et environnements Python de la machine de développement.
- Anciennes versions et sources de compilation du lecteur Steam ; seules la version courante et ses dépendances et licences nécessaires sont incluses.
- Configuration réseau locale, serveur de test et synchroniseur destinés au développement : le package utilise le site public et sa politique de synchronisation Store. L'ancien classement distant reste désactivé.
- Fonctions expérimentales abandonnées modifiant le lancement de Steam ; la détection et l'activation du journal Steam restent incluses.
- Fichiers servant à générer ou installer des données de développement : `application/locales/faq.json`, `application/locales/weapon_names.source-sha256.json` et `application/geoip/requirements.txt`. Les textes, catalogues et données employés par l'application restent inclus.
- Ancienne bibliothèque graphique `static/chartJS_4_2_0.js`, sans référence détectée dans le projet et les versions examinées. La bibliothèque `chart.min.js` utilisée par les graphiques reste incluse.
- Les 24 variantes d'images ci-dessous, non utilisées dans les sources et versions examinées. Elles restent dans le projet de développement ; le gain est d'environ 21,57 Mio avant compression.

Une précision : des modules standards Python `unittest` restent présents, car une dépendance nécessaire au démarrage les importe. Ils ne constituent pas les tests du projet ; les retirer casserait l'import de cette dépendance. Le module de diagnostic du tracker et `unittest.mock` sont absents du candidat de distribution contrôlé.

### Variantes d'images exclues

- `tracker-eye-loader-transparent.png`
- `home-logo-eye.png`
- `home-logo-elden-runes-fidele.png`
- `menu-logo-eye-bronze.png`
- `menu-logo-eye-bronze-v2.png`
- `menu-logo-transparent.png`
- `tracker-eye-emblem.png`
- `home-logo-eye-arabesques.png`
- `home-logo-elden-pvp-tracker-equal.png`
- `home-logo-elden-pvp-tracker-clean.png`
- `home-logo-elden-pvp-tracker-bronze.png`
- `home-logo-elden-runes-transparent.png`
- `split2.png`
- `onboarding-ornate-frame.png`
- `onboarding-card-frame.png`
- `albino.png`
- `elden-pvp-tracker-logo.png`
- `footer-corner.png`
- `EldenRing_logo.png`
- `tracker-loader-eye-black.png`
- `start-stop-frame-v2.png`
- `home-logo-elden-runes.png`
- `back4.jpg`
- `back3.jpg`

## Points restant à vérifier avant distribution

- Certains anciens conflits de rencontres nécessitent aussi le correctif correspondant sur le site public ; un package seul ne met pas le site à jour.
- La suppression de la bordure de capture dépend de l'autorisation Windows. L'activation Steam testée n'a pas ouvert l'onglet Console sur ce PC, mais Steam peut encore revenir au premier plan.
- Vérifier une installation ou mise à jour Store réelle, la récupération de la sauvegarde, le classement, le ping, Steam, la capture et la politique de confidentialité mise à jour avant soumission.
