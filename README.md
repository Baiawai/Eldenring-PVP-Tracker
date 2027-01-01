# Elden Ring PvP Tracker

Elden Ring PvP Tracker est une application Windows locale qui suit les combats PvP à partir des notifications affichées dans le jeu. Son interface s'ouvre dans le navigateur et les données sont conservées sur le PC. Ce document décrit les sources de développement en préparation pour la **1.0.23.0**.

## Fonctionnalités

- Suivi séparé de l'arène 1v1, des invasions et des défenses lorsque votre monde est envahi. Les égalités concernent uniquement l'arène.
- En arène, « Tous les combattants ont quitté le combat » est aussi enregistré si le duel est annulé pendant le rassemblement. Sans début de duel détecté, cet événement réinitialise l’attente sans compter de combat, de résultat ou de durée ; ses lectures OCR répétées ne créent pas de doublons.
- Statistiques, captures de résultat, historique des événements et liste des joueurs rencontrés.
- La capture fonctionne toujours au maximum, sans délai ajouté entre deux analyses. L’ancien intervalle enregistré est ignoré ; ce réglage n’apparaît plus dans Configuration → Général. La cadence effective dépend du temps de capture et de reconnaissance OCR.
- La page Statistiques présente uniquement le personnage sélectionné : totaux par mode, évolution et répartition des captures conservées, durées disponibles et adversaires d'arène probables. À l'ouverture, elle sélectionne le dernier mode de combat connu pour ce personnage ; pour les données antérieures, elle utilise la dernière capture attribuée, ou l'arène si aucun indice n'est disponible. Les relations de dominance distinguent les joueurs dont le bilan est favorable de ceux dont le bilan est défavorable. La période choisie en haut de la page concerne les captures ; les totaux cumulés et les relations issues de l'historique conservé couvrent toutes les périodes.
- Dans le volet du personnage sélectionné, les relations de dominance comparent les victoires et défaites en arène pour chaque compte Steam observé seul pendant un duel. L'adversaire reste probable ; les autres modes et les résultats incertains ne sont pas comptés. La vue utilise l'historique actif et les archives sans compter deux fois les événements restaurés. La suppression définitive de toutes les copies d'une rencontre la retire du calcul ; les résultats déjà supprimés ne peuvent pas être reconstitués.
- Profil de personnage avec pseudo, niveau, image et légende ; volet de session et dernier combat.
- Détection des joueurs et informations réseau disponibles via Steam, avec accès aux profils Steam lorsque ceux-ci sont identifiés.
- En invasion, le propriétaire du lobby Steam peut être indiqué « Hôte » sur sa carte et dans l’overlay lorsque son identifiant correspond à un joueur connecté et que les indices sont sans contradiction. Ce rôle reste probable : le propriétaire du lobby n’est pas garanti comme hôte du monde. En duel d’arène, le même tag indique le propriétaire du lobby Steam s’il s’agit de l’adversaire ; il ne remplace pas son rôle de duelliste. Si le propriétaire est le joueur local, aucune carte distante ne reçoit ce tag. Les lobbies ambigus et les observations périmées ne permettent pas cette attribution ; le tag suit l’option d’affichage des rôles.
- Les profils Steam rencontrés qui sont dans votre liste d'amis Steam reçoivent automatiquement le tag local « Ami Steam », distinct des catégories personnelles. Le statut enregistré est celui de la dernière vérification disponible lors d'une rencontre ; aucune clé API n'est nécessaire. Les anciennes attributions « Ami », « Rival » et « Partenaire » sont conservées, sans créer ces catégories par défaut.
- Langues de l’interface et du jeu réglables séparément. Au premier lancement, l’interface utilise la langue du navigateur si elle est disponible, sinon l’anglais. Le tracker tente de lire la langue du jeu dans la configuration Steam, sans modifier ces fichiers ; si elle est introuvable, il choisit l’anglais. Vérifiez ce réglage avant le suivi. L’interface propose aussi des langues supplémentaires qui ne changent pas la reconnaissance des messages du jeu. Les messages de retour d’invasion reconnus sont affichés dans la langue de l’interface, y compris dans l’historique lorsque le texte enregistré correspond exactement à un message connu ; le texte enregistré reste inchangé.
- Dans Configuration → Notifications, trois alertes sonores facultatives signalent l’arrivée d’un envahisseur, le rassemblement des combattants d’un duel et une invasion réussie. Elles sont désactivées par défaut. Le son choisi est joué en aperçu lors de sa sélection et par le tracker lors d’un événement reconnu, même si plusieurs onglets sont ouverts.

La reconnaissance utilise l'OCR et ne peut lire que les notifications visibles. Un texte ou un nom peut être mal reconnu ; un personnage et un compte Steam ne sont pas nécessairement associés. L'ancien classement distant est désactivé. Le code du package Store en préparation utilise le site `https://eldenringpvp.com` ; la version source utilise uniquement un site local configuré. La participation nécessite une autorisation explicite et une connexion Steam vérifiée. Dans l'application, les profils des autres joueurs sont affichés après l'acceptation des conditions. Les statistiques locales restent disponibles hors ligne.

L'interface technique des services en ligne est une **API privée**, réservée aux versions officielles du tracker et à leur développement autorisé. Elle ne constitue pas une interface publique pour des clients tiers. Les droits d'accès et les limites sont appliqués par le serveur ; la confidentialité des chemins ou du code d'un client distribué ne constitue pas une protection d'accès.

Le choix local ou public dans ce code est une protection contre les envois involontaires, pas une preuve d'origine auprès du serveur. Le marqueur de build ne prouve pas qu'une requête provient d'un package réellement installé depuis le Microsoft Store ; l'authentification Steam et le jeton identifient un compte et une installation, pas l'exécutable.

Lorsqu'une version de développement participe au classement, le pseudo publié porte le suffixe ` (dev)`. Le profil de personnage local n'est pas modifié. Les packages préparés pour le Microsoft Store ne reçoivent pas automatiquement ce suffixe.

Dans Joueurs, le compteur « Utilisateur du tracker » réutilise les vérifications du site conservées localement pendant 24 heures, y compris après un redémarrage. Le cache est séparé par site, installation et personnage ; il ne contient ni identifiant Steam en clair ni jeton. Une tâche démarre avec le tracker et réexamine toutes les cinq minutes les joueurs connus du personnage sélectionné. Elle ne demande au site que les profils nouveaux ou expirés, par lots de 16 espacés de dix secondes, sous réserve des autorisations existantes. Ouvrir Joueurs utilise immédiatement le cache et peut aussi mettre les profils manquants en file ; fermer la page n'interrompt pas le lot. « Vérification… » indique un premier contrôle en cours, un nombre suivi de « + » un total encore partiel, et « – » une information indisponible. Un échec réseau ne devient jamais une confirmation d'absence. Les profils privés ou non publiés peuvent rester absents des correspondances publiques.

## Installation de la version de développement

### Prérequis

- Windows, Elden Ring et Steam pour le suivi en jeu.
- Python 3.15 64 bits pour lancer le projet depuis ses sources.
- Tesseract OCR : préparez la version 5.5.4 locale avec `.\.venv\Scripts\python.exe store\prepare_tesseract.py`. À défaut, l'application utilise `C:\Program Files\Tesseract-OCR\tesseract.exe`. Les modèles OCR se trouvent dans `application/locales/tessdata/`.

Depuis PowerShell, à la racine du projet :

```powershell
py -3.15 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\Lancer le tracker.bat
```

