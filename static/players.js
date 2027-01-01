(function () {
    const panel = document.getElementById('players_panel');
    const menuButton = document.getElementById('menu_button_players');
    const search = document.getElementById('players_search');
    const sort = document.getElementById('players_sort');
    const list = document.getElementById('players_list');
    const activeScope = () => window.trackerDataScope && window.trackerDataScope.get() === 'unassigned' ? 'unassigned' : 'current';
    const scopedUrl = url => url + (url.includes('?') ? '&' : '?') + 'scope=' + encodeURIComponent(activeScope());
    const readOnly = () => activeScope() === 'unassigned';
    let scopeGeneration = 0;
    let selectedCharacter = window.trackerSelectedCharacter && window.trackerSelectedCharacter.id || null;
    document.addEventListener('pointerdown', event => {
        list.querySelectorAll('.player-category-multiselect[open]').forEach(menu => {
            if (!menu.contains(event.target)) menu.open = false;
        });
    });
    let players = [];
    let activeFilter = 'all';
    let countryCode = '';
    let knownCountries = [];
    let lastRequest = 0;
    let lastRevision = null;
    let unnamedCaptures = 0;
    let requestedPlayer = null;
    let snapshot = null;
    let nextOffset = 0;
    let hasMore = false;
    let loading = false;
    let totalPlayers = 0;
    let filteredCount = 0;
    let directoryStats = null;
    let hasSummoning = false;
    let hasSteam = false;
    let searchTimer = null;
    let refreshTimer = null;
    let snapshotTarget = null;
    let restoreState = null;
    let legacyPlayers = null;
    const cardCategoryVersions = new WeakMap();
    let categories = [];
    let categoryColoursSupported = false;
    let multipleCategoriesSupported = false;
    let categoryCounts = null;
    let categoryFilter = '';
    let trackerUserPending = false;
    let trackerUserComplete = false;
    let trackerUserAvailable = false;
    let trackerUserRevision = null;
    let trackerUserTimer = null;
    let trackerUserPollFailures = 0;
    let trackerUserIdlePolls = 0;
    let trackerUserPollSuspended = false;
    let trackerUserObservedRevision = null;
    let trackerUserDeferred = false;
    const categoryTools = document.createElement('div');
    categoryTools.className = 'player-category-tools';
    categoryTools.innerHTML = '<div class="player-category-bar"><button type="button" class="player-category-toggle"></button><div class="player-category-tags"></div></div><form class="player-category-form" hidden><label><span></span><input type="text" maxlength="50" required></label><label class="player-category-colour"><span></span><input type="color" value="#c9a96b"></label><button type="submit"></button><button type="button" class="player-category-cancel"></button></form><p class="player-category-status" role="status"></p>';
    panel.querySelector('.players-controls').after(categoryTools);
    const categoryButton = categoryTools.querySelector('.player-category-toggle');
    const categoryForm = categoryTools.querySelector('form');
    const categoryInput = categoryForm.querySelector('input[type=text]');
    const categoryColour = categoryForm.querySelector('input[type=color]');
    const categoryStatus = categoryTools.querySelector('.player-category-status');
    const categoryTags = categoryTools.querySelector('.player-category-tags');
    const categorySelectLabel = document.createElement('label');
    categorySelectLabel.className = 'players-category-filter';
    const categorySelectText = document.createElement('span');
    const categorySelect = document.createElement('select');
    categorySelectLabel.append(categorySelectText, categorySelect);
    const favouritesFilter = document.createElement('button');
    favouritesFilter.type = 'button';
    favouritesFilter.className = 'players-filter';
    favouritesFilter.dataset.filter = 'favourite';
    favouritesFilter.setAttribute('aria-pressed', 'false');
    const filterOptions = panel.querySelector('.players-filters');
    filterOptions.appendChild(favouritesFilter);

    // Build the panel here so a cached older HTML template can use it after a
    // refresh, without restarting the tracker or duplicating the filter state.
    const filterButton = document.createElement('button');
    filterButton.type = 'button';
    filterButton.className = 'players-filter-toggle';
    filterButton.setAttribute('aria-haspopup', 'dialog');
    filterButton.setAttribute('aria-expanded', 'false');
    filterButton.setAttribute('aria-controls', 'players-filter-dialog');
    filterButton.innerHTML = '<svg aria-hidden="true" viewBox="0 0 24 24"><path d="M3 5h18l-7 8v5l-4 2v-7z"/></svg><span class="players-filter-toggle-label"></span><span class="players-filter-count" hidden></span>';
    panel.querySelector('.players-controls').appendChild(filterButton);
    const filterDialog = document.createElement('dialog');
    filterDialog.id = 'players-filter-dialog';
    filterDialog.className = 'players-filter-dialog';
    filterDialog.setAttribute('aria-labelledby', 'players-filter-title');
    filterDialog.innerHTML = '<div class="players-filter-dialog-header"><h2 id="players-filter-title"></h2><button type="button" class="players-filter-dialog-close">×</button></div><p class="players-filter-dialog-hint"></p><div class="players-filter-dialog-content"></div>';
    const filterDialogContent = filterDialog.querySelector('.players-filter-dialog-content');
    const resetFilters = document.createElement('button');
    resetFilters.type = 'button';
    resetFilters.className = 'players-filter-reset';
    filterDialogContent.append(search.closest('.players-search'), sort.closest('.players-sort'), filterOptions, categorySelectLabel, resetFilters);
    panel.appendChild(filterDialog);
    function updateFilterIndicator() {
        const count = Number(activeFilter !== 'all') + Number(Boolean(categoryFilter)) + Number(Boolean(countryCode)) + Number(Boolean(search.value.trim()));
        const badge = filterButton.querySelector('.players-filter-count');
        badge.textContent = count ? String(count) : '';
        badge.hidden = !count;
        filterButton.classList.toggle('has-active-filters', Boolean(count));
    }
    function closeFilterDialog() {
        if (filterDialog.open) filterDialog.close();
    }
    filterButton.addEventListener('click', () => {
        if (filterDialog.open) return;
        filterDialog.showModal();
        filterButton.setAttribute('aria-expanded', 'true');
        filterDialog.querySelector('.players-filter-dialog-close').focus();
    });
    filterDialog.querySelector('.players-filter-dialog-close').addEventListener('click', closeFilterDialog);
    filterDialog.addEventListener('close', () => {
        filterButton.setAttribute('aria-expanded', 'false');
        if (!panel.hidden) filterButton.focus({preventScroll:true});
        applyDeferredTrackerUserUpdate();
    });
    filterDialog.addEventListener('click', event => {
        if (event.target !== filterDialog) return;
        const bounds = filterDialog.getBoundingClientRect();
        if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) closeFilterDialog();
    });
    const scrollArea = document.createElement('div');
    scrollArea.className = 'players-list-scroll';
    scrollArea.tabIndex = 0;
    list.parentNode.insertBefore(scrollArea, list);
    scrollArea.appendChild(list);
    // Also upgrade a template cached by the running server after a refresh.
    // Remove the old heading when the server still serves a cached template.
    panel.querySelector('.players-list-heading')?.remove();
    const controls = panel.querySelector('.players-controls');
    if (!scrollArea.closest('.players-directory')) {
        const directory = element('div', 'players-directory');
        const toolbar = element('div', 'players-directory-toolbar');
        controls.before(directory);
        directory.appendChild(toolbar);
        toolbar.appendChild(categoryTools);
        directory.appendChild(scrollArea);
    }
    // The filter drawer and the character-scope notice still use the original controls.
    const header = panel.querySelector('.players-header');
    const shown = element('span', 'players-shown');
    shown.hidden = true;
    controls.prepend(shown);
    const metrics = panel.querySelector('.players-overview');
    const drawsMetric = element('div', 'players-metric tracker-frame draw');
    const drawsCount = element('strong');
    drawsCount.id = 'players_draws';
    drawsMetric.append(element('span'), drawsCount);
    metrics.appendChild(drawsMetric);
    header.append(controls, metrics);
    const charts = element('div', 'players-charts');
    charts.hidden = drawsMetric.hidden = true;
    scrollArea.closest('.players-directory').prepend(charts);
    scrollArea.setAttribute('aria-labelledby', 'players_title');
    scrollArea.setAttribute('role', 'region');
    list.removeAttribute('aria-live');
    const columnHeading = element('div', 'players-column-heading');
    columnHeading.setAttribute('aria-hidden', 'true');
    const columns = [['player_name', 'Pseudo'], ['player_country', 'Pays'], ['victories', 'Victoires'], ['defeats', 'Défaites'], ['draw', 'Égalités'], ['last_seen', 'Dernière rencontre']];
    columns.forEach(() => columnHeading.appendChild(element('span')));
    scrollArea.prepend(columnHeading);
    const sentinel = document.createElement('div');
    sentinel.className = 'players-load-sentinel';
    sentinel.setAttribute('aria-hidden', 'true');
    scrollArea.appendChild(sentinel);
    const pageObserver = 'IntersectionObserver' in window ? new IntersectionObserver(entries => {
        if (entries.some(entry => entry.isIntersecting)) loadNextPage();
    }, {root:scrollArea, rootMargin:'200px'}) : null;
    const tr = (key, fallback) => window.uiT ? window.uiT(key, fallback) : fallback;
    function translateColumns() {
        columns.forEach(([key, fallback], index) => { columnHeading.children[index].textContent = tr(key, fallback); });
        shown.textContent = tr('players_shown', 'Joueurs affichés') + ' · ' + filteredCount;
    }
    translateColumns();
    const countryHost = element('div', 'players-country-filter');
    const countryLabel = element('span');
    countryHost.appendChild(countryLabel);
    filterDialogContent.insertBefore(countryHost, filterOptions);
    const countryFilter = window.createCountryFilter(countryHost, {
        flagsPath:'/static/flags/',
        locale:() => document.documentElement.lang || 'fr',
        label:() => tr('player_country', 'Pays'),
        allLabel:() => tr('country_all', 'Tous les pays'),
        onChange:code => { countryCode = code; requestedPlayer = null; updateFilterIndicator(); loadPlayers(); }
    });
    function updateCountryFilter(codes) {
        if (Array.isArray(codes)) knownCountries = codes;
        countryLabel.textContent = tr('player_country', 'Pays');
        countryFilter.update(knownCountries, countryCode);
    }
    updateCountryFilter();
    function setCategoryStatus(key, fallback) {
        if (!key) {
            delete categoryStatus.dataset.i18n;
            delete categoryStatus.dataset.i18nFr;
            categoryStatus.textContent = '';
            return;
        }
        categoryStatus.dataset.i18n = key;
        categoryStatus.dataset.i18nFr = fallback;
        categoryStatus.textContent = tr(key, fallback);
    }
    const categoryName = category => category.builtin || category.former_default ? ({steam_friend:tr('player_category_steam_friend', 'Ami Steam'), tracker_user:tr('tracker_user_badge', 'Utilisateur du tracker'), friend:tr('player_category_friend', 'Ami'), rival:tr('player_category_rival', 'Rival'), partner:tr('player_category_partner', 'Partenaire')})[category.id] || category.id : category.name;
    const categoryColourValue = category => /^#[0-9a-f]{6}$/i.test(category.color || '') ? category.color : ({friend:'#69c37b', rival:'#dc6a6a', partner:'#d4af37'})[category.id] || '#c9a96b';

    function categoryOptions(select, selected, all) {
        select.replaceChildren();
        if (!select.multiple) {
            const first = document.createElement('option');
            first.value = '';
            first.textContent = all ? tr('history_all_categories', 'Toutes les catégories') : tr('player_category_none', 'Aucune catégorie');
            select.appendChild(first);
        }
        categories.forEach(category => {
            const option = document.createElement('option');
            option.value = category.id;
            option.textContent = categoryName(category);
            if (select.multiple) option.selected = Array.isArray(selected) && selected.includes(category.id);
            select.appendChild(option);
        });
        if (!select.multiple) select.value = selected || '';
    }

    let categoryOptionsDeferred = false;
    function refreshCategoryFilterOptions() {
        // Rebuilding a focused native select can close its menu while the user
        // is choosing an option, including when an earlier request completes.
        if (filterDialog.open && document.activeElement === categorySelect) {
            categoryOptionsDeferred = true;
            return;
        }
        categoryOptionsDeferred = false;
        categoryOptions(categorySelect, categoryFilter, true);
    }
    categorySelect.addEventListener('blur', () => {
        if (categoryOptionsDeferred) refreshCategoryFilterOptions();
    });

    function translateCategoryTools() {
        translateColumns();
        updateCountryFilter();
        categoryButton.textContent = tr('player_category_create', 'Créer une catégorie');
        categoryForm.querySelector('label span').textContent = tr('player_category_name', 'Nom de la catégorie');
        categoryForm.querySelector('.player-category-colour span').textContent = tr('player_category_color', 'Couleur');
        categoryForm.querySelector('[type=submit]').textContent = tr('profile_legend_save', 'Enregistrer');
        categoryForm.querySelector('.player-category-cancel').textContent = tr('online_cancel', 'Annuler');
        categorySelectText.textContent = tr('history_category', 'Catégorie');
        favouritesFilter.textContent = tr('player_favourites', 'Favoris');
        filterButton.querySelector('.players-filter-toggle-label').textContent = tr('history_filter_drawer', 'Filtre');
        filterDialog.querySelector('#players-filter-title').textContent = tr('filter_players', 'Filtrer les joueurs');
        filterDialog.querySelector('.players-filter-dialog-close').setAttribute('aria-label', tr('initialization_close', 'Fermer'));
        filterDialog.querySelector('.players-filter-dialog-hint').textContent = tr('players_filters_immediate', 'Les filtres s’appliquent immédiatement.');
        resetFilters.textContent = tr('history_filters_reset', 'Réinitialiser');
        refreshCategoryFilterOptions();
        renderCategoryTags();
    }

    function renderCategoryTags() {
        updateFilterIndicator();
        const active = document.activeElement;
        const focused = categoryTags.contains(active) && active.matches('button[data-category-id]') ? {
            id:active.dataset.categoryId,
            remove:active.classList.contains('player-category-remove')
        } : null;
        categoryTags.replaceChildren();
        categories.forEach(category => {
            const pill = document.createElement('span');
            pill.className = 'player-category-pill';
            pill.style.setProperty('--category-colour', category.id === 'steam_friend' ? '#4d99c2' : categoryColourValue(category));
            const tag = document.createElement('button');
            tag.type = 'button';
            tag.className = 'player-category-tag';
            tag.dataset.categoryId = category.id;
            tag.setAttribute('aria-pressed', String(categoryFilter === category.id));
            const name = document.createElement('span');
            name.textContent = categoryName(category);
            const count = document.createElement('span');
            count.className = 'player-category-count';
            count.textContent = categoryCounts ? String(categoryCounts[category.id] || 0) : '–';
            if (category.id === 'tracker_user' && !trackerUserComplete) {
                const confirmed = categoryCounts && categoryCounts[category.id] || 0;
                const status = trackerUserPending ? tr('online_steam_checking', 'Vérification…') :
                    tr('online_steam_status_unavailable', 'Indisponible');
                count.textContent = trackerUserAvailable && confirmed ? String(confirmed) + '+' : (trackerUserPending ? status : '–');
                tag.title = status;
                tag.setAttribute('aria-busy', String(trackerUserPending));
            }
            tag.append(name, count);
            tag.addEventListener('click', () => {
                categoryFilter = categoryFilter === category.id ? '' : category.id;
                categorySelect.value = categoryFilter;
                requestedPlayer = null;
                renderCategoryTags();
                loadPlayers();
            });
            pill.appendChild(tag);
            if (!category.builtin && !readOnly()) {
                const remove = document.createElement('button');
                remove.type = 'button';
                remove.className = 'player-category-remove';
                remove.dataset.categoryId = category.id;
                remove.textContent = '×';
                remove.setAttribute('aria-label', tr('player_category_delete', 'Supprimer la catégorie') + ' : ' + categoryName(category));
                remove.title = remove.getAttribute('aria-label');
                remove.addEventListener('click', async () => {
                    const requestedCharacter = selectedCharacter;
                    const generation = scopeGeneration;
                    const confirmed = await window.uiConfirm({
                        section:'players', destructive:true,
                        title:() => tr('player_category_delete', 'Supprimer la catégorie'),
                        message:() => tr('player_category_delete_confirm', 'Supprimer la catégorie « {name} » ? Les joueurs associés seront retirés de cette catégorie, mais conserveront leurs favoris.').replace('{name}', () => categoryName(category)),
                        accept:() => tr('history_archive_delete', 'Supprimer')
                    });
                    if (!confirmed || generation !== scopeGeneration || readOnly() || requestedCharacter !== selectedCharacter) return;
                    remove.disabled = true;
                    setCategoryStatus();
                    try {
                        const response = await fetch(scopedUrl('/players/categories/' + encodeURIComponent(category.id)), {
                            method:'DELETE', headers:{'X-Tracker-Character': requestedCharacter || ''}
                        });
                        if (!response.ok) {
                            const error = await response.json().catch(() => ({}));
                            if (error.error === 'category_used_by_other_character') {
                                setCategoryStatus('player_category_used_other_character', 'Cette catégorie est utilisée par un autre personnage ou dans les données non attribuées.');
                                return;
                            }
                            throw new Error('request');
                        }
                        categories = categories.filter(item => item.id !== category.id);
                        if (categoryCounts) delete categoryCounts[category.id];
                        const wasFiltered = categoryFilter === category.id;
                        if (wasFiltered) categoryFilter = '';
                        translateCategoryTools();
                        loadPlayers(!wasFiltered);
                        categoryButton.focus();
                    } catch (_) {
                        setCategoryStatus('history_action_error', 'L’opération a échoué. Réessayez.');
                    } finally { remove.disabled = false; }
                });
                pill.appendChild(remove);
            }
            categoryTags.appendChild(pill);
        });
        if (focused) {
            const replacement = Array.from(categoryTags.querySelectorAll('button[data-category-id]')).find(button =>
                button.dataset.categoryId === focused.id && button.classList.contains('player-category-remove') === focused.remove);
            if (replacement) replacement.focus({preventScroll:true});
        }
    }

    async function loadCategories(watchTrackerMembers) {
        const generation = scopeGeneration;
        try {
            const url = '/players/categories' + (watchTrackerMembers === true ? '?watch_tracker_members=1' : '');
            const response = await fetch(scopedUrl(url), {cache:'no-store'});
            if (!response.ok) throw new Error('request');
            const data = await response.json();
            if (generation !== scopeGeneration) return;
            categories = data.categories;
            if (categoryFilter && Array.isArray(categories) && !categories.some(category => category.id === categoryFilter)) {
                categoryFilter = '';
                requestedPlayer = null;
                if (!panel.hidden) scheduleRefresh();
            }
            categoryColoursSupported = Array.isArray(categories) && categories.some(category => category.builtin) &&
                categories.filter(category => category.builtin).every(category => /^#[0-9a-f]{6}$/i.test(category.color || ''));
            multipleCategoriesSupported = data.multi_category === true;
            categoryCounts = data.counts && typeof data.counts === 'object' ? data.counts : null;
            updateTrackerUserState(data);
            translateCategoryTools();
            return data;
        } catch (_) {
            // Preserve already displayed categories if a refresh fails.
        }
    }

    function updateTrackerUserState(data) {
        if (!data || typeof data.tracker_user_pending !== 'boolean' || !Number.isInteger(data.tracker_user_revision)) return;
        if (trackerUserRevision !== null && data.tracker_user_revision < trackerUserRevision) return;
        trackerUserPending = data.tracker_user_pending;
        trackerUserComplete = data.tracker_user_complete === true;
        trackerUserAvailable = data.tracker_user_available === true;
        trackerUserRevision = data.tracker_user_revision;
        trackerUserObservedRevision = trackerUserObservedRevision === null ? trackerUserRevision : Math.max(trackerUserObservedRevision, trackerUserRevision);
        updateEmptyMessage();
        if (trackerUserPending) scheduleTrackerUserRefresh();
        else { clearTimeout(trackerUserTimer); trackerUserTimer = null; }
    }

    function trackerUserInteraction() {
        const active = document.activeElement;
        return filterDialog.open || (!categoryForm.hidden && categoryForm.contains(active)) || scrollArea.contains(active) ||
            (panel.contains(active) && active.matches('input, textarea')) || !!list.querySelector('.player-category-multiselect[open]');
    }

    function applyDeferredTrackerUserUpdate() {
        if (!trackerUserDeferred || panel.hidden) return;
        setTimeout(async () => {
            if (!trackerUserDeferred || panel.hidden || trackerUserInteraction() || loading || restoreState) return;
            const previous = trackerUserRevision;
            const generation = scopeGeneration;
            const data = await loadCategories();
            if (!data || generation !== scopeGeneration || panel.hidden) return;
            trackerUserDeferred = false;
            if (previous !== null && Number.isInteger(data.tracker_user_revision) && data.tracker_user_revision > previous) scheduleRefresh();
        }, 0);
    }

    document.addEventListener('focusout', applyDeferredTrackerUserUpdate);
    document.addEventListener('pointerdown', applyDeferredTrackerUserUpdate);
    list.addEventListener('toggle', applyDeferredTrackerUserUpdate, true);

    function scheduleTrackerUserRefresh() {
        if (trackerUserTimer !== null || panel.hidden || trackerUserPollSuspended) return;
        trackerUserTimer = setTimeout(async () => {
            trackerUserTimer = null;
            if (panel.hidden || !trackerUserPending) return;
            if (loading || restoreState) {
                scheduleTrackerUserRefresh();
                return;
            }
            if (trackerUserInteraction()) {
                // Read progress without changing displayed data or focus.
                // Keep the watch flag for older servers; apply updates after
                // the user leaves the field or closes the category chooser.
                const generation = scopeGeneration;
                let data = null;
                try {
                    const response = await fetch(scopedUrl('/players/categories?watch_tracker_members=1'), {cache:'no-store'});
                    if (response.ok) data = await response.json();
                } catch (_) { /* Retry only within the bounded polling limit. */ }
                if (generation !== scopeGeneration || panel.hidden) return;
                if (!data || typeof data.tracker_user_pending !== 'boolean' || !Number.isInteger(data.tracker_user_revision)) {
                    if (++trackerUserPollFailures >= 3) {
                        trackerUserPollSuspended = true;
                        trackerUserDeferred = true;
                        applyDeferredTrackerUserUpdate();
                        return;
                    }
                } else {
                    trackerUserPollFailures = 0;
                    const observed = trackerUserObservedRevision === null ? trackerUserRevision : trackerUserObservedRevision;
                    if (observed !== null && data.tracker_user_revision > observed) trackerUserIdlePolls = 0;
                    else if (data.tracker_user_pending) trackerUserIdlePolls++;
                    if (observed === null || data.tracker_user_revision > observed) trackerUserObservedRevision = data.tracker_user_revision;
                    if (data.tracker_user_revision > trackerUserRevision || data.tracker_user_pending !== trackerUserPending ||
                            (data.tracker_user_complete === true) !== trackerUserComplete ||
                            (data.tracker_user_available === true) !== trackerUserAvailable) trackerUserDeferred = true;
                    if (trackerUserDeferred) applyDeferredTrackerUserUpdate();
                    if (!data.tracker_user_pending) return;
                    if (trackerUserIdlePolls >= 12) {
                        trackerUserPollSuspended = true;
                        trackerUserDeferred = true;
                        applyDeferredTrackerUserUpdate();
                        return;
                    }
                }
                scheduleTrackerUserRefresh();
                return;
            }
            const previous = trackerUserRevision;
            const generation = scopeGeneration;
            const data = await loadCategories(true);
            if (generation !== scopeGeneration || panel.hidden) return;
            if (!data) {
                trackerUserPollFailures++;
                if (trackerUserPollFailures >= 3) {
                    trackerUserPollSuspended = true;
                    clearTimeout(trackerUserTimer);
                    trackerUserTimer = null;
                    updateEmptyMessage();
                    return;
                }
            } else {
                trackerUserPollFailures = 0;
            }
            if (data && previous !== null && Number.isInteger(data.tracker_user_revision) && data.tracker_user_revision > previous) {
                trackerUserIdlePolls = 0;
                scheduleRefresh();
            } else if (data && trackerUserPending && ++trackerUserIdlePolls >= 12) {
                // A long server outage must not poll indefinitely. Keep the
                // pending marker and retry on the next explicit page action.
                trackerUserPollSuspended = true;
                clearTimeout(trackerUserTimer);
                trackerUserTimer = null;
                updateEmptyMessage();
                return;
            }
            if (trackerUserPending) scheduleTrackerUserRefresh();
        }, 10000);
    }
    translateCategoryTools();
    categoryButton.addEventListener('click', () => { if (readOnly()) return; categoryForm.hidden = false; setCategoryStatus(); categoryInput.focus(); });
    categoryForm.querySelector('.player-category-cancel').addEventListener('click', () => { categoryForm.hidden = true; setCategoryStatus(); categoryButton.focus(); });
    categoryForm.addEventListener('submit', async event => {
        event.preventDefault();
        if (readOnly()) return;
        if (!categoryColoursSupported) {
            setCategoryStatus('online_restart_required', 'Redémarrez le tracker pour activer ce réglage.');
            return;
        }
        const submit = categoryForm.querySelector('[type=submit]');
        submit.disabled = true;
        try {
            const response = await fetch(scopedUrl('/players/categories'), {method:'POST',
                headers:{'Content-Type':'application/json', 'X-Tracker-Character':selectedCharacter || ''},
                body:JSON.stringify({name:categoryInput.value, color:categoryColour.value})});
            if (!response.ok) throw new Error('request');
            const data = await response.json();
            categories.push(data.category);
            if (categoryCounts) categoryCounts[data.category.id] = 0;
            translateCategoryTools();
            categoryInput.value = '';
            categoryColour.value = '#c9a96b';
            categoryForm.hidden = true;
            setCategoryStatus();
            // Rebuild the visible selectors without changing the current position.
            loadCategories().then(() => { if (!panel.hidden) loadPlayers(true); });
            categoryButton.focus();
        } catch (_) { setCategoryStatus('history_action_error', 'L’opération a échoué. Réessayez.'); }
        finally { submit.disabled = false; }
    });
    categorySelect.addEventListener('change', () => {
        const value = categorySelect.value;
        // A deferred select can still display an option removed by a response
        // received while it had focus. Never request that obsolete category.
        categoryFilter = value && categories.some(category => category.id === value) ? value : '';
        if (categoryFilter !== value) categorySelect.value = categoryFilter;
        requestedPlayer = null;
        renderCategoryTags();
        loadPlayers();
    });
    const avatarQueue = [];
    const avatarJobs = new Map();
    const avatarAvailable = new Set();
    let activeAvatarJobs = 0;
    const avatarObserver = 'IntersectionObserver' in window ? new IntersectionObserver(entries => {
        entries.forEach(entry => {
            if (entry.isIntersecting && entry.target.dataset.steamAvatarId) {
                scheduleSteamAvatar(entry.target.dataset.steamAvatarId);
            }
        });
    }, {root:scrollArea, rootMargin:'100px'}) : null;

    function avatarTargets(steamId) {
        return Array.from(list.querySelectorAll('.player-emblem-steam[data-steam-avatar-id]'))
            .filter(node => node.dataset.steamAvatarId === steamId);
    }

    function showSteamAvatar(emblem, steamId) {
        if (emblem.querySelector('img')) return;
        const portrait = document.createElement('img');
        portrait.alt = '';
        portrait.loading = 'lazy';
        portrait.addEventListener('load', () => emblem.classList.add('has-avatar'));
        portrait.addEventListener('error', () => {
            portrait.remove(); emblem.classList.remove('has-avatar');
            avatarAvailable.delete(steamId);
            if (avatarObserver && emblem.isConnected) avatarObserver.observe(emblem);
        });
        portrait.src = scopedUrl('/players/steam-avatar/' + steamId);
        emblem.appendChild(portrait);
    }

    function scheduleSteamAvatar(steamId) {
        if (panel.hidden || readOnly() || !/^\d{17}$/.test(steamId)) return;
        if (avatarAvailable.has(steamId) || avatarTargets(steamId).some(node => node.classList.contains('has-avatar'))) return;
        const previous = avatarJobs.get(steamId);
        if (previous && (previous.pending || Date.now() < previous.nextAttempt)) return;
        if (avatarQueue.length >= 64) return;
        if (avatarJobs.size >= 512) {
            for (const [id, job] of avatarJobs) {
                if (!job.pending) { avatarJobs.delete(id); break; }
            }
        }
        avatarJobs.set(steamId, {pending:true, nextAttempt:0});
        avatarQueue.push(steamId);
        drainSteamAvatars();
    }

    function drainSteamAvatars() {
        while (activeAvatarJobs < 2 && avatarQueue.length) {
            const steamId = avatarQueue.shift();
            activeAvatarJobs++;
            requestSteamAvatar(steamId).finally(() => {
                activeAvatarJobs--;
                drainSteamAvatars();
            });
        }
    }

    async function requestSteamAvatar(steamId) {
        let ready = false;
        try {
            if (panel.hidden || !avatarTargets(steamId).some(node => node.isConnected)) return;
            const response = await fetch(scopedUrl('/players/steam-avatar/request'), {
                method:'POST', headers:{'X-Tracker-Character':selectedCharacter || ''},
                body:new URLSearchParams({steam_id:steamId})
            });
            if (!response.ok) return;
            const result = await response.json();
            if (result.state === 'cached') ready = true;
            else if (result.state === 'queued') {
                // Steamworks loads portraits asynchronously. Poll only while
                // the page is open, then let a later visit retry if needed.
                const deadline = Date.now() + 40000;
                while (!panel.hidden && Date.now() < deadline && avatarTargets(steamId).some(node => node.isConnected)) {
                    await new Promise(resolve => setTimeout(resolve, 2500));
                    if (panel.hidden) break;
                    const image = await fetch(scopedUrl('/players/steam-avatar/' + steamId), {cache:'no-store'});
                    if (image.ok && (image.headers.get('content-type') || '').startsWith('image/png')) {
                        if (image.body) await image.body.cancel();
                        ready = true; break;
                    }
                    if (image.status !== 404) break;
                }
            }
            if (ready) {
                avatarAvailable.add(steamId);
                if (avatarAvailable.size > 512) avatarAvailable.delete(avatarAvailable.values().next().value);
                avatarTargets(steamId).forEach(node => showSteamAvatar(node, steamId));
            }
        } catch (_) {
            // Missing Steam, an unavailable avatar, or an older backend is
            // normal: retain the neutral placeholder without interrupting UI.
        } finally {
            const nextAttempt = Date.now() + (ready ? 0 : 120000);
            avatarJobs.set(steamId, {pending:false, nextAttempt});
            if (!ready) window.setTimeout(() => {
                if (panel.hidden || document.hidden) return;
                const area = panel.getBoundingClientRect();
                const visible = avatarTargets(steamId).some(node => {
                    const bounds = node.getBoundingClientRect();
                    return node.isConnected && bounds.bottom >= area.top - 100 && bounds.top <= area.bottom + 100;
                });
                if (visible) scheduleSteamAvatar(steamId);
            }, 120000);
        }
    }

    function element(tag, className, text) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    }

    function normalize(value) {
        return value.normalize('NFKC').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLocaleLowerCase();
    }

    function formatDate(value) {
        const match = /^(\d{4})-(\d{2})-(\d{2})(?:\s+(\d{2}):(\d{2}))?/.exec(value || '');
        if (!match) return value || tr('date_unknown', 'Date inconnue');
        return match[3] + '/' + match[2] + '/' + match[1] + (match[4] ? ' · ' + match[4] + ':' + match[5] : '');
    }

    function modeLabel(mode, personal) {
        if (personal && mode === 'Defense') return tr('pvp_mode_defense', 'Défense de monde');
        if (personal && mode === 'Invasion') return tr('pvp_mode_invasion', 'Invasion');
        return ({Arena: tr('arena', 'Arène 1v1'), Invasion: tr('invasion', 'Invasions'), Defense: tr('defense', 'Monde envahi'),
            Ally: tr('pvp_mode_ally', 'Allié de l’hôte'), Hunter: tr('pvp_mode_hunter', 'Chasseur')})[mode] || tr('unknown_mode', 'Mode non déterminé');
    }

    function outcomeLabel(outcome) {
        return ({victory: tr('victory', 'Victoire'), defeat: tr('defeat', 'Défaite'), draw: tr('draw', 'Égalité'),
            no_result: tr('no_result', 'Sans résultat'), opponent_left: tr('stats_opponent_left', 'Adversaires partis'),
            abandon: tr('encounter_abandon', 'Combat non classé'), connection_error: tr('session_connection_error', 'Erreur de connexion'),
            game_closed: tr('stats_game_closed', 'Jeu fermé en combat')})[outcome] || tr('encounter_result_unknown', 'Résultat non déterminé');
    }
    function sightingLabel(player) {
        if (player.steam) return tr('steam_profile', 'Profil Steam');
        if (player.roles.includes('hunter')) {
            if (player.relations.includes('ally') && player.relations.includes('opponent')) return tr('hunter_mixed', 'Chasseur · camps multiples');
            if (player.relations.includes('opponent')) return tr('hunter_opponent', 'Chasseur adverse');
            if (player.relations.includes('ally')) return tr('hunter_ally', 'Chasseur allié');
            return tr('hunter_unknown', 'Chasseur · camp non déterminé');
        }
        if (player.roles.includes('invader')) return player.relations.includes('coinvader') ? tr('co_invader', 'Autre envahisseur') : tr('invader', 'Envahisseur');
        if (player.roles.includes('cooperator')) return tr('enemy_cooperator', 'Allié adverse');
        if (player.roles.includes('ally')) return tr('summoned_ally', 'Allié invoqué');
        return tr('encounter_observed', 'Rencontre observée');
    }

    function participantEventDescription(match) {
        const role = match.subject_role;
        let label;
        if (match.event_type === 'death') {
            label = ({host: tr('pvp_host_defeated', 'L’hôte de la session a été vaincu'),
                invader: tr('pvp_invader_death', 'Envahisseur mort'),
                ally: tr('pvp_ally_death', 'Allié mort'), hunter: tr('pvp_hunter_death', 'Chasseur mort')})[role] ||
                tr('pvp_subject_unknown', 'Joueur inconnu') + ' · ' + tr('defeat', 'Défaite');
        } else if (match.event_type === 'return') {
            label = tr('pvp_event_return', 'Retour dans votre monde · issue indéterminée');
        } else if (match.event_type === 'session_end') {
            label = tr('pvp_event_session_end', 'Fin de session');
        } else {
            label = tr('pvp_event_departure', 'A quitté la session');
        }
        const reason = ({dismissed: tr('pvp_event_dismissed', 'Joueur renvoyé'),
            disconnected: tr('pvp_event_disconnected', 'Déconnexion Steam'),
            connection_error: tr('pvp_event_connection_error', 'Erreur de connexion'),
            game_closed: tr('pvp_event_game_closed', 'Jeu fermé en combat')})[match.reason];
        if (reason) label = match.event_type === 'session_end' ? label + ' · ' + reason : reason;
        const subject = match.subject_is_reporter ? tr('pvp_tracker_user', 'Utilisateur du tracker') :
            (typeof match.subject_name === 'string' && match.subject_name.trim() ? match.subject_name.trim() : tr('pvp_subject_unknown', 'Joueur inconnu'));
        if (match.event_type === 'death' || match.event_type === 'departure') label += ' : ' + subject;
        const host = match.host_is_reporter ? tr('pvp_tracker_user', 'Utilisateur du tracker') :
            (typeof match.host_name === 'string' && match.host_name.trim() ? match.host_name.trim() : tr('pvp_subject_unknown', 'Joueur inconnu'));
        return label + ' · ' + tr('pvp_session_host', 'Hôte de session') + ' : ' + host;
    }

    function playerKey(player) {
        return player.steam ? 'steam:' + player.steam.id : 'game:' + normalize(player.name);
    }

    function categoryVersion() {
        return JSON.stringify([categories, categoryColoursSupported, multipleCategoriesSupported]);
    }

    // The API totals cover the entire record. History is a window onto recent
    // events and includes sightings and other participants' results as well.
    function encounterStats(player) {
        const wins = player.victories ?? 0;
        const losses = player.defeats ?? 0;
        const draws = player.draws ?? 0;
        const total = wins + losses + draws;
        const hasDraws = draws > 0 || !!player.steam || player.activity_modes?.Arena || player.history.some(item => item.mode === 'Arena');
        const results = [
            ['win', 'victories', 'Victoires', wins],
            ['loss', 'defeats', 'Défaites', losses],
            ['draw', 'draw', 'Égalités', hasDraws ? draws : null]
        ];
        return {total, wins, losses, results};
    }

    function activityModes(player) {
        if (player.activity_modes) return player.activity_modes;
        const modes = {};
        for (const match of player.history) {
            const mode = match.mode || 'Unknown';
            modes[mode] = (modes[mode] || 0) + 1;
        }
        return modes;
    }

    function activityBars(modes, className) {
        const total = Object.values(modes).reduce((sum, count) => sum + count, 0);
        const bars = element('div', className);
        for (const [mode, count] of Object.entries(modes)) {
            if (!count) continue;
            const row = element('div');
            row.dataset.mode = mode;
            const track = element('span', 'encounter-track');
            const fill = element('i');
            fill.style.width = (100 * count / total) + '%';
            track.appendChild(fill);
            row.append(element('span', '', modeLabel(mode)), track, element('strong', '', count));
            bars.appendChild(row);
        }
        return bars;
    }

    function winRate(wins, total) {
        const locale = window.ELDEN_UI_PACKS?.[window.uiCurrentLanguage?.()]?.html_lang || 'fr';
        return (100 * wins / total).toLocaleString(locale, {maximumFractionDigits:2}) + ' %';
    }

    function renderDirectoryStats() {
        const stats = directoryStats;
        for (const name of ['count', 'victories', 'defeats', 'draws']) {
            document.getElementById('players_' + name).textContent = stats?.[name] ?? '—';
        }
        document.getElementById('players_count').dataset.of = stats && stats.count !== totalPlayers ? ' / ' + totalPlayers : '';
        drawsMetric.hidden = stats?.draws == null;
        drawsMetric.firstChild.textContent = tr('draw', 'Égalités');
        shown.hidden = !stats || stats.draws != null || filteredCount === totalPlayers;
        charts.replaceChildren();
        charts.hidden = true;
        if (!stats?.count || stats.draws == null) return;
        const total = stats.victories + stats.defeats + stats.draws;
        if (total) {
            const balance = element('div', 'players-balance');
            const ring = element('strong', 'players-rate', winRate(stats.victories, total));
            ring.style.setProperty('--won', (100 * stats.victories / total) + '%');
            ring.style.setProperty('--decided', (100 * (stats.victories + stats.defeats) / total) + '%');
            const labels = element('div');
            labels.append(element('span', '', tr('stats_win_rate', 'Taux de victoire')),
                          element('span', '', tr('player_result_total', 'Résultats cumulés') + ' · ' + total));
            balance.append(ring, labels);
            charts.appendChild(balance);
        }
        const activity = Object.values(stats.activity_modes).reduce((sum, count) => sum + count, 0);
        if (activity) {
            const section = element('div', 'players-activity');
            section.append(element('span', '', tr('player_activity_modes', 'Activités par mode') + ' · ' + activity),
                           activityBars(stats.activity_modes, 'players-mode-bars'));
            charts.appendChild(section);
        }
        charts.hidden = !charts.childElementCount;
    }

    function encounterReport(player, stats) {
        const report = element('section', 'encounter-report');
        if (!stats.total) {
            // A co-player can have activity without a single attributable duel.
            const modes = activityModes(player);
            if (!Object.keys(modes).length) {
                report.appendChild(element('p', '', tr('last_combat_empty', 'Aucun combat enregistré.')));
                return report;
            }
            report.classList.add('encounter-observations');
            report.append(element('h3', '', tr('player_activity_modes', 'Activités par mode')),
                          activityBars(modes, 'encounter-modes'));
            return report;
        }

        const ring = element('div', 'encounter-rate');
        ring.append(element('strong', '', winRate(stats.wins, stats.total)), element('span', '', tr('stats_win_rate', 'Taux de victoire')));
        ring.title = tr('stats_rate_explanation', 'Victoires divisées par les victoires, les défaites et les égalités en arène.');
        const body = element('div', 'encounter-breakdown');
        const title = tr('player_local_record', 'Votre bilan');
        body.appendChild(element('h3', '', player.steam ? title + ' · ' + modeLabel('Arena') : title));
        const figures = element('div', 'encounter-figures');
        const figuresData = [['total', 'fights', 'Combats', stats.total], ...stats.results];
        for (const [className, key, fallback, value] of figuresData) {
            if (value == null) continue;
            const figure = element('div', className);
            figure.append(element('strong', '', value), element('span', '', tr(key, fallback)));
            figures.appendChild(figure);
        }
        body.appendChild(figures);
        report.append(ring, body);

        // Only these entries contribute to the record above. Steam outcomes
        // outside the arena describe the session, not a head-to-head result.
        const recent = player.recent_results ?? player.history.filter(match =>
            (match.kind === 'combat' || (match.mode === 'Arena' && (!match.kind || match.kind === 'steam'))) &&
            (match.outcome === 'victory' || match.outcome === 'defeat' ||
                (match.mode === 'Arena' && match.outcome === 'draw'))
        ).slice(0, 10);
        if (recent.length > 1) {
            const trend = element('div', 'encounter-trend');
            const marks = element('ol');
            for (const match of recent.slice().reverse()) {
                const item = element('li', match.outcome);
                item.title = [formatDate(match.date), modeLabel(match.mode), outcomeLabel(match.outcome)].join(' · ');
                item.setAttribute('aria-label', item.title);
                marks.appendChild(item);
            }
            trend.append(element('span', '', tr('stats_dashboard_recent', 'Combats récents')), marks);
            report.appendChild(trend);
        }
        return report;
    }

    function playerCard(player) {
        const cardGeneration = scopeGeneration;
        const cardCharacter = selectedCharacter;
        const card = element('details', 'player-card tracker-frame');
        // Native accordion grouping also covers keyboard and paginated rows.
        card.setAttribute('name', 'encountered-player');
        cardCategoryVersions.set(card, categoryVersion());
        card.dataset.playerKey = playerKey(player);
        card.dataset.mode = player.history[0]?.mode || player.steam?.mode || '';
        const stats = encounterStats(player);
        if (stats.total) {
            card.style.setProperty('--won', (100 * stats.wins / stats.total) + '%');
            card.style.setProperty('--decided', (100 * (stats.wins + stats.losses) / stats.total) + '%');
        }
        const summary = element('summary');
        // Only a direct activation of the row should reposition the list.
        // Programmatic restoration and the buttons within a row must not jump.
        summary.addEventListener('click', event => {
            if (card.open || event.defaultPrevented || event.target.closest('button, a, input, select, textarea, label')) return;
            requestAnimationFrame(() => {
                if (!card.isConnected || !card.open || panel.hidden) return;
                const bounds = scrollArea.getBoundingClientRect();
                const header = columnHeading.getBoundingClientRect();
                // Client rects include the tracker zoom. Scroll offsets use CSS pixels.
                const zoom = parseFloat(getComputedStyle(document.documentElement).zoom) || 1;
                const top = Math.max(bounds.top + scrollArea.clientTop * zoom, header.bottom);
                // Put the opened row below the sticky header even when the
                // whole card fits the list: its bottom may be off screen.
                const delta = summary.getBoundingClientRect().top - top;
                if (delta) scrollArea.scrollTop += delta / zoom;

                // The list itself can extend below the visible panel/window.
                // Reveal as much of the card as possible without moving the
                // page or hiding its row above the fixed table heading.
                const panelBounds = panel.getBoundingClientRect();
                const visibleTop = Math.max(panelBounds.top + panel.clientTop * zoom, 0);
                const visibleBottom = Math.min(panelBounds.top + (panel.clientTop + panel.clientHeight) * zoom, window.innerHeight);
                const headingTop = columnHeading.getBoundingClientRect().top;
                const cardBottom = card.getBoundingClientRect().bottom;
                if (headingTop < visibleTop) panel.scrollTop += (headingTop - visibleTop) / zoom;
                else if (cardBottom > visibleBottom)
                    panel.scrollTop += Math.min(cardBottom - visibleBottom, Math.max(0, headingTop - visibleTop)) / zoom;
            });
        });
        const steamId = player.steam && /^[0-9]{17}$/.test(player.steam.id) ? player.steam.id : null;
        const emblem = element('span', 'player-emblem');
        if (steamId) {
            // The portrait is decorative: the adjacent name identifies the player.
            emblem.classList.add('player-emblem-steam');
            emblem.dataset.steamAvatarId = steamId;
            emblem.setAttribute('aria-hidden', 'true');
            const placeholder = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
            placeholder.setAttribute('viewBox', '0 0 64 64');
            placeholder.innerHTML = '<circle cx="32" cy="23" r="12"/><path d="M10 58c1-13 9-20 22-20s21 7 22 20z"/>';
            emblem.appendChild(placeholder);
            if (player.steam.avatar_available === true || avatarAvailable.has(steamId)) showSteamAvatar(emblem, steamId);
            else if (avatarObserver) avatarObserver.observe(emblem);
            else queueMicrotask(() => scheduleSteamAvatar(steamId));
        } else {
            const initials = Array.from(player.name.trim())[0] || '?';
            emblem.textContent = initials.toLocaleUpperCase();
        }
        const emblemWrap = element('span', 'player-emblem-wrap');
        emblemWrap.appendChild(emblem);
        const main = element('span', 'player-main');
        main.appendChild(emblemWrap);
        const identity = element('span', 'player-identity');
        if (steamId) {
            const nameLink = element('a', 'player-name player-profile-button', player.name);
            nameLink.href = 'https://steamcommunity.com/profiles/' + steamId;
            nameLink.target = '_blank';
            nameLink.rel = 'noopener noreferrer';
            nameLink.title = tr('steam_profile_browser', 'Ouvrir le profil dans le navigateur');
            // Keep the row's disclosure independent from the profile link.
            nameLink.addEventListener('click', event => event.stopPropagation());
            identity.appendChild(nameLink);
        } else {
            identity.appendChild(element('strong', 'player-name', player.name));
        }
        const gameNames = Array.isArray(player.steam?.game_names)
            ? player.steam.game_names.filter(name => typeof name === 'string' && name.trim()).slice(0, 8)
            : [];
        if (gameNames.length) {
            identity.appendChild(element('span', 'player-meta player-game-names',
                tr('player_possible_game_names', 'Pseudos en jeu possibles') + ' : ' + gameNames.join(' · ')));
        }
        const roles = element('span', 'player-roles');
        if (player.steam) roles.appendChild(element('span', 'player-role', tr('steam_profile', 'Profil Steam')));
        if (player.relations.includes('opponent')) roles.appendChild(element('span', 'player-role', tr('opponent', 'Adversaire')));
        if (player.relations.includes('ally')) roles.appendChild(element('span', 'player-role', tr('ally', 'Allié')));
        if (player.relations.includes('coinvader')) roles.appendChild(element('span', 'player-role', tr('co_invader', 'Autre envahisseur'))); 
        if (player.roles.includes('hunter')) roles.appendChild(element('span', 'player-role', tr('hunter', 'Chasseur')));
        if (player.relations.includes('unknown')) roles.appendChild(element('span', 'player-role', tr('unknown_side', 'Camp non déterminé')));
        identity.appendChild(roles);
        const playerCategories = Array.isArray(player.categories) ? player.categories.slice() : (player.category ? [player.category] : []);
        const categoryBadges = element('span', 'player-custom-categories');
        function renderPlayerBadges() {
            categoryBadges.replaceChildren();
            categories.filter(item => playerCategories.includes(item.id)).forEach(item => {
                const badge = element('span', 'player-custom-category', categoryName(item));
                badge.style.setProperty('--category-colour', categoryColourValue(item));
                categoryBadges.appendChild(badge);
            });
        }
        renderPlayerBadges();
        identity.appendChild(categoryBadges);
        const activity = [];
        if (player.total) activity.push((window.uiCurrentLanguage && window.uiCurrentLanguage() !== 'fra' ? tr('fights', 'Combats') + ' : ' + player.total : player.total + (player.total === 1 ? ' combat' : ' combats')));
        if (player.steam && ['Invasion', 'Defense'].includes(player.steam.mode)) activity.push(tr('steam_profile_unlinked', 'Personnage non confirmé'));
        if (player.sightings) activity.push((window.uiCurrentLanguage && window.uiCurrentLanguage() !== 'fra' ? tr('sightings', 'Observations') + ' : ' + player.sightings : player.sightings + (player.sightings === 1 ? ' apparition observée' : ' apparitions observées')));
        if (activity.length) {
            const meta = element('span', 'player-meta', activity.join(' · '));
            if (activity.length === 1 && stats.total && player.total === stats.total) meta.classList.add('player-combat-count');
            identity.appendChild(meta);
        }
        main.appendChild(identity);
        summary.appendChild(main);
        const country = element('span', 'player-country');
        country.title = tr('player_country_estimated', 'Pays estimé de la connexion');
        if (player.steam && typeof window.appendIpCountry === 'function') window.appendIpCountry(country, player.steam.country_code);
        if (!country.childElementCount) country.textContent = '—';
        summary.appendChild(country);
        const record = element('span', 'player-record');
        if (stats.total) record.classList.add('has-results');
        stats.results.forEach(([className, key, fallback, count]) => {
            const value = player.total ? count : null;
            const cell = element('span', className, value == null ? '—' : String(value));
            cell.dataset.label = tr(key, fallback);
            cell.setAttribute('aria-label', cell.dataset.label + ' : ' + cell.textContent);
            if (value == null) {
                cell.classList.add('none');
                if (!player.total) cell.title = sightingLabel(player);
            }
            record.appendChild(cell);
        });
        const favourite = element('button', 'player-favourite');
        favourite.type = 'button';
        const favouriteIcon = document.createElement('img');
        favouriteIcon.src = '/static/icon-favourite-bronze.svg';
        favouriteIcon.alt = '';
        favourite.appendChild(favouriteIcon);
        if (readOnly() || (player.steam && !steamId)) favourite.disabled = true;
        favourite.setAttribute('aria-pressed', String(!!player.favourite));
        favourite.title = player.favourite ? tr('player_unfavourite', 'Retirer des favoris') : tr('player_favourite', 'Ajouter aux favoris');
        favourite.setAttribute('aria-label', favourite.title);
        emblemWrap.insertBefore(favourite, emblem);
        summary.appendChild(record);
        const lastSeen = element('time', 'player-last-seen');
        if (player.last_seen) lastSeen.dateTime = player.last_seen.replace(' ', 'T');
        lastSeen.setAttribute('aria-label', tr('last_seen', 'Dernière rencontre') + ' : ' + formatDate(player.last_seen));
        const dateParts = formatDate(player.last_seen).split(' · ');
        lastSeen.appendChild(element('span', '', dateParts[0]));
        if (dateParts[1]) lastSeen.appendChild(element('span', 'player-last-clock', dateParts[1]));
        summary.appendChild(lastSeen);
        const expand = element('span', 'player-expand');
        expand.setAttribute('aria-hidden', 'true');
        summary.appendChild(expand);
        card.appendChild(summary);
        const history = element('div', 'player-history');
        const details = element('div', 'player-details-meta');
        const activities = element('section', 'player-activity-section');
        history.append(encounterReport(player, stats), details, activities);
        const hasCustomCategory = categories.some(item => !item.builtin && !item.automatic && !item.former_default && item.id !== 'steam_friend' && item.id !== 'tracker_user');
        const personal = element('div', 'player-category-setting');
        personal.hidden = !hasCustomCategory;
        personal.appendChild(element('span', 'player-category-label', tr('assign_category_player', 'Assigner une catégorie')));
        const category = element('details', 'player-category-multiselect');
        const categoryTrigger = element('summary', 'player-category-trigger');
        const categoryMenu = element('div', 'player-category-options');
        category.append(categoryTrigger, categoryMenu);
        personal.appendChild(category);
        categories.filter(item => !item.automatic && item.id !== 'steam_friend').forEach(item => {
            const option = document.createElement('label');
            option.className = 'player-category-option';
            const input = document.createElement('input');
            input.type = 'checkbox';
            input.value = item.id;
            input.checked = playerCategories.includes(item.id);
            option.append(input, element('span', '', categoryName(item)));
            categoryMenu.appendChild(option);
            input.addEventListener('change', () => { updateCategoryTrigger(); queueCategorySave(selectedCategories()); });
        });
        const selectedCategories = () => Array.from(categoryMenu.querySelectorAll('input:checked'), option => option.value);
        function updateCategoryTrigger() {
            const selected = selectedCategories();
            categoryTrigger.textContent = categories.filter(item => selected.includes(item.id)).map(categoryName).join(', ') || tr('player_category_none', 'Aucune catégorie');
            categoryTrigger.title = categoryTrigger.textContent;
            categoryTrigger.setAttribute('aria-label', tr('assign_category_player', 'Assigner une catégorie') + ' : ' + categoryTrigger.textContent);
        }
        updateCategoryTrigger();
        category.addEventListener('keydown', event => {
            if (event.key === 'Escape' && category.open) { event.preventDefault(); category.open = false; categoryTrigger.focus(); }
        });
        details.appendChild(personal);
        const personalStatus = element('p', 'player-category-status');
        personalStatus.setAttribute('role', 'status');
        personalStatus.hidden = !hasCustomCategory;
        details.appendChild(personalStatus);
        function setCategoryDisabled(disabled) {
            categoryTrigger.setAttribute('aria-disabled', String(disabled));
            categoryMenu.querySelectorAll('input').forEach(input => { input.disabled = disabled; });
            if (disabled) category.open = false;
        }
        categoryTrigger.addEventListener('click', event => { if (categoryTrigger.getAttribute('aria-disabled') === 'true') event.preventDefault(); });
        setCategoryDisabled(readOnly() || !multipleCategoriesSupported || !!(player.steam && !steamId));
        if (!multipleCategoriesSupported) personalStatus.textContent = tr('online_restart_required', 'Redémarrez le tracker pour activer ce réglage.');
        let personalQueue = Promise.resolve();
        let pendingCategoryUpdates = 0;
        async function savePersonal(nextCategories, nextFavourite, favouriteOnly) {
            if (readOnly() || cardGeneration !== scopeGeneration) return false;
            const previousCategories = playerCategories.slice();
            personalStatus.textContent = '';
            try {
                const payload = {
                    source:steamId ? 'steam' : 'game', identity:steamId || player.name,
                    category:nextCategories[0] || null, favourite:nextFavourite,
                    character_id:cardCharacter
                };
                if (multipleCategoriesSupported) payload.categories = nextCategories;
                const response = await fetch(scopedUrl('/players/preferences'), {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
                if (!response.ok) throw new Error('request');
                const automatic = playerCategories.filter(id => id === 'steam_friend' || categories.some(item => item.id === id && item.automatic));
                player.categories = automatic.concat(nextCategories);
                playerCategories.splice(0, playerCategories.length, ...player.categories);
                player.category = nextCategories[0] || null;
                player.favourite = nextFavourite;
                favourite.setAttribute('aria-pressed', String(nextFavourite));
                favourite.title = nextFavourite ? tr('player_unfavourite', 'Retirer des favoris') : tr('player_favourite', 'Ajouter aux favoris');
                favourite.setAttribute('aria-label', favourite.title);
                if (favouriteOnly) {
                    if (activeFilter === 'favourite' && !nextFavourite) scheduleRefresh();
                } else {
                    await loadCategories();
                    renderPlayerBadges();
                    if (categoryFilter && (previousCategories.includes(categoryFilter) !== playerCategories.includes(categoryFilter))) scheduleRefresh();
                }
                return true;
            } catch (_) {
                card.open = true;
                personalStatus.textContent = tr('history_action_error', 'L’opération a échoué. Réessayez.');
                return false;
            }
        }
        function queueCategorySave(nextCategories) {
            pendingCategoryUpdates++;
            personalQueue = personalQueue.then(async () => {
                const saved = await savePersonal(nextCategories, !!player.favourite, false);
                pendingCategoryUpdates--;
                if (!saved && pendingCategoryUpdates === 0) {
                    categoryMenu.querySelectorAll('input').forEach(input => { input.checked = playerCategories.includes(input.value); });
                    updateCategoryTrigger();
                }
            });
        }
        favourite.addEventListener('click', event => {
            event.preventDefault(); event.stopPropagation();
            favourite.disabled = true;
            personalQueue = personalQueue.then(async () => {
                await savePersonal(playerCategories.filter(id => id !== 'steam_friend' && !categories.some(item => item.id === id && item.automatic)), !player.favourite, true);
                favourite.disabled = readOnly() || cardGeneration !== scopeGeneration || !!(player.steam && !steamId);
            });
        });
        if (steamId) {
            const links = element('div', 'player-profile-links');
            const profileLink = (className, label, icon, href) => {
                const link = element('a', 'player-profile-link ' + className);
                link.href = href;
                link.target = '_blank';
                link.rel = 'noopener noreferrer';
                const image = document.createElement('img');
                image.src = '/static/' + icon;
                image.alt = '';
                link.append(image, element('span', '', label));
                links.appendChild(link);
            };
            profileLink('player-profile-web', tr('player_steam_profile_button', 'Profil Steam'),
                'icon-steam-metal-bronze.png', 'https://steamcommunity.com/profiles/' + steamId);
            profileLink('player-profile-site', tr('player_website_profile_button', 'Page du joueur'),
                'icon-player-profile-bronze.png', '/players/steam/' + steamId + '/website');
            details.appendChild(links);
        }
        details.hidden = !hasCustomCategory && !steamId;
        activities.appendChild(element('h3', '', player.history_has_more ? tr('recent_activity', 'Historique des rencontres') :
            player.total + player.sightings > 20 ? tr('recent_twenty', '20 dernières activités') : tr('recent_activity', 'Historique des rencontres')));
        function appendHistoryMatch(match, before) {
            const line = element('div', 'player-match');
            if (match.kind !== 'sighting') line.dataset.outcome = match.outcome || '';
            let label = outcomeLabel(match.outcome);
            if (match.kind === 'steam') {
                label = match.outcome ? outcomeLabel(match.outcome) : tr('steam_history_encounter', 'Joueur Steam rencontré');
                if (match.outcome && match.outcome_perspective === 'tracker') label = tr('pvp_tracker_result', 'Résultat du tracker') + ' : ' + label;
            }
            if (match.kind === 'sighting') {
                if (match.role === 'invader') label = match.relation === 'coinvader' ?
                    (match.event === 'died' ? tr('coinvader_died', 'Autre envahisseur mort') : tr('coinvader_arrived', 'Autre envahisseur arrivé')) :
                    (match.event === 'died' ? tr('invader_died', 'Envahisseur mort') : tr('invasion_detected', 'Invasion détectée'));
                else if (match.role === 'hunter') label = ({summoning: tr('hunter_summoning', 'Invocation de chasseur observée'), joined: tr('hunter_arrived', 'Chasseur arrivé'), left: tr('hunter_left', 'Chasseur reparti'), dismissed: tr('hunter_dismissed', 'Chasseur renvoyé'), died: tr('hunter_died', 'Chasseur mort'), completed: tr('hunter_objective_completed', 'Objectif du chasseur accompli')})[match.event] || tr('hunter_observed', 'Chasseur observé');
                else if (match.event === 'died') label = match.role === 'cooperator' ? tr('cooperator_died', 'Allié adverse mort') : tr('ally_died', 'Allié mort');
                else if (match.event === 'dismissed') label = match.role === 'cooperator' ? tr('cooperator_dismissed', 'Allié adverse renvoyé dans son monde') : tr('ally_dismissed', 'Allié renvoyé dans son monde');
                else if (match.event === 'left') label = match.role === 'cooperator' ? tr('cooperator_left', 'Allié adverse reparti') : tr('ally_left', 'Allié reparti');
                else label = match.role === 'cooperator' ? tr('cooperator_summoned', 'Allié adverse arrivé') : tr('summoned_ally', 'Allié invoqué');
                if (match.relation === 'opponent') label += ' · ' + tr('enemy_side', 'Camp adverse');
                if (match.relation === 'unknown') label += ' · ' + tr('unknown_side', 'Camp non déterminé');
            }
            const outcome = element('span', 'player-outcome');
            if (match.kind === 'participant_event') {
                const detail = participantEventDescription(match);
                const result = match.outcome === 'neutral' ? detail : outcomeLabel(match.outcome);
                outcome.appendChild(element('span', '', result));
                if (match.outcome !== 'neutral') outcome.appendChild(element('span', 'player-match-detail', detail));
                if (match.reporter_outcome && match.reporter_outcome !== 'neutral') {
                    outcome.appendChild(element('span', 'player-match-detail', tr('pvp_tracker_result', 'Résultat du tracker') + ' : ' + outcomeLabel(match.reporter_outcome)));
                }
                outcome.title = tr('pvp_inference_info', 'Rôle déduit par le tracker ; association non confirmée.');
            } else {
                outcome.appendChild(element('span', '', label));
            }
            line.appendChild(outcome);
            line.appendChild(element('span', '', modeLabel(match.mode, match.kind === 'participant_event')));
            let dateLabel = formatDate(match.date);
            if (Number.isSafeInteger(match.duration_seconds) && match.duration_seconds >= 0) dateLabel += ' · ' + match.duration_seconds + ' s';
            line.appendChild(element('span', '', dateLabel));
            if (Number.isSafeInteger(match.capture_id) && Array.isArray(player.capture_refs) && player.capture_refs.some(ref => ref.id === match.capture_id)) {
                const view = element('button', 'player-capture-link');
                view.type = 'button';
                view.title = tr('player_open_capture', 'Voir la capture');
                view.setAttribute('aria-label', view.title);
                const icon = document.createElement('img');
                icon.src = '/static/icon-camera-bronze.png';
                icon.alt = '';
                view.appendChild(icon);
                view.addEventListener('click', () => {
                    if (typeof window.openPlayerCapture === 'function') window.openPlayerCapture(player.capture_refs, match.capture_id);
                });
                line.appendChild(view);
            } else {
                const empty = element('span', 'player-capture-empty');
                empty.setAttribute('aria-hidden', 'true');
                line.appendChild(empty);
            }
            activities.insertBefore(line, before || null);
        }
        player.history.forEach(match => appendHistoryMatch(match));
        if (steamId && player.history_has_more && snapshot && snapshot !== 'legacy') {
            const historySnapshot = snapshot;
            const historyScope = activeScope();
            let historyOffset = player.history.length;
            const more = element('button', 'player-history-more', tr('history_more', 'Afficher les événements précédents'));
            const moreStatus = element('span', 'player-history-status');
            more.type = 'button';
            moreStatus.setAttribute('role', 'status');
            more.addEventListener('click', async () => {
                if (more.disabled || cardGeneration !== scopeGeneration || !card.isConnected) return;
                more.disabled = true;
                moreStatus.textContent = '';
                try {
                    const query = new URLSearchParams({snapshot: historySnapshot, offset: String(historyOffset), scope: historyScope});
                    const response = await fetch('/players/steam/' + steamId + '/history?' + query.toString());
                    if (cardGeneration !== scopeGeneration || !card.isConnected || activeScope() !== historyScope) return;
                    if (response.status === 409) {
                        loadPlayers(true);
                        return;
                    }
                    if (!response.ok) throw new Error('request');
                    const page = await response.json();
                    if (cardGeneration !== scopeGeneration || !card.isConnected || activeScope() !== historyScope) return;
                    if (!Array.isArray(page.history) || !Number.isSafeInteger(page.next_offset) || page.next_offset < historyOffset) throw new Error('response');
                    page.history.forEach(match => appendHistoryMatch(match, more));
                    historyOffset = page.next_offset;
                    if (!page.has_more) { more.remove(); moreStatus.remove(); }
                } catch (_) {
                    moreStatus.textContent = tr('history_action_error', 'L’opération a échoué. Réessayez.');
                } finally {
                    more.disabled = false;
                }
            });
            activities.append(more, moreStatus);
        }
        card.appendChild(history);
        return card;
    }

    function emptyMessage() {
        if (categoryFilter === 'tracker_user' && !trackerUserComplete) {
            return trackerUserPending && !trackerUserPollSuspended ?
                tr('online_steam_checking', 'Vérification…') :
                tr('online_steam_status_unavailable', 'Indisponible');
        }
        return totalPlayers ? tr('no_players_match', 'Aucun joueur ne correspond à cette recherche.') :
            tr('no_players_yet', 'Aucun joueur identifié pour le moment. Les pseudos apparaîtront ici lorsqu’ils seront reconnus en jeu.');
    }

    function statusMessage(text) {
        const status = element('div', 'players-empty', text);
        status.setAttribute('role', 'status');
        return status;
    }

    function updateEmptyMessage() {
        if (players.length || loading) return;
        const empty = list.querySelector('.players-empty');
        if (empty) empty.textContent = emptyMessage();
    }

    function render() {
        if (avatarObserver) avatarObserver.disconnect();
        list.replaceChildren();
        const visiblePlayers = restoreState ? restoreState.previousPlayers : players;
        if (!visiblePlayers.length) {
            list.appendChild(statusMessage(loading ? tr('players_loading', 'Chargement des joueurs…') : emptyMessage()));
            return;
        }
        const fragment = document.createDocumentFragment();
        visiblePlayers.forEach(player => fragment.appendChild(playerCard(player)));
        list.appendChild(fragment);
    }

    function commitRefreshedPlayers(state) {
        const previous = new Map(state.previousPlayers.map(player => [playerKey(player), player]));
        const cards = new Map(Array.from(list.querySelectorAll('.player-card'), card => [card.dataset.playerKey, card]));
        const top = scrollArea.getBoundingClientRect().top;
        const anchor = Array.from(cards.values()).find(card => card.getBoundingClientRect().bottom > top);
        const anchorOffset = anchor ? anchor.getBoundingClientRect().top - top : 0;
        const scrollTop = scrollArea.scrollTop;
        const focused = document.activeElement;
        const retained = new Set();
        const currentCategories = categoryVersion();
        const keys = new Set(players.map(playerKey));
        const removeAvatarObservers = card => {
            if (avatarObserver) card.querySelectorAll('[data-steam-avatar-id]').forEach(node => avatarObserver.unobserve(node));
        };
        Array.from(list.children).forEach(card => {
            if (!keys.has(card.dataset.playerKey)) {
                removeAvatarObservers(card);
                card.remove();
            }
        });
        let cursor = list.firstElementChild;
        players.forEach(player => {
            const key = playerKey(player);
            const existing = cards.get(key);
            const unchanged = existing && cardCategoryVersions.get(existing) === currentCategories &&
                JSON.stringify(previous.get(key)) === JSON.stringify(player);
            const card = unchanged ? existing : playerCard(player);
            if (!unchanged && existing) {
                card.open = existing.open;
                removeAvatarObservers(existing);
                existing.replaceWith(card);
                if (cursor === existing) cursor = card;
            }
            retained.add(card);
            if (card !== cursor) list.insertBefore(card, cursor);
            cursor = card.nextElementSibling;
        });
        Array.from(list.children).forEach(card => {
            if (retained.has(card)) return;
            removeAvatarObservers(card);
            card.remove();
        });
        if (!players.length) list.appendChild(statusMessage(emptyMessage()));
        const currentAnchor = anchor && Array.from(retained).find(card => card.dataset.playerKey === anchor.dataset.playerKey);
        scrollArea.scrollTop = currentAnchor
            ? scrollArea.scrollTop + currentAnchor.getBoundingClientRect().top - top - anchorOffset
            : scrollTop;
        if (focused && focused.isConnected && list.contains(focused) && document.activeElement !== focused) {
            focused.focus({preventScroll:true});
        }
        renderNotice();
    }

    function renderNotice() {
        const notice = unnamedCaptures ?
            (window.uiCurrentLanguage && window.uiCurrentLanguage() !== 'fra' ? tr('unnamed_captures', 'Captures sans pseudo reconnu :') + ' ' + unnamedCaptures :
             unnamedCaptures + (unnamedCaptures === 1 ? ' capture sans pseudo reconnu n’apparaît pas dans ce journal.' : ' captures sans pseudo reconnu n’apparaissent pas dans ce journal.')) : '';
        document.getElementById('players_notice').textContent = notice;
    }
    document.addEventListener('ui-language-change', function() {
        translateCategoryTools();
        if (!panel.hidden) { renderDirectoryStats(); renderNotice(); render(); }
    });

    function observeNextPage() {
        if (pageObserver) {
            pageObserver.unobserve(sentinel);
            if (hasMore && !panel.hidden) pageObserver.observe(sentinel);
        } else if (hasMore && !panel.hidden && scrollArea.scrollHeight - scrollArea.scrollTop <= scrollArea.clientHeight + 200) {
            loadNextPage();
        }
    }

    function loadPlayers(restoring) {
        if (restoring === true) {
            // Build the replacement snapshot off-screen. Keep the visible cards
            // and the original pagination state until every required page arrives.
            restoreState = restoreState || {count:players.length, previousPlayers:players,
                snapshot, nextOffset, hasMore, legacyPlayers, totalPlayers, filteredCount, restarts:0};
            restoreState.open = new Set(Array.from(list.querySelectorAll('.player-card[open]'), card => card.dataset.playerKey));
        } else {
            restoreState = null;
            snapshotTarget = requestedPlayer;
            trackerUserIdlePolls = 0;
            trackerUserPollSuspended = false;
        }
        ++lastRequest;
        snapshot = null;
        legacyPlayers = null;
        nextOffset = 0;
        hasMore = true;
        loading = false;
        players = [];
        if (pageObserver) pageObserver.unobserve(sentinel);
        if (!restoreState) {
            directoryStats = null;
            renderDirectoryStats();
            panel.scrollTop = 0;
            scrollArea.scrollTop = 0;
            if (avatarObserver) avatarObserver.disconnect();
            list.replaceChildren();
        }
        loadNextPage();
    }

    async function loadNextPage() {
        if (panel.hidden || loading || !hasMore) return;
        const generation = lastRequest;
        const first = !snapshot;
        const params = new URLSearchParams({limit:'30', offset:String(nextOffset)});
        params.set('scope', activeScope());
        if (snapshot) params.set('snapshot', snapshot);
        else {
            params.set('q', search.value.trim());
            params.set('filter', activeFilter);
            if (categoryFilter) params.set('category', categoryFilter);
            if (countryCode) params.set('country', countryCode);
            params.set('sort', sort.value);
            if (snapshotTarget) {
                params.set('target_id', snapshotTarget.id);
                params.set('target_name', snapshotTarget.name);
                params.set('target_source', snapshotTarget.source);
            }
        }
        loading = true;
        scrollArea.setAttribute('aria-busy', 'true');
        if (first && !restoreState) {
            list.replaceChildren(statusMessage(tr('players_loading', 'Chargement des joueurs…')));
        }
        try {
            let data;
            if (legacyPlayers !== null) {
                data = {snapshot:'legacy', players:legacyPlayers.slice(nextOffset, nextOffset + 30),
                    next_offset:Math.min(nextOffset + 30, legacyPlayers.length), has_more:nextOffset + 30 < legacyPlayers.length,
                    filtered_count:filteredCount, count:totalPlayers, unnamed_captures:unnamedCaptures,
                    has_summoning:hasSummoning, has_steam:hasSteam};
            } else {
                const response = await fetch('/players?' + params.toString());
                if (generation !== lastRequest || panel.hidden) return;
                if (response.status === 409 && snapshot) {
                    // A changing server must not cause an endless restart loop.
                    if (restoreState && ++restoreState.restarts > 1) throw new Error('snapshot');
                    loading = false;
                    loadPlayers(true);
                    return;
                }
                if (!response.ok) throw new Error('request');
                data = await response.json();
                if (generation !== lastRequest || panel.hidden) return;
                // A running older backend can expose its full list until its next restart.
                if (first && data.snapshot && !Array.isArray(data.countries)) {
                    const legacy = await fetch(scopedUrl('/players'));
                    if (!legacy.ok) throw new Error('request');
                    data = await legacy.json();
                    if (generation !== lastRequest || panel.hidden) return;
                }
            }
            // Old backends can still return their original unpaginated response.
            if (!data.snapshot) {
                const all = data.players || [];
                updateCountryFilter(all.map(p => p.steam && p.steam.country_code));
                const query = normalize(search.value.trim());
                const target = snapshotTarget;
                legacyPlayers = all.filter(p => (normalize(p.name).includes(query) || (Array.isArray(p.steam?.game_names) && p.steam.game_names.some(name => typeof name === 'string' && normalize(name).includes(query))) || (target && target.id && p.steam && String(p.steam.id) === target.id)) &&
                    (activeFilter === 'all' || (activeFilter === 'opponent' && p.relations.includes('opponent')) ||
                     (activeFilter === 'ally' && p.relations.includes('ally')) || (activeFilter === 'hunter' && p.roles.includes('hunter')) ||
                     (activeFilter === 'victory' && p.victories > 0) || (activeFilter === 'defeat' && p.defeats > 0) ||
                     (activeFilter === 'favourite' && p.favourite)) && (!categoryFilter || (Array.isArray(p.categories) ? p.categories.includes(categoryFilter) : p.category === categoryFilter)) &&
                    (!countryCode || p.steam && p.steam.country_code === countryCode));
                legacyPlayers.sort((a,b) => sort.value === 'matches' && a.total !== b.total ? b.total - a.total : sort.value === 'name' ? a.name.localeCompare(b.name, undefined, {sensitivity:'base'}) : b.last_seen.localeCompare(a.last_seen) || a.name.localeCompare(b.name));
                const matches = target ? legacyPlayers.filter(p => target.id ? p.steam && String(p.steam.id) === target.id : normalize(p.name) === normalize(target.name) &&
                    (target.source === 'steam' ? !!p.steam : target.source === 'game' ? !p.steam : true)) : [];
                if (matches.length === 1) {
                    legacyPlayers.splice(legacyPlayers.indexOf(matches[0]), 1);
                    legacyPlayers.unshift(matches[0]);
                }
                totalPlayers = all.length;
                filteredCount = legacyPlayers.length;
                unnamedCaptures = data.unnamed_captures || 0;
                hasSummoning = all.some(p => p.history.some(h => h.event === 'summoning'));
                hasSteam = all.some(p => !!p.steam);
                const summary = {count:filteredCount, victories:0, defeats:0, draws:0, activity_modes:{}};
                let complete = true;
                for (const player of legacyPlayers) {
                    for (const name of ['victories', 'defeats', 'draws']) summary[name] += player[name] || 0;
                    if (!player.activity_modes && player.history_total > player.history.length) complete = false;
                    for (const [mode, count] of Object.entries(activityModes(player))) {
                        summary.activity_modes[mode] = (summary.activity_modes[mode] || 0) + count;
                    }
                }
                if (!complete) summary.activity_modes = {};
                data = {snapshot:'legacy', players:legacyPlayers.slice(0, 30), next_offset:Math.min(30, legacyPlayers.length),
                    has_more:legacyPlayers.length > 30, filtered_count:filteredCount, count:totalPlayers,
                    unnamed_captures:unnamedCaptures, has_summoning:hasSummoning, has_steam:hasSteam,
                    summary, exact_match:matches.length === 1};
            }
            const previousTrackerRevision = trackerUserRevision;
            if (Array.isArray(data.countries)) updateCountryFilter(data.countries);
            const wasTrackerPending = trackerUserPending;
            const wasTrackerComplete = trackerUserComplete;
            const wasTrackerAvailable = trackerUserAvailable;
            updateTrackerUserState(data);
            if (previousTrackerRevision !== trackerUserRevision && previousTrackerRevision !== null) {
                loadCategories();
            } else if (wasTrackerPending !== trackerUserPending || wasTrackerComplete !== trackerUserComplete || wasTrackerAvailable !== trackerUserAvailable) {
                renderCategoryTags();
            }
            snapshot = data.snapshot;
            nextOffset = data.next_offset;
            hasMore = data.has_more;
            filteredCount = data.filtered_count;
            totalPlayers = data.count;
            unnamedCaptures = data.unnamed_captures;
            hasSummoning = data.has_summoning;
            hasSteam = data.has_steam;
            // A refreshed list and its charts become visible together. Later
            // pages of the same snapshot never change the displayed totals.
            const stats = first ? (data.summary || {count:data.count, victories:data.victories, defeats:data.defeats})
                : restoreState?.summary;
            const openingTarget = first && !restoreState && requestedPlayer && data.exact_match;
            if (restoreState) {
                if (first) restoreState.summary = stats;
                players.push(...data.players);
                data.players.forEach(player => restoreState.open.delete(playerKey(player)));
                loading = false;
                if (hasMore && (players.length < restoreState.count || restoreState.open.size)) {
                    queueMicrotask(loadNextPage);
                    return;
                }
                const restored = restoreState;
                restoreState = null;
                commitRefreshedPlayers(restored);
            } else if (first) {
                players = data.players;
                loading = false;
                renderNotice(); render();
                requestedPlayer = null;
            } else {
                players.push(...data.players);
                const fragment = document.createDocumentFragment();
                data.players.forEach(player => fragment.appendChild(playerCard(player)));
                list.appendChild(fragment);
                loading = false;
            }
            if (stats) {
                directoryStats = stats;
                shown.textContent = tr('players_shown', 'Joueurs affichés') + ' · ' + filteredCount;
                renderDirectoryStats();
            }
            if (openingTarget && players.length) {
                list.firstElementChild.open = true;
                list.firstElementChild.dataset.requestedPlayer = 'true';
                list.firstElementChild.scrollIntoView({block:'nearest'});
            }
            observeNextPage();
        } catch (_) {
            if (generation !== lastRequest || panel.hidden) return;
            loading = false;
            if (restoreState) {
                players = restoreState.previousPlayers;
                snapshot = restoreState.snapshot;
                nextOffset = restoreState.nextOffset;
                hasMore = restoreState.hasMore;
                legacyPlayers = restoreState.legacyPlayers;
                totalPlayers = restoreState.totalPlayers;
                filteredCount = restoreState.filteredCount;
                restoreState = null;
                document.getElementById('players_notice').textContent = tr('players_error', 'Impossible de charger les joueurs. Réessayez dans un instant.');
                if (pageObserver) pageObserver.unobserve(sentinel);
            } else if (first) {
                hasMore = false;
                list.replaceChildren(statusMessage(tr('players_error', 'Impossible de charger les joueurs. Réessayez dans un instant.')));
            } else if (pageObserver) {
                // Keep already displayed cards; retry only when the user scrolls.
                pageObserver.unobserve(sentinel);
            }
        } finally {
            if (generation === lastRequest) {
                loading = false;
                scrollArea.setAttribute('aria-busy', 'false');
            }
        }
    }

    function scheduleRefresh() {
        clearTimeout(refreshTimer);
        refreshTimer = setTimeout(function refresh() {
            if (panel.hidden) return;
            if (loading || restoreState) { refreshTimer = setTimeout(refresh, 300); return; }
            loadPlayers(true);
        }, 250);
    }

    function closePlayers() {
        closeFilterDialog();
        clearTimeout(refreshTimer);
        clearTimeout(trackerUserTimer);
        trackerUserTimer = null;
        trackerUserPending = false;
        trackerUserComplete = false;
        trackerUserAvailable = false;
        trackerUserPollFailures = 0;
        trackerUserIdlePolls = 0;
        trackerUserPollSuspended = false;
        trackerUserObservedRevision = null;
        trackerUserDeferred = false;
        restoreState = null;
        ++lastRequest;
        panel.hidden = true;
        menuButton.classList.remove('active');
        if (pageObserver) pageObserver.unobserve(sentinel);
        if (avatarObserver) avatarObserver.disconnect();
    }

    function resetCharacterView() {
        countryCode = '';
        countryFilter.close();
        updateCountryFilter([]);
        updateFilterIndicator();
        scopeGeneration++;
        ++lastRequest;
        clearTimeout(refreshTimer);
        clearTimeout(trackerUserTimer);
        trackerUserTimer = null;
        trackerUserPending = false;
        trackerUserComplete = false;
        trackerUserAvailable = false;
        trackerUserRevision = null;
        trackerUserPollFailures = 0;
        trackerUserIdlePolls = 0;
        trackerUserPollSuspended = false;
        trackerUserObservedRevision = null;
        trackerUserDeferred = false;
        loading = false;
        snapshot = null;
        legacyPlayers = null;
        players = [];
        list.replaceChildren();
        directoryStats = null;
        renderDirectoryStats();
        avatarQueue.length = 0;
        categoryButton.hidden = readOnly();
        categoryForm.hidden = true;
        if (!panel.hidden) loadCategories().then(() => { if (!panel.hidden) loadPlayers(); });
    }
    categoryButton.hidden = readOnly();
    window.addEventListener('tracker-data-scope-change', resetCharacterView);
    window.addEventListener('tracker-character-selection', function(event) {
        const next = event.detail && event.detail.id || null;
        if (next === selectedCharacter) return;
        selectedCharacter = next;
        resetCharacterView();
    });

    menuButton.addEventListener('click', function() {
        if (!panel.hidden) { closePlayers(); return; }
        ['menu_button_captures', 'menu_button_multi', 'menu_button_settings'].forEach(function(id) {
            const button = document.getElementById(id);
            if (button.classList.contains('active')) button.click();
        });
        panel.hidden = false;
        menuButton.classList.add('active');
        loadCategories().then(() => { if (!panel.hidden) loadPlayers(); });
    });
    window.openEncounteredPlayer = function(name, source, id) {
        if (!name && !id) return;
        clearTimeout(searchTimer);
        requestedPlayer = {name:String(name || ''), source:source || '', id:String(id || '')};
        search.value = name || '';
        activeFilter = 'all';
        categoryFilter = '';
        countryCode = '';
        updateCountryFilter();
        categorySelect.value = '';
        renderCategoryTags();
        panel.querySelectorAll('.players-filters .players-filter').forEach(function(item) {
            const active = item.dataset.filter === 'all';
            item.classList.toggle('active', active);
            item.setAttribute('aria-pressed', String(active));
        });
        if (panel.hidden) menuButton.click();
        else loadPlayers();
    };
    // Dominance is always scoped to the selected character; look up the exact
    // Steam profile even when its display name has changed since the encounter.
    window.openDominancePlayer = function(name, id) {
        if (typeof id !== 'string' || !/^[0-9]{17}$/.test(id)) return;
        if (window.trackerDataScope && typeof window.trackerDataScope.set === 'function') {
            window.trackerDataScope.set('current');
        }
        window.openEncounteredPlayer(typeof name === 'string' && name.trim() ? name : id, 'steam', id);
    };

    // Result sentences are supplied as escaped text; create the button in the
    // DOM so player names never become executable HTML.
    function linkCombatResults(root) {
        root.querySelectorAll('.combat-result-text[data-opponent]').forEach(function(result) {
            if (result.dataset.playerLinked) return;
            result.dataset.playerLinked = 'true';
            const name = result.dataset.opponent;
            if (!name) return;
            const walker = document.createTreeWalker(result, NodeFilter.SHOW_TEXT);
            let node;
            while ((node = walker.nextNode())) {
                const index = node.data.indexOf(name);
                if (index < 0) continue;
                const link = element('button', 'encounter-player-link', name);
                link.type = 'button';
                link.addEventListener('click', () => window.openEncounteredPlayer(name, result.dataset.opponentSource));
                node.replaceWith(document.createTextNode(node.data.slice(0, index)), link, document.createTextNode(node.data.slice(index + name.length)));
                break;
            }
        });
    }
    const liveResults = document.querySelector('.cadreStats');
    if (liveResults) {
        linkCombatResults(liveResults);
        new MutationObserver(() => linkCombatResults(liveResults)).observe(liveResults, {childList:true, subtree:true});
    }
    ['menu_button_captures', 'menu_button_multi', 'menu_button_settings', 'menu_button_history', 'menu_button_info', 'start'].forEach(function(id) {
        document.getElementById(id).addEventListener('click', closePlayers);
    });
    resetFilters.addEventListener('click', function() {
        clearTimeout(searchTimer);
        searchTimer = null;
        search.value = '';
        requestedPlayer = null;
        activeFilter = 'all';
        categoryFilter = '';
        categorySelect.value = '';
        countryCode = '';
        countryFilter.close();
        updateCountryFilter();
        panel.querySelectorAll('.players-filters .players-filter').forEach(item => {
            const active = item.dataset.filter === 'all';
            item.classList.toggle('active', active);
            item.setAttribute('aria-pressed', String(active));
        });
        renderCategoryTags();
        loadPlayers();
    });
    search.addEventListener('input', function() {
        requestedPlayer = null;
        updateFilterIndicator();
        clearTimeout(searchTimer);
        searchTimer = setTimeout(loadPlayers, 200);
    });
    sort.addEventListener('change', function() { requestedPlayer = null; loadPlayers(); });
    scrollArea.addEventListener('scroll', function() {
        if (scrollArea.scrollHeight - scrollArea.scrollTop <= scrollArea.clientHeight + 200) loadNextPage();
    });
    panel.querySelectorAll('.players-filters .players-filter').forEach(function(button) {
        button.addEventListener('click', function() {
            activeFilter = button.dataset.filter;
            updateFilterIndicator();
            panel.querySelectorAll('.players-filters .players-filter').forEach(function(item) {
                const active = item === button;
                item.classList.toggle('active', active);
                item.setAttribute('aria-pressed', String(active));
            });
            requestedPlayer = null;
            loadPlayers();
        });
    });
    $(document).ajaxSuccess(function(event, xhr, settings) {
        if (!panel.hidden && settings.url === '/capture') scheduleRefresh();
        if (settings.url === '/interval' && xhr.responseJSON && Number.isInteger(xhr.responseJSON.sightings_revision)) {
            const revision = xhr.responseJSON.sightings_revision;
            if (!panel.hidden && lastRevision !== null && revision !== lastRevision) scheduleRefresh();
            lastRevision = revision;
        }
    });
})();
