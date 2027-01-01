# Vérification des parcours du tracker

Essais des 30 et 31 décembre 2026 sur les sources de développement prévues pour la **1.0.23.0**. La version affichée par le code reste **1.0.22.0** tant que la version de livraison n’a pas été préparée. Aucun package Store n’a été construit ou installé pendant ces essais.

## Si un joueur reste bloqué

| Ce que voit le joueur | Comment continuer |
| --- | --- |
| Le chargement initial échoue | Cliquez sur **Réessayer**. Si le tracker vient de fermer, relancez-le. |
| **Participer au classement** est grisé | Dans **Configuration → Classement en ligne**, utilisez **Choisir un personnage**. Si le tracker ne trouve aucune sauvegarde, vérifiez que le jeu en a créé une. |
| **Oui, autoriser** est hors de l’écran en 1.0.22.0 | Fermez la fenêtre de participation. Dans **Configuration → Graphismes → Taille de l’interface et du texte**, choisissez temporairement **100 %**. Agrandissez la fenêtre du navigateur, puis rouvrez la participation et lisez les conditions avant de choisir. |
| **Oui, autoriser** est grisé pendant un combat | Attendez la fin du combat. Cliquez sur **Réessayer**, puis sur **Arrêter le suivi** si le tracker le propose. Vérifiez le personnage avant de donner votre accord. Relancez le suivi avec **Start**. |
| Le jeu vient de sauvegarder ou le personnage a changé | Actualisez les personnages. Si le nom a changé, fermez la fenêtre et recommencez avec le bon personnage. Le tracker ne réutilise pas le clic sur **Oui**. |
| Le personnage est autorisé, mais la participation reste incomplète | Ouvrez **Conditions du classement**, puis terminez la connexion Steam. Un compte déjà participant peut aussi avoir un accord à confirmer. |
| Le joueur veut rester en local | **Non, garder local** concerne le personnage. **Tous les personnages → Désactiver la participation** concerne l’installation et propose de conserver ou de retirer les données publiées. |
| Une page de captures ne se charge pas | Cliquez sur **Réessayer** sous les captures visibles. Le journal reste accessible. |
| Il faut demander de l’aide | Dans **Configuration → Classement en ligne**, cliquez sur **Copier le diagnostic**. Pour un blocage de l’autorisation, ouvrez **Diagnostic** directement dans la fenêtre concernée et copiez le rapport depuis cet endroit. Si la copie automatique est refusée, appuyez sur **Ctrl+C** dans le texte sélectionné, puis **Ctrl+V** dans Steam. Ne transmettez jamais le code de connexion Steam. |

## Points contrôlés

| Parcours | Essais et résultats attendus |
| --- | --- |
| Réponse lente du tracker local | Un seul contrôle d’état qui dépasse cinq secondes laisse la page ouverte. Deux délais dépassés de suite affichent l’avertissement de déconnexion. Un changement d’instance entraîne toujours le rechargement. |
| Premier démarrage et reprise | Chargement lent, erreur locale, changement de personnage pendant le chargement, aperçu JPEG temporaire incomplet. Une erreur récupérable permet un nouvel essai. Une session déjà active reste active au rechargement. |
| Guide et navigation | Accès au personnage, au profil et au classement depuis le guide. Navigation au clavier, fermeture par Échap, menu à hauteur réduite et volet replié. La consultation du guide ne lance aucune capture et ne donne aucun accord. |
| Paramètres et lancement | Distinction entre ouverture du tracker et début du suivi. Échec puis réussite de l’enregistrement du démarrage automatique. Lecture du statut du lanceur pendant le remplacement de son fichier par Windows. |
| Personnages et profil | Copie de sauvegarde, choix ambigu, sélection et association de données historiques. Lecture du nom et du niveau, contrôle de l’avatar, fermeture de la sélection pendant une lecture et changement de personnage pendant une confirmation. |
| Suivi des combats | Arène, invasion et défense, interruptions, doublons et absence de résultat. Réponse lente ou tardive du suivi, nouvelle lecture après erreur sans avancer la position dans le journal. |
| Classement | Première activation, retour après annulation, compte déjà participant, accord sur les résultats sans réactiver le partage de la langue, refus individuel et confirmation du retrait global. Un combat signalé entre le clic et le traitement de l’arrêt empêche cet arrêt. |
| Connexion Steam | Navigation simulée avec fenêtre refusée, fermée ou indisponible, code de confirmation, reprise et récupération d’une installation. Conservation du code saisi lors du changement de langue. |
| Captures | Modes, résultats, visionneuse, noms du jeu et noms Steam, image absente, réponse incomplète et pagination interrompue. Sur 72 captures de test, les 50 premières restent visibles après l’échec puis les 72 apparaissent une seule fois. La sélection suivante affiche ses propres captures. |
| Mémoire des captures | Seule la dernière image utile au direct est retenue dans chaque tampon. Les captures déjà enregistrées restent accessibles par la galerie. |
| Statistiques, historique et joueurs | Séparation par personnage et par mode, périodes, dernier mode, événements système, archivage et restauration sur bases temporaires. Filtres, catégories de joueurs, navigation entre rencontre et fiche, ordre des événements. |
| Capture du jeu, P2P et ping | Détection simulée, repli de la capture, aperçu, affichage des joueurs et absence de mesure. Tests des lecteurs et protocoles de ping avec données synthétiques. Les sources et le Store emploient des collecteurs différents. |
| Affichage et aide | Superposition en jeu, réglages sonores, raccourcis, infobulles, diagnostic des erreurs et copie du rapport avec presse-papiers simulé. Les cas de test excluent le pseudo, les identifiants de compte et les jetons de sauvegarde du rapport partagé. |

