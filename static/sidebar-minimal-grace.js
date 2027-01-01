(function () {
    'use strict';
    const sidebar = document.getElementById('profile_sidebar');
    const container = sidebar && sidebar.querySelector('.cadreInfo');
    const profile = container && container.querySelector('.profile-card');
    if (!sidebar || !container || !profile || sidebar.dataset.minimalGraceReady === 'true') return;
    sidebar.dataset.minimalGraceReady = 'true';

    const text = (key, french) => window.uiT ? window.uiT(key, french) : french;
    function translated(tag, key, french) {
        const node = document.createElement(tag);
        node.dataset.i18n = key;
        node.dataset.i18nFr = french;
        node.textContent = text(key, french);
        return node;
    }
    function unavailable() { return translated('strong', 'store_update_version_unavailable', 'Indisponible'); }
    const validCount = value => Number.isSafeInteger(value) && value >= 0;
    function infoRow(key, french, value) {
        const row = document.createElement('div');
        row.className = 'sidebar-drawer-info-row';
        row.append(translated('span', key, french), value || unavailable());
        return row;
    }
    function accordion(key, french, open) {
        const details = document.createElement('details');
        details.className = 'sidebar-drawer-accordion';
        details.open = !!open;
        const summary = document.createElement('summary');
        summary.appendChild(translated('span', key, french));
        const content = document.createElement('div');
        content.className = 'sidebar-drawer-accordion-content';
        details.append(summary, content);
        return {details:details, content:content};
    }
    // Remove a footer left by an older cached template or script.
    sidebar.querySelector('.sidebar-drawer-footer')?.remove();

    const profileHeader = profile.querySelector('.profile-card-header');

    const scoreboard = profile.querySelector('.sidebar-scoreboard');
    if (scoreboard) {
        // Move the existing mode row rather than duplicating it: the tracker
        // and the win-rate observer both use the same live #sidebar_mode.
        // Keeping it in the scoreboard also preserves onboarding visibility.
        const modeRow = document.getElementById('sidebar_mode')?.closest('.sidebar-summary-row');
        if (modeRow) {
            modeRow.classList.add('sidebar-drawer-mode');
            scoreboard.prepend(modeRow);
        }
        const metrics = scoreboard.querySelector('ul');
        if (metrics && !metrics.querySelector('.combats_count')) {
            const fightMetric = document.createElement('li');
            const fightCount = document.createElement('span'); fightCount.className = 'combats_count';
            fightCount.textContent = window.trackerSidebarFightCount == null ? '—' : String(window.trackerSidebarFightCount);
            fightMetric.append(translated('span', 'fights', 'Combats'), fightCount); metrics.appendChild(fightMetric);
        }
        const rate = document.createElement('div'); rate.className = 'sidebar-drawer-rate';
        const rateHeading = document.createElement('div'); rateHeading.className = 'sidebar-drawer-rate-heading';
        const rateLabel = translated('span', 'stats_win_rate', 'Taux de victoire');
        const rateValue = document.createElement('strong'); rateValue.textContent = '—';
        const track = document.createElement('div'); track.className = 'sidebar-drawer-rate-track'; track.setAttribute('role', 'progressbar');
        track.setAttribute('aria-valuemin', '0'); track.setAttribute('aria-valuemax', '100');
        rateValue.setAttribute('aria-hidden', 'true');
        rateHeading.append(track, rateValue);
        rate.append(rateHeading, rateLabel);
        scoreboard.insertBefore(rate, metrics);
        function value(name) {
            const raw = metrics?.querySelector('.' + name + '_count')?.textContent.trim();
            const number = raw ? Number(raw) : NaN;
            return validCount(number) ? number : null;
        }
        let lastRateKey;
        function updateRate() {
            const mode = window.detected_stats_mode || '';
            const wins = value('victory'), losses = value('defeat');
            const draws = mode === 'Invasion' || mode === 'Defense' ? 0 : value('egality');
            // The tracking poll rewrites the counters even between fights.
            const key = [mode, wins, losses, draws].join('|');
            if (lastRateKey === key) return;
            lastRateKey = key;
            if (scoreboard.dataset.sidebarMode !== mode) scoreboard.dataset.sidebarMode = mode;
            // The fight counter also includes encounters without a result.
            const total = [wins, losses, draws].includes(null) ? 0 : wins + losses + draws;
            track.setAttribute('aria-label', text('stats_win_rate', 'Taux de victoire'));
            if (!total) {
                rateValue.textContent = '—';
                track.removeAttribute('aria-valuenow');
                track.setAttribute('aria-valuetext', text('store_update_version_unavailable', 'Indisponible'));
                track.style.removeProperty('--win-end');
                track.style.removeProperty('--loss-end');
                return;
            }
            const ratio = window.TrackerStats ? window.TrackerStats.winRate([null, null, wins, losses, draws], mode)
                : Math.round(wins / total * 10000) / 100;
            const formatted = new Intl.NumberFormat(document.documentElement.lang || undefined, {maximumFractionDigits:2}).format(ratio) + ' %';
            rateValue.textContent = formatted;
            track.style.setProperty('--win-end', wins / total * 100 + '%');
            track.style.setProperty('--loss-end', (wins + losses) / total * 100 + '%');
            track.setAttribute('aria-valuenow', String(ratio));
            track.setAttribute('aria-valuetext', formatted);
        }
        // Watch only the inputs. The chart itself now lives inside the scoreboard.
        const observer = new MutationObserver(updateRate);
        if (metrics) observer.observe(metrics, {subtree:true, childList:true, characterData:true});
        if (modeRow) observer.observe(modeRow, {subtree:true, childList:true, characterData:true});
        document.addEventListener('ui-language-change', () => { lastRateKey = null; updateRate(); });
        updateRate();
    }

    const accordions = document.createElement('div'); accordions.className = 'sidebar-drawer-accordions';
    const character = accordion('profile_capture_title', 'Profil du personnage', true);
    const levelValue = document.createElement('strong');
    const classValue = unavailable();
    const weaponValue = unavailable();
    const classRow = infoRow('sidebar_character_class', 'Classe', classValue);
    const weaponRow = infoRow('sidebar_main_weapon', 'Arme principale', weaponValue);
    weaponRow.classList.add('sidebar-drawer-weapon');
    character.content.append(infoRow('leaderboard_level', 'Niveau', levelValue),
        classRow, weaponRow);
    const levelSource = profile.querySelector('.sidebar-profile-level');
    function updateProfile() {
        const value = levelSource?.querySelector('.sidebar-profile-level-value');
        const sourceText = (value || levelSource)?.textContent.trim() || '';
        // Cached older templates may contain the label and number together.
        const legacyNumber = !value && sourceText.match(/^[^\d]*(\d+)\s*$/);
        levelValue.textContent = (legacyNumber ? legacyNumber[1] : sourceText) || text('sidebar_level_missing', 'Niveau non renseigné');
    }
    if (profileHeader) new MutationObserver(updateProfile).observe(profileHeader, {subtree:true, childList:true, characterData:true});
    document.addEventListener('ui-language-change', updateProfile); updateProfile();
    const startingClasses = {vagabond:'Vagabond', warrior:'Guerrier', hero:'Héros', bandit:'Bandit',
        astrologer:'Astrologue', prophet:'Prophète', confessor:'Confesseur', samurai:'Samouraï',
        prisoner:'Prisonnier', wretch:'Indigent', idus_knight:'Chevalier d’Idus'};
    let selectedCharacter = window.trackerSelectedCharacter || null;
    function updateCharacterClass() {
        const label = classRow.querySelector('span');
        label.dataset.i18n = selectedCharacter ? 'character_select_class' : 'sidebar_character_class';
        label.dataset.i18nFr = selectedCharacter ? 'Classe de départ' : 'Classe';
        label.textContent = text(label.dataset.i18n, label.dataset.i18nFr);
        const key = selectedCharacter && selectedCharacter.starting_class;
        if (typeof key === 'string' && Object.prototype.hasOwnProperty.call(startingClasses, key)) {
            classValue.dataset.i18n = 'character_class_' + key;
            classValue.dataset.i18nFr = startingClasses[key];
        } else {
            classValue.dataset.i18n = 'store_update_version_unavailable';
            classValue.dataset.i18nFr = 'Indisponible';
        }
        classValue.textContent = text(classValue.dataset.i18n, classValue.dataset.i18nFr);
        const translations = selectedCharacter && selectedCharacter.main_weapon_labels;
        const language = typeof window.uiCurrentLanguage === 'function' ? window.uiCurrentLanguage() : 'fra';
        const weapon = translations && typeof translations === 'object'
            ? (translations[language] || translations.eng || selectedCharacter.main_weapon_label)
            : selectedCharacter && selectedCharacter.main_weapon_label;
        if (typeof weapon === 'string' && weapon.trim()) {
            delete weaponValue.dataset.i18n;
            delete weaponValue.dataset.i18nFr;
            weaponValue.textContent = weapon;
        } else {
            weaponValue.dataset.i18n = 'store_update_version_unavailable';
            weaponValue.dataset.i18nFr = 'Indisponible';
            weaponValue.textContent = text(weaponValue.dataset.i18n, weaponValue.dataset.i18nFr);
        }
    }
    window.addEventListener('tracker-character-selection', function (event) {
        selectedCharacter = event.detail && typeof event.detail === 'object' ? event.detail : null;
        updateCharacterClass();
    });
    document.addEventListener('ui-language-change', updateCharacterClass);
    updateCharacterClass();
    accordions.appendChild(character.details);

    const last = profile.querySelector('.sidebar-last');
    if (last) {
        const lastDetails = accordion('last_combat', 'Dernier combat', true);
        const lastHeading = last.querySelector('#sidebar_last_title');
        if (lastHeading) lastDetails.details.querySelector('summary').replaceChildren(lastHeading);
        const lastContent = last.querySelector('#sidebar_last_combat');
        if (lastContent) lastDetails.content.appendChild(lastContent);
        last.replaceChildren(lastDetails.details); accordions.appendChild(last);
    }
    const technical = accordion('sidebar_technical_details', 'Informations techniques', false);
    const summary = profile.querySelector('.sidebar-summary');
    if (summary) technical.content.appendChild(summary);
    const steamStatus = document.getElementById('steam_peer_status');
    const steamValue = unavailable();
    technical.content.appendChild(infoRow('steam_diag_stage_status', 'Statut Steam', steamValue));
    function updateSteamStatus() {
        const current = steamStatus && steamStatus.textContent.trim();
        if (current) {
            delete steamValue.dataset.i18n; delete steamValue.dataset.i18nFr; steamValue.textContent = current;
        } else {
            steamValue.dataset.i18n = 'store_update_version_unavailable'; steamValue.dataset.i18nFr = 'Indisponible'; steamValue.textContent = text('store_update_version_unavailable', 'Indisponible');
        }
    }
    if (steamStatus) new MutationObserver(updateSteamStatus).observe(steamStatus, {subtree:true, childList:true, characterData:true});
    document.addEventListener('ui-language-change', updateSteamStatus); updateSteamStatus();
    const pingValue = unavailable();
    technical.content.appendChild(infoRow('diagnostics_ping', 'Ping Steam moyen disponible', pingValue));
    const diagnostic = document.getElementById('diag_ping');
    const diagnosticContent = document.getElementById('diagnostics_content');
    const settingsMenu = document.getElementById('menu_button_settings');
    const diagnosticPanel = document.querySelector('.contente_settings[setting="6"]');
    function updatePing() {
        const valid = diagnostic && diagnosticContent && !diagnosticContent.hidden && settingsMenu && settingsMenu.classList.contains('active') && diagnosticPanel && !diagnosticPanel.classList.contains('hide');
        const measured = valid && diagnostic.textContent.trim();
        if (measured && measured !== '—') {
            delete pingValue.dataset.i18n; delete pingValue.dataset.i18nFr; pingValue.textContent = measured;
        } else {
            pingValue.dataset.i18n = 'store_update_version_unavailable'; pingValue.dataset.i18nFr = 'Indisponible'; pingValue.textContent = text('store_update_version_unavailable', 'Indisponible');
        }
    }
    [diagnostic, diagnosticContent, settingsMenu, diagnosticPanel].filter(Boolean).forEach(function (node) {
        new MutationObserver(updatePing).observe(node, {subtree:true, childList:true, characterData:true, attributes:true, attributeFilter:['class', 'hidden']});
    });
    document.addEventListener('ui-language-change', updatePing); updatePing();
    accordions.appendChild(technical.details);
    const dominance = accordion('sidebar_dominance', 'Relations de dominance', false);
    const dominatedValue = unavailable(), dominantValue = unavailable();
    const dominanceBar = document.createElement('div');
    dominanceBar.className = 'sidebar-dominance-bar';
    dominanceBar.setAttribute('aria-hidden', 'true');
    dominanceBar.hidden = true;
    dominance.content.append(dominanceBar, infoRow('sidebar_dominated_opponents', 'Adversaires dominés', dominatedValue),
        infoRow('sidebar_dominant_opponents', 'Adversaires dominants', dominantValue));
    accordions.appendChild(dominance.details);
    profile.after(accordions);

    // The profile sidebar always describes the selected character. A late
    // response must never overwrite a newer selection or fight.
    let dominanceSerial = 0, dominanceTimer = null;
    const dominanceVisible = () => dominance.details.open && document.body.classList.contains('profile-sidebar-open');
    function setDominanceValue(node, value) {
        if (validCount(value)) {
            delete node.dataset.i18n; delete node.dataset.i18nFr;
            node.textContent = String(value);
        } else {
            node.dataset.i18n = 'store_update_version_unavailable';
            node.dataset.i18nFr = 'Indisponible';
            node.textContent = text(node.dataset.i18n, node.dataset.i18nFr);
        }
    }
    function renderDominance(dominated, dominant) {
        setDominanceValue(dominatedValue, dominated);
        setDominanceValue(dominantValue, dominant);
        dominanceBar.hidden = !validCount(dominated) || !validCount(dominant) || dominated + dominant === 0;
        if (dominanceBar.hidden) dominanceBar.style.removeProperty('--dominated-share');
        else dominanceBar.style.setProperty('--dominated-share', dominated / (dominated + dominant) * 100 + '%');
    }
    function refreshDominance() {
        window.clearTimeout(dominanceTimer);
        const serial = ++dominanceSerial;
        if (!dominanceVisible()) return;
        fetch('/api/dominance?scope=current', {credentials:'same-origin', cache:'no-store'})
            .then(response => response.ok ? response.json() : Promise.reject(new Error('unavailable')))
            .then(data => {
                if (serial !== dominanceSerial) return;
                if (selectedCharacter && typeof selectedCharacter.id === 'string' &&
                    data && Object.prototype.hasOwnProperty.call(data, 'character_id') && data.character_id !== selectedCharacter.id) {
                    renderDominance(); return;
                }
                renderDominance(data?.dominated, data?.dominant);
            }).catch(() => { if (serial === dominanceSerial) renderDominance(); });
    }
    function scheduleDominance(reset) {
        ++dominanceSerial;
        window.clearTimeout(dominanceTimer);
        if (reset) renderDominance();
        if (dominanceVisible()) dominanceTimer = window.setTimeout(refreshDominance, 100);
    }
    dominance.details.addEventListener('toggle', () => scheduleDominance(false));
    let sidebarOpen = document.body.classList.contains('profile-sidebar-open');
    new MutationObserver(function () {
        const open = document.body.classList.contains('profile-sidebar-open');
        if (open !== sidebarOpen) { sidebarOpen = open; scheduleDominance(false); }
    }).observe(document.body, {attributes:true, attributeFilter:['class']});
    window.addEventListener('tracker-character-selection', () => scheduleDominance(true));
    document.addEventListener('ui-language-change', function () {
        [dominatedValue, dominantValue].forEach(node => {
            if (node.dataset.i18n) node.textContent = text(node.dataset.i18n, node.dataset.i18nFr);
        });
    });
    if (scoreboard) {
        const scoreSnapshot = () => ['victory', 'defeat', 'egality', 'combats']
            .map(name => scoreboard.querySelector('.' + name + '_count')?.textContent.trim() || '').join('|');
        let previousScore = scoreSnapshot();
        new MutationObserver(function () {
            const currentScore = scoreSnapshot();
            if (currentScore !== previousScore) { previousScore = currentScore; scheduleDominance(false); }
        }).observe(scoreboard, {subtree:true, childList:true, characterData:true});
    }
    // A Steam encounter may be recorded after the score changes. Observe the
    // existing tracking poll rather than issuing a second /interval request.
    if (typeof window.jQuery === 'function') {
        let lastSightingsRevision = null;
        window.jQuery(document).ajaxSuccess(function (event, xhr, settings) {
            if (settings.url !== '/interval' || !xhr.responseJSON || !Number.isInteger(xhr.responseJSON.sightings_revision)) return;
            const revision = xhr.responseJSON.sightings_revision;
            if (lastSightingsRevision !== null && revision !== lastSightingsRevision && dominanceVisible()) scheduleDominance(false);
            lastSightingsRevision = revision;
        });
    }

    // Guidance and tutorial cards can be inserted, removed, hidden or shown
    // asynchronously. Only mask the details; their original hidden/open
    // state continues to belong to onboarding and the other UI controllers.
    function visibleNotice(card) {
        for (let node = card; node && node !== container; node = node.parentElement) {
            if (node.hidden) return false;
            const style = getComputedStyle(node);
            if (style.display === 'none' || style.visibility === 'hidden') return false;
        }
        return true;
    }
    function updateNoticeVisibility() {
        const cards = container.querySelectorAll('.sidebar-guidance .carde_info, .onboarding-card');
        sidebar.classList.toggle('sidebar-has-notice', Array.from(cards).some(visibleNotice));
    }
    new MutationObserver(function (mutations) {
        if (mutations.some(function (mutation) {
            const target = mutation.target;
            return target === container || (target.nodeType === 1 &&
                (target.closest('.sidebar-guidance, .onboarding-card') ||
                 Array.from(mutation.addedNodes || []).some(node => node.nodeType === 1 &&
                    (node.matches('.sidebar-guidance, .onboarding-card') || node.querySelector('.sidebar-guidance, .onboarding-card')))));
        })) updateNoticeVisibility();
    }).observe(container, {subtree:true, childList:true, attributes:true, attributeFilter:['hidden', 'style', 'class']});
    // Opening the drawer changes inherited visibility without mutating any
    // card; recompute after that body class changes as well.
    new MutationObserver(updateNoticeVisibility).observe(document.body, {attributes:true, attributeFilter:['class']});
    updateNoticeVisibility();
    window.trackerSidebarStartup?.ready('layout');

})();
