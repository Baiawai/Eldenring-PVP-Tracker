(function () {
    const panel = document.getElementById('history_panel');
    const button = document.getElementById('menu_button_history');
    const mode = document.getElementById('history_mode');
    const list = document.getElementById('history_list');
    const more = document.getElementById('history_more');
    const count = document.getElementById('history_count');
    // Move existing controls out of a server-cached older history template.
    const dataSection = document.querySelector('.contente_settings[setting="9"]');
    const settingsPanel = document.querySelector('.settings-panel');
    const controls = document.querySelector('.history-storage-controls');
    const archivesSection = document.querySelector('.history-archives');
    if (dataSection && controls && archivesSection) {
        let storageSection = controls.closest('.history-storage-section');
        if (!storageSection) {
            storageSection = document.createElement('section');
            storageSection.className = 'history-storage-section';
            archivesSection.before(storageSection);
        }
        [controls, document.getElementById('history_storage_note'), document.getElementById('history_monitor_note'), document.getElementById('history_action_status')].filter(Boolean).forEach(node => storageSection.appendChild(node));
        let group = dataSection.querySelector('.history-data-settings');
        if (!group) {
            group = document.createElement('div');
            group.className = 'history-data-settings';
            const heading = document.createElement('h2');
            heading.id = 'history_data_title';
            heading.dataset.i18n = 'history_data_title';
            heading.dataset.i18nFr = 'Données de l’historique';
            heading.textContent = window.uiT ? window.uiT('history_data_title', heading.dataset.i18nFr) : heading.dataset.i18nFr;
            group.setAttribute('aria-labelledby', heading.id);
            group.appendChild(heading);
            dataSection.appendChild(group);
        }
        group.append(storageSection, archivesSection);
        const intro = archivesSection.querySelector('[data-i18n="history_archives_intro"]');
        if (intro) {
            intro.dataset.i18nFr = 'Archive l’historique actif pour le retirer de la liste de l’historique. Les archives restent stockées localement et peuvent être restaurées.';
            intro.textContent = window.uiT ? window.uiT('history_archives_intro', intro.dataset.i18nFr) : intro.dataset.i18nFr;
        }
    }
    // Support an older template cached by the running server.
    const modeLabelNode = document.querySelector('label[for="history_mode"]');
    modeLabelNode.dataset.i18n = 'history_category';
    modeLabelNode.dataset.i18nFr = 'Catégorie';
    const allOption = mode.querySelector('option[value="all"]');
    allOption.dataset.i18n = 'history_all_categories';
    allOption.dataset.i18nFr = 'Toutes les catégories';
    if (!mode.querySelector('option[value="System"]')) {
        const option = new Option('Système', 'System');
        option.dataset.i18n = 'history_system';
        allOption.after(option);
    }
    let entries = [];
    let journalSummary = null;
    let jumpId = 0;
    let hasMore = false;
    let generation = 0;
    let loading = false;
    let autoLoadBlocked = false;
    let poller = null;
    let storage = null, mutationPending = false, storageRequest = 0;
    let archiveView = null, scopeRevision = 0;
    const storageSize = document.getElementById('history_storage_size');
    const storageNote = document.getElementById('history_storage_note');
    const purge = document.getElementById('history_purge');
    const archive = document.getElementById('history_archive');
    const archiveList = document.getElementById('history_archives_list');
    const actionStatus = document.getElementById('history_action_status');
    const monitorNote = document.getElementById('history_monitor_note');
    const tr = (key, fallback) => window.uiT ? window.uiT(key, fallback) : fallback;
    const dataScope = () => window.trackerDataScope && window.trackerDataScope.get() === 'unassigned' ? 'unassigned' : 'current';
    // Upgrade the server-cached template too, without restarting a running tracker.
    if (!list.closest('.history-journal')) {
        const journal = element('div', 'history-journal');
        const toolbar = element('div', 'history-toolbar');
        const heading = panel.querySelector('.players-list-heading');
        const filters = panel.querySelector('.history-controls');
        list.before(journal);
        journal.appendChild(toolbar);
        if (heading) toolbar.appendChild(heading);
        if (filters) toolbar.appendChild(filters);
        journal.append(list, more);
    }
    // Build controls in JavaScript so a server-cached older template is upgraded too.
    let filters = mode.closest('.history-controls');
    if (!filters) {
        filters = element('div', 'history-controls');
        modeLabelNode.before(filters);
        filters.append(modeLabelNode, mode);
    }
    const categoryFilter = element('div', 'history-filter');
    modeLabelNode.before(categoryFilter);
    categoryFilter.append(modeLabelNode, mode);
    function filterControl(id, key, fallback, input) {
        const group = element('div', 'history-filter');
        const label = element('label', '', fallback);
        label.htmlFor = id;
        label.dataset.i18n = key;
        label.dataset.i18nFr = fallback;
        input.id = id;
        group.append(label, input);
        filters.appendChild(group);
        return input;
    }
    const eventType = document.createElement('select');
    [['all', 'history_type_all', 'Tous les types'], ['detection', 'history_type_detection', 'Détection'],
        ['steam', 'history_type_steam', 'Rencontre Steam'], ['monitor', 'history_type_monitor', 'Suivi']]
        .forEach(([value, key, fallback]) => {
            const option = new Option(fallback, value);
            option.dataset.i18n = key;
            option.dataset.i18nFr = fallback;
            eventType.add(option);
        });
    filterControl('history_type_filter', 'history_type', 'Type', eventType);
    const search = document.createElement('input');
    search.type = 'search';
    search.maxLength = 200;
    search.placeholder = 'Joueur ou événement';
    search.dataset.i18nPlaceholder = 'history_search_placeholder';
    filterControl('history_search', 'history_search', 'Rechercher', search);
    const fromDate = document.createElement('input');
    fromDate.type = 'date';
    filterControl('history_from_date', 'history_from_date', 'Du', fromDate);
    const toDate = document.createElement('input');
    toDate.type = 'date';
    filterControl('history_to_date', 'history_to_date', 'Au', toDate);
    const resetFilters = element('button', 'history-filter-reset', 'Réinitialiser');
    resetFilters.type = 'button';
    resetFilters.dataset.i18n = 'history_filters_reset';
    resetFilters.dataset.i18nFr = 'Réinitialiser';
    filters.appendChild(resetFilters);
    const filterStatus = element('p', 'history-filter-status');
    filterStatus.id = 'history_filter_status';
    filterStatus.setAttribute('role', 'status');
    fromDate.setAttribute('aria-describedby', filterStatus.id);
    toDate.setAttribute('aria-describedby', filterStatus.id);
    filters.appendChild(filterStatus);
    // Use the same right-hand modal drawer as the Players page. Move the
    // existing controls rather than duplicating their state or listeners.
    const filterButton = element('button', 'players-filter-toggle history-filter-toggle');
    filterButton.type = 'button';
    filterButton.setAttribute('aria-haspopup', 'dialog');
    filterButton.setAttribute('aria-expanded', 'false');
    filterButton.setAttribute('aria-controls', 'history-filter-dialog');
    filterButton.innerHTML = '<svg aria-hidden="true" viewBox="0 0 24 24"><path d="M3 5h18l-7 8v5l-4 2v-7z"/></svg><span class="history-filter-toggle-label"></span><span class="players-filter-count" hidden></span>';
    filters.before(filterButton);
    const filterDialog = element('dialog', 'players-filter-dialog history-filter-dialog');
    filterDialog.id = 'history-filter-dialog';
    filterDialog.setAttribute('aria-labelledby', 'history-filter-title');
    filterDialog.innerHTML = '<div class="players-filter-dialog-header"><h2 id="history-filter-title"></h2><button type="button" class="players-filter-dialog-close history-filter-dialog-close">×</button></div><p class="players-filter-dialog-hint"></p><div class="players-filter-dialog-content"></div>';
    filterDialog.querySelector('.players-filter-dialog-content').appendChild(filters);
    panel.appendChild(filterDialog);
    const closeFilterDialog = () => { if (filterDialog.open) filterDialog.close(); };
    filterButton.addEventListener('click', () => {
        if (filterDialog.open) return;
        filterDialog.showModal();
        filterButton.setAttribute('aria-expanded', 'true');
        filterDialog.querySelector('.history-filter-dialog-close').focus();
    });
    filterDialog.querySelector('.history-filter-dialog-close').addEventListener('click', closeFilterDialog);
    filterDialog.addEventListener('close', () => {
        filterButton.setAttribute('aria-expanded', 'false');
        if (!panel.hidden) filterButton.focus({preventScroll:true});
    });
    filterDialog.addEventListener('click', event => {
        if (event.target !== filterDialog) return;
        const bounds = filterDialog.getBoundingClientRect();
        if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) closeFilterDialog();
    });
    function updateFilterIndicator() {
        const active = Number(mode.value !== 'all') + Number(eventType.value !== 'all') +
            Number(Boolean(search.value.trim())) + Number(Boolean(fromDate.value)) + Number(Boolean(toDate.value));
        const badge = filterButton.querySelector('.players-filter-count');
        badge.textContent = active ? String(active) : '';
        badge.hidden = !active;
        filterButton.classList.toggle('has-active-filters', Boolean(active));
    }
    function translateFilters() {
        filters.querySelectorAll('[data-i18n]').forEach(node => {
            node.textContent = tr(node.dataset.i18n, node.dataset.i18nFr || node.textContent);
        });
        search.placeholder = tr('history_search_placeholder', 'Joueur ou événement');
        const title = tr('history_filter_drawer', 'Filtre');
        filterButton.querySelector('.history-filter-toggle-label').textContent = title;
        filterDialog.querySelector('#history-filter-title').textContent = title;
        filterDialog.querySelector('.history-filter-dialog-close').setAttribute('aria-label', tr('initialization_close', 'Fermer'));
        filterDialog.querySelector('.players-filter-dialog-hint').textContent = tr('players_filters_immediate', 'Les filtres s’appliquent immédiatement.');
    }
    translateFilters();
    let searchTimer = null;
    const heading = panel.querySelector('.players-list-heading');
    if (heading) {
        heading.classList.add('history-list-heading');
        const title = heading.querySelector('h2');
        if (title) {
            title.id = 'history_events_title';
            list.setAttribute('aria-labelledby', title.id);
        }
    }
    // Keep the original controls and heading when upgrading a cached template.
    const journal = list.closest('.history-journal');
    const header = panel.querySelector('.history-header') || element('header', 'players-header history-header');
    const overview = journal.querySelector('.history-toolbar') || element('div');
    overview.className = 'history-overview';
    header.classList.add('history-toolbar');
    journal.prepend(header);
    const metrics = element('div', 'players-overview history-metrics');
    filterButton.querySelector('.history-filter-toggle-label').classList.add('players-filter-toggle-label');
    header.append(filterButton, metrics);
    const applied = element('div', 'history-applied');
    const appliedText = element('span');
    const clearApplied = element('button');
    clearApplied.type = 'button';
    clearApplied.addEventListener('click', () => {
        resetFilters.click();
        filterButton.focus({preventScroll:true});
    });
    applied.append(appliedText, clearApplied);
    const distribution = element('div', 'history-distribution');
    const ring = element('div', 'history-ring');
    ring.setAttribute('aria-hidden', 'true');
    const legend = element('div', 'history-legend');
    legend.setAttribute('role', 'group');
    distribution.append(ring, legend);
    const activity = element('div', 'history-activity');
    const activityDate = element('span');
    const readout = element('span', 'history-readout');
    const activityHeading = element('div', 'history-activity-heading');
    const scale = element('div', 'history-scale');
    scale.setAttribute('aria-hidden', 'true');
    const bars = element('div', 'history-bars');
    bars.setAttribute('role', 'group');
    bars.setAttribute('aria-labelledby', 'history_count');
    const axis = element('div', 'history-axis');
    activityHeading.append(count, activityDate, readout);
    activity.append(activityHeading, scale, bars, axis);
    overview.append(distribution, activity);
    const jumpBanner = element('div', 'history-jump');
    const jumpDate = element('span');
    const recent = element('button');
    recent.type = 'button';
    recent.addEventListener('click', () => load('jump', 0));
    jumpBanner.append(jumpDate, recent);
    header.after(applied, overview, jumpBanner);
    if (heading) list.before(heading);
    if (!more.closest('.history-footer')) {
        const footer = element('div', 'history-footer');
        more.before(footer);
        footer.appendChild(more);
    }
    const table = element('table', 'history-table');
    const tableHead = table.createTHead();
    const headerRow = tableHead.insertRow();
    const columns = [['date', 'Date'], ['history_event', 'Événement'], ['history_category', 'Catégorie'],
        ['history_type', 'Type'], ['history_result', 'Résultat'], ['history_player', 'Joueur']];
    columns.forEach(([key, fallback]) => {
        const cell = element('th', '', tr(key, fallback));
        cell.scope = 'col';
        headerRow.appendChild(cell);
    });
    const tableBody = table.createTBody();
    const rowSignatures = new WeakMap();
    let emptyState = 'empty';
    list.replaceChildren(table);
    list.removeAttribute('aria-live');
    list.setAttribute('role', 'region');
    count.setAttribute('role', 'status');
    const archiveBanner = element('div', 'history-archive-view');
    const archiveLabel = element('span', 'history-archive-view-label');
    const archiveReturn = element('button', 'players-filter');
    archiveReturn.type = 'button';
    archiveBanner.hidden = true;
    archiveBanner.append(archiveLabel, archiveReturn);
    header.after(archiveBanner);
    // Keep the journal scrollable without pushing the archive controls away.
    list.tabIndex = 0;
    const moreError = element('p', 'history-action-status');
    moreError.hidden = true;
    moreError.setAttribute('role', 'status');
    more.before(moreError);

    function element(tag, cls, value) {
        const node = document.createElement(tag);
        if (cls) node.className = cls;
        if (value !== undefined) node.textContent = value;
        return node;
    }
    function formatDate(value) {
        const match = /^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2})/.exec(value || '');
        return match ? match[3] + '/' + match[2] + '/' + match[1] + ' · ' + match[4] + ':' + match[5] : value;
    }
    function historicalOpponent(line) {
        const templates = ['Vous remportez la victoire contre {opponent} !', 'Vous avez perdu contre {opponent}.', 'Le combat s’achève par une égalité avec {opponent}.'];
        Object.values(window.ELDEN_UI_PACKS || {}).forEach(function(pack) {
            if (pack.modern) templates.push(pack.modern.victory_against, pack.modern.defeat_against, pack.modern.draw_against,
                pack.modern.history_legacy_victory_against, pack.modern.history_legacy_defeat_against, pack.modern.history_legacy_draw_against);
        });
        for (const template of templates) {
            if (typeof template !== 'string' || !template.includes('{opponent}')) continue;
            const parts = template.split('{opponent}');
            if (parts.length !== 2 || !line.startsWith(parts[0]) || !line.endsWith(parts[1])) continue;
            const name = line.slice(parts[0].length, parts[1] ? -parts[1].length : undefined);
            if (name) return name;
        }
        return '';
    }
    // History stores the text as observed at the time. Translate only known
    // tracker templates; never guess at an arbitrary player name or OCR text.
    let recordedRolePrefixes = null;
    function historyUnexpectedEnd(text, metadata) {
        if (metadata && metadata.event_type === 'unexpected_end') return true;
        const first = String(text || '').split('\n', 1)[0].trim();
        const values = [
            'Le combattant a quitté le combat', 'Tous les combattants ont quitté le combat',
            'Une erreur de connexion est survenue', 'Erreur de suivi du combat', 'Fin du combat'
        ];
        Object.values(window.ELDEN_UI_PACKS || {}).forEach(function(pack) {
            if (pack.backend) [0, 1, 3, 11, 13, 21].forEach(index => values.push(pack.backend[index]));
        });
        return !!first && values.some(value => typeof value === 'string' && value.split(/<br\s*\/?\s*>/i)[0].trim() === first);
    }
    function historyResultHasDuration(text, metadata) {
        const first = String(text || '').split('\n', 1)[0].trim();
        if (historyUnexpectedEnd(text, metadata)) return true;
        if (historicalOpponent(first) || (metadata && metadata.outcome && ['victory', 'defeat', 'draw'].includes(metadata.outcome))) return true;
        const fallback = ['Vous remportez la victoire !', 'Vous avez perdu', "Le combat s'achève par une égalité"];
        const values = [...fallback];
        Object.values(window.ELDEN_UI_PACKS || {}).forEach(function(pack) {
            if (pack.backend) [10, 12, 20].forEach(index => values.push(pack.backend[index]));
        });
        return values.some(value => typeof value === 'string' && value.trim() === first);
    }
    // Older invasion-return events were recorded in the game language. The
    // server identifies only complete catalog matches; never rewrite arbitrary
    // OCR text or player names based on a guessed phrase.
    const returnNoticeLabels = {
        tracking_return_world: 'Retour dans votre monde…',
        tracking_host_objective_return: 'L’Hôte des Doigts a accompli son objectif. Retour dans votre monde.',
        tracking_host_objective_far_return: 'L’Hôte des Doigts a accompli son objectif à distance. Retour dans votre monde.'
    };
    function localizedReturnNotice(entry, text) {
        const key = entry.return_notice_key;
        return entry.kind === 'detection' && Object.prototype.hasOwnProperty.call(returnNoticeLabels, key)
            ? tr(key, returnNoticeLabels[key]) : text;
    }
    function localizedHistoryLine(line, metadata) {
        const frenchBackend = {4:'Veuillez attendre que tous les combattants soient rassemblés.', 8:'Tous les combattants sont rassemblés',
            9:'Début du combat', 10:'Vous remportez la victoire !', 12:'Vous avez perdu',
            20:'Le combat s\'achève par une égalité'};
        const packs = Object.values(window.ELDEN_UI_PACKS || {});
        for (const [index, french] of Object.entries(frenchBackend)) {
            const candidates = [french, ...packs.map(pack => pack.backend && pack.backend[Number(index)])];
            // Older history entries retain the former waiting label in the
            // language used when the event was recorded.
            if (Number(index) === 4) {
                candidates.push('En attente de joueur(s)', ...packs.map(pack => pack.modern && pack.modern.arena_waiting_legacy));
            }
            if (candidates.some(value => typeof value === 'string' && !/<br\s*\/?\s*>/i.test(value) && value.trim() === line.trim())) {
                const language = window.uiCurrentLanguage ? window.uiCurrentLanguage() : 'fra';
                const target = window.ELDEN_UI_PACKS?.[language]?.backend?.[Number(index)] || french;
                return target.replace(/<br\s*\/?\s*>/gi, ' ').trim();
            }
        }
        const templates = [
            ['victory_against', 'Vous remportez la victoire contre {opponent} !', 'opponent'],
            ['defeat_against', 'Vous avez perdu contre {opponent}.', 'opponent'],
            ['draw_against', 'Le combat s’achève par une égalité avec {opponent}.', 'opponent'],
            ['tracking_defending_against', '{name} a envahi votre monde', 'name'],
            ['hunter_objective_completed_message', "Son objectif accompli, le Chasseur {name} s'en est retourné dans son monde.", 'name']
        ];
        for (const [key, french, placeholder] of templates) {
            const marker = '{' + placeholder + '}';
            const candidates = [french, ...packs.map(pack => pack.modern && pack.modern[key])];
            // UI copy may evolve after events have been stored. Optional
            // legacy templates retain recognition without changing user data.
            candidates.push(...packs.map(pack => pack.modern && pack.modern['history_legacy_' + key]));
            for (const template of candidates) {
                if (typeof template !== 'string' || !template.includes(marker)) continue;
                const pieces = template.split(marker);
                if (pieces.length !== 2 || !line.startsWith(pieces[0]) || !line.endsWith(pieces[1])) continue;
                const name = line.slice(pieces[0].length, pieces[1] ? -pieces[1].length : undefined);
                if (!name || (placeholder === 'opponent' && metadata.opponent && metadata.opponent !== name)) continue;
                if (placeholder === 'opponent' && metadata.opponent === name) {
                    // The player already has a dedicated column. Keep older
                    // unstructured entries intact when that column is empty.
                    const result = {
                        victory_against: [10, 'Vous remportez la victoire !'],
                        defeat_against: [12, 'Vous avez perdu'],
                        draw_against: [20, "Le combat s'achève par une égalité"]
                    }[key];
                    const language = window.uiCurrentLanguage ? window.uiCurrentLanguage() : 'fra';
                    return (window.ELDEN_UI_PACKS?.[language]?.backend?.[result[0]] || result[1])
                        .replace(/<br\s*\/?\s*>/gi, ' ').trim();
                }
                return tr(key, french).replace(marker, () => name);
            }
        }
        const roles = [
            ['summoned_ally','Allié arrivé'], ['ally_left','Allié reparti'], ['ally_dismissed','Allié renvoyé dans son monde'], ['ally_died','Allié mort'],
            ['cooperator_summoned','Allié adverse arrivé'], ['cooperator_left','Allié adverse reparti'], ['cooperator_dismissed','Allié adverse renvoyé dans son monde'], ['cooperator_died','Allié adverse mort'],
            ['hunter_arrived','Chasseur arrivé'], ['hunter_summoning','Chasseur en cours d’invocation'], ['hunter_left','Chasseur reparti'],
            ['hunter_objective_completed','Objectif du chasseur accompli'], ['hunter_dismissed','Chasseur renvoyé dans son monde'], ['hunter_died','Chasseur mort'],
            ['coinvader_arrived','Autre envahisseur arrivé'], ['coinvader_died','Autre envahisseur mort'],
            ['invasion_detected','Envahisseur arrivé'], ['invader_died','Envahisseur mort']
        ];
        if (!recordedRolePrefixes) {
            recordedRolePrefixes = roles.flatMap(([key, french]) => [french, ...packs.map(pack => pack.modern && pack.modern[key])]
                .filter(value => typeof value === 'string' && value).map(value => ({value, key, french})));
            [['cooperator_summoned','arrivé'], ['cooperator_left','reparti'],
             ['cooperator_dismissed','renvoyé dans son monde'], ['cooperator_died','mort']].forEach(([key, suffix]) => {
                const french = roles.find(role => role[0] === key)[1];
                recordedRolePrefixes.push({value:'Coopérateur adverse ' + suffix, key, french});
            });
            recordedRolePrefixes.sort((a, b) => b.value.length - a.value.length);
        }
        for (const prefix of recordedRolePrefixes) {
            const marker = prefix.value + ' : ';
            if (line.startsWith(marker) && line.length > marker.length)
                return tr(prefix.key, prefix.french) + ' : ' + line.slice(marker.length);
        }
        return line;
    }
    function appendPlayerName(container, line, name, source, id) {
        const index = name ? line.indexOf(name) : -1;
        if (index < 0 || !window.openEncounteredPlayer) {
            container.appendChild(document.createTextNode(line));
            return;
        }
        const link = element('button', 'encounter-player-link', name);
        link.type = 'button';
        link.addEventListener('click', () => window.openEncounteredPlayer(name, source, id));
        container.append(document.createTextNode(line.slice(0, index)), link, document.createTextNode(line.slice(index + name.length)));
    }
    function modeLabel(value) {
        return ({Arena:tr('arena','Arène 1v1'), Invasion:tr('invasion','Invasions'), Defense:tr('defense','Monde envahi'), System:tr('history_system','Système'), Unknown:tr('unknown_mode','Mode non déterminé')})[value] || tr('unknown_mode','Mode non déterminé');
    }
    function formatSize(bytes) {
        if (!Number.isFinite(bytes) || bytes < 0) return '—';
        const units = ['B','KiB','MiB','GiB','TiB'];
        let index = 0;
        while (bytes >= 1024 && index < units.length - 1) { bytes /= 1024; index++; }
        return new Intl.NumberFormat(document.documentElement.lang || undefined, {maximumFractionDigits:1}).format(bytes) + ' ' + units[index];
    }
    function renderStorage() {
        if (!storage || !storageSize || !archiveList) return;
        storageSize.textContent = (storage.history.estimated ? tr('history_estimated', 'Environ') + ' ' : '') + formatSize(storage.history.bytes);
        if (storageNote) {
            storageNote.dataset.i18n = storage.history.estimated ? 'history_storage_estimated_note' : 'history_storage_note';
            storageNote.dataset.i18nFr = storage.history.estimated
                ? 'Estimation de la taille des données de l’historique actif dans la base locale.'
                : 'Espace alloué dans la base locale : après une purge, SQLite peut le réutiliser sans réduire immédiatement la taille du fichier.';
            storageNote.textContent = tr(storageNote.dataset.i18n, storageNote.dataset.i18nFr);
        }
        const stopped = !storage.monitor_running;
        const readOnly = dataScope() === 'unassigned';
        purge.disabled = archive.disabled = readOnly || mutationPending || !stopped || storage.history.events === 0;
        if (stopped) window.uiSetStatus(monitorNote);
        else window.uiSetStatus(monitorNote, 'history_stop_required', 'Arrêtez le suivi pour archiver ou purger l’historique.');
        archiveList.replaceChildren();
        if (!storage.archives.length) {
            archiveList.appendChild(element('p', 'history-archives-empty', tr('history_archives_empty', 'Aucune archive pour le moment.')));
            return;
        }
        storage.archives.forEach(function(item) {
            const row = element('div', 'history-archive-row tracker-frame');
            const details = element('div', 'history-archive-details');
            const date = element('time', '', formatDate(item.created_at));
            date.dateTime = item.created_at.replace(' ', 'T');
            const summary = element('span', '', new Intl.NumberFormat(document.documentElement.lang || undefined).format(item.events) + ' ' + tr('history_archive_events', 'événements') + ' · ' + tr('history_archive_data', 'données chiffrées') + ' : ' + formatSize(item.bytes));
            const actions = element('div', 'history-archive-actions');
            if (readOnly) {
                const view = element('button', '', tr('history_archive_view', 'Consulter'));
                view.type = 'button';
                view.setAttribute('aria-label', tr('history_archive_view', 'Consulter') + ' : ' + formatDate(item.created_at));
                view.addEventListener('click', function() {
                    if (panel.hidden) button.click();
                    archiveView = item;
                    generation++; entries = []; hasMore = false; autoLoadBlocked = false;
                    list.scrollTop = 0; render(); load('initial');
                });
                actions.appendChild(view);
            } else {
                const restore = element('button', '', tr('history_restore', 'Restaurer'));
                restore.type = 'button'; restore.disabled = mutationPending || !stopped;
                restore.setAttribute('aria-label', tr('history_restore', 'Restaurer') + ' : ' + formatDate(item.created_at));
                restore.addEventListener('click', () => mutate('/history-archives/' + item.id + '/restore', 'restore'));
                const remove = element('button', '', tr('history_archive_delete', 'Supprimer'));
                remove.type = 'button'; remove.disabled = mutationPending || !stopped;
                remove.setAttribute('aria-label', tr('history_archive_delete', 'Supprimer') + ' : ' + formatDate(item.created_at));
                remove.addEventListener('click', () => mutate('/history-archives/' + item.id + '/delete', 'delete'));
                actions.append(restore, remove);
            }
            details.append(date, summary); row.append(details, actions); archiveList.appendChild(row);
        });
    }
    async function refreshStorage() {
        if (!storageSize) return;
        const version = ++storageRequest;
        try {
            const response = await fetch('/history-storage' + (dataScope() === 'unassigned' ? '?scope=unassigned' : ''), {cache:'no-store'});
            if (!response.ok) throw new Error('storage');
            const result = await response.json();
            if (result.request !== 'success') throw new Error('storage');
            if (version !== storageRequest) return;
            storage = result; renderStorage();
        } catch (_) {
            if (version !== storageRequest) return;
            storage = null; storageSize.textContent = '—'; purge.disabled = archive.disabled = true;
            window.uiSetStatus(monitorNote, 'history_storage_error', 'Impossible de charger les informations de l’historique.');
        }
    }
    async function mutate(url, kind) {
        if (mutationPending || dataScope() === 'unassigned' || !storage) return;
        const revision = scopeRevision;
        const character = storage.character_id;
        const title = () => {
            if (kind === 'purge') return tr('history_purge', 'Purger l’historique');
            if (kind === 'archive') return tr('history_archive', 'Archiver l’historique');
            return tr('history_archives_title', 'Archives');
        };
        const message = () => kind === 'purge'
            ? tr('history_purge_scope_confirm', 'Supprimer définitivement l’historique actif affiché, y compris les rencontres Steam ? Les autres personnages, archives, captures et statistiques sont conservés.')
            : kind === 'archive'
                ? tr('history_archive_scope_confirm', 'Archiver l’historique actif affiché, y compris les rencontres Steam ? Les autres personnages, captures et statistiques sont conservés.')
                : kind === 'delete'
                    ? tr('history_archive_scope_delete_confirm', 'Supprimer les événements affichés dans cette archive ? Les autres personnages, l’historique actif, les captures et les statistiques sont conservés.')
                    : tr('history_restore_scope_confirm', 'Restaurer les événements affichés de cette archive dans l’historique actif ? L’archive est conservée.');
        const confirmed = await window.uiConfirm({
            section:'history', title, message, destructive:kind === 'purge' || kind === 'delete',
            accept:() => kind === 'restore' ? tr('history_restore', 'Restaurer')
                : kind === 'archive' ? tr('history_archive', 'Archiver l’historique') : tr('history_archive_delete', 'Supprimer')
        });
        if (!confirmed || mutationPending || revision !== scopeRevision || dataScope() === 'unassigned'
                || !storage || storage.character_id !== character || storage.monitor_running) return;
        mutationPending = true; renderStorage(); window.uiSetStatus(actionStatus);
        try {
            const query = new URLSearchParams();
            if (Object.hasOwn(storage, 'character_id')) query.set('expected_character', storage.character_id || '');
            const response = await fetch(url + (query.size ? '?' + query.toString() : ''), {method:'POST'});
            const result = await response.json();
            if (revision !== scopeRevision) return;
            if (!response.ok || result.request !== 'success') {
                if (result.reason === 'monitor_running') throw new Error('monitor_running');
                if (result.reason === 'empty') throw new Error('empty');
                if (result.reason === 'archive_id_conflict') throw new Error('archive_id_conflict');
                throw new Error('request');
            }
            if (kind === 'purge') window.uiSetStatus(actionStatus, 'history_purge_done', 'Historique actif purgé.');
            else if (kind === 'archive') window.uiSetStatus(actionStatus, 'history_archive_done', 'Historique archivé et retiré de la liste active.');
            else if (kind === 'restore' && result.restored) window.uiSetStatus(actionStatus, 'history_restore_done', 'Les événements absents ont été restaurés.');
            else if (kind === 'restore') window.uiSetStatus(actionStatus, 'history_restore_none', 'Tous les événements de cette archive sont déjà présents.');
            if (kind !== 'delete') {
                generation++; entries = []; hasMore = false; autoLoadBlocked = false; render();
                load('initial');
            }
        } catch (error) {
            if (error.message === 'monitor_running') window.uiSetStatus(actionStatus, 'history_stop_required', 'Arrêtez le suivi pour archiver ou purger l’historique.');
            else if (error.message === 'empty') window.uiSetStatus(actionStatus, 'history_archive_empty_error', 'Il n’y a aucun événement à archiver.');
            else if (error.message === 'archive_id_conflict') window.uiSetStatus(actionStatus, 'history_archive_id_conflict', 'Impossible de restaurer cette archive : un autre événement utilise le même identifiant. L’archive et l’historique sont conservés.');
            else window.uiSetStatus(actionStatus, 'history_action_error', 'L’opération a échoué. Réessayez.');
        } finally { mutationPending = false; await refreshStorage(); }
    }
    if (purge && archive) {
        purge.addEventListener('click', () => mutate('/history-purge', 'purge'));
        archive.addEventListener('click', () => mutate('/history-archives', 'archive'));
    }
    // Storage controls now live in settings, independently of the journal page.
    let storagePoller = null;
    function updateStorageVisibility() {
        const visible = dataSection && settingsPanel && dataSection.getClientRects().length > 0;
        if (visible && !storagePoller) {
            if (purge && archive) purge.disabled = archive.disabled = true;
            if (archiveList) archiveList.querySelectorAll('button').forEach(button => { button.disabled = true; });
            refreshStorage();
            storagePoller = setInterval(refreshStorage, 5000);
        } else if (!visible && storagePoller) {
            clearInterval(storagePoller); storagePoller = null;
            storageRequest++;
        }
    }
    if (dataSection && settingsPanel) {
        const observer = new MutationObserver(updateStorageVisibility);
        observer.observe(dataSection, {attributes:true, attributeFilter:['class','style','hidden']});
        observer.observe(settingsPanel, {attributes:true, attributeFilter:['class','style','hidden']});
        updateStorageVisibility();
    }
    const modeNames = ['Arena', 'Invasion', 'Defense', 'System', 'Unknown'];
    const typeLabels = {
        detection:['history_type_detection', 'Détection'],
        steam:['history_type_steam', 'Rencontre Steam'],
        monitor:['history_type_monitor', 'Suivi']
    };
    function eventGroup(kind) {
        if (kind === 'detection') return 'detection';
        if (kind?.startsWith('steam_')) return 'steam';
        if (kind?.startsWith('monitor_')) return 'monitor';
        return '';
    }
    function renderAppliedFilters() {
        const labels = [];
        if (mode.value !== 'all') labels.push(modeLabel(mode.value));
        if (eventType.value !== 'all') labels.push(tr(...typeLabels[eventType.value]));
        if (search.value.trim()) labels.push(search.value.trim());
        for (const field of [fromDate, toDate]) {
            if (field.value) labels.push(field.labels[0].textContent + ' ' + field.value.split('-').reverse().join('/'));
        }
        applied.hidden = !labels.length;
        appliedText.textContent = labels.join(' · ');
        clearApplied.textContent = tr('history_filters_reset', 'Réinitialiser');
        header.dataset.mode = mode.value;
        header.dataset.type = eventType.value;
        header.toggleAttribute('data-archive', Boolean(archiveView));
    }

    // A tracker already running before the update can still serve the old API.
    function loadedSummary() {
        const groups = {detection:0, steam:0, monitor:0};
        const categories = new Map(modeNames.map(name => [name, 0]));
        const points = [];
        for (const entry of entries) {
            const group = eventGroup(entry.kind);
            if (group) groups[group]++;
            const name = categories.has(entry.mode) ? entry.mode : 'Unknown';
            categories.set(name, categories.get(name) + 1);
            // Times in the log are local wall-clock values. Use a uniform axis
            // without converting them through the browser's time zone.
            const date = /^(\d{4})-(\d\d)-(\d\d)[ T](\d\d):(\d\d)/.exec(entry.date);
            if (date) {
                const minute = Date.UTC(+date[1], date[2] - 1, +date[3], +date[4], +date[5]) / 60000;
                points.push({minute, name, id:entry.id});
            }
        }
        return {total:entries.length, types:groups, modes:Object.fromEntries(categories), activity:loadedActivity(points)};
    }

    function renderOverview() {
        renderAppliedFilters();
        metrics.hidden = overview.hidden = !entries.length;
        if (!entries.length) {
            metrics.replaceChildren();
            legend.replaceChildren();
            bars.replaceChildren();
            ring.style.removeProperty('--breakdown');
            for (const node of [ring, count, activityDate, readout, scale, axis]) node.replaceChildren();
            return;
        }
        const stats = journalSummary || loadedSummary();
        count.textContent = stats.total + ' ' + (stats.total === 1 ? tr('history_event', 'Événement') : tr('history_archive_events', 'événements'));
        if (!journalSummary && hasMore) count.textContent = tr('events_shown', 'Événements affichés') + ' · ' + stats.total;
        metrics.replaceChildren();
        for (const group of Object.keys(typeLabels)) {
            const stat = element('div', 'players-metric');
            stat.dataset.group = group;
            const label = group === 'detection' ? tr('history_detections', 'Détections')
                : group === 'steam' ? 'Steam' : tr(...typeLabels[group]);
            stat.append(element('span', '', label), element('strong', '', stats.types[group]));
            metrics.appendChild(stat);
        }
        const stops = [];
        let used = 0;
        legend.setAttribute('aria-label', tr('history_category', 'Catégorie'));
        for (const name of modeNames) {
            const total = stats.modes[name];
            let item = legend.querySelector('[data-mode="' + name + '"]');
            if (!item) {
                item = element('button');
                item.type = 'button';
                item.dataset.mode = name;
                item.append(element('span'), element('strong'));
                item.addEventListener('click', () => {
                    mode.value = mode.value === name ? 'all' : name;
                    filtersChanged();
                    filterButton.focus({preventScroll:true});
                });
                legend.appendChild(item);
            }
            item.hidden = !total;
            if (!total) continue;
            const start = 100 * used / stats.total;
            used += total;
            stops.push('var(--' + name + ') ' + start + '% ' + 100 * used / stats.total + '%');
            item.firstChild.textContent = modeLabel(name);
            item.lastChild.textContent = total;
            item.setAttribute('aria-pressed', String(mode.value === name));
            item.title = mode.value === name ? tr('history_all_categories', 'Toutes les catégories')
                : tr('history_filter_drawer', 'Filtre') + ' · ' + modeLabel(name);
        }
        ring.style.setProperty('--breakdown', 'conic-gradient(' + stops.join(',') + ')');
        ring.textContent = stats.total;
        ring.classList.toggle('is-large', stats.total >= 10000);
        renderActivity(stats.activity);
    }

    function loadedActivity(points) {
        if (points.length !== entries.length) return null;
        let first = points[0].minute, last = first;
        for (const {minute} of points) {
            first = Math.min(first, minute);
            last = Math.max(last, minute);
        }
        // Choose a readable interval from minutes through days, keeping gaps.
        const day = 1440;
        const minimum = Math.ceil((last - first + 1) / 18);
        const step = [1, 2, 5, 10, 15, 30, 60, 120, 180, 360, 720, day, 2 * day, 7 * day]
            .find(size => size >= minimum) || Math.ceil(minimum / day) * day;
        const start = Math.floor(first / step) * step;
        const bins = Array.from({length:Math.floor((last - start) / step) + 1}, () => ({total:0, counts:{}}));
        for (const point of points) {
            const bin = bins[Math.floor((point.minute - start) / step)];
            if (!bin.total) bin.id = point.id;
            bin.total++;
            bin.counts[point.name] = (bin.counts[point.name] || 0) + 1;
        }
        return {first, last, start, step, bins};
    }

    function renderActivity(series) {
        const previous = bars.contains(document.activeElement) ? document.activeElement.dataset.start : null;
        bars.replaceChildren();
        axis.replaceChildren();
        activityDate.textContent = readout.textContent = '';
        bars.hidden = axis.hidden = scale.hidden = !series;
        if (!series) return;
        const {first, last, start, step, bins} = series;
        const day = 1440;
        const peak = Math.max(...bins.map(bin => bin.total));
        scale.replaceChildren(element('span', '', peak), element('span', '', 0));
        const stamp = minute => new Date(minute * 60000).toISOString();
        const clock = minute => stamp(minute).slice(11, 16);
        const date = minute => stamp(minute).slice(0, 10).split('-').reverse().join('/');
        const sameDay = date(first) === date(last);
        const label = minute => sameDay ? clock(minute) : date(minute) + (step < day ? ' · ' + clock(minute) : '');
        const summary = sameDay ? date(first) : '';
        activityDate.textContent = summary;
        axis.appendChild(element('span', '', label(first)));
        if (first !== last) axis.appendChild(element('span', '', label(last)));
        const action = tr('history_jump', 'Voir les événements');
        let firstBar;
        bins.forEach((bin, index) => {
            if (!bin.total) {
                bars.appendChild(element('span', 'history-gap'));
                return;
            }
            const bar = element('button', 'history-bar');
            const left = Math.max(first, start + index * step);
            const right = Math.min(last, start + (index + 1) * step - 1);
            const range = label(left) + (label(left) === label(right) ? '' : ' – ' + label(right));
            const value = range + ' · ' + bin.total;
            bar.type = 'button';
            bar.dataset.start = start + index * step;
            const period = (sameDay ? summary + ' · ' : '') + range;
            bar.setAttribute('aria-label', action + ' · ' + period + ' · ' + bin.total);
            bar.title = action + ' · ' + period + '\n' + modeNames.filter(key => bin.counts[key])
                .map(key => modeLabel(key) + ' · ' + bin.counts[key]).join('\n');
            bar.tabIndex = firstBar ? -1 : 0;
            if (!firstBar) firstBar = bar;
            for (const name of modeNames) {
                if (!bin.counts[name]) continue;
                const segment = element('span');
                segment.dataset.mode = name;
                segment.style.height = 100 * bin.counts[name] / peak + '%';
                bar.appendChild(segment);
            }
            bar.dataset.value = value;
            bar.addEventListener('mouseenter', () => { readout.textContent = value; });
            bar.addEventListener('focus', () => { readout.textContent = value; });
            bar.addEventListener('mouseleave', () => { readout.textContent = bars.querySelector(':focus')?.dataset.value || ''; });
            bar.addEventListener('blur', () => { readout.textContent = ''; });
            bar.addEventListener('click', () => {
                const row = tableBody.querySelector('[data-history-id="' + bin.id + '"]');
                if (row) focusRow(row);
                else load('jump', bin.id);
            });
            bars.appendChild(bar);
        });
        if (previous) (bars.querySelector('[data-start="' + previous + '"]') || firstBar).focus({preventScroll:true});
    }
    function focusRow(row) {
        row.focus({preventScroll:true});
        list.style.scrollPaddingTop = tableHead.offsetHeight + 'px';
        row.scrollIntoView({block:row === tableBody.rows[0] ? 'nearest' : 'start', inline:'nearest'});
    }
    bars.addEventListener('keydown', event => {
        if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
        event.preventDefault();
        const buttons = Array.from(bars.querySelectorAll('button'));
        const next = buttons.indexOf(event.target) + (event.key === 'ArrowLeft' ? -1 : 1);
        buttons[next]?.focus({preventScroll:true});
    });

    function render(preservePosition, keepOverview = false) {
        if (!entries.length) {
            journalSummary = null;
            jumpId = 0;
        }
        jumpBanner.hidden = !jumpId;
        jumpDate.textContent = jumpId ? formatDate(entries[0].date) : '';
        recent.textContent = '↑ ' + tr('recent_events', 'Événements récents');
        archiveBanner.hidden = !archiveView;
        archiveLabel.textContent = archiveView ? tr('history_archives_title', 'Archives') + ' · ' + formatDate(archiveView.created_at) : '';
        archiveReturn.textContent = tr('history_archive_return', 'Historique actif');
        columns.forEach(([key, fallback], index) => { headerRow.cells[index].textContent = tr(key, fallback); });
        headerRow.cells[2].dataset.secondary = headerRow.cells[3].textContent;
        const anchor = preservePosition && Array.from(tableBody.querySelectorAll('.history-entry')).find(card => card.getBoundingClientRect().bottom > tableHead.getBoundingClientRect().bottom);
        const anchorId = anchor && anchor.dataset.historyId;
        const anchorOffset = anchor && anchor.getBoundingClientRect().top;
        if (!journalSummary || !keepOverview) renderOverview();
        more.hidden = !hasMore;
        if (!entries.length) {
            const labels = {
                empty:['history_category_empty', 'Aucun événement enregistré pour cette catégorie.'],
                invalid:['history_filter_dates_invalid', 'La date de début doit précéder la date de fin.'],
                loading:['history_loading', 'Chargement de l’historique…'],
                error:['history_error', 'Impossible de charger l’historique. Réessayez dans un instant.']
            };
            const row = element('tr');
            const cell = element('td', 'history-empty', tr(...labels[emptyState]));
            cell.colSpan = columns.length;
            cell.setAttribute('role', 'status');
            row.appendChild(cell);
            tableBody.replaceChildren(row);
            return;
        }
        const existing = new Map(Array.from(tableBody.querySelectorAll('.history-entry')).map(row => [row.dataset.historyId, row]));
        const ids = new Set(entries.map(entry => String(entry.id)));
        Array.from(tableBody.children).forEach(row => { if (!ids.has(row.dataset.historyId)) row.remove(); });
        let cursor = tableBody.firstElementChild;
        entries.forEach(function(entry) {
            const signature = JSON.stringify([window.uiCurrentLanguage ? window.uiCurrentLanguage() : 'fra', entry]);
            const previous = existing.get(String(entry.id));
            if (previous && rowSignatures.get(previous) === signature) {
                if (previous !== cursor) tableBody.insertBefore(previous, cursor);
                cursor = previous.nextElementSibling;
                return;
            }
            const card = element('tr', 'history-entry');
            card.dataset.historyId = entry.id;
            card.tabIndex = -1;
            const date = element('td', 'history-date');
            const time = element('time');
            const dateParts = formatDate(entry.date).split(' · ');
            time.appendChild(element('span', '', dateParts[0]));
            if (dateParts[1]) time.appendChild(element('span', 'history-clock', dateParts[1]));
            time.dateTime = entry.date.replace(' ', 'T');
            date.appendChild(time);
            const message = element('td', 'history-message');
            let text = localizedReturnNotice(entry, entry.message);
            if (!window.uiCurrentLanguage || window.uiCurrentLanguage() === 'fra') text = text.replace(/^Coopérateur adverse(?= (?:arrivé|reparti|renvoyé|mort|observé))/,'Allié adverse');
            if (entry.kind === 'monitor_start') text = tr('monitor_started', 'Suivi démarré');
            if (entry.kind === 'monitor_stop') text = tr('history_monitor_stopped', 'Suivi arrêté');
            if (entry.kind === 'monitor_error') text = tr('history_monitor_error', 'Suivi arrêté à cause d’une erreur');
            if (entry.metadata && entry.kind && entry.kind.startsWith('steam_')) {
                const label = entry.kind === 'steam_encounter' ? tr('steam_history_encounter', 'Joueur Steam rencontré') : null;
                if (label && (entry.metadata.name || entry.metadata.id)) {
                    text = label;
                }
            }
            const durationLabels = {
                Arena:['duration_arena', 'Durée de votre duel'],
                Invasion:['duration_invasion', 'Durée de l’invasion'],
                Defense:['duration_defense', 'Durée de présence de l’envahisseur']
            };
            const duration = entry.kind === 'detection' && historyResultHasDuration(text, entry.metadata) && durationLabels[entry.mode];
            text = text.replace(/Time:/g, duration ? tr(duration[0], duration[1]) + ' :' : tr('time', 'Temps') + ':');
            text.split('\n').forEach(function(line, i) {
                const metadata = entry.metadata || {};
                const simplifiedResult = entry.kind === 'detection' && metadata.opponent && historicalOpponent(line) === metadata.opponent;
                if (entry.kind === 'detection') line = localizedHistoryLine(line, metadata);
                if (i) message.appendChild(document.createElement('br'));
                const translatedWarnings = Object.values(window.ELDEN_UI_PACKS || {}).map(pack => pack.modern.inventory_warning);
                const span = element('span', line.startsWith('Pensez à retirer') || translatedWarnings.includes(line) ? 'history-warning' : '');
                const steamEvent = entry.kind && entry.kind.startsWith('steam_');
                const simplifiedSteam = entry.kind === 'steam_encounter' && (metadata.name || metadata.id);
                const name = i === 0 && !simplifiedResult && !simplifiedSteam ? (steamEvent ? (metadata.name || metadata.id || '') : (metadata.opponent || historicalOpponent(line))) : '';
                appendPlayerName(span, line, name, steamEvent ? 'steam' : (metadata.opponent_source || ''), steamEvent ? String(metadata.id || '') : '');
                message.appendChild(span);
            });
            if (entry.kind === 'steam_encounter' && entry.metadata && entry.metadata.country_code) {
                const country = element('div', 'history-steam-country');
                window.appendIpCountry(country, entry.metadata.country_code);
                message.appendChild(country);
            }
            const category = element('td', 'history-category');
            const badge = element('span', 'history-mode', modeLabel(entry.mode));
            badge.dataset.mode = entry.mode;
            category.appendChild(badge);
            const type = element('td', 'history-event-type');
            const group = eventGroup(entry.kind);
            type.textContent = group ? tr(...typeLabels[group]) : '—';
            const metadata = entry.metadata && typeof entry.metadata === 'object' ? entry.metadata : {};
            const resultLabel = ({victory:tr('victory', 'Victoire'), defeat:tr('defeat', 'Défaite'),
                draw:tr('draw', 'Égalité')})[metadata.outcome] || '—';
            const result = element('td', 'history-result', resultLabel);
            if (resultLabel !== '—') result.dataset.outcome = metadata.outcome;
            const player = element('td', 'history-player');
            const steamEvent = entry.kind && entry.kind.startsWith('steam_');
            const playerName = steamEvent ? (metadata.name || metadata.id || '') : (metadata.opponent || '');
            if (typeof playerName === 'string' && playerName) {
                appendPlayerName(player, playerName, playerName, steamEvent ? 'steam' : (metadata.opponent_source || ''),
                    steamEvent ? String(metadata.id || '') : '');
            } else player.textContent = '—';
            if (!playerName) player.classList.add('is-empty');
            card.append(date, message, category, type, result, player);
            rowSignatures.set(card, signature);
            if (previous) {
                if (previous === cursor) cursor = previous.nextElementSibling;
                previous.remove();
            }
            tableBody.insertBefore(card, cursor);
            cursor = card.nextElementSibling;
        });
        if (anchorId) {
            const replacement = Array.from(list.querySelectorAll('.history-entry')).find(card => card.dataset.historyId === anchorId);
            const zoom = parseFloat(getComputedStyle(document.documentElement).zoom) || 1;
            if (replacement) list.scrollTop += (replacement.getBoundingClientRect().top - anchorOffset) / zoom;
        }
    }
    function maybeLoadOlder() {
        if (panel.hidden || loading || !hasMore || autoLoadBlocked) return;
        if (list.scrollHeight - list.clientHeight - list.scrollTop <= 160) load('older');
    }
    let queuedJump = null;
    async function load(kind, targetId = 0) {
        if (panel.hidden || (fromDate.value && toDate.value && fromDate.value > toDate.value)) return;
        if (loading) {
            if (kind === 'jump') queuedJump = targetId;
            return;
        }
        if (kind !== 'refresh') moreError.hidden = true;
        const version = generation;
        const filter = mode.value;
        // A bar may point far beyond the loaded table. Seek directly to its
        // newest event and keep that window when checking for fresh totals.
        const anchor = kind === 'jump' ? targetId : kind === 'refresh' ? jumpId : 0;
        const before = kind === 'older' && entries.length ? entries[entries.length - 1].id : anchor ? anchor + 1 : 0;
        loading = true;
        more.disabled = true;
        list.setAttribute('aria-busy', 'true');
        if (!entries.length && kind !== 'refresh') { emptyState = 'loading'; render(); }
        try {
            const query = new URLSearchParams({mode:filter});
            if (eventType.value !== 'all') query.set('type', eventType.value);
            if (search.value.trim()) query.set('q', search.value.trim());
            if (fromDate.value) query.set('from_date', fromDate.value);
            if (toDate.value) query.set('to_date', toDate.value);
            if (dataScope() === 'unassigned') query.set('scope', 'unassigned');
            if (archiveView) query.set('archive_id', String(archiveView.id));
            if (before) query.set('before', String(before));
            if (kind === 'initial' || kind === 'refresh') query.set('summary', '1');
            const response = await fetch('/detection-history?' + query.toString(), {cache:'no-store'});
            if (!response.ok) throw new Error('history request failed');
            const data = await response.json();
            if (version !== generation || panel.hidden) return;
            const summaryChanged = data.summary && JSON.stringify(data.summary) !== JSON.stringify(journalSummary);
            if (kind === 'older') {
                entries = entries.concat(data.events);
                hasMore = data.has_more;
            } else if (kind === 'refresh' && data.summary?.total !== 0) {
                query.delete('summary');
                const known = new Set(entries.map(entry => entry.id));
                const refreshed = data.events.slice();
                let cursorPage = data;
                // A busy interval may add more than one page. Fill the gap to
                // the old head before merging, still requesting only 30 at a time.
                while (entries.length && cursorPage.has_more && cursorPage.events.length &&
                       !cursorPage.events.some(entry => known.has(entry.id)) &&
                       cursorPage.events[cursorPage.events.length - 1].id > entries[0].id) {
                    query.set('before', String(cursorPage.events[cursorPage.events.length - 1].id));
                    const olderResponse = await fetch('/detection-history?' + query.toString(), {cache:'no-store'});
                    if (!olderResponse.ok) throw new Error('history request failed');
                    cursorPage = await olderResponse.json();
                    if (version !== generation || panel.hidden) return;
                    refreshed.push(...cursorPage.events);
                }
                const fresh = new Map(refreshed.map(entry => [entry.id, entry]));
                const added = refreshed.filter(entry => !known.has(entry.id));
                if (!summaryChanged && !added.length && (entries.length || emptyState === 'empty') && entries.every(entry => !fresh.has(entry.id) || JSON.stringify(entry) === JSON.stringify(fresh.get(entry.id)))) return;
                entries = added.concat(entries.map(entry => fresh.get(entry.id) || entry));
                if (!entries.length || entries.length <= data.events.length) hasMore = data.has_more;
            } else {
                if (kind === 'jump' && targetId && data.events[0]?.id !== targetId) {
                    queuedJump = 0;
                    return;
                }
                jumpId = targetId;
                autoLoadBlocked = false;
                list.scrollTop = 0;
                entries = data.events;
                hasMore = data.has_more;
            }
            if (data.summary) journalSummary = data.summary;
            emptyState = 'empty';
            render(kind === 'older' || (kind === 'refresh' && list.scrollTop > 0),
                   kind === 'older' || kind === 'jump' || (kind === 'refresh' && !summaryChanged));
            if (kind === 'jump' && entries.length) {
                if (targetId) focusRow(tableBody.rows[0]);
                else {
                    panel.scrollTop = 0;
                    list.focus({preventScroll:true});
                }
            }
        } catch (error) {
            if (version === generation && !panel.hidden && kind !== 'refresh') {
                if (kind === 'older' || kind === 'jump') {
                    if (kind === 'older') autoLoadBlocked = true;
                    moreError.textContent = tr('history_error', 'Impossible de charger l’historique. Réessayez dans un instant.');
                    moreError.hidden = false;
                    if (kind === 'jump') moreError.scrollIntoView({block:'nearest'});
                }
                else { emptyState = 'error'; render(); }
            }
        } finally {
            loading = false;
            more.disabled = false;
            list.setAttribute('aria-busy', 'false');
            const nextJump = queuedJump;
            queuedJump = null;
            if (version !== generation && !panel.hidden && !searchTimer) load('initial');
            else if (version === generation && nextJump !== null) load('jump', nextJump);
            else if (!panel.hidden && kind !== 'refresh') requestAnimationFrame(maybeLoadOlder);
        }
    }
    function closeHistory() {
        panel.hidden = true;
        closeFilterDialog();
        button.classList.remove('active');
        generation++;
        if (poller) clearInterval(poller);
        poller = null;
    }
    button.addEventListener('click', function() {
        if (!panel.hidden) { closeHistory(); return; }
        ['menu_button_captures', 'menu_button_multi', 'menu_button_settings', 'menu_button_players'].forEach(function(id) {
            const other = document.getElementById(id);
            if (other.classList.contains('active')) other.click();
        });
        panel.hidden = false;
        panel.scrollTop = 0;
        button.classList.add('active');
        archiveView = null;
        jumpId = 0;
        journalSummary = null;
        entries = [];
        hasMore = false;
        autoLoadBlocked = false;
        list.scrollTop = 0;
        generation++;
        load('initial');
        poller = setInterval(() => { load('refresh'); }, 5000);
    });
    ['menu_button_captures', 'menu_button_multi', 'menu_button_settings', 'menu_button_players', 'menu_button_info', 'start'].forEach(function(id) {
        document.getElementById(id).addEventListener('click', closeHistory);
    });
    function filtersChanged() {
        panel.scrollTop = 0;
        updateFilterIndicator();
        clearTimeout(searchTimer);
        searchTimer = null;
        generation++;
        entries = [];
        hasMore = false;
        autoLoadBlocked = false;
        list.scrollTop = 0;
        const invalidDates = fromDate.value && toDate.value && fromDate.value > toDate.value;
        filterStatus.textContent = invalidDates ? tr('history_filter_dates_invalid', 'La date de début doit précéder la date de fin.') : '';
        emptyState = invalidDates ? 'invalid' : 'empty';
        fromDate.setAttribute('aria-invalid', invalidDates ? 'true' : 'false');
        toDate.setAttribute('aria-invalid', invalidDates ? 'true' : 'false');
        render();
        if (!invalidDates) load('initial');
    }
    [mode, eventType, fromDate, toDate].forEach(control => control.addEventListener('change', filtersChanged));
    search.addEventListener('input', function() {
        updateFilterIndicator();
        clearTimeout(searchTimer);
        // Invalidate any in-flight request immediately; wait before sending the next search.
        generation++;
        searchTimer = setTimeout(() => { searchTimer = null; filtersChanged(); }, 300);
    });
    resetFilters.addEventListener('click', function() {
        mode.value = 'all'; eventType.value = 'all'; search.value = ''; fromDate.value = ''; toDate.value = '';
        filtersChanged();
    });
    archiveReturn.addEventListener('click', function() {
        archiveView = null;
        generation++; entries = []; hasMore = false; autoLoadBlocked = false;
        list.scrollTop = 0; render(); load('initial');
    });
    function dataScopeChanged() {
        scopeRevision++; generation++; storageRequest++;
        archiveView = null; entries = []; hasMore = false; autoLoadBlocked = false;
        storage = null;
        if (purge && archive) purge.disabled = archive.disabled = true;
        if (archiveList) archiveList.replaceChildren();
        list.scrollTop = 0; render();
        if (!panel.hidden) load('initial');
        if (dataSection && dataSection.getClientRects().length) refreshStorage();
    }
    window.addEventListener('tracker-data-scope-change', dataScopeChanged);
    window.addEventListener('tracker-character-selection', dataScopeChanged);
    document.addEventListener('ui-language-change', function() {
        translateFilters();
        if (fromDate.value && toDate.value && fromDate.value > toDate.value)
            filterStatus.textContent = tr('history_filter_dates_invalid', 'La date de début doit précéder la date de fin.');
        if (dataSection && dataSection.getClientRects().length) renderStorage();
        if (!panel.hidden) {
            render(true); renderStorage();
            if (!moreError.hidden) moreError.textContent = tr('history_error', 'Impossible de charger l’historique. Réessayez dans un instant.');
        }
    });
    list.addEventListener('scroll', maybeLoadOlder, {passive:true});
    more.addEventListener('click', () => { autoLoadBlocked = false; load('older'); });
})();
