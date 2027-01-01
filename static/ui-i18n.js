(function () {
    let language = 'fra';
    // BEGIN SHARED FAQ
    const faqFrench = {"faq_q_12":"Faut-il installer Python ou Tesseract ?","faq_a_12":"La version Store comprend les composants nécessaires. Pour lancer le projet depuis ses sources, installez Python et préparez la distribution locale de Tesseract ou utilisez une installation existante ; consultez le README du projet.","faq_q_01":"Comment démarrer le suivi ?","faq_a_01":"Lancez le tracker et Elden Ring, sélectionnez le personnage utilisé et vérifiez la langue du jeu dans Configuration. Cliquez sur Start pour lancer le suivi, ou activez son démarrage automatique. Stop arrête le suivi ; le relancer remet la session en mémoire à zéro sans effacer les statistiques enregistrées.","faq_q_05":"Comment choisir la langue ?","faq_a_05":"Au premier lancement, l’interface utilise la langue du navigateur si elle est prise en charge, sinon l’anglais. Le tracker essaie de détecter la langue du jeu dans les réglages Steam ; à défaut, il utilise l’anglais. Vous pouvez choisir ces deux langues séparément dans Configuration. Vos choix sont conservés.","faq_q_03":"Quels modes sont suivis ?","faq_a_03":"L’arène 1v1, les invasions et les défenses sont séparées. Les égalités concernent uniquement l’arène.","faq_q_19":"Comment le tracker établit-il les statistiques ?","faq_a_19":"Il capture l’écran du jeu et lit les notifications grâce à l’OCR, ou reconnaissance optique de caractères : cette technologie transforme le texte d’une image en texte lisible. Il identifie les événements et résultats pour mettre à jour les statistiques du mode concerné. L’OCR peut mal lire ou manquer une notification.","faq_q_02":"Le jeu doit-il rester visible ?","faq_a_02":"Gardez Elden Ring au premier plan pendant la détection. Les notifications masquées ou absentes ne peuvent pas être lues.","faq_q_06":"Comment régler les captures ?","faq_a_06":"Dans Configuration → Capture, la zone de notification est détectée automatiquement et stabilisée après reconnaissance d’un message sur deux lignes. Si la fenêtre ou l’écran change, la détection reprend. Vous pouvez vérifier l’aperçu ou choisir un réglage manuel. La capture fonctionne sans délai volontaire ajouté ; il n’y a plus de réglage d’intervalle. Sa vitesse dépend du traitement et du PC.","faq_q_20":"Que se passe-t-il lorsque l’overlay Steam est ouvert ?","faq_a_20":"La capture se met en pause tant que l’overlay Steam est détecté. Fermez-le pour reprendre. Avec la capture classique, le jeu doit aussi être au premier plan. Le mode expérimental de capture en arrière-plan peut continuer derrière une autre fenêtre, si le jeu n’est pas réduit et fournit des images. Les notifications masquées par Steam peuvent être manquées.","faq_q_04":"Pourquoi un résultat manque-t-il ?","faq_a_04":"Le tracker lit les notifications à l’écran par reconnaissance de texte (OCR). Un message masqué, manqué ou mal lu peut laisser un résultat inconnu. Vérifiez la langue du jeu et la zone dans Configuration → Capture, puis testez-la avec un exemple reconnu sur deux lignes.","faq_q_07":"Comment lire les statistiques ?","faq_a_07":"Les statistiques concernent le personnage sélectionné et séparent les modes. Le taux de victoire divise les victoires par les victoires, défaites et égalités ; les égalités concernent uniquement l’arène. La période et les graphiques utilisent les captures conservées, tandis que les totaux restent cumulés. Les relations de dominance utilisent les duels d’arène attribuables dans l’historique conservé ; l’adversaire Steam reste probable.","faq_q_15":"Comment récupérer mon profil de personnage ?","faq_a_15":"Dans Configuration → Profil, le pseudo et le niveau viennent de la sauvegarde du personnage sélectionné. Pour son avatar, lancez la capture puis ouvrez l’écran « Quitter la partie » du jeu sans quitter. Vérifiez l’aperçu avant d’enregistrer ou annulez. L’image est conservée pour ce personnage ; la capture ne remplace pas son identité issue de la sauvegarde.","faq_q_08":"Que montre la page Joueurs ?","faq_a_08":"La page Joueurs regroupe les rencontres du personnage sélectionné : noms en jeu et profils Steam, résultats, pays connu et dernière rencontre. Vous pouvez rechercher, filtrer, ajouter des favoris et des catégories. Ouvrir une ligne referme la fiche précédente. Les captures disponibles s’ouvrent depuis la fiche. Un nom en jeu et un compte Steam restent des identités distinctes, même s’ils se ressemblent.","faq_q_17":"Comment activer la détection Steam ?","faq_a_17":"Dans Configuration → P2P, activez la détection des joueurs. L’activation automatique du journal Steam est proposée par défaut : elle demande à Steam d’activer le journal nécessaire au démarrage du tracker ou de Steam. Si elle échoue, la commande manuelle reste disponible. Les profils observés ne sont pas automatiquement associés aux personnages en jeu.","faq_q_09":"Comment fonctionne le ping ?","faq_a_09":"Les informations Steam et le ping apparaissent lorsqu’ils sont disponibles. Une adresse peut être celle d’un relais et sa localisation reste indicative. La mesure avancée du ping peut demander une autorisation administrateur Windows. En cas de refus ou d’indisponibilité, le ping Steam est utilisé lorsqu’il est disponible. La mesure avancée est demandée automatiquement au démarrage du suivi dans les versions Store et de développement.","faq_q_11":"Le classement est-il disponible ?","faq_a_11":"La participation est facultative pour chaque personnage et nécessite l’accord général et une connexion Steam vérifiée. Accepter les conditions permet aussi d’afficher les profils dans l’application. La version Store utilise eldenringpvp.com ; la version de développement utilise son site local configuré. Le classement par personnage nécessite une API du site compatible.","faq_q_18":"Comment connecter Steam et participer au classement ?","faq_a_18":"Dans Configuration → Classement en ligne, choisissez votre personnage. Si le suivi est actif, attendez la fin du combat avant de l’arrêter. Autorisez ce personnage, acceptez les conditions, puis connectez Steam. La confirmation peut être automatique. Si un code apparaît, saisissez-le dans le tracker sans le partager. Le lien vers votre profil Steam reste facultatif. Une synchronisation en attente ne confirme pas la publication. En cas de blocage, cliquez sur « Copier le diagnostic ».","faq_q_21":"Mes anciens combats sont-ils importés dans le classement ?","faq_a_21":"Après association de l’ancien profil au bon personnage et autorisation de sa participation, les statistiques locales existantes sont reprises par mode comme historique antérieur non vérifié. Elles ne sont pas copiées sur tous les personnages. Les nouveaux combats autorisés sont synchronisés ; les envois interrompus sont réessayés sans compter deux fois un événement déjà accepté.","faq_q_22":"Puis-je utiliser le tracker sans connexion ?","faq_a_22":"Le suivi et les statistiques locales restent disponibles hors ligne. Le classement en ligne et la connexion Steam nécessitent Internet ; les événements de classement en attente sont réessayés au retour de la connexion.","faq_q_23":"Quelles informations d’activité le tracker transmet-il ?","faq_a_23":"La version Store transmet au site un identifiant aléatoire au démarrage, puis un signal d’activité environ toutes les cinq minutes lorsque l’interface est utilisée ou que le suivi est actif, indépendamment du classement. Pour les participants, un signal distinct peut indiquer publiquement une activité récente. La version de développement ne transmet pas ce signal au service public. La copie complète de la sauvegarde du jeu n’est pas envoyée.","faq_q_10":"Où sont mes données ?","faq_a_10":"Les statistiques, réglages, captures et historiques sont stockés sur votre PC. Consultez Informations → Dossier des données pour connaître leur emplacement, puis arrêtez le tracker avant de sauvegarder les dossiers indiqués.","faq_q_14":"Comment protéger mes informations ?","faq_a_14":"Les sauvegardes du tracker, copies de sauvegarde du jeu, captures et historiques peuvent contenir des données personnelles : protégez-les avant tout partage. La participation au classement se choisit par personnage. La participation inclut le partage des détails du personnage et des rencontres Steam ; le lien vers le profil Steam reste facultatif. Refuser la participation arrête les futurs envois concernés, mais ne supprime pas automatiquement une fiche déjà publiée.","faq_q_16":"Comment fonctionnent l’archivage et la purge de l’historique ?","faq_a_16":"Arrêtez le suivi avant d’archiver ou de purger l’historique actif. L’archivage retire les événements de la liste, y compris les rencontres Steam, et les conserve chiffrés localement. La restauration ajoute les événements absents sans doublons et conserve l’archive. La purge retire l’historique actif mais conserve les archives, les captures et les statistiques cumulées.","faq_q_13":"Fermer l’onglet arrête-t-il le suivi ?","faq_a_13":"Fermer l’onglet laisse le tracker actif. Stop arrête le suivi ; Configuration → Quitter ferme le programme. Redémarrer le suivi remet la session en mémoire à zéro, mais conserve les statistiques enregistrées.","faq_q_24":"Comment choisir ou changer de personnage ?","faq_a_24":"Choisissez le personnage de votre sauvegarde que vous utilisez en jeu. Pour en changer, arrêtez le suivi puis utilisez le menu du personnage et actualisez la liste si nécessaire. Les statistiques, captures et rencontres restent séparées. Un changement de personnage en jeu ne remplace pas votre sélection dans le tracker.","faq_q_25":"Que deviennent mes anciennes données après la mise à jour ?","faq_a_25":"Si un seul personnage correspond au nom et au niveau de l’ancien profil, l’association est automatique. Sinon, le tracker attend votre choix et la confirmation de l’association. Les anciens scores, captures et historiques sont conservés ; ils ne sont pas répartis arbitrairement entre plusieurs personnages. Les données sans attribution restent consultables séparément.","faq_q_26":"Le tracker modifie-t-il ma sauvegarde du jeu ?","faq_a_26":"Non. Le tracker lit une copie locale de la sauvegarde pour identifier les personnages et leur équipement, sans modifier le fichier utilisé par le jeu. Si la sauvegarde est absente, inaccessible ou illisible, aucune identité n’est inventée : vérifiez son emplacement et actualisez les personnages. Les copies conservées dans les données du tracker doivent être protégées comme vos sauvegardes.","faq_q_27":"Le tracker peut-il se lancer automatiquement avec le jeu ?","faq_a_27":"Oui, avec l’option de Configuration → Général. Un petit programme compagnon démarre avec Windows et ouvre le tracker au lancement d’Elden Ring s’il n’est pas déjà actif. Windows doit autoriser ce démarrage ; la désactivation dans ses réglages est respectée. Après avoir quitté le tracker, le compagnon attend le prochain lancement du jeu. Le démarrage automatique du suivi est un réglage distinct.","faq_q_28":"Comment afficher l’overlay en jeu ?","faq_a_28":"Activez-le dans Configuration → Overlay en jeu et choisissez sa position, son apparence et les informations affichées. Pour une nouvelle installation, il apparaît par défaut pendant la capture ; les utilisateurs existants conservent leur réglage. Utilisez le mode fenêtré ou sans bordure : le plein écran exclusif peut le masquer. Il reste aussi masqué si Windows ne permet pas de l’exclure des captures.","faq_q_29":"Que représentent les pays et les drapeaux ?","faq_a_29":"Dans le tracker, le pays d’un joueur Steam est estimé à partir de sa connexion lorsqu’elle est disponible. Un relais ou un VPN peut rendre cette estimation inexacte. Sur le site, un profil du tracker peut aussi utiliser un pays associé à sa langue d’interface déclarée. Ces indications ne prouvent ni la nationalité ni la position exacte. Le filtre propose seulement les pays connus.","faq_q_30":"Comment le tag « Utilisateur du tracker » est-il vérifié ?","faq_a_30":"Avec les autorisations nécessaires, le tracker compare les profils Steam connus aux participants visibles sur le site. Les résultats sont conservés localement pendant 24 heures ; une tâche en arrière-plan vérifie les profils nouveaux ou expirés, sans tout recalculer à chaque ouverture de Joueurs. Une vérification en cours, un échec réseau ou un profil privé ne prouvent pas que le joueur n’utilise pas le tracker.","faq_q_31":"Comment les mises à jour de l’application fonctionnent-elles ?","faq_a_31":"Une installation Microsoft Store vérifie les mises à jour via le Store. Lorsqu’une mise à jour est confirmée, le tracker attend la fin d’un combat en cours puis propose son installation. La disponibilité dépend du Store ; la relance automatique n’est pas garantie. Sauvegardez vos données avant une mise à jour importante. La version de développement se met à jour séparément. Une fois confirmée, cette mise à jour est nécessaire pour continuer à utiliser le tracker.","faq_q_32":"Puis-je activer des alertes sonores ?","faq_a_32":"Oui, dans Configuration → Notifications. Vous pouvez choisir le son, écouter un aperçu et activer séparément les alertes proposées pour l’arène, l’invasion et la défense. Une alerte dépend de la reconnaissance de l’événement correspondant ; elle ne remplace pas les notifications du jeu.","faq_q_33":"Pourquoi mon arme principale est-elle absente ou ancienne ?","faq_a_33":"L’arme affichée vient de la main active dans la dernière copie de sauvegarde lue, pas d’une lecture continue de l’écran. Après un changement d’équipement enregistré par le jeu, arrêtez le suivi et actualisez les personnages. Un équipement non reconnu reste indisponible. Le nom suit la langue prise en charge par le catalogue, avec un repli en anglais."};
    const faqOrder = ["12","01","24","25","26","05","03","19","02","06","20","04","07","15","33","08","29","30","17","09","28","32","27","11","18","21","22","23","10","14","16","31","13"];
    const faqList = document.querySelector('.faq-list');
    if (faqList) {
        faqOrder.forEach(function (number) {
            const questionKey = 'faq_q_' + number, answerKey = 'faq_a_' + number;
            let question = faqList.querySelector('[data-i18n="' + questionKey + '"]');
            let item = question && question.closest('.faq-item');
            if (!item) {
                item = document.createElement('details'); item.className = 'faq-item';
                question = document.createElement('summary'); question.dataset.i18n = questionKey;
                item.appendChild(question);
            }
            let answer = item.querySelector('[data-i18n="' + answerKey + '"]');
            if (!answer) {
                answer = document.createElement('p'); answer.dataset.i18n = answerKey;
                item.appendChild(answer);
            }
            for (const [node, key] of [[question, questionKey], [answer, answerKey]]) {
                node.textContent = faqFrench[key]; node.dataset.i18nFr = faqFrench[key];
            }
            faqList.appendChild(item);
        });
    }
    // END SHARED FAQ
    // Keep the community link available when an existing server has cached its template.
    const informationShell = document.querySelector('#information_panel .information-shell');
    if (informationShell && !informationShell.querySelector('.information-discord-panel')) {
        informationShell.querySelectorAll('.information-discord').forEach(node => node.remove());
        const panel = document.createElement('section');
        panel.className = 'information-discord-panel';
        panel.setAttribute('aria-labelledby', 'information_discord_title');
        panel.innerHTML = '<img class="information-discord-icon" src="/static/icon-discord-bronze.png" alt=""><div class="information-discord-content"><h2 id="information_discord_title" data-i18n="information_discord_title">Aide et assistance</h2><p data-i18n="information_discord_help">Pour toute aide ou demande de support, rejoignez notre serveur Discord.</p><a class="information-discord" href="https://discord.gg/y79z83D2Ua" target="_blank" rel="noopener noreferrer" data-i18n="information_discord">Rejoindre le serveur Discord</a></div>';
        informationShell.prepend(panel);
    }
    // Remove the former standalone notice from templates cached by the server.
    if (informationShell) informationShell.querySelectorAll('[data-i18n="tracker_presence_notice"]').forEach(node => node.remove());
    const rankingPanel = document.querySelector('.cadre_multi');
    if (rankingPanel) {
        // Restore the original layout even when Flask has cached the disabled-page template.
        const header = rankingPanel.querySelector('.leaderboard-header');
        if (header && !header.querySelector('.leaderboard-intro')) {
            const intro = document.createElement('p');
            intro.className = 'leaderboard-intro'; intro.dataset.i18n = 'leaderboard_intro';
            intro.textContent = 'Retrouvez les résultats des combattants de l’arène.';
            header.querySelector('div').appendChild(intro);
        }
        if (header && !header.querySelector('#leaderboard_refresh')) {
            const refresh = document.createElement('button');
            refresh.type = 'button'; refresh.id = 'leaderboard_refresh'; refresh.dataset.i18n = 'leaderboard_refresh';
            refresh.textContent = 'Actualiser'; header.appendChild(refresh);
        }
        rankingPanel.querySelectorAll('.leaderboard-intro, #leaderboard_refresh').forEach(node => { node.hidden = false; });
        const rankingContent = rankingPanel.querySelector('.panel_multi_body');
        if (rankingContent) { rankingContent.id = 'leaderboard_content'; rankingContent.hidden = true; }
        if (header) {
            let options = rankingPanel.querySelector('.leaderboard-content-options');
            if (!options) { options = document.createElement('section'); options.className = 'leaderboard-content-options'; }
            options.innerHTML = '<a class="leaderboard-report" data-i18n="leaderboard_report_button" href="https://discord.gg/y79z83D2Ua" target="_blank" rel="noopener noreferrer">Signaler un contenu</a>';
            header.parentElement.appendChild(options);
        }
        const status = rankingPanel.querySelector('#leaderboard_status');
        if (status) {
            status.hidden = true; status.removeAttribute('data-i18n'); status.textContent = '';
        }
    }
    // Remove the former card action even when Flask serves a cached template.
    document.querySelectorAll('#leaderboard_player_dialog .leaderboard-player-report, #leaderboard_player_dialog .leaderboard-player-report-help')
        .forEach(node => node.remove());
    // Older cached templates still contain the former section heading.
    const diagnosticsSection = document.querySelector('.diagnostics-settings[setting="6"]');
    if (diagnosticsSection) {
        const heading = diagnosticsSection.querySelector(':scope > #diagnostics_title');
        if (heading) heading.remove();
        diagnosticsSection.removeAttribute('aria-labelledby');
        diagnosticsSection.setAttribute('aria-label', 'Diagnostic');
        diagnosticsSection.dataset.i18nAria = 'diagnostics_title';
        diagnosticsSection.dataset.i18nAriaFr = 'Diagnostic';
    }
    // Refresh the favicon even when the running server has cached an older template.
    document.querySelectorAll('link[rel~="icon"]').forEach(link => { link.href = '/static/tracker-eye-ornament.ico'; });
    const profileInstructions = document.getElementById('profile_capture_instructions');
    const profileCaptureLabel = 'Récupérer mon avatar';
    const profileCaptureHelp = 'Après sélection du personnage, son pseudo et son niveau viennent d’une copie de la sauvegarde du jeu. Ouvrez « Quitter la partie » dans le jeu sans quitter pour récupérer son avatar, puis vérifiez l’aperçu avant d’enregistrer.';
    const profileSidebarHelp = 'Après sélection du personnage, son pseudo et son niveau viennent d’une copie de la sauvegarde du jeu. Ouvrez « Quitter la partie » dans le jeu sans quitter pour récupérer son avatar, puis vérifiez l’aperçu avant d’enregistrer.';
    document.querySelectorAll('#profile_capture_start, .carde_info[info="profile"] h5, .carde_info[info="pseudo"] h5').forEach(function (node) {
        node.dataset.i18n = 'profile_capture_start';
        node.dataset.i18nFr = profileCaptureLabel;
        node.textContent = profileCaptureLabel;
    });
    const profileCaptureSuccess = document.getElementById('profile_capture_success');
    if (profileCaptureSuccess) {
        profileCaptureSuccess.dataset.i18n = 'profile_capture_success';
        profileCaptureSuccess.dataset.i18nFr = 'Avatar récupéré. Vérifiez l’aperçu avant d’enregistrer.';
        profileCaptureSuccess.textContent = profileCaptureSuccess.dataset.i18nFr;
    }
    if (profileInstructions && !profileInstructions.classList.contains('profile-capture-guide')) {
        profileInstructions.dataset.i18n = 'profile_step_menu';
        profileInstructions.dataset.i18nFr = profileCaptureHelp;
        profileInstructions.textContent = profileCaptureHelp;
    }
    // Upgrade the guidance in templates cached by an already-running tracker.
    const legacyProfile = document.querySelector('.carde_info[info="pseudo"]');
    if (legacyProfile) {
        legacyProfile.setAttribute('info', 'profile');
        const title = legacyProfile.querySelector('h5');
        const description = legacyProfile.querySelector('p');
        if (title) { title.classList.remove('btr_3'); title.dataset.i18n = 'profile_capture_start'; title.dataset.i18nFr = profileCaptureLabel; title.textContent = profileCaptureLabel; }
        if (description) description.classList.remove('btr_4');
        document.querySelectorAll('.carde_info[info="avatar"], .carde_info[info="niveau"]').forEach(node => node.remove());
    }
    const profileGuidance = document.querySelector('.carde_info[info="profile"] p');
    if (profileGuidance) {
        profileGuidance.dataset.i18n = 'sidebar_profile_guidance';
        profileGuidance.dataset.i18nFr = profileSidebarHelp;
        profileGuidance.textContent = profileSidebarHelp;
    }
    // The old legacy labels say only "your language"; this card configures
    // game recognition, independently of the interface language.
    const gameLanguageCard = document.querySelector('.sidebar-guidance .carde_info[info="languages"]');
    if (gameLanguageCard) {
        const title = gameLanguageCard.querySelector('h5');
        const description = gameLanguageCard.querySelector('p');
        if (title) {
            title.dataset.i18n = 'game_language_label';
            title.dataset.i18nFr = 'Langue du jeu';
        }
        if (description) {
            description.dataset.i18n = 'help_game_language';
            description.dataset.i18nFr = 'Choisit la langue utilisée pour reconnaître les messages du jeu sans modifier ses réglages.';
        }
    }
    // Keep the entire guidance card operable, including in cached templates.
    document.querySelectorAll('.sidebar-guidance .carde_info[info="languages"], .sidebar-guidance .carde_info[info="profile"]').forEach(function(card) {
        let hint = card.querySelector('.sidebar-guidance-action');
        if (!hint) { hint = document.createElement('p'); hint.className = 'sidebar-guidance-action'; card.appendChild(hint); }
        hint.dataset.i18n = 'sidebar_guidance_hint';
        hint.dataset.i18nFr = 'Cliquez dans le cadre pour accéder à cette option.';
        hint.textContent = hint.dataset.i18nFr;
        card.setAttribute('role', 'button'); card.tabIndex = 0;
        card.addEventListener('keydown', function(event) {
            if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); card.click(); }
        });
    });
    document.querySelectorAll('.carde_info[info="captures"]').forEach(node => node.remove());
    [['languages', 'icon-settings-bronze.png'], ['profile', 'icon-edit-profile-bronze.png']].forEach(function (entry) {
        const icon = document.querySelector('.carde_info[info="' + entry[0] + '"] img');
        if (icon) { icon.src = '/static/' + entry[1]; icon.alt = ''; }
    });
    // Refresh the ornament label even when the running tracker serves an older template.
    const ornamentLabel = document.querySelector('label[data-i18n="display_arabesques"]');
    if (ornamentLabel) {
        ornamentLabel.dataset.i18nFr = 'Visibilité des ornements';
        ornamentLabel.textContent = ornamentLabel.dataset.i18nFr;
    }
    const settingsPanel = document.querySelector('.settings-panel');
    // Upgrade the markup served by an already-running tracker with a cached template.
    const oldHeading = settingsPanel && settingsPanel.querySelector('.settings-page-heading');
    if (oldHeading) {
        oldHeading.classList.replace('settings-page-heading', 'page-heading');
        const oldIcon = oldHeading.querySelector('.settings-page-heading-icon');
        if (oldIcon) oldIcon.classList.replace('settings-page-heading-icon', 'page-heading-icon');
    }
    if (settingsPanel && !settingsPanel.querySelector('.page-heading')) {
        // Support a template cached by the running tracker after a page refresh.
        const heading = document.createElement('header');
        heading.className = 'page-heading';
        const frame = document.createElement('span');
        frame.className = 'page-heading-icon';
        const icon = document.createElement('img');
        icon.src = '/static/icon-settings-bronze.png'; icon.alt = '';
        const title = document.createElement('h1'); title.textContent = 'Configuration';
        frame.appendChild(icon); heading.append(frame, title); settingsPanel.prepend(heading);
    }
    const settingsHeadingIcon = settingsPanel && settingsPanel.querySelector('.page-heading-icon img');
    if (settingsHeadingIcon) settingsHeadingIcon.src = '/static/icon-settings-bronze.png';
    const headingPages = [
        ['.cadre_multi', 'menu_button_multi', 'ranking', 'Classement'],
        ['#stats_panel', 'menu_button_info', 'statistics', 'Statistiques'],
        ['#players_panel', 'menu_button_players', 'players', 'Joueurs'],
        ['#history_panel', 'menu_button_history', 'history', 'Historique'],
        ['#information_panel', 'menu_button_information', 'information', 'Informations']
    ];
    headingPages.forEach(function (entry) {
        const panel = document.querySelector(entry[0]);
        if (!panel || panel.querySelector(':scope > .page-heading')) return;
        const heading = document.createElement('header');
        heading.className = 'page-heading';
        const frame = document.createElement('span');
        frame.className = 'page-heading-icon';
        const icon = document.createElement('img');
        icon.src = '/static/page-icon-' + entry[2] + '.png'; icon.alt = '';
        const title = document.createElement('span');
        title.className = 'page-heading-title';
        const menu = entry[1] && document.getElementById(entry[1]);
        const updateTitle = () => { title.textContent = menu && menu.textContent.trim() || entry[3]; };
        if (menu) new MutationObserver(updateTitle).observe(menu, {childList:true, subtree:true, characterData:true});
        updateTitle();
        frame.appendChild(icon); heading.append(frame, title); panel.prepend(heading);
    });
    document.querySelectorAll('.page-heading').forEach(function(pageHeading) {
        const panel = pageHeading.parentElement;
        let sparks = pageHeading.querySelector('.page-heading-sparks');
        if (!sparks) {
            sparks = document.createElement('span');
            sparks.className = 'page-heading-sparks';
            sparks.setAttribute('aria-hidden', 'true');
            pageHeading.prepend(sparks);
        }
        function regenerateHeadingSparks() {
            const fragment = document.createDocumentFragment();
            for (let index = 0; index < 130; index++) {
                const spark = document.createElement('i');
                const x = Math.pow(Math.random(), 1.25) * 96;
                const y = 50 + (Math.random() + Math.random() + Math.random() - 1.5) * 18;
                const size = .5 + Math.random() * 1.3;
                spark.style.left = x + '%'; spark.style.top = y + '%';
                spark.style.width = size + 'px'; spark.style.height = size + 'px';
                spark.style.opacity = .18 + Math.random() * .48;
                fragment.appendChild(spark);
            }
            sparks.replaceChildren(fragment);
        }
        let wasVisible = getComputedStyle(panel).display !== 'none' && !panel.hidden;
        if (wasVisible) regenerateHeadingSparks();
        new MutationObserver(function () {
            const visible = getComputedStyle(panel).display !== 'none' && !panel.hidden;
            if (visible && !wasVisible) regenerateHeadingSparks();
            wasVisible = visible;
        }).observe(panel, {attributes:true, attributeFilter:['style', 'class', 'hidden']});
    });
    // Provide translated tooltips on the existing settings icons.
    const settingsTitles = {
        '0': ['settings_tab_general', 'Général'],
        '10': ['settings_tab_notifications', 'Notifications'],
        '1': ['settings_tab_display', 'Graphismes'],
        '2': ['settings_tab_capture', 'Capture'],
        '8': ['settings_overlay_section', 'Overlay en jeu'],
        '3': ['settings_tab_profile', 'Profil'],
        '5': ['settings_tab_p2p', 'P2P'],
        '9': ['settings_tab_data', 'Données du tracker'],
        '6': ['settings_tab_diagnostics', 'Diagnostic'],
        '7': ['online_title', 'Classement en ligne'],
        '4': ['settings_tab_exit', 'Quitter']
    };
    document.querySelectorAll('.contente_header_settings .btn_menu_settings[menu]').forEach(function(tab) {
        const entry = settingsTitles[tab.getAttribute('menu')];
        if (!entry) return;
        tab.dataset.i18nTitle = entry[0];
        tab.dataset.i18nTitleFr = entry[1];
        tab.title = entry[1];
        if (tab.hasAttribute('data-i18n-aria')) {
            tab.dataset.i18nAria = entry[0];
            tab.setAttribute('aria-label', entry[1]);
        }
    });
    // Add accessible translations to templates already cached by the running server.
    [['.players-overview', 'players_recognized', 'Joueurs identifiés'],
     ['#capture_mode', 'captures_mode_label', 'Mode des captures']].forEach(function(entry) {
        const node = document.querySelector(entry[0]);
        if (node) { node.dataset.i18nAria = entry[1]; node.dataset.i18nAriaFr = entry[2]; }
    });
    window.uiT = function(key, french) {
        const pack = window.ELDEN_UI_PACKS && window.ELDEN_UI_PACKS[language];
        return pack && pack.modern && pack.modern[key] ? pack.modern[key] : french;
    };
    // Keep cancellation the default, including Escape and programmatic dismissal.
    window.uiConfirm = function({section, title, message, accept, destructive = false}) {
        if (document.querySelector('dialog[open]')) return Promise.resolve(false);
        const dialog = document.createElement('dialog');
        dialog.className = 'tracker-dialog';
        dialog.dataset.section = section;
        dialog.setAttribute('aria-labelledby', 'tracker_confirmation_title');
        dialog.setAttribute('aria-describedby', 'tracker_confirmation_message');
        dialog.innerHTML = `
            <header class="tracker-dialog-header"><h2 id="tracker_confirmation_title"></h2></header>
            <p class="tracker-dialog-body" id="tracker_confirmation_message"></p>
            <form method="dialog" class="tracker-dialog-actions">
                <button class="tracker-cancel" value="cancel" autofocus></button>
                <button class="tracker-accept" value="confirm"></button>
            </form>`;
        dialog.classList.toggle('tracker-destructive', destructive);
        function translate() {
            dialog.querySelector('h2').textContent = title();
            dialog.querySelector('p').textContent = message();
            dialog.querySelector('.tracker-cancel').textContent = window.uiT('online_cancel', 'Annuler');
            dialog.querySelector('.tracker-accept').textContent = accept ? accept() : window.uiT('online_steam_code_confirm', 'Confirmer');
        }
        translate();
        document.addEventListener('ui-language-change', translate);
        document.body.appendChild(dialog);
        return new Promise(resolve => {
            dialog.addEventListener('close', () => {
                document.removeEventListener('ui-language-change', translate);
                dialog.remove();
                resolve(dialog.returnValue === 'confirm');
            }, {once:true});
            dialog.showModal();
        });
    };
    // Remember the key for temporary status text so language changes update it too.
    window.uiSetStatus = function(node, key, french) {
        if (!node) return;
        if (!key) {
            delete node.dataset.i18n;
            delete node.dataset.i18nFr;
            node.textContent = '';
            return;
        }
        node.dataset.i18n = key;
        node.dataset.i18nFr = french;
        node.textContent = window.uiT(key, french);
    };
    window.uiApplyLanguage = function(next) {
        language = next || 'fra';
        const pack = window.ELDEN_UI_PACKS && window.ELDEN_UI_PACKS[language];
        document.documentElement.lang = pack ? pack.html_lang : 'fr';
        document.querySelectorAll('[data-i18n]').forEach(function(node) {
            if (!Object.prototype.hasOwnProperty.call(node.dataset, 'i18nFr')) node.dataset.i18nFr = node.textContent;
            if (node.dataset.i18n === 'invasion') node.dataset.i18nFr = 'Invasions';
            if (node.dataset.i18n === 'arena') node.dataset.i18nFr = 'Arène 1v1';
            node.textContent = window.uiT(node.dataset.i18n, node.dataset.i18nFr);
        });
        document.querySelectorAll('[data-i18n-title]').forEach(function(node) {
            if (!Object.prototype.hasOwnProperty.call(node.dataset, 'i18nTitleFr')) node.dataset.i18nTitleFr = node.title || '';
            node.title = window.uiT(node.dataset.i18nTitle, node.dataset.i18nTitleFr);
        });
        document.querySelectorAll('[data-i18n-placeholder]').forEach(function(node) {
            if (!Object.prototype.hasOwnProperty.call(node.dataset, 'i18nPlaceholderFr')) node.dataset.i18nPlaceholderFr = node.getAttribute('placeholder') || '';
            node.setAttribute('placeholder', window.uiT(node.dataset.i18nPlaceholder, node.dataset.i18nPlaceholderFr));
        });
        document.querySelectorAll('[data-i18n-aria]').forEach(function(node) {
            if (!Object.prototype.hasOwnProperty.call(node.dataset, 'i18nAriaFr')) node.dataset.i18nAriaFr = node.getAttribute('aria-label') || '';
            node.setAttribute('aria-label', window.uiT(node.dataset.i18nAria, node.dataset.i18nAriaFr));
        });
        document.dispatchEvent(new CustomEvent('ui-language-change', {detail:{language:language}}));
    };
    window.uiCurrentLanguage = function() { return language; };
    // One tooltip per page, moved into an open dialog when necessary so it is
    // not clipped by the player's scrollable card or hidden behind its backdrop.
    let infoButton = null, infoBox = null;
    function hideTrackerInfo() {
        if (infoButton) infoButton.removeAttribute('aria-describedby');
        if (infoBox) infoBox.hidden = true;
        infoButton = null;
    }
    function positionTrackerInfo() {
        if (!infoButton || !infoBox || infoBox.hidden) return;
        if (!infoButton.isConnected) { hideTrackerInfo(); return; }
        const button = infoButton.getBoundingClientRect();
        const box = infoBox.getBoundingClientRect();
        const margin = 8;
        const left = Math.max(margin, Math.min(button.left + button.width / 2 - box.width / 2, window.innerWidth - box.width - margin));
        const below = button.bottom + margin;
        const top = below + box.height <= window.innerHeight - margin ? below : Math.max(margin, button.top - box.height - margin);
        const zoom = parseFloat(getComputedStyle(document.documentElement).zoom) || 1;
        infoBox.style.left = left / zoom + 'px';
        infoBox.style.top = top / zoom + 'px';
    }
    function showTrackerInfo(button) {
        if (!button.isConnected) { hideTrackerInfo(); return; }
        if (!infoBox) {
            infoBox = document.createElement('div');
            infoBox.id = 'tracker-info-tooltip';
            infoBox.className = 'tracker-info-tooltip';
            infoBox.setAttribute('role', 'tooltip');
        }
        if (infoButton && infoButton !== button) infoButton.removeAttribute('aria-describedby');
        const host = button.closest('dialog[open]') || document.body;
        if (infoBox.parentNode !== host) host.appendChild(infoBox);
        infoButton = button;
        infoBox.textContent = button.trackerInfoText();
        button.setAttribute('aria-describedby', infoBox.id);
        infoBox.hidden = false;
        positionTrackerInfo();
    }
    function updateTrackerInfoLabel(button) {
        const name = button.trackerInfoContext && button.trackerInfoContext();
        button.setAttribute('aria-label', window.uiT('information_title', 'Informations') + (name ? ' : ' + name : ''));
    }
    window.createTrackerInfoButton = function(description, context) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'tracker-info-button';
        button.textContent = 'i';
        button.dataset.i18nAria = 'information_title';
        button.dataset.i18nAriaFr = 'Informations';
        button.trackerInfoText = description;
        button.trackerInfoContext = context;
        updateTrackerInfoLabel(button);
        button.addEventListener('pointerenter', event => { if (event.pointerType !== 'touch') showTrackerInfo(button); });
        button.addEventListener('pointerleave', () => { if (document.activeElement !== button && infoButton === button) hideTrackerInfo(); });
        button.addEventListener('focus', () => showTrackerInfo(button));
        button.addEventListener('blur', () => { if (infoButton === button) hideTrackerInfo(); });
        button.addEventListener('click', event => { event.preventDefault(); event.stopPropagation(); showTrackerInfo(button); });
        return button;
    };
    document.addEventListener('pointerdown', event => { if (infoButton && event.target !== infoButton) hideTrackerInfo(); });
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && infoButton) { event.preventDefault(); event.stopPropagation(); hideTrackerInfo(); }
    }, true);
    document.addEventListener('scroll', positionTrackerInfo, {capture:true, passive:true});
    window.addEventListener('resize', positionTrackerInfo, {passive:true});
    document.addEventListener('ui-language-change', () => {
        document.querySelectorAll('.tracker-info-button').forEach(updateTrackerInfoLabel);
        if (infoButton) showTrackerInfo(infoButton);
    });
    function updateSettingsPageHeading() {
        const title = settingsPanel && settingsPanel.querySelector('.page-heading h1');
        const menu = document.getElementById('menu_button_settings');
        if (title && menu && menu.textContent.trim()) title.textContent = menu.textContent.trim();
    }
    document.addEventListener('ui-language-change', updateSettingsPageHeading);
    const settingsNav = document.querySelector('.contente_header_settings');
    const settingsTitle = settingsPanel && settingsPanel.querySelector('.settings-section-title');
    // Older cached templates positioned this label above the tab strip.
    if (settingsNav && settingsNav.contains(settingsTitle)) {
        settingsPanel.querySelector('.page-heading')?.appendChild(settingsTitle);
    }
    function updateSettingsTitle() {
        if (!settingsTitle) return;
        const active = settingsNav.querySelector('.btn_menu_settings.active_setting');
        const entry = active && settingsTitles[active.getAttribute('menu')];
        if (entry) settingsTitle.textContent = window.uiT(entry[0], entry[1]);
        if (active) {
            const navBox = settingsNav.getBoundingClientRect();
            const tabBox = active.getBoundingClientRect();
            if (navBox.width) settingsNav.style.setProperty('--settings-marker', ((tabBox.left + tabBox.width / 2 - navBox.left) / navBox.width * 100) + '%');
        }
    }
    if (settingsNav && settingsTitle) {
        new MutationObserver(updateSettingsTitle).observe(settingsNav, {subtree:true, attributes:true, attributeFilter:['class']});
        document.addEventListener('ui-language-change', updateSettingsTitle);
        window.addEventListener('resize', updateSettingsTitle);
        if (window.ResizeObserver) new ResizeObserver(updateSettingsTitle).observe(settingsNav);
        updateSettingsTitle();
    }
})();