## Affichage dans les petites fenêtres

Le 31 décembre, une comparaison dans Chrome a reproduit la coupure de la fenêtre de participation avec les sources du tag `v1.0.22.0`. L’échelle de l’interface agrandissait des fenêtres déjà dimensionnées sur toute la largeur et la hauteur du navigateur. À 390 × 640 et 130 %, même en fin de défilement, le texte du bouton **Oui, autoriser** restait hors de l’écran.

Dans la version de développement, le texte des conditions défile indépendamment des choix. La sélection du personnage, le guide, les filtres et la fiche de classement s’adaptent aussi à la place disponible. Le profil se replie temporairement quand il masquerait une page ouverte. La préférence enregistrée est conservée.

Le contrôle [check_responsive_layout.py](../tests/support/check_responsive_layout.py) utilise un personnage et des captures fictifs. Il teste huit combinaisons de taille et d’échelle, les onze onglets de Configuration, les trois choix de participation, les conditions, les filtres et la visionneuse. Il vérifie la position des commandes avant le clic pour éviter que le défilement automatique du navigateur masque une régression. Le test des boutons de participation couvre les 30 langues.

## Conditions de vérification

Les essais utilisent des profils et des bases temporaires, des images de test et des serveurs locaux séparés du tracker habituel. Les réponses distantes, les actions de jeu et le presse-papiers sont simulés dans les parcours concernés. Les chiffres ci-dessous comptent chaque test une seule fois, même après plusieurs passages.

- Sur **2 342 tests Python**, 2 321 ont réussi dans les copies isolées. Les contrôles complémentaires ont validé 18 des 21 cas initialement ignorés, dont le rendu de plusieurs personnages, la détection de PHP, les badges et la disponibilité d’une mise à jour. Le total est de **2 339 réussites, 3 cas non exécutés et aucun échec restant**.
- Les **59 programmes de vérification de l’interface** ont réussi après corrections et reprises ciblées dans Chrome. Les contrôles généraux couvrent les 30 langues à 1 440 × 900, 900 × 700 et 390 × 844. Les essais de participation descendent à 320 pixels de largeur. La navigation au clavier a également été vérifiée à 1 280 × 720.
- Un **60ᵉ contrôle dans Chrome** a comparé les 33 questions et réponses de l’application au catalogue dans les 30 langues, en simulant une page en cache. La réponse sur l’inscription explique dans quel ordre autoriser le personnage, accepter les conditions et connecter Steam. Elle reprend le libellé de copie du diagnostic et tient dans la fenêtre étroite. Le site public n’a pas été modifié.
- Les **60 fiches de profil synthétiques** couvrant 15 variantes linguistiques du jeu ont été lues avec Tesseract. Elles ne reproduisent pas toutes les conditions d’éclairage et de résolution du jeu.
- Les quatre vérifications JavaScript, la cohérence des catalogues de traduction et la synchronisation de la FAQ ont réussi.

### Trois cas non exécutés

| Test | Limite rencontrée |
| --- | --- |
| Refus d’un lien symbolique dans le dossier de sauvegarde | Windows n’a pas permis de créer ce lien dans le dossier de test. |
| Activation et désactivation concurrentes de l’ancienne intégration Steam | L’écriture des options de lancement Steam reste désactivée dans le projet. Le lanceur Windows actuel a été testé séparément. |
| Simulation de mise à jour depuis la 1.0.11.0 | Le test nécessite une installation de référence unique de cette version signée par le Store. Elle était indisponible. |

## Essais à prévoir sur une installation de test

1. Démarrer le suivi, jouer un combat puis ouvrir la participation pendant le combat. Vérifier la continuité du suivi et l’enregistrement unique du résultat. Reprendre ensuite l’autorisation hors combat.
2. Fermer puis relancer le jeu normalement, puis répéter après une interruption sur un environnement de test. Vérifier la reprise des images et la fraîcheur des pings, avec et sans autorisation Windows pour la mesure avancée.
3. Vérifier la capture Windows et son repli en conditions réelles, notamment sur plusieurs écrans, lors d’un changement de fenêtre et après restauration du jeu.
4. Sur une installation dédiée et un compte de test, valider la connexion Steam et la visibilité effective du personnage au classement. Contrôler que la copie du diagnostic se colle bien dans Steam.
5. Après préparation du futur package, vérifier l’installation et la mise à jour depuis une version Store signée, la conservation des données et le fonctionnement du collecteur natif.
