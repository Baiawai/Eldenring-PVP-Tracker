# Elden PVP Tracker 1.0.12.0

**Brouillon non publié — préparation de la mise à jour depuis la 1.0.11.0.**

Ces notes décrivent la mise à jour préparée sur la branche main. Aucun exécutable ni package n’est joint au brouillon.

## Français (fr-FR)

- **Choix du personnage depuis la sauvegarde.** Le tracker propose les personnages présents dans une copie locale de la sauvegarde Elden Ring, avec leur nom, niveau, classe de départ et arme principale. La sauvegarde du jeu n’est pas modifiée.
- **Données séparées par personnage.** Statistiques des trois modes, captures, historique, rencontres et préférences de joueurs peuvent être consultés pour le personnage sélectionné, avec un périmètre global ou historique lorsque celui-ci est disponible.
- **Reprise des données de la 1.0.11.0.** L’ancien profil, son avatar et ses données sont associés automatiquement lorsqu’un seul personnage correspond au nom et au niveau connus. Une correspondance absente ou ambiguë demande une association explicite ; elle ne répartit pas arbitrairement les anciens résultats entre les personnages.
- **Classement par personnage.** La participation et les informations partagées sont contrôlées pour chaque personnage. La reprise de l’ancien classement et les réessais après une interruption sont conçus pour éviter les doublons. Cette évolution nécessite le service web compatible.
- **Profil du personnage enrichi.** Le volet droit présente notamment la classe, l’arme principale avec son nom traduit, les informations du personnage et le nom de l’adversaire du dernier combat lorsqu’il est connu.
- **Statistiques détaillées.** La page distingue les résultats cumulés et les données calculées à partir des captures conservées. Elle présente les périodes, résultats récents, durées disponibles, activité et confrontations lorsque les données permettent de les établir.
- **Historique et Joueurs repensés.** Les tableaux, filtres et volets reprennent la présentation du site. Les recherches, chargements progressifs et actualisations conservent mieux la lecture en cours. Dans Joueurs, ouvrir une fiche referme la précédente.
- **Rencontres PvP plus détaillées.** Le suivi des arrivées, départs et morts a été amélioré en invasion et en défense. Les rôles identifiés — envahisseur, allié, chasseur ou duelliste — et les événements associés peuvent apparaître sur les cartes et dans l’historique. Une association ambiguë reste inconnue : les notifications et les comptes Steam ne peuvent pas toujours être rapprochés.
- **Partage facultatif des rencontres Steam.** La version Store préparée comprend une autorisation distincte, désactivée par défaut pour chaque personnage, qui permet de partager les nouvelles rencontres observées après accord. Les rencontres antérieures ne sont pas envoyées rétroactivement. La publication sur le site dépend du déploiement d’un service compatible et l’accord peut être retiré.
- **Propriétaire du lobby Steam.** Un badge « Hôte » peut apparaître sur la carte du joueur et dans l’overlay en invasion ou en duel d’arène lorsque Steam identifie le propriétaire du lobby. Cette indication ne garantit pas à elle seule qu’il s’agit de l’hôte du monde de jeu ; elle reste absente si la preuve est indisponible ou contradictoire.
- **Derniers résultats dans l’overlay.** Une option affiche jusqu’aux dix dernières rencontres identifiées avec chaque joueur : vert pour une victoire, rouge pour une défaite, blanc pour une issue neutre ou indéterminée. Le résultat le plus récent est à droite ; seules les rencontres que le tracker peut associer de façon suffisamment fiable sont affichées.
- **Noms, avatars et catégories des joueurs.** Les noms en jeu reconnus peuvent être associés aux profils Steam lorsque les indices le permettent ; les avatars disponibles sont conservés et les anciens avatars peuvent être récupérés progressivement. Les catégories personnelles restent personnalisables : les anciennes catégories « Ami », « Rival » et « Partenaire » sont conservées sans être recréées par défaut.
- **Pays et filtres de pays.** Les observations Steam peuvent afficher un pays et un drapeau lorsqu’ils sont disponibles. Le filtre propose les pays présents dans les joueurs connus. Il s’agit d’une information estimée, pas d’une nationalité vérifiée.
- **Identification des utilisateurs du tracker mise en cache.** Les vérifications sont partagées et réutilisées pour éviter de recommencer le travail à chaque ouverture de la page Joueurs.
- **Classement harmonisé avec le site.** Les boutons, couleurs, recherches, sélecteurs et fiches des joueurs adoptent une présentation cohérente avec le classement web.
- **Windows Graphics Capture utilisé automatiquement.** Le suivi peut lire le jeu derrière une autre fenêtre tant que celui-ci continue de produire des images. Si cette méthode est indisponible, le tracker revient à la capture classique, qui exige le premier plan. Une fenêtre réduite et un overlay Steam détecté suspendent toujours l’analyse.
- **Capture sans réglage d’intervalle.** Les images sont analysées successivement sans pause volontaire. Le moteur OCR conserve son modèle chargé dans un processus séparé ; un échec déclenche le retour à l’ancien lecteur. L’aperçu affiche l’image avant la fin de la reconnaissance. La cadence dépend du PC et de la scène.
- **Bordure de capture Windows masquée lorsque Windows l’autorise.** Aucun réglage supplémentaire n’est nécessaire ; un refus ou une limitation du système peut laisser cette bordure visible sans empêcher la capture.
- **Ouverture automatique avec le jeu, sur option.** Un petit lanceur démarré avec Windows peut ouvrir le tracker au lancement d’Elden Ring. Quitter le tracker reste valable jusqu’à la prochaine ouverture du jeu.
- **Notifications sonores configurables** et améliorations des messages de suivi, notamment lorsqu’un adversaire quitte l’arène avant le début du duel.
- **Overlay affiché pendant la capture par défaut pour les nouveaux utilisateurs.** Les réglages existants restent conservés.
- **Parcours de mise à jour Store amélioré.** L’application peut demander le téléchargement et l’installation de la mise à jour, avec les confirmations Windows et un accès au Store en repli. Un combat en cours doit se terminer avant le blocage de mise à jour.
- **FAQ actualisée et synchronisée avec le site**, ainsi que des ajustements de traduction et d’accessibilité dans les 30 langues de l’interface.

## État de préparation

La version retenue est **1.0.12.0**. Le contrat réseau est séparé du dépôt public,
les tests et la documentation sont actualisés. Les notes restent en brouillon,
sans package joint. Un push du code ne publie pas la mise à jour.

Avant distribution : déployer et vérifier le service compatible avec les
personnages, envoyer le commit retenu sur GitHub et mettre à jour la cible du
brouillon, reconstruire le package depuis ce commit, puis terminer la recette
d’une vraie mise à jour Store et les essais Windows/Steam/jeu. La cible actuelle
du brouillon précède les derniers changements. Les simulations locales ne
remplacent pas ces vérifications.

La synchronisation facultative des rencontres Steam, de leurs hôtes et de leurs
résultats est préparée dans le package Store avec un accord distinct par
personnage. Le service public compatible avec ce partage n’est pas encore
déployé : les fonctions locales et le choix d’autoriser le partage ne
garantissent donc pas leur publication sur le site.
