# Rencontres PvP — règles convenues et état de l’implémentation

Ce document reprend les décisions de la révision, puis distingue le **comportement attendu** de ce que le tracker et le site peuvent actuellement établir. Le duel d’arène 1v1 est conservé tel qu’il existe et reste hors de cette révision. Les scénarios ont fait l’objet de tests automatisés sur des données isolées ; leur reconnaissance OCR et leur affichage restent à vérifier en jeu pour les nouvelles modifications. Les exemples ci-dessous ne constituent pas des résultats de parties réelles.

**Convention confirmée :** une ligne neutre décrit un événement de la session sans ajouter de victoire ni de défaite. Une personne peut recevoir une telle ligne si elle était présente et qu’aucun résultat personnel ne lui est attribué pour cet événement. Les tableaux décrivent les règles souhaitées ; leur application effective dépend des preuves et des limites précisées plus bas.

## Lignes neutres déjà confirmées

- Si un envahisseur meurt alors qu’un autre envahisseur est présent, afficher une ligne neutre sur le profil du survivant, par exemple « L’envahisseur [pseudo] a été vaincu dans le monde de l’hôte [pseudo] », sans victoire ni défaite pour le survivant.
- Si un allié meurt alors que l’hôte et un chasseur restent présents, afficher une ligne neutre sur les profils de l’hôte et du chasseur.
- Si un chasseur meurt alors que l’hôte et un allié restent présents, afficher une ligne neutre sur les profils de l’hôte et de l’allié.
- Si un allié ou un chasseur meurt alors qu’un autre joueur du même rôle est présent, afficher aussi une ligne neutre sur le profil de cet autre allié ou chasseur.
- Lorsqu’un joueur vivant part, est renvoyé ou se déconnecte, sa propre ligne de départ est accompagnée d’une ligne neutre sur les profils de tous les autres joueurs présents. Mentionner le motif uniquement lorsqu’il est connu.
- Si l’événement donne déjà une victoire ou une défaite à un joueur, afficher une seule ligne contenant ce résultat et son détail ; ne pas lui ajouter une seconde ligne neutre pour le même événement.
- L’arrivée d’un joueur est conservée comme contexte, sans créer de ligne neutre d’arrivée sur les profils.
- Si l’hôte se déconnecte et que la session se termine, afficher pour chaque joueur présent une seule ligne neutre indiquant la déconnexion de l’hôte et la fin de session.
- Si un envahisseur meurt sans être identifié sur Steam alors qu’un autre envahisseur identifié est présent, afficher immédiatement à ce dernier une ligne neutre avec « envahisseur inconnu ».
- Si un allié ou un chasseur meurt sans être identifié sur Steam, les envahisseurs identifiés et présents reçoivent immédiatement leur victoire avec « allié inconnu » ou « chasseur inconnu ». Les défenseurs identifiés encore présents reçoivent immédiatement leur ligne neutre avec la même mention.
- Si l’hôte meurt sans être identifié sur Steam, les envahisseurs identifiés et présents reçoivent immédiatement leur victoire et les alliés ou chasseurs identifiés et présents leur défaite, avec « hôte inconnu ».
- Comme pour les résultats, un même événement neutre signalé par plusieurs trackers ne produit qu’une ligne par profil si le doublon est confirmé ; sinon les signalements restent séparés.
- Ces décisions ne changent pas les victoires et défaites attribuées aux autres participants. Les identités et la présence doivent être suffisamment établies ; la ligne ne prétend pas que le joueur a personnellement vu l’événement ni qu’il connaît le tueur.

## Principes

