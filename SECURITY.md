# Sécurité et publication du tracker

Le client est public ; le serveur et le contrat de ses chemins sont versionnés
dans le dépôt privé du site. Le client utilise des identifiants d’opérations
métier. Les tests publics emploient un contrat fictif et aucun identifiant réel.
Les modules privés installés localement ne doivent jamais être ajoutés à Git,
aux sources d’une release ou aux pièces jointes d’une issue.

Cette séparation limite la publication de détails techniques. Elle ne rend pas
les chemins secrets dans l’application distribuée et ne prouve pas l’origine
d’un client. Le serveur doit toujours vérifier les jetons, Steam, les droits,
les consentements, l’isolation des comptes, les données et les limites d’usage.
Aucun secret partagé d’authentification ne doit être embarqué dans le client.

Les anciens commits et tags restent consultables et peuvent contenir les
anciens chemins. Une suppression dans le commit courant ne les retire pas des
clones, archives ou versions distribuées. Cette préparation ne réécrit pas
l’historique public et ne révoque aucun identifiant. Si un véritable secret est
découvert, le révoquer ou le remplacer avant de traiter ses copies historiques.

Avant publication, exécuter `store/check_publication.py` sur l’index Git,
contrôler la version, relire le diff et utiliser des données isolées pour les
tests. Ce contrôle bloque les chemins serveur versionnés, les fichiers privés
connus et certains formats de secrets ; il ne remplace pas la revue de sécurité.
La quatrième composante du numéro Store reste zéro. Ne pas déplacer un tag
publié pour remplacer silencieusement son code ou son package.

Signaler un problème à support@eldenringpvp.com, sans publier de jeton,
sauvegarde, capture personnelle ou journal non expurgé dans une issue publique.
