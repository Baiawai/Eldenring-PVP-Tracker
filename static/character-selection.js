/* Character selection uses only the tracker's copied save and local API. */
(function () {
    'use strict';
    if (window.TrackerCharacterSelection) return;

    const labels = {
        character: ['Personnage', 'Character'],
        title: ['Choisir un personnage', 'Choose a character'], close: ['Fermer', 'Close'],
        loading: ['Lecture des personnages…', 'Reading characters…'],
        refresh: ['Actualiser les personnages', 'Refresh characters'],
        account: ['Compte Steam', 'Steam account'], account_choose: ['Choisissez un compte', 'Choose an account'],
        no_save: ['Aucune sauvegarde disponible. Lancez le jeu ou vérifiez son emplacement, puis réessayez.', 'No save is available. Start the game or check its location, then retry.'],
        unsupported: ['Cette sauvegarde ne peut pas être lue. Aucune sélection n’a été effectuée.', 'This save cannot be read. No selection was made.'],
        unavailable: ['Les personnages sont temporairement indisponibles. Réessayez.', 'Characters are temporarily unavailable. Please retry.'],
        no_characters: ['Aucun personnage actif trouvé dans cette sauvegarde.', 'No active characters were found in this save.'],
        choose: ['Choisissez le personnage à suivre : ses statistiques sont enregistrées séparément et sa participation au classement est facultative.', 'Choose the character to track: their statistics are recorded separately, and leaderboard participation is optional.'],
        level: ['Niveau', 'Level'], class: ['Classe de départ', 'Starting class'], weapon: ['Arme principale', 'Main weapon'],
        playtime: ['Temps de jeu', 'Play time'],
        unknown: ['Indisponible', 'Unavailable'], select: ['Utiliser ce personnage', 'Use this character'],
        select_identity: ['Choisissez le profil à associer', 'Choose which profile to associate'],
        identity_new: ['Créer un profil distinct', 'Create a separate profile'],
        identity_existing: ['Profil enregistré', 'Saved profile'],
        ambiguous: ['Je confirme que ce profil correspond bien au personnage choisi.', 'I confirm that this profile belongs to the selected character.'],
        legacy: ['J’associe les anciens scores, s’il y en a, à ce personnage.', 'I associate any existing scores with this character.'],
        legacy_help: ['Les anciens scores, s’il y en a, ne peuvent pas être répartis automatiquement. Choisissez le personnage auquel vous souhaitez les associer.', 'Any existing scores cannot be split automatically. Choose the character to associate them with.'],
        legacy_rename_name: ['Si ce personnage a été renommé, saisissez l’ancien pseudo du profil :', 'If this character was renamed, enter the previous profile name:'],
        legacy_rename_confirm: ['Je confirme que ce personnage est le même et j’y associe les anciennes données.', 'I confirm this is the same character and associate the previous data with it.'],
        busy: ['Arrêtez le suivi et attendez la fin des opérations avant de changer de personnage.', 'Stop tracking and wait for ongoing operations to finish before changing character.'],
        migration: ['La synchronisation des anciens scores est en attente. Les données restent conservées.', 'Synchronization of existing scores is pending. Your data remains preserved.'],
        profile_refresh_pending: ['Après l’arrêt du suivi et de la synchronisation, actualisez les personnages pour mettre leurs informations à jour.', 'After tracking and synchronization have stopped, refresh the characters to update their information.'],
        stale: ['La sauvegarde a changé. Actualisez les personnages avant de sélectionner.', 'The save has changed. Refresh the characters before selecting.'],
        selected: ['Personnage sélectionné', 'Selected character'],
        select_error: ['Impossible d’enregistrer ce choix. Réessayez.', 'Unable to save this selection. Please retry.'],
        legacy_name_mismatch: ['Le pseudo du profil existant ne correspond pas à ce personnage. Choisissez le personnage correspondant.', 'The existing profile name does not match this character. Choose the matching character.'],
        legacy_name_missing: ['Impossible d’associer les anciennes données : aucun pseudo vérifiable n’est disponible.', 'Existing data cannot be associated because no verifiable profile name is available.'],
        legacy_profile_unreadable: ['Impossible de vérifier les données du profil existant. Aucune association n’a été effectuée.', 'The existing profile data could not be verified. No association was made.'],
        legacy_active_match: ['Un ancien combat est encore enregistré comme actif. Le choix n’a pas été enregistré.', 'A previous match is still recorded as active. The selection was not saved.'],
        confirm_legacy: ['Confirmez l’association des scores existants.', 'Confirm the association of existing scores.'],
        confirm_identity: ['Confirmez l’association au profil enregistré.', 'Confirm the association with the saved profile.'],
        help_label: ['Aide sur le choix du personnage', 'Help with choosing a character'],
        help_title: ['Choix du personnage', 'Choosing a character'],
        help_rename: ['Pour changer le nom d’un personnage, faites-le dans le jeu. Attendez que l’icône de sauvegarde en haut à droite du jeu apparaisse puis disparaisse avant de cliquer sur « Actualiser les personnages ».', 'To change a character’s name, do so in the game. Wait for the save icon in the top-right corner of the game to appear and disappear before selecting “Refresh characters”.'],
        help_selection: ['Sélectionnez le personnage à suivre : chaque personnage possède ses propres statistiques. La sélection lit une copie de la sauvegarde et ne modifie pas celle du jeu.', 'Select the character to track: each character has their own statistics. The selection reads a copy of the save and does not change the game’s save.'],
        help_association: ['Si le tracker propose d’associer des données existantes, choisissez le profil correspondant et confirmez uniquement s’il s’agit du même personnage. Les anciens scores ne peuvent pas être répartis automatiquement entre plusieurs personnages.', 'If the tracker offers to associate existing data, choose the matching profile and confirm only if it is the same character. Existing scores cannot be split automatically between several characters.']
    };

    function translateLabel(key) {
        const pair = labels[key];
        const fallback = /^fr(?:-|$)/i.test(document.documentElement.lang || 'fr') ? pair[0] : pair[1];
        return typeof window.uiT === 'function' ? window.uiT(['character', 'select', key].join('_'), fallback) : fallback;
    }
    function weaponLabel(character) {
        const translations = character && character.main_weapon_labels;
        if (translations && typeof translations === 'object') {
            const language = typeof window.uiCurrentLanguage === 'function' ? window.uiCurrentLanguage() : 'fra';
            const label = translations[language] || translations.eng;
            if (typeof label === 'string' && label.trim()) return label;
        }
        return character && typeof character.main_weapon_label === 'string' ? character.main_weapon_label : '';
    }
    function interfaceText(key, french, english) {
        const fallback = /^fr(?:-|$)/i.test(document.documentElement.lang || 'fr') ? french : english;
        return typeof window.uiT === 'function' ? window.uiT(key, fallback) : fallback;
    }
    const validCount = value => Number.isSafeInteger(value) && value >= 0;
    function durationLabel(seconds) {
        if (!validCount(seconds)) return translateLabel('unknown');
        const language = document.documentElement.lang || 'en';
        const unit = (number, name, fallback) => {
            try { return new Intl.NumberFormat(language, {style:'unit', unit:name, unitDisplay:'short'}).format(number); }
            catch (_) { return number + ' ' + fallback; }
        };
        if (seconds < 60) return unit(seconds, 'second', 's');
        const minutes = Math.floor(seconds / 60);
        if (minutes < 60) return unit(minutes, 'minute', 'min');
        const hours = Math.floor(minutes / 60), remainder = minutes % 60;
        return unit(hours, 'hour', 'h') + (remainder ? ' ' + unit(remainder, 'minute', 'min') : '');
    }
    function characterTrackerSummary(value, consent) {
        const summary = value && typeof value === 'object' && !Array.isArray(value) ? value : {};
        const unknown = translateLabel('unknown');
        const ranking = typeof consent === 'boolean'
            ? consent
                ? interfaceText('character_tracker_yes', 'Oui', 'Yes')
                : interfaceText('character_tracker_no', 'Non', 'No')
            : unknown;
        const fights = validCount(summary.combats)
            ? new Intl.NumberFormat(document.documentElement.lang || 'en').format(summary.combats) : unknown;
        const section = el('span', 'character-card-summary');
        section.append(el('span', 'character-card-summary-title', interfaceText('character_tracker_summary', 'Activité du tracker', 'Tracker activity')));
        const time = durationLabel(summary.tracker_seconds);
        if (!validCount(summary.tracker_seconds) && typeof consent !== 'boolean' && !validCount(summary.combats)) {
            section.classList.add('is-empty');
            section.append(el('span', '', unknown));
            return section;
        }
        [
            [interfaceText('character_tracker_time', 'Temps d’utilisation', 'Time used'), time,
                interfaceText('character_tracker_time_hint', 'Temps enregistré lorsque ce personnage est sélectionné. Les anciennes sessions peuvent être associées au profil reconnu.', 'Time recorded while this character is selected. Earlier sessions may be associated with the matched profile.')],
            [interfaceText('character_ranking_participation', 'Classement', 'Leaderboard'), ranking,
                consent === true ? interfaceText('character_ranking_participation_hint', 'Accord propre à ce personnage. La publication nécessite aussi l’accord général et la synchronisation.', 'Consent for this character. Publication also requires general consent and synchronization.') : null],
            [interfaceText('character_tracker_fights', 'Combats suivis', 'Fights tracked'), fights]
        ].forEach(([label, text, hint]) => {
            const row = el('span', 'character-card-summary-row');
            const caption = el('span', 'character-card-summary-label', label);
            if (hint) {
                const help = el('span', 'character-card-summary-help', 'ⓘ');
                help.tabIndex = 0; help.setAttribute('role', 'img'); help.setAttribute('aria-label', hint);
                help.dataset.tooltip = hint; caption.append(help);
            }
            row.append(caption, el('strong', '', text));
            section.append(row);
        });
        return section;
    }
    function characterPortrait(character, className) {
        const portrait = el('span', className);
        portrait.setAttribute('aria-hidden', 'true');
        const avatar = character && character.avatar;
        if (typeof avatar === 'string' && avatar.length > 0 && avatar.length <= 4000000 &&
                avatar.length % 4 === 0 && /^[A-Za-z0-9+/]+={0,2}$/.test(avatar)) {
            const image = document.createElement('img');
            image.alt = '';
            image.addEventListener('error', () => image.remove(), {once:true});
            image.src = 'data:image/jpeg;base64,' + avatar;
            portrait.appendChild(image);
        }
        return portrait;
    }
    const modes = [
        ['Arena', 'arena', 'Arène 1v1', 'Arena 1v1'],
        ['Invasion', 'invasion', 'Invasions', 'Invasion'],
        ['Defense', 'defense', 'Monde envahi', 'Invaded world']
    ];
    const outcomes = [
        ['victories', 'Victoires', 'Victories'],
        ['defeats', 'Défaites', 'Defeats'],
        ['draw', 'Égalité', 'Draw']
    ];
    const winRateLabel = () => interfaceText('stats_win_rate', 'Taux de victoire', 'Win rate');
    function characterResults(stats) {
        if (!stats) return null;
        const percent = new Intl.NumberFormat(document.documentElement.lang || 'en',
            {style:'percent', maximumFractionDigits:2});
        // Tracked fights can include unfinished fights. Only known outcomes
        // contribute to the rate, with draws restricted to the arena.
        function result(values) {
            const count = values.reduce((sum, value) => sum + value, 0);
            if (!validCount(count)) return null;
            return {values, count, rate:count ? percent.format(values[0] / count) : '—'};
        }
        const rows = modes.map(([mode]) => {
            const row = stats[mode];
            if (!row) return null;
            const values = [row.victory, row.defeat, mode === 'Arena' ? row.egality : 0];
            return values.every(validCount) ? result(values) : null;
        });
        if (rows.includes(null)) return null;
        const total = result(outcomes.map((_, i) => rows.reduce((sum, row) => sum + row.values[i], 0)));
        return total && {total, rows};
    }
    function resultChart(result, className) {
        const chart = el('span', className);
        chart.setAttribute('aria-hidden', 'true');
        if (result && result.count) {
            const [wins, losses] = result.values;
            chart.style.setProperty('--wins-end', (wins / result.count * 100) + '%');
            chart.style.setProperty('--losses-end', ((wins + losses) / result.count * 100) + '%');
        } else chart.classList.add('is-empty');
        return chart;
    }
    function cardResults(results) {
        const preview = el('span', 'character-card-results');
        if (results && results.total.count) {
            const rate = el('span', 'character-card-rate', results.total.rate);
            rate.title = winRateLabel() + ' · ' + results.total.rate;
            rate.setAttribute('role', 'img');
            rate.setAttribute('aria-label', rate.title);
            preview.append(resultChart(results.total, 'character-result-bar'), rate);
        }
        return preview;
    }
    function characterPvpStats(results) {
        const section = el('div', 'character-pvp-stats');
        const total = results && results.total;
        const numbers = new Intl.NumberFormat(document.documentElement.lang || 'en');
        const overview = el('div', 'character-pvp-overview');
        const rate = el('div', 'character-pvp-rate');
        const ring = resultChart(total, 'character-result-ring');
        const caption = el('span', 'character-pvp-caption');
        caption.append(el('span', '', winRateLabel()),
            el('span', '', interfaceText('all_modes', 'Tous les modes', 'All modes')));
        const dial = el('div', 'character-pvp-dial');
        dial.append(ring, el('strong', '', total ? total.rate : '—'));
        rate.append(dial, caption);
        overview.append(rate);
        const labels = outcomes.map(strings => interfaceText(...strings));
        labels.forEach((label, index) => {
            const counter = el('div', 'character-pvp-stat');
            counter.append(el('strong', 'character-pvp-value', total ? numbers.format(total.values[index]) : '—'),
                el('span', 'character-pvp-label', label));
            overview.append(counter);
        });
        section.append(overview);
        if (!total || !total.count) return section;
        modes.forEach(([mode, ...strings], index) => {
            const result = results.rows[index];
            const row = el('div', 'character-pvp-mode');
            const breakdown = el('div', 'character-mode-breakdown');
            const name = el('span', 'character-mode-name', interfaceText(...strings));
            name.dataset.characterMode = mode;
            breakdown.append(name, resultChart(result, 'character-result-bar'), el('span', 'character-mode-rate', result.rate));
            row.append(breakdown);
            const description = [name.textContent, winRateLabel(), result.rate];
            result.values.forEach((number, i) => {
                const applicable = i !== 2 || mode === 'Arena';
                const text = applicable ? numbers.format(number) : '—';
                if (applicable) description.push(labels[i], text);
                row.append(el('span', 'character-mode-count', text));
            });
            row.setAttribute('role', 'img');
            row.setAttribute('aria-label', description.join(' '));
            section.append(row);
        });
        return section;
    }
    function el(tag, className, value) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (value != null) node.textContent = value;
        return node;
    }
    async function request(path, body) {
        const options = body === undefined ? {method: 'GET'} : {
            method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
        };
        const response = await fetch(path, options);
        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
            const error = new Error('request_failed');
            error.code = data && data.error;
            error.legacyName = data && data.legacy_name;
            throw error;
        }
        return data;
    }

    function mount(options) {
        options = options || {};
        const header = options.header || document.querySelector('.app-header');
        if (!header || header.querySelector('.character-menu')) return null;
        const api = options.api || {
            status: () => request('/characters/status'),
            refresh: accountId => request('/characters/refresh', accountId ? {account_id: accountId} : {}),
            select: value => request('/characters/select', value)
        };
        // Mount dynamically so cached templates receive the same final menu
        // entry. The application uses list items as its navigation controls.
        let mainMenu = header.querySelector('.main-menu');
        if (!mainMenu) { mainMenu = el('ul', 'main-menu'); header.append(mainMenu); }
        const trigger = el('li', 'character-menu character-menu-trigger');
        trigger.tabIndex = 0; trigger.setAttribute('role', 'button');
        trigger.setAttribute('aria-haspopup', 'dialog'); trigger.setAttribute('aria-expanded', 'false');
        trigger.setAttribute('aria-controls', 'character-dialog'); mainMenu.append(trigger);

        const dialog = el('dialog', 'character-dialog'); dialog.id = 'character-dialog'; dialog.setAttribute('aria-labelledby', 'character-dialog-title'); dialog.tabIndex = -1;
        const heading = el('div', 'character-dialog-heading');
        const title = el('h2'); title.id = 'character-dialog-title';
        const helpWrap = el('div', 'character-dialog-help');
        const helpButton = el('button', 'character-dialog-help-button', 'i'); helpButton.type = 'button';
        helpButton.setAttribute('aria-controls', 'character-dialog-help'); helpButton.setAttribute('aria-expanded', 'false');
        const helpPanel = el('section', 'character-dialog-help-panel'); helpPanel.id = 'character-dialog-help';
        helpPanel.setAttribute('aria-labelledby', 'character-dialog-help-title'); helpPanel.hidden = true; helpPanel.tabIndex = 0;
        const helpTitle = el('h3', 'character-dialog-help-title'); helpTitle.id = 'character-dialog-help-title';
        const helpRename = el('p'), helpSelection = el('p'), helpAssociation = el('p');
        helpPanel.append(helpTitle, helpRename, helpSelection, helpAssociation); helpWrap.append(helpButton, helpPanel);
        heading.append(title, helpWrap);
        const status = el('p', 'character-dialog-status'); status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
        const content = el('div', 'character-dialog-content');
        // Keep required confirmations beside the submit action instead of
        // below the potentially long, independently scrollable details.
        const association = el('div', 'character-dialog-association');
        const actions = el('div', 'character-dialog-actions');
        const refresh = el('button'); refresh.type = 'button';
        const close = el('button'); close.type = 'button'; close.autofocus = true;
        const submit = el('button', 'character-dialog-submit'); submit.type = 'button';
        actions.append(refresh, close, submit); dialog.append(heading, status, content, association, actions); document.body.append(dialog);

        let current = null, chosenSlot = null, chosenIdentity = '', identityConfirmed = false,
            legacyConfirmed = false, legacyRenameRequested = false, legacyRenameName = '', legacyRenameConfirmed = false,
            legacyStoredName = '',
            busy = false, previewChecking = false, previewStale = false, previewError = 'stale',
            sequence = 0, previewSequence = 0, accountId = null, pollTimer = null;
        let helpPinned = false, helpHovered = false, reading = false, dismissed = false;
        function fitHelpPanel() {
            if (helpPanel.hidden || !dialog.open) return;
            // Keep the action buttons visible even in a short window. Long
            // translations remain available via the panel's own scrolling.
            const available = actions.getBoundingClientRect().top - helpPanel.getBoundingClientRect().top - 8;
            helpPanel.style.maxHeight = Math.max(0, Math.min(560, available)) + 'px';
        }
        function setHelpOpen(open) {
            helpPanel.hidden = !open;
            helpButton.setAttribute('aria-expanded', String(open));
            if (open) fitHelpPanel();
        }
        function closeHelp(restoreFocus) {
            helpPinned = false;
            if (restoreFocus) helpButton.focus({preventScroll:true});
            setHelpOpen(false);
        }
        helpButton.addEventListener('click', () => {
            if (helpPinned) closeHelp(false);
            else { helpPinned = true; setHelpOpen(true); }
        });
        helpWrap.addEventListener('pointerenter', event => {
            if (event.pointerType === 'mouse') { helpHovered = true; setHelpOpen(true); }
        });
        helpWrap.addEventListener('pointerleave', event => {
            if (event.pointerType !== 'mouse') return;
            helpHovered = false;
            if (!helpPinned && !helpWrap.contains(document.activeElement)) setHelpOpen(false);
        });
        helpWrap.addEventListener('focusin', () => setHelpOpen(true));
        helpWrap.addEventListener('focusout', () => {
            setTimeout(() => {
                if (!helpPinned && !helpHovered && !helpWrap.contains(document.activeElement)) setHelpOpen(false);
            }, 0);
        });
        document.addEventListener('pointerdown', event => {
            if (dialog.open && !helpPanel.hidden && !helpWrap.contains(event.target)) closeHelp(false);
        });
        window.addEventListener('resize', fitHelpPanel);
        function publishSelection() {
            window.trackerSelectedCharacter = current && current.selected || null;
            window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail: window.trackerSelectedCharacter}));
        }
        const pending = () => Boolean(current && (current.requires_selection || current.legacy_association_required));
        function blocked() { return !!current && (current.tracking_active === true || current.active_combat === true || current.change_blocked === true); }
        function automaticCandidate(character) {
            const candidates = character && character.candidates;
            if (!Array.isArray(candidates) || candidates.length !== 1) return null;
            const candidate = candidates[0];
            return candidate && typeof candidate.id === 'string' && candidate.match === 'consistent_unverified'
                ? candidate : null;
        }
        function previewResults(character) {
            return !previewStale && automaticCandidate(character) ? characterResults(character.stats) : null;
        }
        function invalidatePreview(error) {
            previewStale = true;
            previewError = error;
            content.querySelectorAll('.character-card-results').forEach(node => node.replaceChildren());
            content.querySelector('.character-pvp-stats')?.replaceWith(characterPvpStats(null));
            content.querySelectorAll('.character-card-active, .character-detail-active').forEach(node => node.remove());
            content.querySelector('.character-card-summary')?.remove();
            status.textContent = translateLabel(error);
        }
        function refreshPreview(character) {
            // A status read never selects a profile. Update only the same
            // verified association from the same save snapshot; keep the
            // form and any confirmation choices the user has made.
            const ticket = ++previewSequence;
            const selected = automaticCandidate(character);
            if (!current) return;
            const slot = character.slot_index, account = current.account_id, snapshot = current.snapshot_token;
            const signature = item => JSON.stringify((Array.isArray(item && item.candidates) ? item.candidates : [])
                .filter(candidate => candidate && typeof candidate.id === 'string')
                .map(candidate => [candidate.id, candidate.match || '']).sort((a, b) => a[0].localeCompare(b[0])));
            previewChecking = true; syncControls();
            Promise.resolve().then(() => api.status()).then(value => {
                if (ticket !== previewSequence || !dialog.open || !current || current.state !== 'ready' ||
                        chosenSlot !== slot || current.account_id !== account || current.snapshot_token !== snapshot) return;
                if (!value || value.state !== 'ready') {
                    invalidatePreview('unavailable');
                    return;
                }
                const oldCharacter = (current.characters || []).find(item => item.slot_index === slot);
                const newCharacter = (value.characters || []).find(item => item.slot_index === slot);
                ['tracking_active', 'active_combat', 'change_blocked'].forEach(key => {
                    if (typeof value[key] === 'boolean') current[key] = value[key];
                });
                const oldActive = current.selected && current.selected.id, newActive = value.selected && value.selected.id;
                if (!oldCharacter || !newCharacter || value.account_id !== account || value.snapshot_token !== snapshot ||
                        signature(oldCharacter) !== signature(newCharacter) || oldActive !== newActive) {
                    const sameSnapshot = value.account_id === account && value.snapshot_token === snapshot;
                    current.selected = sameSnapshot ? value.selected || null : null;
                    if (sameSnapshot && oldActive !== newActive) publishSelection();
                    invalidatePreview('stale');
                    return;
                } else if (!previewStale) {
                    // The list also shows results. Update only matching profiles,
                    // without replacing the radios or resetting the form.
                    current.characters.forEach(item => {
                        const fresh = value.characters.find(other => other.slot_index === item.slot_index);
                        const matched = automaticCandidate(item) && fresh && signature(item) === signature(fresh);
                        item.stats = matched ? fresh.stats : null;
                        item.tracker_summary = matched ? fresh.tracker_summary : null;
                        item.ranking_consent = matched ? fresh.ranking_consent : null;
                        const card = content.querySelector('.character-card[data-slot-index="' + item.slot_index + '"]');
                        card?.querySelector('.character-card-results')?.replaceWith(cardResults(previewResults(item)));
                    });
                    content.querySelector('.character-pvp-stats')?.replaceWith(characterPvpStats(previewResults(oldCharacter)));
                    const summary = content.querySelector('.character-card-summary');
                    if (summary) {
                        const focused = document.activeElement;
                        const help = Array.from(summary.querySelectorAll('.character-card-summary-help'));
                        const focusIndex = help.indexOf(focused);
                        const replacement = characterTrackerSummary(oldCharacter.tracker_summary, oldCharacter.ranking_consent);
                        summary.replaceWith(replacement);
                        if (focusIndex >= 0) replacement.querySelectorAll('.character-card-summary-help')[focusIndex]?.focus({preventScroll:true});
                    }
                }
                if (!previewStale && blocked() && (!current.selected || !selected || current.selected.id !== selected.id)) status.textContent = translateLabel('busy');
                else if (status.textContent === translateLabel('busy')) status.textContent = '';
            }).catch(() => {
                if (ticket !== previewSequence || !dialog.open || !current || chosenSlot !== slot) return;
                invalidatePreview('unavailable');
            }).finally(() => {
                if (ticket === previewSequence) { previewChecking = false; syncControls(); }
            });
        }
        function syncControls() {
            const ready = current && current.state === 'ready';
            const accountChoice = current && current.state === 'account_selection_required';
            const chosen = ready && Array.isArray(current.characters) &&
                current.characters.find(item => item.slot_index === chosenSlot);
            const candidates = chosen && Array.isArray(chosen.candidates) &&
                chosen.candidates.some(item => item && typeof item.id === 'string');
            const identityValid = !candidates || automaticCandidate(chosen) ||
                (chosenIdentity && (chosenIdentity === 'new' || identityConfirmed));
            const legacyValid = !current || !current.legacy_association_required || legacyConfirmed;
            const renameValid = !legacyRenameRequested || (!!legacyRenameName.trim() && legacyRenameConfirmed);
            const unavailable = busy || previewChecking || previewStale || !ready || blocked();
            refresh.disabled = busy || !!(current && current.state === 'loading') || !!(accountChoice && !accountId);
            close.disabled = busy && !reading;
            // Browsing is safe while tracking: only changes and associations
            // are locked, not the preview of another character.
            content.querySelectorAll('.character-card input').forEach(node => { node.disabled = busy || !ready; });
            association.querySelectorAll('.character-identity select').forEach(node => { node.disabled = unavailable; });
            const accountSelect = content.querySelector('.character-account select');
            if (accountSelect) accountSelect.disabled = busy || current.state === 'loading';
            const identityConfirm = association.querySelector('#character-confirm-identity');
            if (identityConfirm) identityConfirm.disabled = unavailable || !chosen || !chosenIdentity || chosenIdentity === 'new';
            const legacyConfirm = association.querySelector('#character-confirm-legacy');
            if (legacyConfirm) legacyConfirm.disabled = unavailable || !chosen;
            const renameInput = association.querySelector('#character-legacy-rename-name');
            const renameConfirm = association.querySelector('#character-confirm-legacy-rename');
            if (renameInput) renameInput.disabled = unavailable || !chosen;
            if (renameConfirm) renameConfirm.disabled = unavailable || !chosen;
            submit.disabled = !!(unavailable || !chosen || !identityValid || !legacyValid || !renameValid);
        }
        function setBusy(value) { busy = value; syncControls(); }
        function setLabel(node, key) { node.textContent = translateLabel(key); }
        function translate() {
            setLabel(trigger, 'character'); trigger.setAttribute('aria-label', translateLabel('character'));
            setLabel(title, 'title'); setLabel(refresh, 'refresh'); setLabel(close, 'close'); setLabel(submit, 'select');
            helpButton.setAttribute('aria-label', translateLabel('help_label'));
            setLabel(helpTitle, 'help_title'); setLabel(helpRename, 'help_rename');
            setLabel(helpSelection, 'help_selection'); setLabel(helpAssociation, 'help_association');
            if (current) render();
            fitHelpPanel();
        }
        function openDialog() {
            dismissed = false;
            if (!dialog.open) {
                if (typeof dialog.showModal === 'function') dialog.showModal();
                else dialog.setAttribute('open', '');
                // Focusing the help icon opens its panel. Keep focus on an
                // available action while reading the save, also during polls.
                close.focus({preventScroll:true});
            }
            trigger.setAttribute('aria-expanded', 'true');
        }
        function closeDialog() {
            if (busy && !reading) return;
            dismissed = true;
            helpHovered = false;
            closeHelp(false);
            ++previewSequence;
            previewChecking = false;
            if (typeof dialog.close === 'function' && dialog.open) dialog.close(); else dialog.removeAttribute('open');
            trigger.setAttribute('aria-expanded', 'false');
            trigger.focus();
        }
        function detailsRow(label, value) {
            const row = el('span', 'character-card-detail');
            row.append(el('span', '', translateLabel(label)), el('strong', '', value || translateLabel('unknown')));
            return row;
        }
        function render() {
            if (!helpPanel.hidden) requestAnimationFrame(fitHelpPanel);
            const previousListScroll = content.querySelector('.character-list')?.scrollTop || 0;
            const previousContentScroll = content.scrollTop;
            content.replaceChildren(); association.replaceChildren(); status.textContent = '';
            if (!current) { submit.disabled = true; return; }
            const needsAccount = current.state === 'account_selection_required';
            const accounts = (Array.isArray(current.accounts) ? current.accounts : [])
                .filter(value => typeof value === 'string' && /^\d{17}$/.test(value));
            if (needsAccount || (current.state !== 'loading' && accounts.length > 1)) {
                const label = el('label', 'character-account'); label.append(el('span', '', translateLabel('account')));
                const select = el('select'); select.setAttribute('aria-label', translateLabel('account'));
                if (needsAccount || !accounts.includes(accountId)) {
                    const placeholder = el('option', '', translateLabel('account_choose')); placeholder.value = ''; select.append(placeholder);
                }
                accounts.forEach(value => {
                    const option = el('option', '', value); option.value = value; select.append(option);
                });
                select.value = accounts.includes(accountId) ? accountId : '';
                select.addEventListener('change', () => {
                    accountId = select.value || null;
                    if (needsAccount || !accountId) syncControls();
                    else load('refresh');
                });
                label.append(select); content.append(label);
            }
            if (needsAccount) {
                status.textContent = translateLabel('account_choose'); syncControls(); return;
            }
            const stateLabels = {loading: 'loading', no_save: 'no_save', unsupported_save: 'unsupported', error: 'unavailable', copy_error: 'unavailable', stale_snapshot: 'stale'};
            if (current.state !== 'ready') {
                status.textContent = translateLabel(stateLabels[current.state] || 'unavailable'); syncControls(); return;
            }
            const characters = Array.isArray(current.characters) ? current.characters : [];
            const chosen = characters.find(item => item.slot_index === chosenSlot);
            const isActive = character => {
                const candidate = automaticCandidate(character);
                return !!(!previewStale && candidate && current.selected && current.selected.id === candidate.id);
            };
            const legacyErrors = {legacy_name_mismatch: 'legacy_name_mismatch',
                legacy_name_missing: 'legacy_name_missing', legacy_profile_unreadable: 'legacy_profile_unreadable'};
            if (previewStale) status.textContent = translateLabel(previewError);
            else if (Object.hasOwn(legacyErrors, current.legacy_error)) status.textContent = translateLabel(legacyErrors[current.legacy_error]);
            else if (blocked() && chosen && !isActive(chosen)) status.textContent = translateLabel('busy');
            else if (current.migration_pending === true) status.textContent = translateLabel('migration');
            else if (current.profile_refresh_pending === true) status.textContent = translateLabel('profile_refresh_pending');
            if (current.legacy_association_required) content.append(el('p', 'character-legacy-help', translateLabel('legacy_help')));
            if (!characters.length) content.append(el('p', 'character-list-empty-message', translateLabel('no_characters')));
            const picker = el('div', 'character-picker');
            const list = el('fieldset', 'character-list');
            list.setAttribute('aria-label', translateLabel('character'));
            const classFallbacks = {vagabond:'Vagabond', warrior:'Guerrier', hero:'Héros', bandit:'Bandit',
                astrologer:'Astrologue', prophet:'Prophète', confessor:'Confesseur', samurai:'Samouraï',
                prisoner:'Prisonnier', wretch:'Indigent', idus_knight:'Chevalier d’Idus'};
            const className = character => {
                const key = typeof character.starting_class === 'string' ? character.starting_class : '';
                return Object.hasOwn(classFallbacks, key)
                    ? (typeof window.uiT === 'function' ? window.uiT(['character', 'class', key].join('_'), classFallbacks[key]) : classFallbacks[key])
                    : '';
            };
            const slots = new Map();
            characters.forEach(character => {
                if (character && Number.isInteger(character.slot_index) && character.slot_index >= 0 && character.slot_index <= 9 && !slots.has(character.slot_index)) {
                    slots.set(character.slot_index, character);
                }
            });
            for (let slot = 0; slot < 10; slot++) {
                const character = slots.get(slot);
                if (!character) {
                    const empty = el('div', 'character-card character-card-empty');
                    empty.dataset.slotIndex = String(slot);
                    empty.setAttribute('aria-disabled', 'true');
                    empty.append(el('span', 'character-empty-index', '#' + (slot + 1)),
                        el('span', 'character-card-empty-name', interfaceText('character_slot_empty', 'Emplacement vide', 'Empty slot')));
                    list.append(empty);
                    continue;
                }
                const label = el('label', 'character-card');
                label.dataset.slotIndex = String(slot);
                if (typeof character.name === 'string') label.title = character.name;
                const radio = el('input'); radio.type = 'radio'; radio.name = 'tracker-character-slot'; radio.value = String(character.slot_index);
                radio.addEventListener('click', () => {
                    // A second click on the current preview refreshes it too;
                    // radios do not emit a change event when already checked.
                    if (chosenSlot === character.slot_index) refreshPreview(character);
                });
                radio.checked = chosenSlot === character.slot_index; radio.addEventListener('change', () => {
                    chosenSlot = character.slot_index; chosenIdentity = ''; identityConfirmed = false; legacyConfirmed = false;
                    legacyRenameRequested = false; legacyRenameName = ''; legacyRenameConfirmed = false;
                    render();
                    content.querySelector('input[name="tracker-character-slot"]:checked')?.focus({preventScroll:true});
                    refreshPreview(character);
                });
                const body = el('span', 'character-card-body');
                body.append(el('strong', 'character-card-name', typeof character.name === 'string' ? character.name : translateLabel('unknown')));
                const level = Number.isInteger(character.level) && character.level > 0 ? String(character.level) : '—';
                const meta = el('span', 'character-card-meta');
                meta.append(el('span', 'character-card-level', translateLabel('level') + ' ' + level));
                if (isActive(character)) meta.append(el('span', 'character-card-active', interfaceText('character_profile_active', 'Actif', 'Active')));
                body.append(meta, cardResults(previewResults(character)));
                label.append(radio, characterPortrait(character, 'character-card-portrait'), body); list.append(label);
            }
            const detail = el('section', 'character-detail');
            detail.setAttribute('aria-live', 'polite');
            if (!chosen) {
                detail.append(el('p', 'character-detail-empty', translateLabel('choose')));
            } else {
                const header = el('div', 'character-detail-header');
                const identity = el('div', 'character-detail-identity');
                identity.append(el('h3', 'character-detail-name', typeof chosen.name === 'string' ? chosen.name : translateLabel('unknown')));
                if (isActive(chosen)) identity.append(el('span', 'character-detail-active', interfaceText('character_profile_active', 'Actif', 'Active')));
                else identity.append(el('span', 'character-detail-eyebrow', interfaceText('character_preview_selected', 'Sélectionné', 'Selected')));
                const level = el('div', 'character-detail-level');
                level.append(el('span', '', translateLabel('level')),
                    el('strong', '', Number.isInteger(chosen.level) && chosen.level > 0 ? String(chosen.level) : '—'));
                header.append(characterPortrait(chosen, 'character-detail-portrait'), identity, level);
                const facts = el('div', 'character-detail-facts');
                facts.append(detailsRow('class', className(chosen)), detailsRow('weapon', weaponLabel(chosen)),
                    detailsRow('playtime', durationLabel(chosen.seconds_played)));
                header.append(facts);
                detail.append(header, characterPvpStats(previewResults(chosen)));
                if (!previewStale) {
                    const profile = automaticCandidate(chosen) ? chosen : {};
                    detail.append(characterTrackerSummary(profile.tracker_summary, profile.ranking_consent));
                }
            }
            picker.append(list, detail); content.append(picker);
            const candidates = chosen && Array.isArray(chosen.candidates) ? chosen.candidates.filter(item => item && typeof item.id === 'string') : [];
            if (candidates.length && !automaticCandidate(chosen)) {
                const label = el('label', 'character-identity'); label.append(el('span', '', translateLabel('select_identity')));
                const select = el('select'); select.id = 'character-identity-choice'; select.setAttribute('aria-label', translateLabel('select_identity'));
                const placeholder = el('option', '', translateLabel('select_identity')); placeholder.value = ''; select.append(placeholder);
                const newProfile = el('option', '', translateLabel('identity_new')); newProfile.value = 'new'; select.append(newProfile);
                candidates.forEach((candidate, index) => {
                    const candidateName = typeof candidate.name === 'string' && candidate.name.trim() ? ' — ' + candidate.name.trim() : '';
                    const candidateLevel = Number.isInteger(candidate.level) && candidate.level > 0 ? ' · ' + translateLabel('level') + ' ' + candidate.level : '';
                    const option = el('option', '', translateLabel('identity_existing') + ' ' + (index + 1) + candidateName + candidateLevel);
                    option.value = candidate.id; option.dataset.match = candidate.match || 'ambiguous'; select.append(option);
                });
                select.value = chosenIdentity;
                label.append(select); association.append(label);
                const confirm = el('label', 'character-confirm'); const checkbox = el('input'); checkbox.type = 'checkbox'; checkbox.id = 'character-confirm-identity';
                checkbox.checked = identityConfirmed;
                confirm.append(checkbox, el('span', '', translateLabel('ambiguous'))); association.append(confirm); confirm.hidden = !select.value || select.value === 'new';
                select.addEventListener('change', () => {
                    chosenIdentity = select.value; identityConfirmed = false; render();
                    association.querySelector('#character-identity-choice')?.focus();
                });
                checkbox.addEventListener('change', () => {identityConfirmed = checkbox.checked; syncControls();});
            }
            if (current.legacy_association_required) {
                const confirm = el('label', 'character-confirm'); const checkbox = el('input'); checkbox.type = 'checkbox'; checkbox.id = 'character-confirm-legacy';
                checkbox.checked = legacyConfirmed;
                confirm.append(checkbox, el('span', '', translateLabel('legacy'))); association.append(confirm);
                checkbox.addEventListener('change', () => {legacyConfirmed = checkbox.checked; syncControls();});
            }
            if (current.legacy_association_required && chosen && legacyRenameRequested) {
                const nameLabel = el('label', 'character-legacy-rename-name');
                nameLabel.append(el('span', '', translateLabel('legacy_rename_name')));
                if (legacyStoredName) nameLabel.append(el('strong', 'character-legacy-stored-name', legacyStoredName));
                const input = el('input'); input.id = 'character-legacy-rename-name'; input.type = 'text';
                input.maxLength = 128; input.autocomplete = 'off'; input.spellcheck = false; input.value = legacyRenameName;
                input.addEventListener('input', () => {
                    legacyRenameName = input.value; legacyRenameConfirmed = false;
                    if (status.textContent === translateLabel('legacy_rename_name')) status.textContent = '';
                    const confirmation = association.querySelector('#character-confirm-legacy-rename');
                    if (confirmation) confirmation.checked = false;
                    syncControls();
                });
                nameLabel.append(input); association.append(nameLabel);
                const confirm = el('label', 'character-confirm'); const checkbox = el('input');
                checkbox.type = 'checkbox'; checkbox.id = 'character-confirm-legacy-rename'; checkbox.checked = legacyRenameConfirmed;
                confirm.append(checkbox, el('span', '', translateLabel('legacy_rename_confirm'))); association.append(confirm);
                checkbox.addEventListener('change', () => {
                    legacyRenameConfirmed = checkbox.checked; syncControls();
                    if (checkbox.checked && !legacyRenameName.trim()) {
                        status.textContent = translateLabel('legacy_rename_name');
                        input.focus();
                    }
                });
            }
            syncControls();
            list.scrollTop = previousListScroll;
            content.scrollTop = previousContentScroll;
        }
        async function load(action, pollCount) {
            if (busy && !reading) return;
            clearTimeout(pollTimer);
            const previousAccounts = current && Array.isArray(current.accounts) ? current.accounts : [];
            ++previewSequence;
            previewChecking = false; previewStale = false; previewError = 'stale';
            reading = true;
            const token = ++sequence; setBusy(true); status.textContent = translateLabel('loading');
            try {
                const value = action === 'refresh' ? await api.refresh(accountId) : await api.status();
                if (token !== sequence) return;
                current = value && typeof value === 'object' ? value : {state: 'error'};
                if (current.state === 'loading' && (pollCount || 0) >= 30) current = {state:'error', requires_selection:true};
                if (current.state === 'account_selection_required' &&
                    (!Array.isArray(current.accounts) || !current.accounts.includes(accountId))) accountId = null;
                if (current.state === 'ready' && typeof current.account_id === 'string') accountId = current.account_id;
                chosenSlot = null; chosenIdentity = ''; identityConfirmed = false; legacyConfirmed = false;
                legacyRenameRequested = false; legacyRenameName = ''; legacyRenameConfirmed = false;
                if (current.state === 'ready' && !current.requires_selection && current.selected) {
                    const same = (Array.isArray(current.characters) ? current.characters : []).filter(character => {
                        const candidate = automaticCandidate(character);
                        return candidate && candidate.id === current.selected.id;
                    });
                    if (same.length === 1) chosenSlot = same[0].slot_index;
                }
                publishSelection(); render();
                if (pending() && !dismissed) {
                    openDialog();
                }
                if (current.state === 'loading') {
                    pollTimer = setTimeout(() => load('status', (pollCount || 0) + 1), 500);
                }
            } catch (_) {
                if (token !== sequence) return;
                current = {state: 'error', accounts: previousAccounts}; render();
            } finally {
                if (token === sequence) { reading = false; setBusy(false); }
            }
        }
        trigger.addEventListener('click', () => {openDialog(); load('status');});
        trigger.addEventListener('keydown', event => {
            if (event.key === 'Enter' || event.key === ' ') {event.preventDefault(); trigger.click();}
        });
        close.addEventListener('click', closeDialog);
        refresh.addEventListener('click', () => load('refresh'));
        dialog.addEventListener('keydown', event => {
            if (event.key === 'Escape' && !helpPanel.hidden) {
                event.preventDefault(); event.stopPropagation(); closeHelp(true);
            }
        });
        dialog.addEventListener('cancel', event => {
            event.preventDefault();
            if (!helpPanel.hidden) closeHelp(true); else closeDialog();
        });
        document.addEventListener('ui-language-change', translate);
        submit.addEventListener('click', async () => {
            if (busy || previewChecking || previewStale || !current || current.state !== 'ready' || blocked()) return;
            const character = (current.characters || []).find(item => item.slot_index === chosenSlot);
            if (!character) {status.textContent = translateLabel('choose'); return;}
            const identity = association.querySelector('#character-identity-choice');
            const confirmIdentity = association.querySelector('#character-confirm-identity');
            const confirmLegacy = association.querySelector('#character-confirm-legacy');
            const autoIdentity = automaticCandidate(character);
            if (identity && !identity.value) {status.textContent = translateLabel('select_identity'); identity.focus(); return;}
            if (identity && identity.value !== 'new' && !(confirmIdentity && confirmIdentity.checked)) {status.textContent = translateLabel('confirm_identity'); confirmIdentity.focus(); return;}
            if (current.legacy_association_required && !(confirmLegacy && confirmLegacy.checked)) {status.textContent = translateLabel('confirm_legacy'); confirmLegacy.focus(); return;}
            const payload = {account_id: accountId || current.account_id, slot_index: chosenSlot,
                existing_id: autoIdentity ? autoIdentity.id : identity && identity.value !== 'new' ? identity.value : null,
                confirm_ambiguous: Boolean(identity && identity.value !== 'new' && confirmIdentity && confirmIdentity.checked),
                associate_legacy: Boolean(confirmLegacy && confirmLegacy.checked)};
            if (legacyRenameRequested) {
                const name = association.querySelector('#character-legacy-rename-name');
                const confirmation = association.querySelector('#character-confirm-legacy-rename');
                if (!name || !name.value.trim() || !confirmation || !confirmation.checked) return;
                payload.confirm_legacy_rename = true; payload.legacy_name_confirmation = name.value;
            }
            if (typeof current.snapshot_token === 'string') payload.snapshot_token = current.snapshot_token;
            setBusy(true);
            let focusLegacyRename = false;
            try {
                const result = await api.select(payload);
                if (!result || result.success !== true) throw new Error('selection_failed');
                if (typeof window.BroadcastChannel === 'function') {
                    try {
                        const channel = new BroadcastChannel('elden-tracker-character-selection');
                        channel.postMessage('changed');
                        channel.close();
                    } catch (_) { /* Other tabs also verify the selection periodically. */ }
                }
                current = result.status || Object.assign({}, current, {requires_selection:false, legacy_association_required:false});
                publishSelection();
                status.textContent = translateLabel('selected');
                if (typeof options.onSelected === 'function') options.onSelected(result);
                setBusy(false); closeDialog();
            } catch (error) {
                const errorLabels = {stale_snapshot: 'stale', legacy_name_mismatch: 'legacy_name_mismatch',
                    legacy_name_missing: 'legacy_name_missing', legacy_profile_unreadable: 'legacy_profile_unreadable',
                    legacy_scores_unreadable: 'legacy_profile_unreadable', profile_unreadable: 'legacy_profile_unreadable',
                    invalid_statistics: 'legacy_profile_unreadable', active_match: 'legacy_active_match',
                    character_selection_changed: 'stale', slot_unavailable: 'stale', unknown_character: 'stale',
                    invalid_save: 'stale', invalid_account: 'stale', account_mismatch: 'stale',
                    legacy_auto_match_changed: 'stale', legacy_association_required: 'confirm_legacy',
                    confirmation_required: 'confirm_identity', tracking_running: 'busy', busy: 'busy'};
                if (error && error.code === 'legacy_name_mismatch' && current.legacy_association_required &&
                        !current.selected && payload.existing_id === null) {
                    legacyStoredName = typeof error.legacyName === 'string' && error.legacyName.length <= 128 ? error.legacyName : '';
                    legacyRenameRequested = true; render();
                    // The newly rendered input is disabled until setBusy(false).
                    // Focus it afterwards so the dialog scrolls to the required
                    // confirmation, including on short or narrow screens.
                    focusLegacyRename = true;
                }
                status.textContent = translateLabel(errorLabels[error && error.code] || 'select_error');
                if (focusLegacyRename) status.textContent += ' ' + translateLabel('legacy_rename_name') + ' ' + translateLabel('legacy_rename_confirm');
            }
            finally {
                setBusy(false);
                if (focusLegacyRename && dialog.open) association.querySelector('#character-legacy-rename-name')?.focus();
            }
        });
        translate();
        if (options.autoLoad !== false) load('status');
        return {open: () => {openDialog(); return load('status');}, refresh: () => load('refresh'),
            requiresSelection: pending, element: dialog};
    }
    window.TrackerCharacterSelection = {mount: mount};
    // The data attribute distinguishes the real application from embedding
    // and synthetic test pages that provide their own API and mount options.
    if (document.currentScript && document.currentScript.hasAttribute('data-character-selection')) {
        const start = () => {
            window.trackerCharacterPicker = mount({onSelected: () => window.location.reload()});
        };
        if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, {once:true});
        else start();
    }
})();
