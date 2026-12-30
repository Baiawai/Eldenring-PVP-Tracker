# Langues du jeu et de l’interface

## Pseudo et capture de l’avatar

Quand un personnage est sélectionné depuis la sauvegarde, son pseudo guide le choix des modèles OCR pour lire le nom sur la fiche. Un joueur peut par exemple avoir le jeu en anglais et un pseudo en japonais. Les messages du jeu continuent d’utiliser la langue du jeu configurée.

Le tracker reconnaît les écritures japonaise, coréenne, chinoise, cyrillique, thaïe et arabe. Pour les caractères partagés entre le japonais et le chinois, il combine les modèles japonais, chinois simplifié et chinois traditionnel. Pour les lettres latines accentuées, il combine les modèles compatibles avec les accents présents. Sans personnage sélectionné, le parcours historique conserve la langue du jeu.

Le tracker lit toujours le pseudo et le niveau sur l’image. Pour enregistrer l’avatar du personnage sélectionné, il exige que le pseudo corresponde exactement après normalisation Unicode NFC et que le niveau soit identique.

Dans un pseudo mixte, les lettres anglaises peuvent apparaître avant, après ou de part et d’autre d’un groupe de caractères chinois, russes, arabes ou thaïs. Le tracker déduit du pseudo sélectionné le nombre de caractères latins à chercher aux extrémités et le sens de lecture. Il lit chaque groupe sur l’image et mesure les espaces qui les séparent. Si deux personnages de même niveau ont des pseudos comme `Luna نور` et `نور Luna`, l’ordre d’affichage peut les rendre indiscernables. L’enregistrement est alors bloqué.

Pour les idéogrammes communs au chinois et au japonais, le tracker lit deux fois le même bloc en inversant la priorité des modèles chinois simplifié et traditionnel. Il compare les traits avec les polices chinoises disponibles dans Windows. En leur absence ou si la comparaison ne suffit pas, il utilise la police intégrée Noto Sans CJK SC. Il compare alors la direction des traits dans chaque caractère pour distinguer par exemple `剑客` et `劍客`. Si l’image contredit les lectures, le tracker réessaie avec chaque modèle séparément à une autre échelle. Si le doute persiste, il écarte la capture. Il ne convertit jamais une graphie dans l’autre pour la faire correspondre à la sauvegarde.

