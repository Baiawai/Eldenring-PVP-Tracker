# Noms d'armes du jeu

`weapon_names.json` est un catalogue hors ligne de noms d'armes, en quinze
langues du jeu, indexés par leur identifiant. Il est dérivé des fichiers
`WeaponName.fmg.xml`, `WeaponName_dlc01.fmg.xml` et `WeaponName_dlc02.fmg.xml`
de [HigorFr/Elden-Ring-Unpacked-msg](https://github.com/HigorFr/Elden-Ring-Unpacked-msg),
au commit `4c9b6171e1820af9d3a75a740fd8a9ebe1e806ff`. Pour chaque langue,
les fichiers se trouvent dans `Xml_msg/<lang>/item_dlc02-msgbnd-dcx/GR/data/INTERROOT_win64/msg/<lang>/`.
Le dépôt ne fournit pas de fichier de licence explicite pour ces textes du jeu.

La conversion conserve seulement les ID et les noms non vides du tableau
`entries/text`. Les entrées marquées `[ERROR]`, `%null%` ou `dummy`, ainsi que
l'identifiant de test `1000`, sont exclues. Seuls les identifiants présents
dans le catalogue anglais valide sont conservés dans les autres langues. Les
noms non disponibles dans une langue restent absents ; l'interface peut alors
utiliser l'anglais. Les glyphes thaïs privés sont convertis à l'affichage à
l'aide de la même table que les notifications du jeu.

Ces fichiers sont une extraction communautaire dont la version exacte du jeu
n'est pas documentée ; ils ne garantissent donc pas la prise en charge d'armes
ajoutées ultérieurement. En cas d'ID ou d'affinité inconnus, le tracker n'invente
pas de nom. Pour une arme améliorée, il cherche d'abord l'ID exact, puis l'ID
de son affinité en retirant un suffixe de niveau compris entre 1 et 25. Les
identifiants absents ne sont pas ramenés arbitrairement à une autre affinité.

Le lecteur complète ce catalogue par les huit armes et boucliers de base du
Tarnished Pack dont les identifiants ont été recoupés entre le [guide Steam](https://steamcommunity.com/sharedfiles/filedetails/?id=3792776566)
et [EldenRingTool](https://github.com/kh0nsu/EldenRingTool/blob/main/items.csv).
Ces noms anglais sont de simples désignations individuelles ; ce complément ne
copie pas le fichier du dépôt, qui ne précise pas de licence. Le nom français
« Épée d'Idus » est attesté dans ce [guide vidéo](https://www.youtube.com/watch?v=iFybd--deW4).
Les autres langues et les affinités non confirmées restent absentes et suivent
les règles de repli habituelles. Cette liste ne constitue pas un relevé complet
des variantes ajoutées au jeu.

Les douze affinités de l'épée d'Idus sont également recensées : leurs lignes
figurent dans [EquipParamWeapon](https://github.com/Karandra/EldenRing-Enhanced-Weapon-Moveset/blob/master/merges/EquipParamWeapon.csv)
et leurs noms anglais et chinois dans cette [liste bilingue](https://github.com/soarqin/ConvergenceER_CN/blob/master/%E6%B8%B8%E6%88%8F%E5%8E%9F%E6%96%87%E5%91%BD%E5%90%8D%E8%A1%A8.md).
Ces dépôts n'indiquent pas de licence : seules les correspondances factuelles
nécessaires ont été relevées. Les autres affinités du pack ne sont pas déduites
du nom de base sans vérification. Les arcs, arbalètes, boucliers, torches,
catalyseurs et munitions font partie du catalogue quand leur ID apparaît dans
les ressources de noms ; le lecteur ne présente que l'équipement actif résolu,
et non l'inventaire complet ni forcément les deux mains simultanément.

Pour régénérer exactement le catalogue depuis une copie locale du dépôt au
commit indiqué, sans accès réseau ni accès aux sauvegardes des joueurs :

```powershell
.\.venv\Scripts\python.exe -m application.tools.generate_weapon_catalog "CHEMIN_VERS_LE_DEPOT_SOURCE" "CHEMIN_VERS_UN_NOUVEAU_FICHIER.json"
```

Le générateur vérifie les empreintes SHA-256 des 45 fichiers XML contre
`weapon_names.source-sha256.json` et refuse d'écraser un fichier existant.
