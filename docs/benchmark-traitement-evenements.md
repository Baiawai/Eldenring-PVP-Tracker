# Mesures locales des événements PvP

Relevé exploratoire du 4 décembre 2026, réalisé pendant une partie en cours sans arrêter ni interroger la file d'événements du tracker. Les textes de jeu, les noms et la base sont synthétiques. Le répertoire de données et les images d'exécution ont été redirigés vers un dossier temporaire distinct.

## Méthode et limites

- Chaque ligne utilise un texte français exact tiré du catalogue, avec un nom fictif. La colonne « catalogue » est la médiane de trois appels de classification après compilation des expressions. Elle ne comprend ni OCR ni logique de combat.
- « Traitement » est la durée d'un seul appel de `process_game_text` après injection d'un état synthétique. Le compteur d'émissions indique les appels à `emit_tracking_event`, et la colonne « base » contient les durées des vrais appels à `record_detection` sur SQLite isolé. Ces durées sont déjà comprises dans « traitement » : il ne faut pas les additionner.
- Pour garder le test isolé, les accès Steam, le son, les captures, la mise à jour des scores et l'ouverture ou la clôture des rencontres ont été simulés. La publication en mémoire a été appelée, mais le rendu dans le navigateur ou l'overlay n'a pas été mesuré. Les résultats des scénarios qui dépendent de ces opérations ne sont donc pas des délais de bout en bout.
- Un seul échantillon de transition par ligne ne permet pas de calculer des percentiles ni de garantir une stabilité. Les premiers accès peuvent initialiser les tables ou les caches. La machine exécutait aussi le jeu : ces chiffres fluctuent selon sa charge.
- Le nom de l'événement représente le modèle testé, pas nécessairement une notification ou un enregistrement effectivement produit pour tous les états possibles. Aucun FPS, temps de capture, temps OCR ou délai entre l'apparition en jeu et l'affichage à l'écran n'est inclus dans ce tableau.
- Le scénario d'arène a été repris dans un second passage avec une capture synthétique et l'état attendu ; ces trois lignes ne proviennent donc pas du même passage que les autres.

Le banc peut être relancé depuis la racine du projet avec `.\.venv\Scripts\python.exe application\tools\benchmark_events.py`. Il crée automatiquement un dossier temporaire isolé et produit du JSON. Windows peut conserver ce dossier temporairement si une base y est encore ouverte à la sortie.