- **H** : hôte du monde ; **E** : envahisseur ; **A** : allié de l’hôte ; **C** : chasseur. Le tracker peut appartenir à H ou à E aujourd’hui ; le suivi en tant que A ou C reste à concevoir.
- Pour le tableau de travail : un hôte toujours présent, quatre joueurs au maximum dans le monde, utilisateur du tracker compris, et au plus deux envahisseurs. Un monde change de composition au fil des arrivées et des départs.
- Les neuf compositions ci-dessous sont **compatibles avec ces seules limites numériques**. Elles ne prouvent pas que chaque configuration puisse être créée dans le jeu ni qu’elle soit accessible dans toutes les conditions. Les prérequis sont à vérifier en jeu.
- Une mort identifie un joueur vaincu, pas nécessairement son tueur. L’attribution des victoires ci-dessous est une règle de résultat collectif fondée sur la présence, pas une affirmation sur le coup fatal.
- Un joueur déjà parti ou mort ne reçoit pas de résultat destiné aux joueurs présents lors d’un événement ultérieur. Une absence de données ou une association ambiguë ne doit pas être transformée en identité ou présence inventée.
- En défense, l’utilisateur du tracker est l’hôte de son monde. Dans un monde envahi, `GetLobbyOwner` désigne le propriétaire du lobby Steam ; il sert à l’association d’hôte demandée mais ne prouve pas indépendamment que le propriétaire du lobby et l’hôte du monde sont toujours identiques.

## Compositions à examiner

| H | E | A | C | Total | Tracker en invasion | Tracker en défense |
|---:|---:|---:|---:|---:|---|---|
| 1 | 1 | 0 | 0 | 2 | E ; observe H | H ; observe E |
| 1 | 1 | 1 | 0 | 3 | E ; observe H et A | H ; observe E et A |
| 1 | 1 | 0 | 1 | 3 | E ; observe H et C | H ; observe E et C |
| 1 | 2 | 0 | 0 | 3 | Un E ; observe H et l’autre E | H ; observe les deux E |
| 1 | 1 | 2 | 0 | 4 | E ; observe H et les deux A | H ; observe E et les deux A |
| 1 | 1 | 1 | 1 | 4 | E ; observe H, A et C | H ; observe E, A et C |
| 1 | 1 | 0 | 2 | 4 | E ; observe H et les deux C | H ; observe E et les deux C |
| 1 | 2 | 1 | 0 | 4 | Un E ; observe H, l’autre E et A | H ; observe les deux E et A |
| 1 | 2 | 0 | 1 | 4 | Un E ; observe H, l’autre E et C | H ; observe les deux E et C |

Le mot « observe » indique la perspective à prendre en charge ; il ne garantit pas que le compte Steam ou le rôle ait été réellement détecté. Après le départ du dernier envahisseur, H peut rester dans son monde avec des alliés ; cette transition ne donne pas à elle seule une nouvelle victoire ou défaite.

## Mode de combat du joueur dont on consulte le profil

La colonne et les filtres doivent suivre le **mode personnel du joueur concerné**, et non recopier celui du propriétaire du tracker qui l’a observé.

| Joueur sur la ligne | Mode de combat attendu | Couverture actuelle |
|---|---|---|
| Hôte H | Défense de monde | Pris en charge pour l’utilisateur hôte ; hôte observé en invasion dépend d’une preuve Steam. |
| Envahisseur E | Invasion | Pris en charge pour l’utilisateur envahisseur ; le rôle d’un E observé en défense peut être identifié comme probable. |
| Allié de l’hôte A | Allié de l’hôte | Mode et résultats personnels affichables pour un allié observé si les preuves le permettent ; détection de l’utilisateur du tracker comme allié reportée. |
| Chasseur C | Chasseur | Mode et résultats personnels affichables pour un chasseur observé si les preuves le permettent ; détection de l’utilisateur du tracker comme chasseur reportée. |
| Rôle non établi | Inconnu | Aucun mode personnel n’est inventé. |

Le tracker utilise actuellement les modes internes `Arena`, `Invasion` et `Defense` ; la détection du **personnage local** comme allié ou chasseur est reportée en attendant des messages de jeu exacts et vérifiés. Les modes personnels d’allié et de chasseur peuvent déjà qualifier des joueurs observés sur le site et dans Joueurs, sans que cela signifie que ces deux modes locaux fonctionnent. Dans le futur mode local **Allié de l’hôte**, le suivi doit commencer dès son arrivée, sans résultat PvP avant une invasion. Une victoire contre un boss sans envahisseur est hors statistiques PvP.

## Résultats à enregistrer, quel que soit le tracker observateur

Dans la matrice, les victoires et défaites pour les autres joueurs ne concernent que les joueurs identifiés et présents au moment de l’événement. Les « autres » excluent le joueur mort. Le contenu de la ligne est détaillé pour le joueur de son profil, sans copier aveuglément le résultat du propriétaire du tracker.