Le dossier [han](han/) contient [Noto Sans CJK SC Regular 2.004](https://github.com/notofonts/noto-cjk/blob/main/Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Regular.otf) (© 2014-2021 Adobe, http://www.adobe.com/) et la [licence SIL Open Font License 1.1](han/OFL.txt). Les fichiers originaux du dépôt Noto CJK sont conservés sans modification. Les objets Git sont `dc15562470b4f842321894787a0d066879ccff8b` pour la police et `d952d62c065f3f35fb83a173496e90b21525aef3` pour la [licence](https://github.com/notofonts/noto-cjk/blob/main/Sans/LICENSE). La comparaison fonctionne hors ligne, sans installer la police dans Windows ni changer la typographie de l’interface.

Pour le coréen, le tracker peut aussi comparer les traits des syllabes à ceux de [Nanum Gothic Regular](https://github.com/google/fonts/tree/main/ofl/nanumgothic). Ce recours fonctionne hors ligne lorsque Malgun Gothic est absente ou que la comparaison avec cette police ne donne pas de résultat fiable. Il ne modifie pas les polices de Windows ni celles de l’interface.

Pour un pseudo qui mêle lettres anglaises et syllabes coréennes, le tracker repère les groupes de caractères et mesure leur espacement sur l’image. Il lit chaque groupe séparément, ce qui permet par exemple de distinguer `Luna기사` et `Luna 기사`. Si les écritures sont difficiles à séparer, il conserve la lecture de la ligne entière. Quand l’espacement est ambigu ou trop large pour un seul espace, il écarte la capture pour éviter d’attribuer l’avatar au mauvais personnage.

Le dossier [hangul](hangul/) contient le fichier original `NanumGothic-Regular.ttf` de NHN Corporation et sa [licence SIL Open Font License 1.1](hangul/OFL.txt). Le fichier provient de Google Fonts, objet Git `2aa2b20905b4136808a0126d8e36e5c0f576715c`. Aucune copie de Malgun Gothic n’est distribuée.

Pour rejouer les 60 fiches fictives en masquant Malgun Gothic au lecteur, exécuter cette commande depuis la racine du projet.

```powershell
.\.venv\Scripts\python.exe tests\support\check_profile_capture_languages.py --without-malgun
```

L’option `--all-game-languages` ajoute 840 essais en présentant chaque fiche avec les 14 autres réglages de langue du jeu. Les 60 fiches comprennent trois exemples par langue et un témoin commun, `Luna`. Seul le réglage de reconnaissance change entre deux lectures de la même fiche. Chaque essai vérifie le pseudo, le niveau, la zone du portrait, puis l’enregistrement et la relecture de l’avatar dans une base temporaire.

```powershell
.\.venv\Scripts\python.exe tests\support\check_profile_capture_languages.py --without-malgun --all-game-languages
```

L’option `--mixed` teste 30 pseudos mixtes avec le jeu réglé sur l’anglais. Les 15 exemples japonais et les 15 exemples coréens placent les lettres latines avant, après ou de part et d’autre des autres caractères, avec ou sans espace. Pour comparer les résultats avec et sans accès à Malgun Gothic, exécuter les deux commandes suivantes.

```powershell
.\.venv\Scripts\python.exe tests\support\check_profile_capture_languages.py --mixed
.\.venv\Scripts\python.exe tests\support\check_profile_capture_languages.py --mixed --without-malgun
```

L’option `--mixed-five` rejoue 165 essais avec le jeu réglé sur l’anglais. Elle vérifie 75 enregistrements et relectures d’avatars pour des pseudos mixtes en chinois simplifié, chinois traditionnel, russe, arabe et thaï. Les 90 autres essais doivent refuser un personnage du même niveau dont le pseudo diffère par la graphie chinoise (30 cas) ou par un espace (60 cas).

```powershell
.\.venv\Scripts\python.exe tests\support\check_profile_capture_languages.py --mixed-five
```

Pour masquer toutes les polices chinoises de Windows au lecteur, ajouter `--without-windows-chinese`. La première commande conserve les fiches d’origine dessinées avec Microsoft YaHei et Microsoft JhengHei quand ces polices sont disponibles. La seconde dessine aussi les pseudos chinois avec la police intégrée. Dans les deux cas, les 90 refus doivent s’accompagner d’une lecture exacte du pseudo affiché et du niveau.

```powershell
.\.venv\Scripts\python.exe tests\support\check_profile_capture_languages.py --mixed-five --without-windows-chinese
.\.venv\Scripts\python.exe tests\support\check_profile_capture_languages.py --mixed-five --without-windows-chinese --render-bundled-chinese
```

## Catalogues et reconnaissance des messages

Le catalogue `network_messages.json` rassemble 72 messages par langue pour les 15 langues du jeu : réseau, Colisée, mort et limite d’inventaire. Ils proviennent de [HigorFr/Elden-Ring-Unpacked-msg](https://github.com/HigorFr/Elden-Ring-Unpacked-msg), dérivé de [elden-ring-data/msg](https://github.com/elden-ring-data/msg). Les champs entre chevrons sont des valeurs variables du jeu.

Une comparaison ponctuelle avec le dépôt HigorFr au commit `4c9b6171e1820af9d3a75a740fd8a9ebe1e806ff` a retrouvé les 990 textes locaux initiaux à l’identique dans les fichiers XML correspondants. Les quatre messages d’échec d’invasion et les messages d’activation et de désactivation de l’aide des chasseurs ajoutés ensuite dans chaque langue proviennent du même commit. Le dépôt n’indique pas de version précise du jeu pour cette extraction ; cette comparaison ne garantit donc pas la couverture de toutes les mises à jour du jeu.

La langue de l’interface et celle utilisée pour la reconnaissance des messages du jeu se règlent séparément. Les modèles OCR locaux proviennent du dépôt officiel [tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast). Les deux variantes espagnoles partagent un modèle. Toutes les langues, y compris le français et l’anglais, utilisent les modèles locaux du projet.

`ui_packs.json` et `static/ui-packs.js` contiennent les traductions hors ligne de l’interface. Les traductions ont été générées automatiquement avec des modèles Argos Translate, puis les principaux libellés ont été corrigés ; elles ne sont pas toutes révisées par des locuteurs natifs. Les textes de victoire, défaite et égalité proviennent du jeu.

Les tests vérifient la classification des 1 080 textes du catalogue et des transitions simulées pour les 15 langues. Le test OCR automatisé vérifie des messages de victoire synthétiques en français et en anglais ; un ancien essai exploratoire sur images synthétiques avait reconnu 167 messages sur 180, sans constituer un test permanent. La lecture et le suivi nécessitent encore une validation sur des captures réelles, notamment en arabe et dans les écritures est-asiatiques. Les messages identiques d’invocation et d’arrivée d’un chasseur restent volontairement ambigus.
