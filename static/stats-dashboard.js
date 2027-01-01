/* The dashboard only reads the currently selected character's local data. */
(function () {
    'use strict';
    const panel = document.getElementById('stats_panel');
    const choice = document.getElementById('stats_mode_choice');
    const status = document.getElementById('stats_dashboard_status');
    if (!panel || !choice || !status || panel.dataset.dashboardReady === 'true') return;
    panel.dataset.dashboardReady = 'true';
    // Older cached templates may still contain this removed section.
    panel.querySelector('[aria-labelledby="stats_dashboard_activity_title"]')?.remove();
    panel.querySelector('.stats-dashboard-recent')?.remove();
    // Cached templates may still contain the removed list or its disclosure.
    const oldRivals = panel.querySelector('#stats_dashboard_rivals_section');
    if (oldRivals) (oldRivals.closest('.stats-dominance-rivals') || oldRivals).remove();
    panel.querySelector('.stats-kicker')?.remove();
    panel.querySelectorAll('.stats-overview-basis').forEach(note => note.remove());
    const node = id => document.getElementById('stats_dashboard_' + id);
    const tr = (key, fallback) => typeof window.uiT === 'function' ? window.uiT(key, fallback) : fallback;
    const unavailable = () => tr('store_update_version_unavailable', 'Indisponible');
    const nonnegative = value => typeof value === 'number' && Number.isFinite(value) && value >= 0;
    const integer = value => Number.isSafeInteger(value) && value >= 0;
    const number = value => integer(value) ? new Intl.NumberFormat(document.documentElement.lang || undefined).format(value) : '—';
    const labels = () => ({victory:tr('victories', 'Victoires'), defeat:tr('defeats', 'Défaites'), draw:tr('draw', 'Égalité'), unknown:tr('encounter_result_unknown', 'Résultat indéterminé')});
    let timer = null, serial = 0, cached = null, outcomeChart = null, timelineChart = null;
    let lastRevision = null, dominanceSignature = null;
    const avatarQueue = [];
    let activeAvatars = 0;

    function loadQueuedAvatars() {
        while (activeAvatars < 3 && avatarQueue.length) {
            const job = avatarQueue.shift();
            if (!job.image.isConnected || selectedId() !== job.owner) continue;
            activeAvatars++;
            const finish = failed => {
                job.image.onload = job.image.onerror = null;
                if (failed) job.image.src = '/static/steam-default-avatar.jpg';
                activeAvatars--;
                loadQueuedAvatars();
            };
            job.image.onload = () => finish(false);
            job.image.onerror = () => finish(true);
            job.image.src = '/players/steam-avatar/' + encodeURIComponent(job.id) +
                '?scope=current&character_id=' + encodeURIComponent(job.owner);
        }
    }
    const avatarObserver = 'IntersectionObserver' in window ? new IntersectionObserver(entries => {
        entries.forEach(entry => {
            if (!entry.isIntersecting) return;
            const image = entry.target;
            avatarObserver.unobserve(image);
            avatarQueue.push({image, id:image.dataset.steamId, owner:image.dataset.characterId});
        });
        loadQueuedAvatars();
    }, {root:panel, rootMargin:'100px'}) : null;

    function formatDate(value, withTime) {
        if (typeof value !== 'string') return '—';
        const parsed = new Date(value.length === 10 ? value + 'T12:00:00' : value);
        if (Number.isNaN(parsed.getTime())) return value;
        try {
            const options = withTime
                ? {year:'numeric', month:'short', day:'numeric', hour:'2-digit', minute:'2-digit'}
                : {year:'2-digit', month:'2-digit', day:'2-digit'};
            return new Intl.DateTimeFormat(document.documentElement.lang || undefined, options).format(parsed);
        } catch (_) { return value; }
    }

    function duration(value) {
        if (!nonnegative(value)) return unavailable();
        const seconds = Math.round(value), lang = document.documentElement.lang || 'en';
        const unit = (amount, name, fallback) => {
            try { return new Intl.NumberFormat(lang, {style:'unit', unit:name, unitDisplay:'short'}).format(amount); }
            catch (_) { return amount + ' ' + fallback; }
        };
        if (seconds < 60) return unit(seconds, 'second', 's');
        const minutes = Math.floor(seconds / 60);
        if (minutes < 60) return unit(minutes, 'minute', 'min') + (seconds % 60 ? ' ' + unit(seconds % 60, 'second', 's') : '');
        const hours = Math.floor(minutes / 60);
        return unit(hours, 'hour', 'h') + (minutes % 60 ? ' ' + unit(minutes % 60, 'minute', 'min') : '');
    }
    function setText(id, value) { const element = node(id); if (element) element.textContent = value; }
    function setupDurationRange() {
        // Older cached templates do not have these rows. Insert them before
        // the duration count while leaving their existing presentation intact.
        const countRow = node('duration_count')?.closest('.stat-detail-row');
        if (!countRow) return;
        [['min', 'stats_dashboard_duration_min', 'Durée minimale'],
         ['max', 'stats_dashboard_duration_max', 'Durée maximale']].forEach(([id, key, fallback]) => {
            if (node('duration_' + id)) return;
            const row = document.createElement('div'); row.className = 'stat-detail-row';
            const label = document.createElement('span'); label.dataset.i18n = key;
            label.dataset.i18nFr = fallback; label.textContent = tr(key, fallback);
            const value = document.createElement('strong'); value.id = 'stats_dashboard_duration_' + id;
            value.textContent = '—'; row.append(label, value); countRow.before(row);
        });
    }
    function setStatus(key, fallback) {
        status.hidden = !key;
        status.dataset.statusKey = key || '';
        status.dataset.statusFallback = fallback || '';
        status.textContent = key ? tr(key, fallback) : '';
    }
    function showRate(rate) {
        const value = panel.querySelector('.stats-overview .ratio_count');
        if (!value) return;
        const locale = document.documentElement.lang || undefined;
        value.textContent = rate === null ? '—' : new Intl.NumberFormat(locale, {maximumFractionDigits:2}).format(rate);
        // The cached template includes a literal percent sign even without a rate.
        if (value.parentElement.matches('.stat-card--rate strong')) {
            value.parentElement.replaceChildren(value, rate === null ? '' : ' %');
        }
    }
    function mode() {
        const current = window.selected_stats_mode;
        return ['Arena', 'Invasion', 'Defense'].includes(current) ? current :
            (['Arena', 'Invasion', 'Defense'].includes(choice.value) ? choice.value : 'Arena');
    }
    function period() {
        const active = panel.querySelector('.stats-graph .btn-chart button.active[mode]');
        const value = active ? active.getAttribute('mode') : (window.mode_chart || '30j');
        return ({'24h':'24h', '48h':'48h', '7j':'7d', '30j':'30d', 'all':'all'})[value] || '30d';
    }
    function selectedId() {
        const character = window.trackerSelectedCharacter;
        return character && typeof character.id === 'string' ? character.id : null;
    }
    function syncTabs() {
        const tabs = panel.querySelector('.stats-mode-tabs');
        if (tabs) tabs.hidden = false;
        panel.querySelectorAll('[data-stats-mode]').forEach(button => {
            const active = !window.statsModePending && !window.statsModeUnavailable && button.dataset.statsMode === choice.value;
            button.classList.toggle('active', active);
            button.setAttribute('aria-pressed', String(active));
        });
        panel.classList.add('stats-has-tabs');
    }
    function setupDetailHelp() {
        const section = panel.querySelector('.stats-details');
        if (!section) return;
        section.querySelectorAll('.arena-draw-row, .stat-detail-row:has(.egality_count)').forEach(row => row.remove());
        const heading = section.querySelector('h2');
        if (heading && !section.querySelector('.stats-detail-scope')) {
            const scope = document.createElement('p');
            scope.className = 'stats-chart-note stats-detail-scope';
            scope.dataset.i18n = 'stats_detail_scope';
            scope.dataset.i18nFr = 'Données cumulées du personnage pour ce mode, toutes périodes confondues.';
            scope.textContent = tr(scope.dataset.i18n, scope.dataset.i18nFr);
            heading.after(scope);
        }
        const help = [
            ['score_count', 'stats_detail_help_score', 'Score calculé sur les résultats cumulés du personnage et du mode : (3 × victoires − 2 × défaites + égalités + 0,5 × départs adverses − fermetures du jeu) / 30.'],
            ['serie_victory_count', 'stats_detail_help_win_streak', 'Nombre de victoires consécutives parmi les résultats reconnus. Les interruptions sans résultat ne mettent pas fin à la série.'],
            ['serie_defeat_count', 'stats_detail_help_loss_streak', 'Nombre de défaites consécutives parmi les résultats reconnus. Les interruptions sans résultat ne mettent pas fin à la série.'],
            ['noResult_count', 'stats_detail_help_no_result', 'Combats terminés sans victoire, défaite ou égalité reconnue et sans autre cause classée.'],
            ['abandons_count', 'stats_detail_help_unclassified', 'Combats auxquels aucune catégorie de résultat n’a encore été attribuée ; un combat en cours peut y figurer.'],
            ['fight_exit_count', 'stats_detail_help_opponent_left', 'Combats interrompus après la détection du départ du combattant adverse.'],
            ['connexionError_count', 'stats_detail_help_connection', 'Combats interrompus par un problème de connexion détecté.'],
            ['gameExit_count', 'stats_detail_help_game_closed', 'Combats interrompus lorsque la fermeture du jeu a été détectée.']
        ];
        help.forEach(([field, key, fallback]) => {
            const value = section.querySelector('.' + field);
            const row = value && value.closest('.stat-detail-row');
            const label = row && row.querySelector(':scope > span[data-i18n]');
            if (!label || row.querySelector('.stats-detail-info')) return;
            const group = document.createElement('span'); group.className = 'stats-detail-label';
            label.before(group); group.appendChild(label);
            const labelId = 'stats_detail_label_' + field;
            label.id = labelId;
            const wrapper = document.createElement('span'); wrapper.className = 'settings-info stats-detail-info';
            const trigger = document.createElement('button');
            trigger.type = 'button'; trigger.className = 'settings-info-trigger'; trigger.textContent = 'i';
            trigger.setAttribute('aria-labelledby', labelId);
            const tooltip = document.createElement('span');
            tooltip.className = 'settings-info-tooltip'; tooltip.id = 'stats_detail_tooltip_' + field;
            tooltip.setAttribute('role', 'tooltip'); tooltip.dataset.i18n = key; tooltip.dataset.i18nFr = fallback;
            tooltip.textContent = tr(key, fallback); trigger.setAttribute('aria-describedby', tooltip.id);
            wrapper.append(trigger, tooltip); group.prepend(wrapper);
            const place = () => {
                const icon = trigger.getBoundingClientRect(), box = tooltip.getBoundingClientRect();
                const margin = 8, zoom = parseFloat(getComputedStyle(document.documentElement).zoom) || 1;
                const left = Math.max(margin, Math.min(icon.left, window.innerWidth - box.width - margin));
                let top = icon.top - box.height - margin;
                if (top < margin) top = icon.bottom + margin;
                top = Math.max(margin, Math.min(top, window.innerHeight - box.height - margin));
                tooltip.style.left = (left / zoom) + 'px'; tooltip.style.top = (top / zoom) + 'px';
            };
            wrapper.placeTooltip = place;
            wrapper.addEventListener('mouseenter', place);
            trigger.addEventListener('focus', place);
        });
    }
    const repositionDetailHelp = () => panel.querySelectorAll('.stats-detail-info:is(:hover, :focus-within)').forEach(info => info.placeTooltip?.());
    document.addEventListener('scroll', repositionDetailHelp, {capture:true, passive:true});
    window.addEventListener('resize', repositionDetailHelp, {passive:true});
    function setupDrawOverview() {
        const overview = panel.querySelector('.stats-overview');
        if (!overview) return;
        // The overview wraps to fit the pane and no longer needs a scroll stop.
        overview.removeAttribute('tabindex');
        overview.setAttribute('role', 'group');
        overview.dataset.i18nAria = 'stats_title';
        overview.dataset.i18nAriaFr = 'Statistiques';
        overview.setAttribute('aria-label', tr('stats_title', 'Statistiques'));
        const capturedLabel = overview.querySelector('.combats_count')?.previousElementSibling;
        if (capturedLabel) {
            capturedLabel.dataset.i18n = 'stats_overview_recorded';
            capturedLabel.dataset.i18nFr = 'Combats capturés';
            capturedLabel.textContent = tr('stats_overview_recorded', 'Combats capturés');
        }
        let card = overview.querySelector('.arena-draw-overview');
        if (!card) {
            card = document.createElement('div'); card.className = 'stat-card arena-draw-overview';
            const label = document.createElement('span'); label.dataset.i18n = 'draw'; label.dataset.i18nFr = 'Égalité';
            label.textContent = tr('draw', 'Égalité');
            const value = document.createElement('strong'); value.className = 'egality_count';
            value.textContent = '—';
            card.append(label, value);
            const losses = overview.querySelector('.stat-card--losses');
            if (losses) losses.after(card); else overview.appendChild(card);
        }
        card.hidden = mode() !== 'Arena';
    }
    // Reuse the translated totals in both current and cached templates.
    // Only the ring includes captures whose result is unknown.
    function setupOverview() {
        const overview = panel.querySelector('.stats-overview');
        const total = overview?.querySelector('.combats_count')?.closest('.stat-card');
        const ring = node('outcomes_chart')?.closest('.stats-dashboard-chart');
        const breakdown = node('outcomes_text');
        if (!total || !breakdown) return;
        const oldPanel = breakdown.closest('.stats-dashboard-card');
        total.classList.add('stat-card--total');
        if (ring) total.prepend(ring);
        overview.prepend(total);
        overview.append(breakdown);
        const unknown = document.createElement('div');
        unknown.className = 'stat-card stat-card--unknown';
        unknown.hidden = true;
        const label = document.createElement('span');
        label.dataset.i18n = 'encounter_result_unknown';
        label.dataset.i18nFr = 'Résultat indéterminé';
        label.textContent = tr(label.dataset.i18n, label.dataset.i18nFr);
        unknown.append(label, document.createElement('strong'));
        const cards = [overview.querySelector('.victory_count')?.closest('.stat-card'),
            overview.querySelector('.defeat_count')?.closest('.stat-card'),
            overview.querySelector('.arena-draw-overview'), unknown];
        breakdown.replaceChildren(...cards.filter(Boolean));
        oldPanel?.remove();
    }

    function setupChartViews() {
        const graph = panel.querySelector('.stats-graph');
        const timeline = panel.querySelector('.stats-dashboard-timeline');
        const durationCard = node('duration_title')?.closest('.stats-dashboard-card');
        const details = panel.querySelector('.stats-details');
        if (!graph || !timeline || !durationCard || !details) return;

        // Keep the period-specific views together, before the lifetime totals.
        durationCard.before(details);
        graph.after(durationCard);
        const plots = document.createElement('div');
        plots.className = 'stats-plots';
        const controls = document.createElement('div');
        controls.className = 'stats-chart-views';
        graph.before(plots);
        plots.append(controls, graph, timeline);
        const views = [graph, timeline];
        views.forEach((view, index) => {
            const heading = view.querySelector('h2');
            const button = document.createElement('button');
            button.type = 'button';
            button.dataset.i18n = heading.dataset.i18n;
            button.dataset.i18nFr = heading.dataset.i18nFr || heading.textContent;
            button.textContent = heading.textContent;
            view.id = index ? 'stats_daily' : 'stats_trends';
            button.setAttribute('aria-controls', view.id);
            button.setAttribute('aria-pressed', String(index === 0));
            view.hidden = index !== 0;
            button.addEventListener('click', () => {
                views.forEach((section, i) => {
                    section.hidden = i !== index;
                    controls.children[i].setAttribute('aria-pressed', String(i === index));
                });
            });
            controls.append(button);
        });
    }
    function setupGlobalPeriods() {
        const tabs = panel.querySelector('.stats-mode-tabs');
        const legacy = panel.querySelector('.stats-graph .btn-chart');
        if (!tabs || !legacy) return;
        const sources = Array.from(legacy.querySelectorAll('button[mode]'));
        if (!sources.length) return;
        const bar = document.createElement('div'); bar.className = 'stats-global-period';
        const heading = document.createElement('span'); heading.className = 'stats-period-label';
        heading.dataset.i18n = 'stats_dashboard_period'; heading.dataset.i18nFr = 'Période des captures';
        const buttons = document.createElement('div'); buttons.className = 'stats-period-buttons';
        buttons.setAttribute('role', 'group');
        const sync = () => {
            heading.textContent = tr(heading.dataset.i18n, heading.dataset.i18nFr);
            buttons.setAttribute('aria-label', heading.textContent);
            sources.forEach((source, index) => {
                const button = buttons.children[index];
                button.textContent = source.textContent;
                button.setAttribute('aria-pressed', String(source.classList.contains('active')));
            });
        };
        sources.forEach(source => {
            const button = document.createElement('button'); button.type = 'button';
            button.dataset.statsPeriod = source.getAttribute('mode');
            button.addEventListener('click', () => source.click());
            buttons.appendChild(button);
        });
        bar.append(heading, buttons); tabs.after(bar);
        panel.classList.add('stats-has-global-period');
        new MutationObserver(sync).observe(legacy, {subtree:true, attributes:true, childList:true, characterData:true, attributeFilter:['class']});
        document.addEventListener('ui-language-change', sync);
        sync();
    }
    function clearCharts() {
        if (outcomeChart) outcomeChart.destroy();
        if (timelineChart) timelineChart.destroy();
        outcomeChart = timelineChart = null;
    }
    function clearData() {
        clearCharts(); cached = null;
        panel.querySelectorAll('.stats-overview .victory_count, .stats-overview .defeat_count, .stats-overview .egality_count, .stats-overview .combats_count').forEach(element => { element.textContent = '—'; });
        showRate(null);
        dominanceSignature = null;
        avatarQueue.length = 0;
        ['sample','duration_mean','duration_median','duration_min','duration_max','duration_count','dominated','dominant'].forEach(id => setText(id, '—'));
        node('timeline_text')?.replaceChildren();
        const unknown = panel.querySelector('.stat-card--unknown');
        if (unknown) {
            unknown.hidden = true;
            unknown.querySelector('strong').textContent = '—';
        }
        const dominance = node('dominance');
        if (dominance) dominance.hidden = true;
        panel.querySelectorAll('.stats-dominance-players').forEach(list => {
            if (avatarObserver) list.querySelectorAll('img').forEach(image => avatarObserver.unobserve(image));
            const body = list.querySelector('tbody');
            if (body) body.replaceChildren();
            list.hidden = true;
        });
        panel.querySelectorAll('.stats-dominance-empty').forEach(message => {
            message.textContent = unavailable(); message.hidden = false;
        });
    }
    function validResponse(data, wantedMode, wantedPeriod, wantedCharacter) {
        return data && typeof data === 'object' && data.mode === wantedMode && data.period === wantedPeriod &&
            data.character_id === wantedCharacter && Array.isArray(data.timeline) &&
            data.outcomes && typeof data.outcomes === 'object' && data.duration && typeof data.duration === 'object';
    }
    function tableCell(row, textValue, header) {
        const cell = document.createElement(header ? 'th' : 'td');
        if (header) cell.scope = 'col';
        cell.textContent = textValue; row.appendChild(cell);
    }
    function renderGraphs(data) {
        clearCharts();
        const names = labels(), keys = ['victory', 'defeat'];
        if (data.mode === 'Arena') keys.push('draw');
        const colors = window.statsChartColors;
        const outcomes = data.outcomes || {};
        const unknown = panel.querySelector('.stat-card--unknown');
        if (integer(outcomes.unknown) && outcomes.unknown > 0) keys.push('unknown');
        if (unknown) {
            unknown.hidden = !keys.includes('unknown');
            unknown.querySelector('strong').textContent = number(outcomes.unknown);
        }
        const timeline = data.timeline.filter(item => item && typeof item.date === 'string');
        const tableHost = node('timeline_text');
        if (tableHost) {
            tableHost.replaceChildren();
            if (!timeline.length) tableHost.textContent = tr('stats_chart_empty', 'Aucune capture de résultat sur cette période.');
            else {
                const details = document.createElement('details'), summary = document.createElement('summary');
                summary.textContent = tr('stats_details', 'Détails des combats');
                details.appendChild(summary);
                const table = document.createElement('table'), head = document.createElement('thead'), header = document.createElement('tr');
                tableCell(header, tr('date', 'Date'), true);
                keys.forEach(key => tableCell(header, names[key], true)); head.appendChild(header); table.appendChild(head);
                const body = document.createElement('tbody');
                timeline.forEach(item => {
                    const row = document.createElement('tr'); tableCell(row, formatDate(item.date, false));
                    keys.forEach(key => tableCell(row, number(item[key]))); body.appendChild(row);
                });
                table.appendChild(body); details.appendChild(table); tableHost.appendChild(details);
            }
        }
        const outcomesCanvas = node('outcomes_chart'), timelineCanvas = node('timeline_chart');
        const canChart = typeof window.Chart === 'function';
        const outcomeHasData = keys.some(key => integer(outcomes[key]) && outcomes[key] > 0);
        if (outcomesCanvas?.parentElement?.classList.contains('stats-dashboard-chart')) outcomesCanvas.parentElement.hidden = !canChart || !outcomeHasData;
        if (timelineCanvas?.parentElement?.classList.contains('stats-dashboard-chart')) timelineCanvas.parentElement.hidden = !canChart || !timeline.length;
        if (!canChart) return;
        if (outcomesCanvas && outcomeHasData) {
            outcomeChart = new window.Chart(outcomesCanvas, {type:'doughnut', data:{labels:keys.map(key => names[key]),
                datasets:[{data:keys.map(key => integer(outcomes[key]) ? outcomes[key] : 0), backgroundColor:keys.map(key => colors?.[key]), borderColor:'#12110e', borderWidth:2}]},
                options:{responsive:true, maintainAspectRatio:false, animation:false, cutout:'87%', plugins:{legend:{display:false}}}});
        }
        if (timelineCanvas && timeline.length) {
            timelineChart = new window.Chart(timelineCanvas, {type:'bar', data:{labels:timeline.map(item => formatDate(item.date, false)),
                datasets:keys.map(key => ({label:names[key], data:timeline.map(item => integer(item[key]) ? item[key] : 0),
                    backgroundColor:colors?.[key], maxBarThickness:40}))},
                options:window.statsChartOptions?.(true)});
        }
    }
    function setupDominance() {
        const section = node('dominance');
        if (!section || section.querySelector('.stats-dominance-columns')) return;
        const columns = document.createElement('div'); columns.className = 'stats-dominance-columns';
        const groups = [
            ['dominated', 'sidebar_dominated_opponents', 'Adversaires dominés'],
            ['dominant', 'sidebar_dominant_opponents', 'Adversaires dominants']
        ];
        groups.forEach(([key, label, fallback]) => {
            const existing = node(key);
            const oldRow = existing && existing.closest('.stat-detail-row');
            const group = document.createElement('section');
            group.className = 'stats-dominance-group stats-dominance-group--' + key;
            const header = document.createElement('div'); header.className = 'stats-dominance-group-heading';
            const title = document.createElement('h3'); title.dataset.i18n = label;
            title.dataset.i18nFr = fallback; title.textContent = tr(label, fallback);
            const count = existing || document.createElement('strong');
            count.id = 'stats_dashboard_' + key;
            if (!existing) count.textContent = '—';
            header.append(title, count);
            const list = document.createElement('div'); list.className = 'stats-dominance-players';
            list.id = 'stats_dashboard_' + key + '_players';
            list.setAttribute('role', 'region'); list.setAttribute('aria-label', tr(label, fallback));
            list.tabIndex = 0; list.hidden = true;
            const table = document.createElement('table'); table.className = 'stats-dominance-table';
            const head = table.createTHead(), headingRow = head.insertRow();
            [['stats_dominance_steam_player', 'Joueur Steam'], ['victories', 'Victoires'],
             ['defeats', 'Défaites'], ['draw', 'Égalités']].forEach(([column, text]) => {
                const th = document.createElement('th'); th.scope = 'col';
                th.dataset.i18n = column; th.dataset.i18nFr = text; th.textContent = tr(column, text);
                headingRow.appendChild(th);
            });
            table.createTBody(); list.appendChild(table);
            const empty = document.createElement('p'); empty.className = 'stats-dominance-empty';
            empty.id = 'stats_dashboard_' + key + '_empty'; empty.textContent = unavailable();
            group.append(header, list, empty); columns.appendChild(group);
            if (oldRow) oldRow.remove();
        });
        const note = section.querySelector('.stats-chart-note');
        if (note) note.after(columns); else section.appendChild(columns);
    }
    function renderDominance(data) {
        const signature = JSON.stringify([data.character_id, data.mode, data.dominance_players, document.documentElement.lang]);
        if (signature === dominanceSignature) return;
        dominanceSignature = signature;
        avatarQueue.length = 0;
        const groups = data.dominance_players;
        ['dominated', 'dominant'].forEach(key => {
            const list = node(key + '_players'), empty = node(key + '_empty');
            if (!list || !empty) return;
            if (avatarObserver) list.querySelectorAll('img').forEach(image => avatarObserver.unobserve(image));
            const body = list.querySelector('tbody');
            if (!body) return;
            body.replaceChildren();
            const headingKey = key === 'dominated' ? 'sidebar_dominated_opponents' : 'sidebar_dominant_opponents';
            const headingFr = key === 'dominated' ? 'Adversaires dominés' : 'Adversaires dominants';
            const groupHeading = list.parentElement.querySelector('h3');
            if (groupHeading) groupHeading.textContent = tr(headingKey, headingFr);
            list.setAttribute('aria-label', tr(headingKey, headingFr));
            list.querySelectorAll('th[data-i18n]').forEach(th => { th.textContent = tr(th.dataset.i18n, th.dataset.i18nFr); });
            if (!groups || !Array.isArray(groups[key])) {
                list.hidden = true; empty.textContent = unavailable(); empty.hidden = false; return;
            }
            const players = groups[key].filter(player => player && typeof player.name === 'string' &&
                typeof player.steam_id === 'string' && /^[0-9]{17}$/.test(player.steam_id) &&
                integer(player.wins) && integer(player.losses) && integer(player.draws));
            list.hidden = players.length === 0;
            empty.hidden = players.length > 0;
            empty.textContent = tr('online_empty', 'Aucun joueur pour le moment.');
            players.forEach(player => {
                const row = body.insertRow(); row.className = 'stats-dominance-player';
                const playerCell = row.insertCell(); playerCell.className = 'stats-dominance-player-cell';
                const avatar = document.createElement('img'); avatar.className = 'stats-dominance-avatar';
                avatar.alt = ''; avatar.loading = 'lazy'; avatar.src = '/static/steam-default-avatar.jpg'; avatar.dataset.steamId = player.steam_id;
                avatar.dataset.characterId = data.character_id;
                const name = document.createElement('button'); name.type = 'button'; name.className = 'stats-dominance-player-name';
                name.textContent = player.name.trim() || player.steam_id;
                name.addEventListener('click', () => {
                    if (typeof window.openDominancePlayer === 'function') window.openDominancePlayer(player.name, player.steam_id);
                });
                const identity = document.createElement('div'); identity.className = 'stats-dominance-identity';
                identity.append(avatar, name); playerCell.appendChild(identity);
                [['wins','is-win'], ['losses','is-loss'], ['draws','is-draw']].forEach(([field, style]) => {
                    const cell = row.insertCell(); cell.className = style; cell.textContent = number(player[field]);
                });
                if (avatarObserver) avatarObserver.observe(avatar);
                else avatarQueue.push({image:avatar, id:player.steam_id, owner:data.character_id});
            });
        });
        if (!avatarObserver) loadQueuedAvatars();
    }
    function render(data) {
        const drawCard = panel.querySelector('.arena-draw-overview');
        if (drawCard) drawCard.hidden = data.mode !== 'Arena';
        const overview = panel.querySelector('.stats-overview');
        if (overview) {
            const results = data.outcomes;
            const update = (selector, value) => { const element = overview.querySelector(selector); if (element) element.textContent = value; };
            update('.victory_count', number(results.victory));
            update('.defeat_count', number(results.defeat));
            update('.egality_count', number(results.draw));
            const count = number(data.sample_count);
            update('.combats_count', count);
            overview.querySelector('.combats_count')?.classList.toggle('is-long', count.length > 5);
            const valid = integer(results.victory) && integer(results.defeat) && (data.mode !== 'Arena' || integer(results.draw));
            const total = valid ? results.victory + results.defeat + (data.mode === 'Arena' ? results.draw : 0) : 0;
            const rate = total ? Math.round((results.victory / total * 100 + Number.EPSILON) * 100) / 100 : null;
            showRate(rate);
        }
        setText('sample', number(data.sample_count));
        const durationHeading = node('duration_title');
        if (durationHeading) {
            const card = durationHeading.closest('.stats-dashboard-card');
            if (card) card.hidden = data.sample_count === 0;
            let description = node('duration_mode');
            if (!description) {
                description = document.createElement('p'); description.id = 'stats_dashboard_duration_mode';
                description.className = 'stats-chart-note'; durationHeading.after(description);
            }
            const durationLabels = {Arena:['duration_arena', 'Durée de votre duel'], Invasion:['duration_invasion', 'Durée de l’invasion'], Defense:['duration_defense', 'Durée de présence de l’envahisseur']};
            const label = durationLabels[data.mode]; description.textContent = label ? tr(label[0], label[1]) : '';
        }
        setText('duration_mean', duration(data.duration.mean_seconds));
        setText('duration_median', duration(data.duration.median_seconds));
        setText('duration_min', duration(data.duration.min_seconds));
        setText('duration_max', duration(data.duration.max_seconds));
        setText('duration_count', number(data.duration.count));
        const dominance = node('dominance'); if (dominance) dominance.hidden = data.mode !== 'Arena';
        setText('dominated', data.dominance ? number(data.dominance.dominated) : '—');
        setText('dominant', data.dominance ? number(data.dominance.dominant) : '—');
        renderDominance(data);
        renderGraphs(data);
    }
    async function load() {
        window.clearTimeout(timer);
        const ticket = ++serial;
        if (panel.hidden || window.statsModePending || window.statsModeUnavailable) return;
        const wantedMode = mode(), wantedPeriod = period(), wantedCharacter = selectedId();
        if (!wantedCharacter) { clearData(); setStatus('store_update_version_unavailable', 'Indisponible'); return; }
        const options = {credentials:'same-origin', cache:'no-store'};
        try {
            const response = await fetch('/api/statistics/dashboard?mode=' + encodeURIComponent(wantedMode) + '&period=' + encodeURIComponent(wantedPeriod), options);
            if (!response.ok) throw new Error('unavailable');
            const data = await response.json();
            if (ticket !== serial || panel.hidden || selectedId() !== wantedCharacter || mode() !== wantedMode || period() !== wantedPeriod) return;
            if (!validResponse(data, wantedMode, wantedPeriod, wantedCharacter)) throw new Error('unexpected');
            cached = data; setStatus('', ''); render(data);
        } catch (_) {
            if (ticket !== serial || panel.hidden || selectedId() !== wantedCharacter || mode() !== wantedMode || period() !== wantedPeriod) return;
            clearData(); setStatus('stats_unavailable', 'Statistiques indisponibles.');
        }
    }
    function schedule(reset) {
        ++serial; window.clearTimeout(timer);
        if (reset) clearData();
        if (!panel.hidden) timer = window.setTimeout(load, 120);
    }
    panel.addEventListener('click', event => {
        const tab = event.target.closest('[data-stats-mode]');
        if (tab && panel.contains(tab) && ['Arena','Invasion','Defense'].includes(tab.dataset.statsMode)) {
            choice.value = tab.dataset.statsMode;
            choice.dispatchEvent(new Event('change', {bubbles:true})); syncTabs(); schedule(true); return;
        }
        const button = event.target.closest('.stats-graph .btn-chart button[mode]');
        if (button && panel.contains(button)) schedule(true);
    });
    choice.addEventListener('change', () => { syncTabs(); setupDrawOverview(); schedule(true); });
    window.addEventListener('tracker-stats-updated', () => schedule(false));
    window.addEventListener('tracker-character-selection', () => { syncTabs(); schedule(true); });
    window.addEventListener('tracker-stats-identity-invalid', () => {
        ++serial; window.clearTimeout(timer);
        clearData();
        syncTabs();
        setStatus('stats_unavailable', 'Statistiques indisponibles.');
    });
    window.addEventListener('tracker-stats-mode-unavailable', () => {
        ++serial; window.clearTimeout(timer);
        clearData();
        setStatus('stats_unavailable', 'Statistiques indisponibles.');
    });
    document.addEventListener('ui-language-change', () => {
        const overview = panel.querySelector('.stats-overview');
        if (overview) overview.setAttribute('aria-label', tr('stats_title', 'Statistiques'));
        setupDrawOverview();
        panel.querySelectorAll('.stats-detail-scope, .stats-detail-info .settings-info-tooltip').forEach(element => { element.textContent = tr(element.dataset.i18n, element.dataset.i18nFr); });
        repositionDetailHelp();
        const drawLabel = panel.querySelector('.arena-draw-overview span[data-i18n="draw"]');
        if (drawLabel) drawLabel.textContent = tr('draw', 'Égalité');
        if (cached) render(cached);
        if (status.dataset.statusKey) setStatus(status.dataset.statusKey, status.dataset.statusFallback);
    });
    new MutationObserver(() => { if (panel.hidden) { ++serial; window.clearTimeout(timer); } else { syncTabs(); schedule(false); } })
        .observe(panel, {attributes:true, attributeFilter:['hidden']});
    if (typeof window.jQuery === 'function') window.jQuery(document).ajaxSuccess(function (_, xhr, settings) {
        if (settings.url !== '/interval' || !xhr.responseJSON || !Number.isInteger(xhr.responseJSON.sightings_revision)) return;
        const revision = xhr.responseJSON.sightings_revision;
        if (lastRevision !== null && revision !== lastRevision && !panel.hidden) schedule(false);
        lastRevision = revision;
    });
    setupDominance();
    setupGlobalPeriods();
    setupDetailHelp();
    setupDrawOverview();
    setupDurationRange();
    setupOverview();
    setupChartViews();
    clearData();
    syncTabs();
    if (!panel.hidden) schedule(false);
})();