| Événement reconnu | Ligne pour H | Ligne pour les E | Ligne pour les A | Ligne pour les C |
|---|---|---|---|---|
| Un E meurt pendant une invasion | **Victoire** pour H présent ; exception de publication si H utilise le tracker et E est inconnu, voir ci-dessous | **Défaite** pour le E mort ; ligne **neutre** pour l’autre E survivant | **Victoire** pour chaque A présent | **Victoire** pour chaque C présent |
| Un A meurt pendant une invasion | Ligne **neutre** pour H survivant | **Victoire** pour chaque E présent | **Défaite** pour le A mort ; ligne **neutre** pour chaque autre A présent | Ligne **neutre** pour chaque C présent |
| Un C meurt pendant une invasion | Ligne **neutre** pour H survivant | **Victoire** pour chaque E présent | Ligne **neutre** pour chaque A présent | **Défaite** pour le C mort ; ligne **neutre** pour chaque autre C présent |
| H meurt alors qu’au moins un E est présent | **Défaite** | **Victoire** pour chaque E encore présent | **Défaite** pour chaque A encore présent | **Défaite** pour chaque C encore présent |
| H meurt après le départ ou la mort des E, sans envahisseur qui aurait pu en être responsable | Aucun résultat PvP pour cette mort ; les victoires antérieures restent acquises | Aucun nouveau résultat | Aucun nouveau résultat PvP pour cette mort | Aucun nouveau résultat PvP pour cette mort |
| Un E, A ou C vivant part, est renvoyé ou se déconnecte | Ligne **neutre** si H est présent | Ligne **neutre** pour le joueur concerné et chaque E encore présent | Ligne **neutre** pour le joueur concerné et chaque A encore présent | Ligne **neutre** pour le joueur concerné et chaque C encore présent |
| H se déconnecte ou ferme son jeu et la session des autres se termine | Une ligne **neutre** de déconnexion et de fin de session | Une ligne **neutre** pour chaque E présent | Une ligne **neutre** pour chaque A présent | Une ligne **neutre** pour chaque C présent |

La règle de mort d’un E s’applique aussi si le tracker appartient à un E, y compris si c’est le tracker lui-même ou l’autre E qui meurt. Le survivant ne reçoit ni victoire ni défaite pour la mort de l’autre E. Si H meurt pendant qu’un E est présent, les résultats s’appliquent même si la cause exacte est inconnue ou si la mort est due à un monstre ou à une chute. Le même principe s’applique à la mort d’un A ou d’un C pendant qu’un E est présent. Aucun de ces résultats ne désigne le tueur.

La ligne neutre des survivants ne compte ni victoire ni défaite. Le même événement ne donne pas une seconde ligne neutre à un joueur qui reçoit déjà une ligne de victoire ou de défaite pour cet événement.

Les mêmes événements s’affichent selon la perspective du profil. Par exemple :

| Situation | Profil de l’utilisateur du tracker | Profil d’un autre joueur identifié |
|---|---|---|
| Tracker H : E meurt | **Victoire** : E identifié est vaincu dans le monde de H | Profil de E : **Défaite** ; profil de chaque A/C présent : **Victoire** |
| Tracker E : un A meurt | **Victoire** : l’allié [pseudo Steam A] a été vaincu dans le monde de l’hôte [pseudo Steam H] | Profil de A : **Défaite** avec le même détail ; autre E présent : **Victoire** ; H et autres A/C présents : ligne **neutre** |
| Tracker E : le tracker meurt | **Défaite** de ce E | Profil de H et de chaque A/C présent : **Victoire** ; autre E survivant : ligne **neutre** |
| Tracker H ou E : H meurt alors qu’au moins un E est présent | **Défaite** si le tracker est H ; **Victoire** s’il est un E encore présent | H et chaque A/C présent : **Défaite** ; chaque E présent : **Victoire** |

