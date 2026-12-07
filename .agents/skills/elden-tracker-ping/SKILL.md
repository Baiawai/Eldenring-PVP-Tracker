---
name: elden-tracker-ping
description: Diagnostiquer ou modifier la mesure du ping Steam et Windows d’Elden Ring PvP Tracker, en distinguant le développement du package Microsoft Store.
---

# Ping du tracker

Appliquer les consignes du `AGENTS.md` du dépôt et lire `store/README.md` pour tout travail concernant le package. Vérifier la branche réellement choisie dans `application/peer_tracking.py` et l’identité, la date et le contexte du binaire en cours avant de conclure qu’un correctif est actif.

## Architecture à préserver

- Le lecteur Steam ordinaire `application/steam_peers/TrackerSteamPeersV9.exe` détecte les joueurs et gère leurs avatars. Ne pas faire dépendre la mesure avancée du chargement des avatars : une ancienne version pouvait se bloquer pendant ce traitement. Les améliorations du lecteur partagé sont compilées dans son exécutable ; modifier les sources C# seules ne met pas à jour ce dernier.
- En développement, la mesure avancée utilise le lecteur .NET élevé (`_ElevationAttempt`). Dans le package Store préparé, `STORE_BUILD` sélectionne le collecteur natif élevé `TrackerPingNative.exe` (`_NativeElevationAttempt`) ; le lecteur Steam ordinaire reste distinct. Les deux utilisent le ping Steam disponible en repli lorsque la mesure avancée manque.
- Le suivi demande automatiquement la mesure avancée ; Windows peut demander une autorisation administrateur dans les deux versions. Ne pas garantir un ping pour chaque connexion, ni assimiler le comportement d’une version à celui de l’autre.
- Le collecteur natif reçoit les informations réseau nécessaires en mémoire et utilise ETW. Préserver la protection des canaux, la vérification d’identité, la récupération prudente des sessions et l’absence d’adresses ou de données de joueur dans les journaux. Les erreurs de ping sont consignées dans `tracker-errors.log` ; consulter `application/error_log.py` pour le repli temporaire et les limites.

## Diagnostic et validation

- Distinguer l’ancien blocage lié aux avatars des pics CPU et blocages à l’arrêt observés avec l’ancien lecteur en contexte Store. Le remplacement par le collecteur natif répond à ces problèmes observés ; ne pas présenter une cause exacte de la charge CPU comme établie sans preuve supplémentaire.
- La 1.0.16.0 en vol privé a affiché un ping sur le PC de l’utilisateur. Ce test ne prouve ni une publication générale, ni le bon fonctionnement sur toutes les machines, ni le comportement de la version de développement. Vérifier l’état courant du package et les résultats effectivement observés avant de communiquer.
- Pour les changements, utiliser des tests isolés et vérifier le ping, la consommation CPU et l’arrêt dans le contexte réellement visé. Tester aussi la récupération après interruption pour le collecteur natif. Une compilation ou un test synthétique ne remplace pas un essai du package Store installé. Préserver les données réelles et ne pas interrompre un combat ; respecter les vérifications de `AGENTS.md` avant tout redémarrage ou diagnostic qui pourrait prendre le premier plan.
- Avant un build Store, suivre `store/README.md` : reconstruire les exécutables dont les sources ont changé avec les scripts prévus, puis vérifier leur présence et leur identité dans l’artefact. Ne pas affirmer qu’un package déjà installé contient une modification locale sans reconstruction et installation vérifiées.
