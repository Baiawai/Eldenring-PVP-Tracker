---
name: elden-tracker-release-notes
description: Préparer, corriger ou publier les notes de version GitHub multilingues d’Elden Ring PvP Tracker.
---

# Notes de version du tracker

Appliquer ce guide aux notes de version GitHub du projet, en respectant les consignes du dépôt et la demande de l’utilisateur. Vérifier les changements réellement présents dans la version concernée avant de les décrire ; ne pas inventer de fonctionnalité ni attribuer à la version Store un comportement observé uniquement en développement.

## Contenu et présentation

- Ne présenter que les nouveautés, améliorations et correctifs pertinents pour les utilisateurs. Exclure les états temporaires de soumission, certification, déploiement ou disponibilité du Microsoft Store, dans toutes les langues : ces états changent et ne sont pas des nouveautés.
- Conserver le format commun des notes GitHub récentes dans `release/github-notes-*.md` : titre de version, liste française, puis sections repliables avec la même liste traduite. Préserver les marqueurs `release-notes-i18n` et `release-notes-lang` utilisés par le projet.
- Couvrir les 30 langues prises en charge : le français et les 29 sections traduites. Garder la même structure, le même ordre de changements et le même sens dans chaque langue ; employer les traductions existantes vérifiées lorsque disponibles. Les variantes d’espagnol, portugais et chinois restent distinctes.
- Si les notes Store existent, les comparer aux notes GitHub ; ne pas modifier leur contenu ni les paramètres du Store sauf si la demande le couvre. `tests/test_1017_release_notes.py` illustre la correspondance des codes de langues et les vérifications existantes.

## Version et publication

- Identifier la version, le tag et le commit correspondant aux changements. Ne pas présenter un autre instantané Git ou package comme celui de la version concernée ; si l’instantané exact manque, signaler clairement la limite et éviter toute archive trompeuse.
- Une version de test doit rester identifiable comme telle. Pour une ancienne release, préserver le statut « Latest » de la version courante. Ne publier ou modifier une release distante que si la demande l’autorise.
- Vérifier les notes et les 30 langues avant publication, puis relire la release distante et confirmer sa version, son statut et le maintien de la dernière release. Ne pas inclure de données personnelles, secrets ou chemins privés dans les notes ou pièces jointes.