Le lanceur utilise `.venv` et ouvre normalement [elden-tracker.localhost](http://elden-tracker.localhost/). Le serveur écoute uniquement sur ce PC : le port 5000 reste disponible pour les anciens onglets et le port 80 est utilisé pour l’adresse courte. Si le port 80 est occupé, l’adresse devient `http://elden-tracker.localhost:5000/`. Dans Configuration → Graphismes ou depuis l’icône de notification, choisissez le navigateur ou une fenêtre dédiée utilisant Chrome ou Edge installé. Si le tracker tourne déjà, utilisez sa page existante ou l’icône dans la zone de notification.

Sur ce PC, `Lancer le tracker.bat` démarre aussi le site de développement voisin `Eldenring-PVP-WebSite` sur `127.0.0.1:8000` et l’ouvre dans le navigateur. Il réutilise le site attendu s’il tourne déjà et ne lance pas un second tracker. Si le site ne peut pas être identifié ou démarré, le tracker démarre hors ligne pour cette session ; aucune configuration ni donnée n’est modifiée. Une instance du tracker déjà ouverte peut utiliser une autre copie de données : terminez tout combat et fermez-la avant de relancer la session souhaitée.

Le lanceur du site cherche d’abord son installation PHP locale, puis un PHP compatible installé dans `C:\php` ou accessible par le `PATH` Windows. Il vérifie les exigences Composer et les extensions nécessaires avant de démarrer le site.

Dans **Configuration → Général**, vous pouvez créer un raccourci du tracker sur le bureau ou dans le menu Démarrer. En développement, il lance `Lancer le tracker.bat` depuis le dossier du projet ; si ce dossier est déplacé, recréez le raccourci. La version Store peut créer un raccourci de bureau vers l’application installée ; Windows ajoute déjà cette dernière à la liste du menu Démarrer. Ces actions n’épinglent pas automatiquement l’application et ne remplacent pas un fichier existant.

Pour afficher les messages du programme dans une console :

```powershell
.\.venv\Scripts\python.exe ELDENRING_Tracker.py
```

Au démarrage, une notification Windows peut indiquer que le tracker prépare son interface. Elle utilise la langue de Windows, car la langue du navigateur et les préférences du tracker ne sont pas encore disponibles à ce stade. Son affichage dépend des réglages de notifications de Windows.

Un environnement virtuel dépend de l'installation Python et de son chemin : recréez `.venv` après avoir déplacé le projet sur un autre PC.

## Démarrer le suivi

1. Lancez le tracker et Elden Ring.
2. Dans **Configuration → Général**, vérifiez la langue utilisée dans le jeu pour la reconnaissance et choisissez séparément la langue de l’interface. Ces réglages ne modifient pas la langue du jeu.
3. Ouvrez **Personnage** et choisissez celui que vous jouez. Le guide **Bien démarrer** du volet droit donne accès à cette sélection, au profil et aux réglages du classement facultatif.
4. Cliquez sur **Start**. Sous Windows 11, la capture utilise automatiquement Windows Graphics Capture. Le jeu peut rester derrière une autre fenêtre s’il continue à produire des images. Sous Windows 10, la capture Python classique exige le jeu au premier plan. Préférez le mode fenêtré sans bordure et ne réduisez pas le jeu. Si la capture Windows échoue, son repli classique exige également le premier plan. **Stop** arrête le suivi.
5. Consultez les captures, les statistiques, les joueurs et l'historique depuis le menu. La session affichée dans le volet repart de zéro au prochain démarrage du suivi.

Au clavier, utilisez **Tab** pour parcourir le menu et **Entrée** ou **Espace** pour ouvrir une rubrique. Si l’interface ou une page de captures ne se charge pas, cliquez sur **Réessayer**. Recharger la page pendant le suivi laisse la session en cours active, y compris si le démarrage automatique est activé.

### Quelle option de démarrage choisir ?

Dans **Configuration → Général**, choisissez selon ce que vous voulez automatiser. Ces trois réglages sont indépendants.

| Votre objectif | Réglage |
| --- | --- |
| Ouvrir le tracker en arrière-plan quand le jeu démarre | **Lancer le tracker avec Elden Ring** |
| Commencer le suivi quand le jeu apparaît, si le tracker est déjà ouvert | **Démarrer le suivi à l’ouverture du jeu** |
| Commencer le suivi dès le chargement de l’interface du tracker | **Démarrer le suivi à l’ouverture du tracker** |

Pour ouvrir le tracker en arrière-plan et commencer le suivi avec le jeu, activez les deux premiers réglages. Après un arrêt manuel du suivi, le deuxième réglage attend la prochaine ouverture du jeu.

### Affichage pendant le suivi

Dans **Configuration → Overlay en jeu**, l'overlay facultatif affiche le mode détecté, les joueurs Steam actuellement détectés avec leur ping disponible et le dernier événement du suivi. Pour les nouveaux utilisateurs, « Affichage de l’overlay » est réglé sur la capture active avec le jeu au premier plan. Les installations existantes conservent leur mode d’affichage. Les autres choix permettent d’afficher l’overlay pendant une capture active même lorsque le jeu est en arrière-plan, tant que le suivi est lancé même en attente de capture, lorsque le jeu est au premier plan, lorsque sa fenêtre n’est pas réduite, ou tant que le tracker est ouvert. Les modes autorisant l’arrière-plan peuvent afficher l’overlay au-dessus des autres fenêtres. L'overlay est activé par défaut et peut être désactivé dans les réglages ; il ne prend pas le focus et laisse passer les clics. La fenêtre est externe au jeu et ne modifie pas celui-ci. Utilisez le jeu en mode fenêtré ou sans bordure : le plein écran exclusif peut masquer l'overlay. Les joueurs Steam ne sont pas nécessairement les personnages identifiés par l'OCR.

L’overlay se place par défaut en haut à droite de la zone de jeu, sous la barre de titre en mode fenêtré. Il reste dans le coin choisi quand vous déplacez la fenêtre, la redimensionnez ou la faites passer sur un autre écran.

Cette section permet de choisir l’un des quatre coins de la fenêtre du jeu, la largeur de l'overlay, la transparence et la couleur du fond, la transparence, la couleur et la taille du texte, l'arrondi et la couleur des bordures, ainsi que les informations à afficher. Le contour extérieur peut aussi être masqué. Elle permet aussi de régler les avatars, les dimensions et l'espacement des cartes et les couleurs du ping. La transparence du fond et celle du texte sont indépendantes. Avec le style « Avec bandeau », les victoires sont vertes et les états normaux du suivi sont dorés, comme dans le suivi principal ; le style « Minimaliste » conserve la couleur de texte configurée. Les réglages sont conservés localement et appliqués pendant le fonctionnement du tracker. Les avatars des joueurs détectés sont récupérés par Steamworks, mis en cache en mémoire et remplacés par une silhouette s'ils sont indisponibles. La durée de connexion commence à la première observation par le tracker ; elle repart si la détection est interrompue. Lorsque son affichage est activé, le nombre de rencontres indique si les données sont indisponibles.

Les options « Informations des joueurs » s'appliquent aux cartes de l'overlay et de l'application, à l'exception du rôle, dont le libellé concerne uniquement l'application, et du nom, du pays et du ping, dont les options concernent uniquement l'overlay. Dans l'application, ces trois informations restent affichées lorsqu'elles sont disponibles. Dans l'overlay, le rôle reconnu est indiqué par la couleur de la carte : allié, hôte et duelliste dorés, chasseur bleu, envahisseur rouge et allié adverse pourpre. L'association utilise les notifications confirmées et, lorsque leurs noms correspondent, un seul joueur Steam de ce nom. Lorsqu’un seul joueur Steam est détecté, le tracker peut aussi l’associer à un allié invoqué, à l’envahisseur d’une défense ou à l’hôte du monde envahi, même si son nom Steam diffère du nom en jeu. Le nom en jeu est présenté séparément : il apparaît seul dans l’overlay et avec le signe ≈ dans l’application. Cette association reste probable et limitée à la session ; elle ne modifie ni les identifiants Steam ni les noms de personnage. Si les joueurs présents sont déjà identifiés comme alliés en défense, le seul nouveau joueur Steam peut être associé à la notification confirmant l’arrivée d’un envahisseur. Une notification confirmée qui précède le profil Steam peut attendre celui-ci jusqu’à dix secondes ; ce délai n’est pas une attente obligatoire avant identification. Une connexion nouvellement observée dispose de sa propre fenêtre de rapprochement de 60 secondes. Les associations établies sont conservées tant que leur contexte reste valide. En défense, un chasseur n’est associé qu’après l’identification d’un envahisseur encore présent ; pour déduire son identité sans correspondance de nom, un seul nouveau joueur Steam distinct doit être apparu depuis cette identification, avant la notification confirmant l’arrivée du chasseur. Une invocation en cours ne confirme pas son arrivée. En duel d'arène, l'unique participant Steam observé et encore connecté est présenté comme duelliste si aucun autre pair n'a rendu la rencontre ambiguë. Les cartes dont le rôle est inconnu gardent leur couleur neutre. Le libellé du rôle dans l’application peut être masqué dans les réglages ; la couleur reste visible dans l’overlay. La ligne facultative avec le drapeau et le nom du pays indique le pays estimé à partir de l'adresse réseau si elle est disponible, et non la langue du joueur ; elle peut manquer ou être inexacte, notamment en cas de relais ou de VPN.

Dans Joueurs, le pseudo d’un profil Steam valide ouvre directement son profil dans un nouvel onglet. Sa fiche propose aussi les boutons « Profil Steam » et « Page du joueur », qui ouvrent chacun un nouvel onglet. La page du joueur utilise le site configuré pour cette installation et peut ne pas exister si le profil n’y est pas connu. Dans Joueurs, les avatars Steam observés sont conservés chiffrés localement avec l'historique. Le cache accueille au minimum 2 048 profils et sa capacité augmente si nécessaire pour conserver les profils de l'historique actif présents lors de la récupération initiale, ainsi que les avatars déjà en cache. Si cette capacité est ensuite atteinte, les images les plus anciennes sont retirées sans supprimer les rencontres. Une silhouette apparaît lorsqu'un avatar manque. L'archivage conserve les avatars associés ; la purge ou la rétention retire les images qui ne sont plus liées à aucun événement actif ou archivé.

Les noms en jeu rapprochés d’un compte Steam pendant le suivi sont conservés avec la rencontre et affichés comme pseudos possibles. Si aucun nom en jeu n’est reconnu lors d’une rencontre ultérieure, le dernier nom mémorisé peut apparaître précédé de « ≈ » ; il ne constitue pas une preuve d’identité ni de rôle. Les noms suivent l’isolation par personnage et les autorisations de synchronisation des rencontres.

Une seule fois par installation, le tracker récupère progressivement en arrière-plan les avatars manquants des profils Steam déjà présents dans l'historique actif au premier lancement de cette version. Il réutilise les images en cache et le lecteur Steam existant, sans ouvrir le jeu ni Steam. Si le jeu, Steam ou la détection P2P n'est pas disponible, il attend ; une interruption du tracker ne fait pas recommencer les profils déjà traités. Les demandes sont espacées, partagées avec la page Joueurs et limitées ; un avatar indisponible après trois essais espacés est considéré comme traité et conserve sa silhouette. Les profils découverts après le début de cette opération continuent d'utiliser le fonctionnement habituel. Une fois tous les profils du lot traités, cette récupération unique ne se relance plus aux démarrages suivants.

Dans l'historique d'une fiche Joueurs, l'icône de capture ouvre la visionneuse et ses flèches parcourent les captures associées à ce joueur. Les images sont chargées une par une. Pour un profil Steam, l'icône n'apparaît que lorsqu'une capture peut être associée à la rencontre sans ambiguïté à partir des données enregistrées ; toutes les observations Steam n'ont pas de capture correspondante.

Le journal des rencontres charge les joueurs par lots de 30. Dans Joueurs, ouvrir les détails d'un joueur referme automatiquement la fiche précédente, à la souris comme au clavier. Lorsqu'une actualisation ou l'expiration de la liste impose de reprendre les lots, les lignes restent affichées jusqu'à la fin du chargement. Les fiches inchangées, l'ouverture de la fiche consultée et la position de lecture sont conservées ; un échec garde la liste consultable et affiche une erreur. Les changements de personnage ou de filtre ouvrent une nouvelle liste.

La page **Joueurs** présente dès l’ouverture le bilan cumulé de toutes les fiches qui correspondent aux filtres, même si seules les 30 premières lignes sont chargées. Le graphique circulaire montre le taux de victoire et la répartition des résultats. Les barres par mode comptent toutes les activités des profils retenus, y compris les observations sans résultat. Les profils Steam et les pseudos en jeu restent distincts. Un même combat peut donc figurer sur plusieurs fiches.

Chaque ligne indique la dernière rencontre et le bilan face à ce joueur. Une barre sous les résultats montre la part des victoires, des défaites et des égalités. Un tiret indique une valeur inconnue ou une égalité non applicable. Sur une fenêtre étroite, les résultats passent sous le pseudo avec leurs libellés.

Cliquez sur une ligne ou utilisez le clavier pour ouvrir la fiche. Le taux de victoire est calculé sur les combats dont le résultat est connu. Les repères montrent les dix derniers résultats disponibles, du plus ancien au plus récent, même s’ils précèdent les 20 premières activités affichées. Pour un profil Steam, seuls les duels en arène entrent dans ce bilan. En l’absence de résultat attribuable, la fiche indique la répartition de toutes les activités par mode. Elle donne aussi accès aux catégories, aux rencontres et à leurs captures.

Le pays indiqué est une estimation pour la connexion Steam. Il ne permet de déduire ni la nationalité du joueur ni son personnage en jeu. Seul le code pays accompagne les observations autorisées à être synchronisées vers l’annuaire. Cet export ne contient aucune adresse réseau.

Le volet **Filtre** regroupe la recherche, le tri et les filtres. Les filtres s’appliquent immédiatement et peuvent être réinitialisés sans modifier le tri, les favoris ni les catégories enregistrées. Le filtre Pays propose les pays connus du personnage courant, avec leurs drapeaux et noms traduits, y compris ceux des pages encore à charger. Il se combine avec la recherche et les autres filtres. « Tous les pays » rétablit la liste complète. Un changement de personnage ou de périmètre remet ce filtre à zéro.

La page Joueurs permet aussi de créer des catégories personnelles avec une couleur, d'en attribuer plusieurs à un joueur et de marquer des favoris. Les anciennes catégories « Ami », « Rival » et « Partenaire » restent accessibles lorsqu'elles ont déjà été attribuées ; elles ne sont plus créées par défaut. Dans une fiche, le menu « Assigner une catégorie » apparaît lorsqu’au moins une catégorie personnelle existe et permet d’en sélectionner plusieurs ; chaque choix est enregistré automatiquement. Les anciennes attributions restent conservées et leurs tags restent visibles même si aucune catégorie personnelle n’existe. Une catégorie personnelle ou une ancienne catégorie peut être supprimée depuis son tag : les joueurs concernés perdent cette catégorie et conservent leurs autres catégories et leurs favoris. La suppression est refusée si la catégorie est également utilisée par un autre personnage ou dans des données non attribuées. Les tags automatiques « Ami Steam » et « Utilisateur du tracker » ne peuvent pas être supprimés. Ces choix sont conservés localement dans les paramètres et restent distincts pour un personnage reconnu et un profil Steam, même si leurs noms sont identiques. Ils restent enregistrés lors de l'archivage ou de la purge de l'historique ; la fiche réapparaît si le joueur est observé à nouveau.

Le nombre de rencontres est calculé localement à partir des observations de connexions Steam enregistrées dans l'historique actif et ses archives. Une rencontre restaurée n'est comptée qu'une fois ; la connexion actuelle peut être incluse. Une reconnexion peut constituer une nouvelle observation, qui ne correspond pas nécessairement à un combat. Aucun appel au classement n'est nécessaire pour ce compteur.

Dans Joueurs, le tag automatique « Utilisateur du tracker » identifie les profils Steam de l'historique qui sont publiquement associés à un participant visible dans le classement. Lorsque la participation au classement et l'option d'identification des utilisateurs du tracker sont activées, les SteamID concernés sont comparés au service par lots. Un profil non identifié peut simplement être indisponible, ne pas partager son Steam ou ne pas encore avoir été vérifié ; son absence de tag ne prouve pas qu'il n'utilise pas le tracker. Les cartes Steam de l’overlay et de l’application réutilisent aussi ces confirmations publiques pour le personnage actif, en complément de leur vérification privée existante. Les deux vérifications restent soumises aux autorisations et ne donnent un badge que pour une correspondance positive. Les tags personnels et les favoris restent indépendants. Pour les nouvelles rencontres d’une défense confirmée, lorsque les autorisations existantes du classement et du personnage le permettent, le tracker peut transmettre au seul site local l’hôte du monde et le rôle probable d’envahisseur identifié pendant la session, sans attendre son résultat. Ces preuves restent liées à la rencontre et sont retirées lorsque leur contexte devient incohérent. À la mort reconnue d’un envahisseur, un résultat personnel estimé peut être associé au joueur identifié comme envahisseur (défaite) et aux alliés ou chasseurs identifiés encore présents (victoire). Les associations et les résultats incertains restent inconnus ; ils ne sont pas reconstruits pour les anciennes rencontres. Chaque décès distinct peut produire ses propres signalements : ceux de trackers différents ne sont pas dédupliqués entre eux. Ces estimations ne modifient pas les statistiques officielles des personnages. Le package Store et le site public ne reçoivent pas cette synchronisation locale.

Pour les cartes en direct, le remplacement initial du SteamID par le pseudo Steam conserve le rôle déjà associé. Après identification des participants présents en défense, un nouveau joueur Steam unique peut être rapproché pendant 60 secondes d’une notification confirmée d’allié ou d’envahisseur, sans réattribuer les rôles déjà connus. Un joueur dont le départ est confirmé est exclu des nouveaux rapprochements jusqu’à sa déconnexion Steam ; une réinvocation confirmée du même allié peut rétablir son association précédente si elle reste unique. Un changement de monde ou une liste ambiguë invalide le rapprochement. Le journal distingue une nouvelle arrivée après un départ confirmé des images répétées de la même notification. La lecture OCR complémentaire concerne les notifications reconnues d’arrivée ou de départ d’allié, d’arrivée d’envahisseur et de chasseur, avec accord des noms et types d’événements ; elle ne permet pas de retrouver un texte illisible dès la première lecture. Les textes de chasseur qui ne distinguent pas son invocation de son arrivée restent ambigus.

Au chargement reconnu d’une invasion, les rôles du monde précédent sont effacés. Une notification d’autre envahisseur n’est rapprochée d’un profil Steam qu’après identification de l’hôte ; si son identité reste ambiguë, le rôle reste inconnu.

Les notifications d’allié et d’envahisseur conservent les candidats Steam présents dès leur première lecture, pendant au plus 15 secondes avant confirmation OCR. Les notifications confirmées dont les profils sont déjà visibles restent disponibles jusqu’à 60 secondes après cette première lecture, sans prolongation par les images répétées. Elles sont rapprochées ensemble : seule une association commune à toutes les correspondances possibles est retenue. L’arrivée rapide d’un envahisseur ne fait donc plus perdre les indices déjà lus sur l’allié. Deux anciens profils peuvent rester inconnus tout en permettant d’identifier une troisième arrivée distincte, si deux notifications confirmées permettent d’exclure les deux premiers. L’ordre du tableau Steam ne constitue jamais une preuve. Un texte non confirmé, une notification manquante, des connexions groupées sans indice distinctif, une coupure ou un changement de monde laissent les associations ambiguës sans rôle.

En défense, si un chasseur est confirmé avant son apparition dans Steam, son arrivée peut être conservée pendant 10 secondes lorsque l’envahisseur est déjà identifié et qu’aucun autre profil n’est inconnu. Son rôle est associé seulement si les observations permettent un rapprochement unique ; une invocation seule ne confirme pas son arrivée.

Pour éviter de perturber les captures, l'overlay reste masqué si Windows ne confirme pas son exclusion des captures ; cette fonction nécessite Windows 10 version 2004 ou ultérieure. Le rendu, l'exclusion avec le système de capture du tracker, la compatibilité avec l'anti-triche et celle du package Store doivent encore être vérifiés en jeu et sur une installation Store réelle.

### Capture et reconnaissance

Si la capture de fenêtre produit une image noire ou presque noire, le tracker essaie immédiatement la capture d'écran de secours lorsque le jeu est au premier plan. Il écarte aussi les images de secours noires avant la reconnaissance du texte. Si le lecteur de fenêtre reste noir pendant une seconde alors que la capture de secours montre le jeu, le tracker relance le lecteur. En arrière-plan, la capture d'écran de secours reste désactivée.

Le lecteur Windows attend la première demande avant de démarrer la capture pour ne pas perdre l’unique image d’une fenêtre immobile. Si le jeu et la capture de secours affichent tous les deux du noir, il reste actif pendant la transition. Après une capture réussie, si Windows cesse de fournir des images et que la zone du jeu au premier plan reste inchangée, le tracker conserve la demande en cours jusqu’à 15 secondes d’immobilité. Si le jeu bouge alors que le lecteur ne répond plus, ou si ce délai expire, le tracker signale l’échec selon les réglages habituels et remplace le lecteur dès l’analyse suivante. Les échecs de démarrage répétés conservent leurs délais de reprise.

Les messages du jeu utilisés pour la reconnaissance proviennent du dépôt [HigorFr/Elden-Ring-Unpacked-msg](https://github.com/HigorFr/Elden-Ring-Unpacked-msg), dérivé de [elden-ring-data/msg](https://github.com/elden-ring-data/msg). Le tracker utilise une sélection de 66 messages pour chacune des 15 langues ; la provenance et les limites de vérification sont détaillées dans [application/locales/README.md](application/locales/README.md).

Dans **Configuration → Capture**, la détection automatique de la zone de notification est active par défaut. Elle cherche les messages reconnus et prévoit une hauteur suffisante pour deux lignes ; si elle ne peut pas situer le message, elle analyse la zone centrale de l'image. Après reconnaissance d’une notification sur deux lignes, elle fixe automatiquement la zone : les messages suivants sur une seule ligne ne la modifient pas. Le passage entre Windows Graphics Capture et la capture de secours conserve ce verrouillage si la fenêtre sans bordure couvre exactement le même écran. Si le cadrage de la capture change, la détection reprend. Vous pouvez aussi désactiver le mode automatique pour définir les limites manuellement.

L'aperçu et le test OCR utilisent une notification reconnue sur deux lignes. Si aucun exemple n'est disponible, démarrez le suivi et attendez une notification de ce type. Le test ne modifie pas les statistiques. Le dernier exemple est chiffré et conservé localement après le redémarrage.

L'écran contenant la fenêtre du jeu est détecté automatiquement. La reconnaissance dépend aussi de la langue sélectionnée et de la visibilité des notifications.

### Profil et connexions Steam

Au démarrage, le tracker recherche les sauvegardes PC dans `%APPDATA%\EldenRing`, puis copie le dossier du compte Steam choisi dans `game_save_snapshots` à côté de sa base de profil. Il lit uniquement cette copie et ne modifie pas la sauvegarde du jeu. Plusieurs comptes exigent un choix explicite. Si la copie ou sa lecture échoue, actualisez la liste depuis **Personnage** ; le suivi attend un personnage valide.

En cas de problème de participation, ouvrez **Configuration → Classement en ligne**, cliquez sur **Copier le diagnostic** et attendez la confirmation. Faites ensuite **Ctrl+V** dans la conversation Steam. Si le navigateur refuse la copie, le tracker sélectionne le texte pour vous permettre de faire **Ctrl+C**. Le lien **Consulter** ouvre le rapport local `/diagnostics/participation` dans un nouvel onglet.

Si la fenêtre d'autorisation du personnage est ouverte, dépliez **Diagnostic** pour copier le rapport sans fermer la fenêtre. La copie inclut alors trois précisions sur cette fenêtre, à savoir un éventuel changement de personnage, la disponibilité du bouton **Oui, autoriser** et le dernier code d'erreur de la demande.

Le rapport résume la dernière lecture de la sauvegarde, la sélection du personnage, les blocages du suivi, les autorisations et le dernier état de synchronisation connu. Il ne contient ni pseudo, ni identifiant Steam, ni jeton, ni chemin de fichier. Il ne change aucun réglage et ne vérifie pas en direct la présence du personnage sur le site. Une valeur `unknown` ou `unavailable` indique que l'information manque.

Pour ouvrir une page de diagnostic manuellement, gardez le tracker lancé. Dans la barre d'adresse de son navigateur, conservez exactement le nom d'hôte et le port affichés puis remplacez le chemin par `/diagnostics/participation`, `/diagnostics/characters` ou `/diagnostics/log`. Un clic depuis Steam peut être refusé (`403 Forbidden`). La page des personnages donne les codes de la dernière actualisation jusqu'au prochain essai ou au redémarrage. Celle du journal ne montre que les entrées reconnues. Aucun de ces résumés n'est envoyé automatiquement.

`/diagnostics/log/raw` permet de consulter au maximum les 64 derniers Kio du journal brut local. Il peut contenir des chemins, des noms ou d'autres informations personnelles : vérifiez son contenu avant de le partager. Ces pages nécessitent la session locale du tracker. Elles ne modifient pas les sauvegardes et ne remplacent pas une recherche de la cause ; certains journaux ou événements peuvent être absents.

Pour les erreurs HTTP transmises par le système de diagnostic existant, le code numérique et, pour certains refus connus de synchronisation des observations, un motif technique issu d'une liste fixe permettent de distinguer les cas sans transmettre la réponse complète du service. Les autorisations et limites habituelles des signalements continuent de s'appliquer ; les anciens rapports ne contiennent pas rétroactivement ces précisions.

Les nouveaux diagnostics de délai du lecteur Steam distinguent un état actif sans observation récente d'une attente trop longue à la fermeture du lecteur. Ils ne prouvent pas à eux seuls que le processus est bloqué ; les rapports antérieurs ne précisent pas cette phase.

Choisissez un personnage parmi les emplacements occupés, puis utilisez **Personnage** après avoir arrêté le suivi pour en changer. Le nom, le niveau et la classe de départ proviennent de la sauvegarde ; celle-ci ne décrit pas nécessairement la classe actuelle du personnage. L'arme principale est déterminée depuis la main active de la sauvegarde copiée ; actualisez les personnages après une sauvegarde du jeu pour obtenir une modification d'équipement. Les noms sont disponibles dans les 15 langues du jeu, avec un repli en anglais pour les autres langues de l'interface. Un équipement incohérent ou absent du catalogue reste indisponible. La source et les limites du catalogue sont décrites dans [application/locales/weapon_names.README.md](application/locales/weapon_names.README.md).

Après un changement de pseudo en jeu, actualisez les personnages. Le nom affiché est lu dans les données du personnage, même si le résumé de la sauvegarde contient encore un autre nom. Le compte, l’emplacement, la classe, le niveau et le temps de jeu servent d’indices, mais ne prouvent pas à eux seuls l’identité : pour conserver les statistiques d’un personnage renommé, choisissez son ancien profil enregistré et confirmez explicitement l’association. Un emplacement peut avoir été réutilisé pour un autre personnage.

La carte affiche séparément le temps de jeu lu dans cette copie et le temps de fonctionnement du tracker avec le personnage sélectionné. Les anciennes sessions globales peuvent être associées une seule fois à l'ancien profil si un personnage correspond sans ambiguïté au nom et au niveau enregistrés. Si plusieurs personnages possèdent déjà des durées distinctes, ou si les compteurs sont incohérents, le temps global ne leur est pas attribué. Si seul le profil historique possède déjà une durée, le rapprochement avec le total global peut inclure des périodes sans personnage sélectionné, qui ne peuvent pas être distinguées. Le résumé indique aussi les combats associés au profil et son choix individuel de participation au classement. L'indication « Oui » ne confirme pas que la synchronisation ou la publication est terminée.

Les anciens scores et l'avatar sont associés automatiquement si un seul personnage de la sauvegarde correspond au nom et au niveau de l'ancien profil. En cas de correspondance absente ou ambiguë, la sélection reste manuelle et la vérification du pseudo protège les données existantes. Les anciens scores ne peuvent pas être répartis automatiquement entre plusieurs personnages. Chaque personnage possède ensuite ses propres statistiques par mode, captures, rencontres, historique et image de profil confirmée. Lors de la mise à jour, les enregistrements antérieurs sont associés une seule fois au personnage principal déjà identifié pour les anciens scores. Si cette association n'est pas encore disponible, ils sont conservés et l'attribution attend sa résolution. Les données sans personnage identifiable créées après cette transition restent consultables séparément en lecture seule. Si une ancienne préférence de joueur entre en conflit avec une préférence déjà enregistrée pour le personnage principal, l'ancienne valeur est conservée séparément plutôt qu'écrasée. Les graphiques d'un personnage utilisent uniquement ses captures.

Les copies successives sont conservées dans le dossier de données du tracker et peuvent contenir des informations personnelles. La disponibilité de ce dossier et l'accès à la sauvegarde d'origine doivent encore être vérifiés avec un package Microsoft Store installé. Le classement par personnage nécessite la version correspondante de l'API du site ; le serveur en production n'est pas modifié par l'installation de ce code.

Dans **Configuration → Profil**, après avoir sélectionné un personnage issu d’une copie de la sauvegarde du jeu, la capture permet de récupérer son avatar. Elle lit aussi le pseudo et le niveau à l'écran pour vérifier qu'il s'agit du bon personnage ; vérifiez l'aperçu avant d'enregistrer, car l'OCR peut se tromper. Le guide présente les étapes et un schéma indicatif : dans Elden Ring, ouvrez le menu du jeu, puis ses paramètres, et sélectionnez le dernier onglet à droite sans confirmer la sortie. Gardez le jeu au premier plan quelques secondes ; si la lecture n'est pas terminée, revenez au même écran du jeu. Les libellés peuvent varier selon la langue du jeu. Sans personnage sélectionné, l'ancien profil utilise encore les trois informations capturées.

Dans **Configuration → P2P**, l'activation automatique du journal Steam est proposée par défaut. Lorsque la détection P2P est active, le tracker demande au client Steam d'activer son journal au démarrage ou après un redémarrage de Steam. Désactivez cette option pour utiliser la configuration manuelle ; la commande reste disponible dans la section P2P.

Le diagnostic P2P distingue l’état de la demande automatique et l’observation du fichier : absent, non vérifiable avec les droits du processus principal, en attente d’une modification récente ou modification observée. Ce contrôle examine uniquement les métadonnées et l’ouverture en lecture, sans lire le contenu du journal ; il ne prouve ni que le filtre Steam demandé est actif, ni que tous les joueurs seront détectés. Un journal silencieux peut simplement ne pas encore avoir été alimenté. Le lecteur utilisé pour le ping avancé peut avoir des droits différents en développement. Le tracker envoie au plus une demande automatique par session Steam : un délai dépassé ou un code d’erreur après lancement ne prouve pas que Steam ne l’a pas reçue. Seul un échec certain avant le lancement peut être retenté automatiquement, au maximum trois fois à deux minutes d’intervalle et sans nouvelle demande d’élévation. Une nouvelle session Steam déclenche une nouvelle demande. Un refus Windows n’est jamais relancé automatiquement ; la commande manuelle reste disponible.

Si des joueurs sont déjà connectés au lancement du tracker, le lecteur examine les événements récents du journal Steam et vérifie leur connexion actuelle auprès de Steam avant de les afficher. Cette reprise dépend du journal : si leur arrivée n'y a pas été enregistrée ou ne figure plus dans les 8 Mo les plus récents, elle ne peut pas les retrouver avant une nouvelle connexion.

Pour participer au classement, [autorisez votre personnage, acceptez les conditions et connectez Steam](#configuration-du-classement-en-ligne-développement). Si la confirmation automatique échoue, saisissez dans le tracker le code temporaire affiché par le site. Ne partagez jamais ce code. Le partage du lien vers le profil Steam est facultatif. Son activation ou son retrait prend effet à la prochaine synchronisation réussie.

Après accord, les statistiques locales existantes sont reprises une fois pour chaque mode. Les débuts et résultats détectés ensuite, leur mode et leur date sont conservés localement en attente puis transmis au serveur, qui calcule les scores. Les envois sont réessayés sans être comptés deux fois après une interruption. Si les compteurs du serveur dépassent les données locales, la reprise s'arrête pour éviter d'écraser les données. Ces contrôles ne prouvent pas qu'un combat envoyé par un client modifié a réellement eu lieu.

Si vous avez perdu l'accès à une ancienne installation, activez la participation puis utilisez **Récupérer une installation** dans cette même section. Confirmez à nouveau le compte Steam avec le code affiché et choisissez l'installation publiée à récupérer. Son ancien jeton sera révoqué, son score sera conservé et les combats en attente seront envoyés à la prochaine synchronisation.

Au démarrage du suivi, les versions de développement et Store demandent automatiquement la mesure avancée du ping. Windows peut demander une autorisation administrateur. Si Elden Ring se ferme ou plante et que le suivi reste actif, le tracker suspend la mesure et garde le processus déjà autorisé en attente. Au retour du jeu, il reprend la mesure sans nouvelle demande et sans réutiliser les anciens pings.

Une nouvelle autorisation peut être nécessaire si le processus de mesure s'est arrêté, si vous avez désactivé la détection P2P ou si vous avez quitté le tracker. Après un refus, le tracker ne renouvelle pas la demande pendant ce suivi. Pour réessayer manuellement une fois le jeu ouvert, utilisez **Configuration → P2P → Activer la mesure des pings**.

Le lecteur Steam reste actif pendant la demande. Après un refus ou un échec, le tracker utilise le ping Steam lorsqu'il est disponible. Certaines connexions ne fournissent aucune mesure. Une adresse affichée peut être celle d'un relais et sa géolocalisation est indicative.

### Comprendre la qualité de la connexion

Dans **Configuration → Overlay en jeu → Informations des joueurs**, quatre réglages indépendants s’appliquent aux cartes du tracker et de l’overlay. Ils sont activés par défaut. Les calculs restent en mémoire, sans requête réseau supplémentaire. Ils décrivent la liaison entre les deux joueurs et ne permettent pas d’attribuer un ralentissement à l’un des deux.

- **Risque de latence** affiche une pastille après cinq mesures. Le risque augmente dès qu’un indicateur se dégrade. Deux mesures successives doivent confirmer une amélioration.
- **Stabilité** indique la régularité des dix dernières mesures de ping disponibles. Le tracker retient le plus grand écart-type entre sa série et celui du lecteur avancé quand ce dernier est disponible.
- **Pics de latence** compte les mesures supérieures d’au moins 60 ms à la médiane de la série. Par exemple, « 2/10 » signifie que deux des dix dernières mesures ont atteint ce seuil.
- **Paquets reçus dans l’ordre** indique la proportion annoncée par Steam. Si les deux sens sont connus, la carte affiche la valeur la plus faible. La ligne disparaît en l’absence de données. Le désordre des paquets peut aussi faire baisser ce pourcentage.

Le niveau affiché correspond au risque le plus élevé parmi les critères disponibles. Ces seuils sont des repères pour la connexion en cours.

| Risque | Ping médian | Écart-type | Pics | Paquets reçus dans l’ordre |
|---|---:|---:|---:|---:|
| Très faible | < 80 ms | < 10 ms | 0 | ≥ 99 % |
| Modéré | 80 à moins de 130 ms | 10 à moins de 25 ms | 1 | 97 à moins de 99 % |
| Élevé | 130 à moins de 180 ms | 25 à moins de 50 ms | 2 | 94 à moins de 97 % |
| Très élevé | ≥ 180 ms | ≥ 50 ms | 3 ou plus | < 94 % |

Le lecteur avancé distingue les nouvelles mesures même si le ping reste identique. Pour le ping Steam seul, chaque relevé contient l’estimation courante de Steam. Après dix secondes sans nouvelle mesure, le risque redevient indéterminé. Un changement de source ou le départ du joueur réinitialise la série.

### Historique et archives

Dès l’ouverture de la page **Historique**, les compteurs et les graphiques couvrent tout l’historique du personnage ou de l’archive consultée, en tenant compte des filtres. Seul le tableau charge ses lignes par groupes de 30. Le graphique circulaire répartit les événements par catégorie. Les barres montrent leur évolution dans le temps avec les mêmes couleurs. Un combat peut produire plusieurs événements, par exemple une détection et une rencontre Steam.

Cliquez sur une catégorie de la légende pour la sélectionner, puis à nouveau dessus pour retirer ce filtre. Cliquez sur une barre pour rejoindre directement l’événement le plus récent de cet intervalle. Si la période se situe au-delà des lignes déjà chargées, **Événements récents** permet de revenir en tête du tableau. Au clavier, utilisez les flèches gauche et droite puis Entrée. Le volet **Filtre** permet de choisir une catégorie, un type, des dates ou de rechercher un texte ou un joueur. La recherche peut prendre plus de temps dans un historique volumineux, car les textes sont chiffrés.

Les en-têtes du tableau restent visibles pendant le défilement. Sur une fenêtre étroite, chaque événement se lit sur plusieurs lignes. Les liens ouvrent les fiches **Joueurs**. Un tiret indique une information absente. Une rencontre Steam ne prouve pas à elle seule le rôle du joueur. Les nouveaux résultats reconnus sont enregistrés pour les événements futurs, sans modifier les anciens.

Dans **Configuration → Données du tracker → Données de l’historique**, la taille correspond à l'espace alloué aux événements actifs et à leurs index lorsque SQLite fournit cette mesure ; sinon, elle est estimée à partir des données enregistrées.

Arrêtez le suivi avant de purger ou d'archiver l'historique actif. Ces opérations concernent le personnage sélectionné : l'archivage retire ses événements de la liste active et les conserve chiffrés dans la même base locale, y compris les rencontres Steam. La restauration ajoute les événements absents sans écraser les événements déjà présents et conserve l'archive. Les autres personnages sont préservés. Les données non attribuées et leurs archives sont consultables séparément en lecture seule.

La purge retire également les rencontres Steam de la liste active des joueurs, mais ne supprime ni les archives, ni les captures, ni les statistiques cumulées. SQLite peut réutiliser l'espace libéré sans réduire immédiatement la taille du fichier.

Les durées de conservation des captures et de l'historique Steam sont désactivées par défaut. Si vous en activez une, les anciennes données sont supprimées au démarrage. La suppression des captures peut modifier les graphiques et certaines rencontres, sans modifier les statistiques cumulées.

Ces durées de conservation se règlent dans **Configuration → Données du tracker**. Une archive peut également être supprimée individuellement après confirmation et arrêt du suivi ; l'historique actif, les captures et les statistiques sont conservés.

## Mesure du nombre d’installations

Le code du package Store en préparation transmet à `https://eldenringpvp.com` un identifiant aléatoire créé localement au démarrage, puis un signal d’activité environ toutes les cinq minutes lorsque l’interface est utilisée ou que le suivi fonctionne, indépendamment de la participation au classement. Le serveur peut demander d’espacer ces envois. La version source ne transmet pas ce signal au site public. Le serveur conserve une empreinte de cet identifiant ainsi que les dates de première réception, de dernière réception et de dernière activité pour compter les installations et estimer celles qui sont actives. Ce compteur ne permet pas de connaître le nombre exact de personnes, ni les installations antérieures qui ne se sont pas encore signalées. Les données de combat et le profil ne sont pas inclus dans cette requête. Une nouvelle installation ou la suppression des données locales peut produire un nouvel identifiant. Les journaux techniques de l’hébergement peuvent contenir des données de connexion telles que l’adresse IP.

## Données locales et sauvegarde

En développement, les bases SQLite de profil, configuration, captures, historique et statistiques se trouvent dans `%APPDATA%\Elden Ring PvP Tracker\`. La version Store peut utiliser des fichiers privés au package sous `%LOCALAPPDATA%\Packages\<famille-du-package>\LocalCache\Roaming\Elden Ring PvP Tracker\`. Le tracker affiche les emplacements des bases dans Information → Dossier des données et peut les ouvrir depuis son icône de notification. Des images temporaires générées pendant le suivi peuvent aussi apparaître dans `application/` en développement. Ces fichiers personnels, les journaux et les environnements virtuels sont exclus du dépôt.

Pour une base déjà présente, la version Store peut utiliser son chemin privé s'il est le seul accessible ou s'il désigne le même fichier que le chemin habituel. Si deux copies différentes ou des fichiers SQLite associés incompatibles existent, elle conserve le chemin habituel : aucune copie n'est automatiquement remplacée ou fusionnée.

Pour sauvegarder vos données, consultez d'abord les emplacements affichés, arrêtez le tracker puis copiez chacun des dossiers indiqués. Les captures et historiques peuvent contenir des pseudos et des adresses réseau : protégez vos sauvegardes avant de les partager.

Une migration de chiffrement peut être préparée sur une **copie distincte**, sans modifier les données originales :

```powershell
.\.venv\Scripts\python.exe -m application.data_protection prepare "$env:APPDATA\Elden Ring PvP Tracker" "$env:USERPROFILE\Desktop\Tracker-copie-securisee"
```

Arrête d'abord le tracker. Le programme demande un mot de passe d'au moins 12 caractères et le confirme. Conserve-le séparément : il protège le fichier `data-key-recovery.json` qui accompagne la copie. Pour utiliser cette copie sur un autre PC, il faut y disposer du projet et de son environnement Python, puis exécuter `python -m application.data_protection restore-key "CHEMIN_DE_LA_COPIE"` et saisir le mot de passe. La clé d'accès au classement dépend de l'utilisateur Windows ; une reconnexion Steam ou la récupération d'installation peut être nécessaire.

**Ne remplace pas encore le dossier habituel par cette copie** si tu utilises une version Store ou une ancienne version du tracker : elles ne savent pas lire le nouveau format. La copie préparée nécessite une version reconstruite intégrant cette modification. L'original et les anciennes sauvegardes restent protégés par l'ancien chiffrement. Cette migration concerne les champs déjà chiffrés ; certaines données locales et certains fichiers restent lisibles en clair, donc protège aussi le PC et les sauvegardes.

Les statistiques d'utilisation sont enregistrées localement dans `usage_metrics.db`. Une session mesure la durée de fonctionnement du tracker, y compris en attente, et est mise à jour environ toutes les 30 secondes. Le temps par personnage est enregistré pendant que le tracker est ouvert et que ce personnage est sélectionné et reconnu ; il est également sauvegardé lors d'un changement de personnage et d'une fermeture normale. Une interruption forcée peut perdre les dernières secondes depuis l'enregistrement périodique. Le diagnostic présente aussi des mesures temporaires du processus courant ; les erreurs OCR techniques ne représentent pas un taux de reconnaissance.

## Version Microsoft Store

La construction et les vérifications du package sont décrites dans [store/README.md](store/README.md). L'ancien classement distant reste désactivé. Dans le code Store en préparation, le nouveau classement utilise exclusivement `https://eldenringpvp.com`, même si un ancien fichier de configuration contient une autre adresse ; la participation nécessite un consentement et une connexion Steam vérifiée. Les profils du classement s'affichent dans l'application après acceptation des conditions. Les packages Store existants et le tag GitHub `v1.0.3.0` peuvent différer de ce code : vérifier le contenu du package soumis avant d'en décrire les fonctionnalités. La mesure avancée du ping peut demander une autorisation administrateur, avec repli sur le ping Steam en cas de refus. Les données et l'installation du package doivent être testées séparément de la version de développement.

## Structure du projet

- `ELDENRING_Tracker.py` : serveur Flask/Waitress et icône de notification.
- `application/functions.py` : orchestration du suivi et des combats.
- `application/mode_stats.py`, `session_summary.py` : statistiques par mode et session.
- `application/detection_history.py`, `history_archives.py`, `player_sightings.py`, `players.py` : événements, archives et rencontres.
- `application/notification_region.py`, `notification_sample.py`, `profile_capture.py` : zone OCR, exemple de notification et capture du profil.
- `application/peer_tracking.py`, `steam_history.py`, `steam_overlay.py`, `steam_peers/` : informations Steam et réseau.
- `application/locales/` : messages du jeu, traductions et modèles OCR ; voir son [README](application/locales/README.md).
- `templates/index.html` et `static/` : interface et ressources.
- `tests/` : tests automatisés.

## Vérification

Depuis la racine :

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

Pour un fichier JavaScript modifié, `node --check static/nom-du-fichier.js` vérifie sa syntaxe si Node est installé. Complétez par des essais de l'interface et, pour l'OCR, par une partie adaptée. Les tests qui écrivent doivent utiliser des données et un `APPDATA` isolés.

Consultez les [consignes de travail](AGENTS.md), la [vérification des parcours pour la 1.0.23.0](docs/verification-parcours-1.0.23.0.md) et le [précédent audit de novembre](AUDIT.md).

### Configuration du classement en ligne (développement)

Dans **Configuration → Classement en ligne**, la fenêtre d’autorisation garde les choix visibles pendant la lecture de la sauvegarde. Si la copie manque ou si le jeu a sauvegardé entre-temps, le tracker tente de relire la sauvegarde du personnage sélectionné. Lorsque la copie change pendant la validation, il attend un nouveau clic sur **Oui, autoriser**. En cas de difficulté, utilisez **Actualiser les personnages** ou ouvrez **Diagnostic** au bas du texte de cette fenêtre. Ces codes locaux ne contiennent ni pseudo, ni identifiant de compte, ni jeton. Un lien ouvert depuis Steam peut être refusé par la protection de la session locale.

La participation au classement est facultative et désactivée par défaut. L’application fonctionne aussi hors ligne. Aucun profil ni événement de combat n’est transmis au classement avant l’acceptation des conditions et l’autorisation du personnage concerné.

1. Dans **Configuration → Classement en ligne**, sélectionnez le personnage si nécessaire. **Participer au classement** indique son choix individuel. Le rappel du volet droit donne accès à la même démarche.
2. Ouvrir la fenêtre laisse le suivi actif. Si un combat est en cours, attendez sa fin et cliquez sur **Réessayer**. Pour autoriser le personnage, cliquez ensuite sur **Arrêter le suivi** si le bouton apparaît, puis sur **Oui, autoriser**. Vous pourrez relancer le suivi avec **Start**. Le refus reste accessible pendant le suivi.
3. Acceptez les conditions du classement et connectez Steam. Si vous avez fermé la fenêtre après avoir autorisé le personnage, utilisez **Conditions du classement** pour reprendre. Un participant qui doit confirmer de nouvelles conditions peut également les consulter depuis cette rubrique.

L’ancien accord global est conservé uniquement pour le personnage historique déjà associé. Chaque autre personnage nécessite une décision explicite. **Non, garder local** bloque les futurs envois pour ce personnage et conserve ses statistiques locales. Une fiche déjà publiée peut rester en ligne. Pour arrêter la participation de toute l’installation, utilisez **Tous les personnages → Désactiver la participation**, puis choisissez de conserver ou de retirer les données publiées. Les profils des autres joueurs s’affichent après l’accord général. Le texte de consentement actuel est provisoire et doit être validé avant la mise en production.

La synchronisation indépendante des personnages lorsque le profil historique n'est pas autorisé nécessite aussi la version correspondante de l'API du site et sa migration de base de données. Sur une ancienne API, le tracker conserve les données locales et signale qu'une mise à jour du service est nécessaire.

Après le retrait de l'accord individuel d'un personnage, les combats restent enregistrés localement mais ne sont pas transmis au classement. Si l'accord est ensuite rétabli, les combats joués pendant cette interruption ne sont pas automatiquement rattrapés dans le classement ; les statistiques locales restent disponibles.

En développement, configurer uniquement une adresse HTTP locale, par exemple `http://127.0.0.1:8000`, dans `leaderboard-config.json`. Une configuration présente à la racine du projet est prioritaire sur celle du dossier de données, même si elle est vide ou invalide. Sans configuration valide, le classement est indisponible ; la version source ne se replie jamais sur le site public et rejette toute adresse distante. Ne pas placer la configuration dans `.venv`. Les envois vers l’ancien serveur et les services de présence et de rapports publics sont suspendus ; les demandes en attente restent conservées. Le code Store en préparation ignore ce fichier et refuse les requêtes vers toute autre adresse que le site public ; une demande déjà en attente sur un ancien serveur reste conservée, mais ne peut pas y être envoyée par la version Store. Un exécutable compilé sans marqueur de build Store ne contacte aucun de ces serveurs.

L’identité, les consentements, les statistiques initiales et la file de classement sont séparés par origine exacte. La version Store conserve son espace historique et chaque site local utilise un espace distinct. Changer de site ne transfère ni jeton, ni consentement, ni file. Une opération encore liée à une autre origine reste refusée (`server_changed`). Ne supprimez pas l’identité ou les files pour contourner ce contrôle. Dans la copie de test locale, l’import historique des rencontres Steam demande une autorisation explicite et reste limité aux personnages associés et autorisés. Dans une version Store disposant de cette fonction et d’un service compatible, seules les nouvelles rencontres observées après accord pour le personnage peuvent être transmises. Les rencontres antérieures à cet accord restent exclues.

Lorsque la participation est activée et Steam vérifié, la synchronisation transmet les événements de combat en attente ainsi que le pseudo, le niveau et l’avatar, au lancement du tracker, automatiquement dix minutes après la dernière synchronisation terminée, et à l’ouverture ou à l’actualisation du classement. La synchronisation automatique fonctionne tant que le tracker est lancé, même sans onglet ouvert. Le serveur calcule les scores à partir des événements ; les totaux des statistiques locales ne sont pas envoyés comme résultats. Les synchronisations ordinaires partagent un délai d’au moins 10 secondes après la fin de la précédente ; les retraits de consentement restent prioritaires et les délais plus longs demandés par le serveur sont respectés. La langue de jeu sélectionnée peut aussi être transmise dans le cadre de la participation ; elle apparaît avec un drapeau qui représente la langue, pas la nationalité. Un rechargement de la page ne déclenche pas de nouvelle synchronisation. Une installation est identifiée par un UUID et un jeton protégé par Windows pour l’utilisateur courant. Ce mécanisme ne prouve pas l’authenticité des résultats transmis. La désactivation propose de conserver les données publiées ou de les retirer : si le serveur est indisponible, le retrait reste en attente et est retenté au prochain lancement. Les statistiques locales ne sont pas supprimées.

À l’ouverture de l’interface, si la participation est active et les accords sont à jour, le tracker prépare en arrière-plan **Arène 1v1**, puis **Invasion** et **Monde envahi**. Pour chaque mode, il garde en mémoire toutes les fiches lues pour calculer les statistiques. Vous pouvez changer de page, afficher 5, 10 ou 20 joueurs et ouvrir les fiches déjà chargées sans nouvelle requête. Une recherche ou un tri différent prépare sa propre liste pour la vue en cours. La désactivation de la participation vide ces listes.

Le préchargement ne déclenche aucun envoi de résultats. Si vous choisissez un mode avant son tour, son chargement démarre immédiatement. Si un bilan a plus de cinq minutes à l’ouverture, il reste visible pendant son actualisation.

La fenêtre **Participer au classement** précise aussi les informations que vous autorisez pour ce personnage. Elles comprennent sa classe de départ, son niveau, l’identifiant de son arme et son temps de jeu, ainsi que la version et le type de compilation du tracker. Les caractéristiques du personnage proviennent de la dernière copie disponible de la sauvegarde. Une valeur inconnue reste vide. La sauvegarde elle-même, les captures de combat et les journaux ne font pas partie de cet envoi. Le partage de la langue garde son propre accord. Vous pouvez retirer votre accord pour le personnage pendant le suivi. L’envoi s’arrête et les demandes de suppression associées sont réessayées jusqu’à confirmation, y compris après un redémarrage.

La participation nécessite de connecter un compte Steam dans le navigateur. Après l'acceptation, la fenêtre de participation guide la connexion et indique son résultat ; l'état du compte apparaît aussi dans Configuration → Classement en ligne sans recharger la page. En cas de fermeture ou de blocage de la fenêtre Steam, la même fenêtre permet de réessayer ou d'annuler. Le site vérifie la réponse auprès de Steam : le tracker ne reçoit pas le mot de passe. L'identifiant Steam vérifié est conservé sur le serveur pour identifier l'installation ; la publication d'un lien vers le profil reste distincte et désactivée par défaut. Ce lien peut être retiré dans Configuration → Classement en ligne ; si le serveur est indisponible, le retrait est réessayé au prochain démarrage. Les anciens profils doivent reconnecter leur compte avant de réapparaître. La connexion Steam vérifie le contrôle du compte, pas l'authenticité des résultats de jeu déclarés par le tracker.

## Lancer le tracker à l’ouverture du jeu

Dans **Configuration → Général → Lancer le tracker avec Elden Ring**, choisissez **Oui** pour activer le lanceur Windows. L’option est désactivée par défaut. Le lanceur démarre immédiatement, puis à chaque ouverture de votre session Windows ; il vérifie la présence du processus `eldenring.exe` de votre session toutes les deux secondes, sans droits administrateur, sans lire la mémoire du jeu et sans modifier Steam. Il ouvre le tracker en arrière-plan, sans ouvrir le navigateur. Le suivi automatique reste soumis aux réglages de suivi et aux contrôles habituels du tracker.

Si le tracker est déjà ouvert, aucune autre instance n’est démarrée. **Quitter** reste respecté jusqu’à la prochaine ouverture du jeu, y compris après un redémarrage du lanceur. Une détection indisponible ne compte pas comme une fermeture du jeu. Un lancement en échec est retenté au maximum trois fois par session de jeu, avec 30 secondes entre les tentatives ; son état apparaît dans le réglage. Choisir **Non** arrête le lanceur et retire son démarrage automatique. Une désactivation imposée par Windows n’est jamais annulée automatiquement : réactivez le lanceur dans **Paramètres Windows → Applications → Démarrage** si nécessaire.

Pour la version de développement, compiler une fois le compagnon après récupération des sources :

```powershell
& application\game_launch_native\build-helper.ps1
```

Ce petit exécutable utilise le compilateur .NET Framework Windows déjà utilisé par le lecteur Steam ; il ne charge ni Python ni l’OCR pendant son attente. L’enregistrement de développement est limité à l’utilisateur et à cette copie du projet (`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`). Déplacer le projet nécessite de désactiver l’option avant le déplacement, puis de la réactiver dans la nouvelle copie. Les fichiers du lanceur se trouvent dans `%LOCALAPPDATA%\Elden Ring PvP Tracker\GameLauncher\dev-…` ; ils ne contiennent ni statistiques ni captures. La version MSIX emploie une tâche `StartupTask` et son propre `LocalState\GameLauncher`. Si l’application est déjà ouverte pendant la modification des sources, la quitter puis la rouvrir pour charger la nouvelle route Python.

### FAQ commune au tracker et au site local

Le catalogue `application/locales/faq.json` contient les 33 questions et leurs réponses dans les 30 langues de l’interface. Il couvre notamment les personnages, la migration des anciennes données, les sauvegardes, le démarrage avec le jeu, l’overlay, les pays, les utilisateurs du tracker, les sons et les mises à jour. Modifier ce catalogue, puis régénérer les traductions, les replis HTML et les réponses utilisées par les anciens modèles en cache :

```powershell
.\.venv\Scripts\python.exe application/tools/sync_faq.py --website "CHEMIN_DU_SITE_LOCAL"
.\.venv\Scripts\python.exe application/tools/sync_faq.py --website "CHEMIN_DU_SITE_LOCAL" --check
```

L’option `--website` est facultative pour travailler uniquement sur l’application. Elle synchronise les FAQ du site sans remplacer ses autres traductions, puis reconstruit ses catalogues de langue. `--check` signale un écart sans modifier les fichiers. Aucun accès aux données utilisateur ni déploiement n’est effectué. Le contrôle navigateur `tests/support/check_faq_sync.py` compare les textes affichés par un tracker isolé et le site local dans toutes les langues, y compris avec un ancien modèle HTML en cache.

### Capture Windows automatique et repli

Sous Windows 11, Windows Graphics Capture (WGC) est utilisé automatiquement, sans option dans Configuration → Capture. Le jeu peut rester derrière une autre fenêtre ; le mode fenêtré sans bordure est recommandé. Si WGC est indisponible ou échoue, le tracker revient à la capture classique au premier plan. Sous Windows 10, le suivi utilise directement la capture Python classique sans lancer WGC ; il suspend la reconnaissance lorsque le jeu n'est plus au premier plan. L’ancien choix enregistré est ignoré sans réécriture ni suppression des paramètres. L’API `/capture-backend` expose seulement l’état en lecture ; les anciens changements par POST sont refusés. Une installation déjà lancée doit être relancée hors combat pour charger cette politique Python ; l’option disparaît dès l’actualisation de l’interface.

Le composant `windows-capture==2.0.1` utilise l’API Windows dans un processus distinct, ciblé par HWND et identifiant de processus. Il n’injecte rien dans le jeu, ne lit pas sa mémoire et ne modifie aucun fichier du jeu. Les images passent uniquement par un pipe local borné, sans fichier de transit ni accès réseau. Un plantage du composant natif est isolé du tracker. Cela ne constitue pas une certification par l’éditeur de l’anti-cheat.

Une image absente, trop ancienne, répétée avec le même horodatage, entièrement noire ou de dimensions incohérentes n’est pas donnée à l’OCR. En cas d’échec, le tracker revient à la capture classique seulement si le jeu est au premier plan et si Steam ne masque pas le jeu. Il peut réessayer WGC après 30 secondes. Une fenêtre réduite et un overlay Steam détecté suspendent la lecture. Si Steam était ouvert avant Alt-Tab, le tracker attend un retour au jeu permettant de confirmer sa fermeture. Par défaut, l’overlay du tracker reste limité au jeu au premier plan. Les modes de visibilité autorisant l’arrière-plan peuvent aussi l’afficher au-dessus d’autres applications pendant la capture ou le suivi.

Sous Windows 11, la bordure de capture Windows est masquée par défaut après une demande d’autorisation officielle, sans réglage supplémentaire dans le tracker. Un refus, une règle système ou une autre application qui exige la bordure peuvent la laisser visible ; la capture reste disponible. Si Windows affiche une demande de consentement, le repli classique peut fonctionner pendant cette attente bornée. Le package Store déclare `graphicsCaptureWithoutBorder`. Le HDR et les différences de rendu/pilote doivent être vérifiés en jeu avant publication. Les notifications cachées par Steam ne sont pas récupérées et un message non rendu ne peut pas être reconstitué. La capture d’avatar dans Configuration → Profil garde son parcours au premier plan.

Retour d’urgence, après fermeture du tracker hors combat : définir `ELDEN_TRACKER_CAPTURE_BACKEND=screen` dans l’environnement du processus de lancement force le moteur classique pour le dépannage. Cette variable technique ne modifie aucune donnée et ne constitue pas une option de l’interface. Une copie des sources affectées doit être conservée avant cette expérimentation ; il ne faut pas réinitialiser le dépôt ni restaurer les bases pour revenir au moteur classique.

Vérifications ciblées :

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_capture_backend tests.test_capture_display tests.test_wgc_frames tests.test_wgc_integration
.\.venv\Scripts\python.exe tests/support/check_wgc_capture.py
.\.venv\Scripts\python.exe tests/support/check_capture_backend_ui.py
```

Le test natif ouvre uniquement deux fenêtres synthétiques et vérifie la capture derrière une fenêtre opaque, les nouvelles images, le redimensionnement et la perte du processus natif. `--exe CHEMIN_EXE` exerce le même protocole avec un exécutable compilé, sans démarrer son serveur ni ses bases. Les autres tests utilisent des données isolées. Ils ne remplacent pas un essai réel d’Elden Ring en ligne avec ses notifications et son anti-cheat.

Le 30 novembre 2026, un diagnostic WGC direct sur Elden Ring, avec l’overlay Steam affiché et confirmé par l’utilisateur, a reçu trois images fraîches de 1920 × 1080. Ces images contenaient les fenêtres Steam superposées au jeu, notamment sur la zone centrale : désactiver la pause du suivi ne permet donc pas de retrouver les notifications cachées dans cette configuration. La protection de production reste active. Les images privées ne sont pas conservées dans le dépôt.

`application/tools/diagnose_wgc_overlay.py --output DOSSIER_PRIVE_NEUF` permet de répéter cette observation avec accord de l’utilisateur, sans OCR, mutation des résultats, lecture des bases ou contrôle du jeu. Il contourne seulement la politique de pause du tracker dans ce processus de diagnostic ; il utilise la même capture Windows que le suivi. Le dossier de sortie doit être hors du dépôt et contient au plus trois images et un rapport. Ne pas le publier.

### Cadence OCR et aperçu

Le suivi n’ajoute aucun délai entre les analyses. Un processus OCR distinct conserve désormais le modèle Tesseract chargé pendant la session, via son [API officielle](https://tesseract-ocr.github.io/tessdoc/APIExample.html). Les modèles embarqués, la zone, les pixels, le mode de reconnaissance et les positions des mots restent les mêmes ; les résultats et l’adaptation sont effacés entre les images. Aucun modèle plus léger ni réduction de résolution n’est utilisé. Les événements restent traités séquentiellement, sans file d’images anciennes. Le processus est fermé à l’arrêt du suivi et remplacé lors d’un changement de langue.

Une panne, une bibliothèque indisponible ou un blocage du processus OCR provoque une nouvelle analyse de la même image par l’ancien lecteur Tesseract. Après dix secondes, la prochaine lecture principale peut relancer une fois le processus pour cette langue. Si la panne se répète, le lecteur classique reste actif jusqu’au changement de langue ou à la fin du suivi. L’attente d’une réponse est bornée à dix secondes, initialisation comprise. `ELDEN_TRACKER_OCR_BACKEND=cli`, défini avant le lancement du tracker, force l’ancien lecteur pour un retour d’urgence sans modifier les données. Cette optimisation utilise les bibliothèques déjà distribuées avec Tesseract et ne demande aucune nouvelle permission Windows.

`.live-preview` reçoit chaque image avant l’OCR. Le cadre de notification arrive ensuite pour cette même révision, sans renvoyer l’image ni afficher le cadre d’une image précédente. La cadence dépend encore de la scène, de la langue, de la résolution et de la charge du PC ; elle n’est pas une fréquence garantie. Les protections Steam et le repli de WGC restent actifs.

Mesure locale du 30 novembre 2026, jeu et tracker ouverts : 21 images de l’ancien aperçu, intervalle médian de 505 ms ; capture WGC médiane de 49 ms sur 23 images après démarrage, préparation JPEG/enregistrement/décodage d’environ 28 ms. Sur les **mêmes pixels** d’une zone réelle de 720 × 93, 24 comparaisons alternées donnent une médiane OCR de **403 ms avant et 82 ms après**, p95 de **542 et 116 ms**, initialisation du nouveau lecteur de 827 ms. Les textes, coordonnées et confiances sont identiques. Ces mesures isolent le traitement, pas une garantie de fréquence en partie. La parité est également testée sur des notifications synthétiques dans les 15 langues du jeu, avec des images vides intercalées.

Pour reproduire sans ouvrir l’application, modifier ses statistiques ou transmettre d’image :

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_game_ocr tests.test_wgc_integration
.\.venv\Scripts\python.exe tests/support/check_live_preview_marker.py
.\.venv\Scripts\python.exe application/tools/benchmark_game_ocr.py --image C:\dossier-prive\zone.png --output C:\dossier-prive\nouveau-rapport.json --rounds 24
```

Le rapport doit être créé hors du dépôt. Il ne contient ni image ni texte reconnu. `--top` et `--bottom` permettent de mesurer une zone proportionnelle de l’image ; `--exe CHEMIN_EXE` teste le lecteur d’une compilation. Les modifications Python nécessitent une relance du tracker hors combat ; un rafraîchissement du navigateur seul ne charge pas ce moteur.


## Préparation de la version 1.0.23.0

La version de l’application, les métadonnées Windows et la version par défaut du script Store sont `1.0.23.0`. Les [notes Store](store/notes-de-version-1.0.23.0.md) résument les [notes GitHub](release/github-notes-1.0.23.0.md) dans les 30 langues.

La [vérification des parcours](docs/verification-parcours-1.0.23.0.md) décrit les essais sur les sources avant la préparation du paquet. Vérifier séparément la reprise de la capture Windows, la lecture Steam et le comportement de la version installée.

Le dépôt public ne contient pas le contrat des chemins du serveur. Un checkout
public fonctionne hors ligne ; les tests utilisent des routes fictives. Pour
le développement autorisé et le build officiel, installer les adaptateurs depuis
le dépôt privé du site avec son script `scripts/install_tracker_contract.py`.
Les modules `application/_private_*.py` restent locaux et ignorés par Git.
L’absence du contrat interdit la résolution des opérations réseau et le build
Store. Les autres contrôles d’origine, de consentement et d’authentification
restent appliqués. Voir [la politique de publication](SECURITY.md).

Avant un commit ou une distribution :

```powershell
.\.venv\Scripts\python.exe store/check_release_version.py --version 1.0.23.0
.\.venv\Scripts\python.exe store/check_publication.py
# Seulement sur le poste autorisé qui prépare le package officiel :
.\.venv\Scripts\python.exe store/check_publication.py --require-contract
```

Le contrôle de publication lit les fichiers de l’index Git ; l’exécuter après
`git add`. Il détecte les chemins serveur versionnés, fichiers privés et certains
formats de secrets. Il complète la revue, sans garantir l’absence de tout secret.
Un push ne déploie pas le site, ne publie pas une release et ne soumet pas le Store.
