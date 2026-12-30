# Collecteur de ping natif pour la version Store

Ce collecteur est intégré au flux de mesure avancée du package Store en
préparation et a été utilisé dans le test privé 1.0.16.0. Il ne remplace pas
le lecteur Steam ordinaire, qui reste responsable de la détection des joueurs
et des avatars ; la version de développement conserve son lecteur avancé
distinct. La réussite du test privé ne garantit pas le fonctionnement sur
tous les systèmes ni la disponibilité publique du package.

Le collecteur reçoit des endpoints uniquement en mémoire et calcule un ping à
partir des événements UDP ETW. Son calcul reprend la méthode
de `ETWPingMonitor.cs` (SteamP2PInfo, licence conservée dans le dossier
parent). Il ne lit aucun contenu de paquet et n'écrit aucun endpoint dans un
fichier ou un journal. Les échantillons avec horodatage inversé ou une durée
d'au moins 60 secondes sont ignorés.

La construction utilise uniquement l'archive officielle Zig Windows x64
0.15.2, dont le SHA-256 est épinglé par le script. Elle ne télécharge et
n'installe rien ; fournir l'archive et un chemin de sortie explicite :

```powershell
.\application\steam_peers\native_ping\build.ps1 -ZigArchive CHEMIN_ZIP -OutputPath CHEMIN_EXE
```

Le protocole binaire local est défini dans `protocol.h`. Le parent doit créer
les deux pipes avec une ACL explicite et un nom aléatoire, vérifier leurs PID
clients et l'image du helper, puis suivre le handshake HELLO/START. Il doit
conserver durablement un marqueur sans données réseau avant START. Un ancien
marqueur ne peut être retiré qu'après RECOVERED ; le nouveau ne peut être
retiré qu'après CLEANED. La mise en œuvre du parent et sa persistance ne sont
pas validées par la seule compilation de ce lecteur.

Dans une ligne de résultat de 28 octets, le mot de 16 bits à la position 18
permet au tracker de reconnaître une nouvelle mesure. Sa valeur est nulle
sans compteur ou sans ping. Sinon, le bit de poids fort est à 1 et les
15 autres bits contiennent le numéro de mesure cyclique de 1 à 32767.
Une relecture du même numéro ne compte pas comme un nouveau ping. Le
compteur reste interne au tracker et ne figure pas sur les cartes.

Entre deux lancements du jeu pendant le même suivi, le parent envoie une table
vide puis PAUSE. Le collecteur arrête ETW et vérifie la disparition de sa
session. Les canaux authentifiés et le marqueur de récupération restent en
place. Les requêtes QUERY vides maintiennent le contrôle de présence du parent.
RESUME redémarre ETW avant l'envoi des nouveaux points réseau. PAUSE et RESUME
exigent une table vide, sa séquence exacte et le bon état du collecteur.
STOP reste possible pendant l'attente. La commande de reprise exige le
collecteur recompilé avec cette version du protocole.

Un timeout ou crash peut laisser une session ETW active. La récupération
vérifie l'ancien PID et son heure de création, l'empreinte du SID, le nonce, le
GUID et les propriétés de la session ; elle n'agit que sur cette session. Ces
identifiants ne prouvent pas l'origine contre un autre processus disposant des
mêmes privilèges ETW. Une erreur de vérification ou de nettoyage doit laisser
le marqueur en place et empêcher une relance automatique incertaine.

Le test synthétique `tests/test_native_ping_protocol.py` utilise un Zig local
(`TRACKER_NATIVE_TEST_ZIG`) et n'ouvre ni session ETW ni Steam. Avant toute
publication, vérifier en plus la récupération après crash et le fonctionnement
du ping, la charge CPU et l'arrêt sur un package Store installé, avec et sans
rencontre et sans enregistrer les endpoints.