La colonne **Résultat** comporte le libellé, par exemple « Victoire » ou « Défaite », et un détail avec les pseudos Steam disponibles. La phrase demandée pour A est : « L’allié [pseudo Steam de l’allié] a été vaincu dans le monde de l’hôte [pseudo Steam de l’hôte] ». Si A est identifié mais H ne l’est pas, afficher sa défaite avec « hôte inconnu ». Un compte Steam non identifié ne reçoit jamais de profil inventé ; cela n’empêche pas d’afficher immédiatement les résultats ou lignes neutres des autres joueurs identifiés avec le rôle suivi de « inconnu », sous réserve de l’exception de H ci-dessous. Le suivi local peut conserver séparément la notification reconnue.

## Lignes, durées et événements successifs

- Une ligne correspond à un résultat ou à une rencontre individuelle affichée pour le joueur concerné. Dans un même monde, une personne peut donc avoir plusieurs lignes.
- Un A invoqué, mort, réinvoqué et mort de nouveau a deux lignes de défaite ; dix morts lors de dix rencontres donnent dix lignes. Les lectures OCR répétées d’une seule mort ne créent pas de doublon.
- Un A présent à la mort de deux E différents a deux lignes de victoire, une par E. S’il est encore présent quand H meurt pendant qu’un E est présent, il reçoit aussi une ligne de défaite.
- Un E présent à la mort d’un A puis d’un C, avant de mourir lui-même, a deux lignes de victoire et une ligne de défaite. Ces lignes ne signifient pas que le E a porté les coups fatals.
- Une ligne neutre ne modifie aucun compteur ; l’arrivée d’un joueur ne crée pas de ligne mais reste disponible comme contexte. Ne pas ajouter de ligne neutre en double à un joueur qui a déjà un résultat pour le même événement.
- La durée d’une ligne part du moment où le joueur concerné est détecté et se termine à son résultat ou à son départ. L’heure de détection est la meilleure borne connue ; elle ne prétend pas être l’heure exacte de son arrivée dans le jeu.
- Une invasion terminée par « Retour dans votre monde » sans résultat final reconnu produit, si l’adversaire est identifié, une ligne « Retour dans votre monde · issue indéterminée ». Si des victoires individuelles avaient déjà été obtenues, la ligne de retour neutre s’ajoute à leurs lignes.
- Un départ, une exclusion ou une erreur de connexion n’est pas transformé en mort. Indiquer le motif uniquement lorsqu’il est effectivement connu ; sinon utiliser un départ ou une fin de session neutre.
- En défense, une mort d’E ne suffit pas à conclure que le monde est fermé : suivre les arrivées et départs ultérieurs. Le contexte de défense ne doit être terminé que sur une transition de mode ou lorsque tous les joueurs Steam de la session ont quitté, selon la règle déjà donnée.

## Site, statistiques et limites