| Événement testé | Catalogue (ms) | Traitement (ms) | Émissions | Base (ms) | État observé ou limite |
| --- | ---: | ---: | ---: | --- | --- |
| Assistance des chasseurs activée | 0,130 | 196,968 | 1 | 193,000 | Premier accès à la base, initialisation comprise |
| Assistance des chasseurs désactivée | 0,103 | 14,197 | 1 | 13,052 | Notification |
| Invocation d'un allié | 0,072 | 14,316 | 1 | 13,718 | Notification |
| Échec d'invocation d'un allié | 0,130 | 14,757 | 1 | 14,060 | Notification |
| Chargement d'invasion | 0,056 | 0,320 | 0 | — | Déjà en phase de chargement |
| Combattants rassemblés en arène | 0,066 | 14,275 | 1 | 13,257 | Notification |
| Recherche d'invasion proche | 0,099 | 14,540 | 1 | 13,263 | Passage en recherche |
| Recherche d'invasion proche ou distante | 0,103 | 13,707 | 1 | 12,501 | Passage en recherche |
| Échec d'invasion | 0,148 | 13,368 | 1 | 12,933 | Fin de la phase de recherche |
| Attente des combattants | 0,166 | 15,170 | 1 | 13,442 | Notification |
| Arrivée d'un allié | 0,062 | 33,347 | 1 | 13,131 | Défense active |
| Arrivée d'un envahisseur | 0,076 | 25,125 | 1 | 12,936 | Défense active |
| Arrivée d'un chasseur | 0,071 | 24,830 | 1 | 12,661 | Défense active |
| Objectif d'un chasseur accompli | 0,293 | 27,888 | 1 | 14,160 | Défense active |
| Invasion commencée | 0,090 | 15,462 | 1 | 13,814 | Chargement → combat ; initialisation Steam simulée |
| Victoire en invasion | 0,161 | 16,791 | 1 | 14,507 | Combat → terminé ; score et clôture simulés |
| Mort d'un allié | 0,114 | 30,333 | 1 | 17,056 | Défense active |
| Mort d'un envahisseur | 0,124 | 60,237 | 2 | 13,609 + 12,676 | Deux émissions produites dans cet état synthétique |
| Mort d'un chasseur | 0,063 | 28,143 | 1 | 14,697 | Défense active |
| Défaite en invasion | 0,134 | 15,705 | 1 | 13,521 | Combat → terminé ; score et clôture simulés |
| Départ d'un allié | 0,098 | 24,654 | 1 | 12,512 | Défense active |
| Départ d'un chasseur | 0,136 | 25,661 | 1 | 12,960 | Défense active |
| Retour dans son monde | 0,055 | 0,678 | 0 | — | Aucune émission immédiate dans cet état |
| Allié renvoyé | 0,093 | 26,812 | 1 | 14,836 | Défense active |
| Chasseur renvoyé | 0,088 | 26,737 | 1 | 13,668 | Défense active |
| Erreur de connexion | 0,107 | 16,874 | 1 | 15,836 | Fin de combat et retour au mode par défaut ; score et clôture simulés |
| Victoire d'un chasseur | 0,093 | 1,239 | 0 | — | Aucune émission dans cet état |
| Tous les combattants ont quitté l'arène | 0,075 | 18,935 | 1 | 17,813 | Combat → terminé ; score et clôture simulés |
| Début de combat en arène | 0,148 | 21,127 | 1 | 17,422 | Passage au combat ; initialisation simulée |
| Victoire en arène | 0,116 | 15,761 | 1 | 14,281 | Combat → terminé ; capture, score et clôture simulés |
| Égalité en arène | 0,116 | 15,941 | 1 | 14,504 | Combat → terminé ; capture, score et clôture simulés |
| Défaite en arène | 0,088 | 14,195 | 1 | 13,187 | Combat → terminé ; capture, score et clôture simulés |
| Vous avez péri | 0,050 | 16,175 | 1 | 14,984 | Défense → terminé ; score et clôture simulés |
| Inventaire plein | 0,231 | 15,878 | 1 | 14,512 | Notification |

## Autres mesures distinctes

- Compteurs de l'instance active, par sa session locale standard : 15 appels OCR en 15 s, pour 1,938 s de travail OCR cumulé ; puis 19 appels en 20,02 s, pour 1,556 s cumulé. Cela représente 34 appels en 35,02 s, soit environ 0,97 appel/s et 3,494 s d'OCR cumulé. Ces appels ne prouvent pas le nombre d'images distinctes, ni le nombre d'événements interprétés ou affichés.
- Mesure isolée de la route HTTP locale `/interval`, sur 100 appels : médiane 5,37 ms et 95e percentile 7,52 ms. Le navigateur interroge nominalement toutes les 1 000 ms ; le délai de rendu n'a pas été mesuré. Ce test n'a pas consommé les événements de la session en cours.
- OCR sur l'image d'exemple fournie : zone 720 × 810, médiane 835,9 ms sur deux lectures persistantes ; zone 720 × 162 avec peu de texte, médiane 12,5 ms sur deux lectures ; lecture et confirmation du bandeau de mort, 650,5 ms sur une mesure. Ces valeurs ne décrivent pas toutes les images ni toutes les langues et ne constituent pas une mesure en jeu.

Ces mesures proviennent de dispositifs, images et états distincts ; elles ne doivent pas être additionnées pour donner une latence de bout en bout. Pour mesurer celle-ci, il faut instrumenter la capture, l'OCR, la logique, la persistance et la réception puis le rendu côté interface, avec une horloge et des identifiants de corrélation communs. Un tel relevé dépend de la cadence effective et de la visibilité des notifications en jeu.