- En défense, si H utilise le tracker et que la mort d’un E est reconnue mais que son compte Steam n’est pas identifié, le compteur local du tracker enregistre immédiatement la victoire ; le site attend l’identification de E avant d’afficher cette victoire sur le profil de H.
- Dans ce même cas, les victoires d’un allié ou d’un chasseur identifié et présent sont affichées immédiatement sur leurs profils même si E n’est pas encore identifié.
- Chaque ligne de profil doit être rattachée au compte suffisamment identifié du joueur dont c’est le profil ; l’identité Steam de l’autre participant peut manquer et être affichée par son rôle suivi de « inconnu », conformément aux règles et à l’exception ci-dessus. Le nom en jeu et le pseudo Steam ne sont pas nécessairement identiques ; ne jamais inventer d’identité.
- Lorsque plusieurs trackers signalent la même mort, la compter une seule fois si le doublon est confirmé ; sinon garder les signalements séparés. Les résultats dérivés de ces observations restent des signalements estimés, et non des statistiques officielles.
- Les événements individuels peuvent désormais être projetés sur les profils selon le rôle personnel connu, avec leurs filtres correspondants. La page Joueurs du tracker présente aussi les événements disponibles et charge progressivement l’historique. Une preuve absente ou contradictoire peut empêcher l’apparition d’une ligne ou laisser le mode et l’identité inconnus ; le tableau décrit la règle cible, pas une garantie que l’OCR ou Steam fournisse toutes les informations.
- Le stockage des nouveaux événements fonctionne localement par personnage ; l’envoi au site utilise séparément les données autorisées au partage. Sans autorisation ou sans preuve de provenance, une ligne locale n’est pas nécessairement transmise. Les nouveaux résultats PvP du déclarant sont publiés à partir des événements individuels lorsqu’ils existent : si aucun événement fiable ne peut être créé, le résultat reste local et peut manquer sur le site. Les anciens résultats restent visibles quand ils sont disponibles ; ils ne sont dédoublonnés avec un nouvel événement que si un lien exact est établi. Des signalements de trackers différents ou un ancien résultat sans lien peuvent donc rester distincts.
- Chaque observation Steam accepte actuellement **256 événements PvP au maximum**. Au-delà, la transaction d’ajout ne peut plus enregistrer l’événement pour l’ensemble des participants concernés ; une session suffisamment longue peut donc perdre des lignes tant que cette limite n’est pas levée. La pagination d’affichage ne supprime pas cette limite de stockage.
- Les départs Steam et les départs OCR identifiés passent par une attente d’environ 21 secondes afin de ne pas ajouter un départ neutre à une mort reconnue dans la fenêtre de corrélation. Une simple disparition ne prouve ni exclusion, ni déconnexion, ni cause de mort. Lorsqu’une fin de session est reconnue, un départ proche mais réellement distinct peut être omis si les indices ne permettent pas de le distinguer de cette fin ; plusieurs changements simultanés ou un suivi interrompu peuvent aussi empêcher la création d’une ligne. La déconnexion de l’hôte n’est donc pas toujours reconnaissable comme telle.
- [Bandai Namco décrit la limite de quatre joueurs et les rôles multijoueurs](https://en.bandainamcoent.eu/elden-ring/news/elden-ring-introduction-the-multiplayer-system), mais cet ancien article mentionne également jusqu’à trois envahisseurs. [La description de la Langue railleuse reproduite par Eldenpedia](https://eldenring.wiki.gg/wiki/Taunter%27s_Tongue) décrit l’arrivée d’un deuxième envahisseur sous condition. La règle de travail « deux maximum » est conservée en attendant une vérification des conditions réelles en jeu.

## Identifier le compte après une mort

Une corrélation prudente est maintenant implémentée pour les **prochaines rencontres**. L’historique enregistre les notifications de mort reconnues et leur heure ; lorsque le message fournit aussi le rôle et le nom en jeu, le tracker peut rapprocher une mort non liée d’un compte Steam qui disparaît ensuite. Ce rapprochement ne démontre pas qui a porté le coup fatal.

1. Lorsqu’une mort est reconnue, conserver l’événement, son heure, son rôle, le contexte du monde et les comptes Steam présents à cet instant.
2. Observer les départs Steam pendant une fenêtre de **20 secondes**. C’est une fenêtre technique prudente, et non une preuve de mort ou une durée validée par de nouveaux essais en jeu.
3. Si un seul compte auparavant présent disparaît et qu’il est compatible avec le rôle reconnu, proposer une **association probable** entre ce compte et le personnage mort. L’hôte confirmé, les rôles contradictoires et les identités déjà liées ne doivent pas être attribués à tort.
4. Si plusieurs morts ou départs se chevauchent, si des joueurs arrivent ou se reconnectent, si le suivi Steam est interrompu ou si le monde change, ne pas choisir arbitrairement : conserver l’identité inconnue jusqu’à disposer d’indices suffisants.
5. Appliquer le rôle issu de la notification au compte seulement lorsque le rapprochement est retenu. Calculer les résultats des autres joueurs selon leur présence **au moment de la mort**, pas au moment du départ Steam.
6. Après identification, compléter les événements et les lignes du site déjà créés, sans recompter la mort ; publier la victoire de l’hôte initialement en attente quand les conditions convenues sont réunies. Corriger ou retirer l’association si une preuve ultérieure la contredit.

L’historique ancien ne conserve pas systématiquement l’heure de disparition Steam correspondante : il ne permet donc pas de reconstituer rétroactivement ce rapprochement. Pour les prochaines rencontres, la corrélation utilise les changements observés en direct et ne choisit pas entre plusieurs candidats ambigus. Un témoin distinct traite certains cas inverses — le départ Steam avant la lecture de la mort — lorsque les preuves d’association sont suffisantes ; l’attente des départs neutres évite alors un doublon. Le fonctionnement complet reste à vérifier en jeu.
