// Older cached templates may not include the early diagnostics script yet.
(function () {
    if (window.trackerBrowserDiagnosticsReady || document.querySelector('script[src*="/browser-diagnostics.js"]')) return;
    const script = document.createElement('script');
    script.src = '/static/browser-diagnostics.js';
    document.head.appendChild(script);
})();

// Load current styles even when the server cached an older template.
['sidebar-notifications.css', 'event-banners.css', 'sidebar-minimal-grace.css', 'character-data-scope.css',
 'online-leaderboard.css', 'tracker-pages.css'].forEach(function (filename) {
    const path = '/static/' + filename;
    const exists = Array.from(document.querySelectorAll('link[rel="stylesheet"]')).some(function (link) {
        return new URL(link.href, document.baseURI).pathname === path;
    });
    if (!exists) {
        const link = document.createElement('link');
        link.rel = 'stylesheet';
        link.href = path;
        document.head.appendChild(link);
    }
});

// Local data pages always describe the selected character. Old servers must
// not silently present shared data as character-specific.
(function () {
    let supported = false, selected = false, legacyBackend = false;
    let statusTimer, statusSerial = 0, serverOwner;
    const controls = [];
    let chartNote = null;
    const tr = (key, fallback) => window.uiT ? window.uiT(key, fallback) : fallback;
    function render() {
        controls.forEach(function (control) {
            control.root.hidden = !legacyBackend;
            control.notice.textContent = tr('character_data_scope_restart', 'Redémarrez le tracker pour séparer les données par personnage. Elles sont encore partagées tant que l’ancienne version fonctionne.');
        });
        if (chartNote) {
            chartNote.hidden = !legacyBackend;
            chartNote.textContent = tr('character_data_scope_restart', 'Redémarrez le tracker pour séparer les données par personnage. Elles sont encore partagées tant que l’ancienne version fonctionne.');
        }
    }
    window.trackerDataScope = {get:() => 'current', set:() => {}, supported:() => supported, refresh:() => loadStatus()};
    function add(host, prepend) {
        if (!host) return;
        const root = document.createElement('div'); root.className = 'character-data-scope'; root.hidden = true;
        const notice = document.createElement('p'); notice.className = 'character-data-scope-notice';
        root.append(notice);
        if (prepend) host.prepend(root); else host.appendChild(root);
        controls.push({root:root, notice:notice});
    }
    function loadStatus() {
        window.clearTimeout(statusTimer);
        const serial = ++statusSerial;
        let oldServer = false;
        fetch('/character-data-scope-status', {credentials:'same-origin', cache:'no-store'})
            .then(response => {
                if (response.status === 404) {
                    oldServer = true;
                    if (serial === statusSerial) { legacyBackend = true; render(); }
                }
                return response.ok ? response.json() : null;
            })
            .then(data => {
                if (serial !== statusSerial || !data || data.supported !== true || typeof data.selected !== 'boolean') return;
                if (Object.prototype.hasOwnProperty.call(data, 'character_id')) {
                    const owner = data.character_id;
                    if (owner !== null && typeof owner !== 'string') return;
                    // A selection in another browser tab affects the single
                    // local tracker. Reload all page data rather than mixing
                    // the old identity with the new one's results.
                    if ((serverOwner !== undefined && serverOwner !== owner) ||
                            (window.trackerSelectedCharacter && window.trackerSelectedCharacter.id !== owner)) {
                        invalidateDisplayedStats();
                        window.dispatchEvent(new CustomEvent('tracker-stats-identity-invalid'));
                        window.location.reload();
                        return;
                    }
                    serverOwner = owner;
                }
                supported = true;
                legacyBackend = false;
                selected = window.trackerSelectedCharacter === undefined ? data.selected : !!window.trackerSelectedCharacter;
                render();
            }).catch(() => {}).finally(() => {
                if (serial === statusSerial && !oldServer) {
                    const stats = document.getElementById('stats_panel');
                    statusTimer = window.setTimeout(loadStatus, stats && !stats.hidden ? 1000 : 5000);
                }
            });
    }
    function mount() {
        add(document.querySelector('.capture-toolbar'));
        add(document.querySelector('#players_panel .players-controls'));
        add(document.querySelector('#history_panel .history-controls'));
        add(document.querySelector('.history-archives'), true);
        const graph = document.querySelector('#stats_panel .stats-graph');
        if (graph) {
            // Remove the old explanatory note from cached templates without
            // affecting the distinct notes on the other statistics charts.
            graph.querySelectorAll('[data-i18n="stats_capture_explanation"]').forEach(note => note.remove());
            chartNote = document.createElement('p');
            chartNote.className = 'stats-chart-note';
            chartNote.hidden = true;
            const heading = graph.querySelector('h2');
            if (heading) heading.after(chartNote); else graph.prepend(chartNote);
        }
        render();
        loadStatus();
        const stats = document.getElementById('stats_panel');
        if (stats) new MutationObserver(function () {
            if (!stats.hidden) loadStatus();
        }).observe(stats, {attributes:true, attributeFilter:['hidden']});
    }
    document.addEventListener('ui-language-change', render);
    window.addEventListener('tracker-character-selection', function (event) {
        const next = event.detail && typeof event.detail.id === 'string' ? event.detail.id : null;
        selected = !!next;
        render();
        if (!supported && selected) loadStatus();
    });
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount, {once:true});
    else mount();
})();

// Add shortcut actions even when the running server has an older cached template.
(function () {
    const settings = document.querySelector('.contente_settings[setting="0"]');
    if (!settings || settings.querySelector('#shortcut_desktop')) return;
    const tr = (key, fallback) => window.uiT ? window.uiT(key, fallback) : fallback;
    const messages = {
        created:['shortcut_created', 'Raccourci créé.'],
        already_available:['shortcut_already_available', 'L’application est déjà disponible dans le menu Démarrer.'],
        already_exists:['shortcut_already_exists', 'Un fichier portant ce nom existe déjà.'],
        unavailable:['shortcut_unavailable', 'Cette option n’est pas disponible sur cet appareil.'],
        failed:['shortcut_error', 'Impossible de créer le raccourci. Réessayez.']
    };
    const actions = [
        {target:'desktop', label:'shortcut_desktop_label', fallback:'Raccourci sur le bureau'},
        {target:'start_menu', label:'shortcut_start_menu_label', fallback:'Raccourci dans le menu Démarrer'}
    ];
    actions.forEach(function (action) {
        const row = document.createElement('div'); row.className = 'form_single shortcut-setting';
        const label = document.createElement('span'); label.className = 'form_single_left'; label.id = 'shortcut_' + action.target + '_label';
        const right = document.createElement('div'); right.className = 'form_single_right';
        const button = document.createElement('button'); button.type = 'button'; button.id = 'shortcut_' + action.target;
        button.setAttribute('aria-labelledby', label.id + ' ' + button.id);
        const status = document.createElement('span'); status.id = button.id + '_status'; status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
        button.setAttribute('aria-describedby', status.id);
        right.append(button, status); row.append(label, right); settings.appendChild(row);
        action.labelElement = label; action.button = button; action.statusElement = status; action.result = null; action.busy = false;
        button.addEventListener('click', async function () {
            if (action.busy) return;
            action.busy = true; action.result = null; render();
            try {
                const response = await fetch('/shortcuts', {method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json'}, body:JSON.stringify({target:action.target})});
                const data = await response.json().catch(() => ({}));
                if (response.ok && data.ok === true && (data.status === 'created' || data.status === 'already_available')) action.result = data.status;
                else if (data.error === 'already_exists' || data.error === 'unavailable') action.result = data.error;
                else action.result = response.status === 404 ? 'unavailable' : 'failed';
            } catch (_) { action.result = 'failed'; }
            finally { action.busy = false; render(); }
        });
    });
    function render() {
        actions.forEach(function (action) {
            action.labelElement.textContent = tr(action.label, action.fallback);
            action.button.textContent = action.busy ? tr('shortcut_creating', 'Création…') : tr('shortcut_create', 'Créer');
            action.button.disabled = action.busy;
            const message = messages[action.result];
            action.statusElement.textContent = message ? tr(message[0], message[1]) : '';
        });
    }
    document.addEventListener('ui-language-change', render);
    render();
})();

// Adapt a running server's cached settings template before binding the tabs.
(function () {
    const nav = document.querySelector('.contente_header_settings');
    const parent = document.querySelector('.cadre_settings_sub');
    if (!nav || !parent) return;
    // Normalize older server-cached templates before binding click handlers.
    nav.querySelectorAll('.btn_menu_settings[menu]').forEach(function (oldTab) {
        let tab = oldTab;
        if (oldTab.tagName !== 'BUTTON') {
            tab = document.createElement('button');
            Array.from(oldTab.attributes).forEach(attribute => tab.setAttribute(attribute.name, attribute.value));
            while (oldTab.firstChild) tab.appendChild(oldTab.firstChild);
            oldTab.replaceWith(tab);
        }
        tab.type = 'button';
        const key = tab.dataset.i18nAria || tab.dataset.i18nTitle;
        const fallback = tab.dataset.i18nAriaFr || tab.dataset.i18nTitleFr || tab.title || tab.textContent.trim();
        if (key && !tab.dataset.i18nAria) tab.dataset.i18nAria = key;
        if (fallback && !tab.dataset.i18nAriaFr) tab.dataset.i18nAriaFr = fallback;
        if (!tab.getAttribute('aria-label') && fallback) tab.setAttribute('aria-label', window.uiT && key ? window.uiT(key, fallback) : fallback);
    });
    // Add Notifications for a server still serving a cached settings template.
    if (!nav.querySelector('[menu="10"]')) {
        const tab = document.createElement('button');
        tab.type = 'button'; tab.className = 'btn_menu_settings notifications-settings-tab';
        tab.setAttribute('menu', '10');
        tab.dataset.i18nAria = 'settings_tab_notifications';
        tab.dataset.i18nAriaFr = 'Notifications';
        tab.setAttribute('aria-label', window.uiT ? window.uiT('settings_tab_notifications', 'Notifications') : 'Notifications');
        const icon = document.createElement('img'); icon.src = '/static/icon-notifications-bronze.svg'; icon.alt = '';
        tab.appendChild(icon);
        const generalTab = nav.querySelector('[menu="0"]');
        nav.insertBefore(tab, generalTab ? generalTab.nextSibling : nav.firstChild);
    }
    let notificationSettings = parent.querySelector('.contente_settings[setting="10"]');
    if (!notificationSettings) {
        notificationSettings = document.createElement('section');
        notificationSettings.className = 'contente_settings hide notification-settings';
        notificationSettings.setAttribute('setting', '10');
        notificationSettings.dataset.i18nAria = 'settings_tab_notifications';
        notificationSettings.dataset.i18nAriaFr = 'Notifications';
        notificationSettings.setAttribute('aria-label', window.uiT ? window.uiT('settings_tab_notifications', 'Notifications') : 'Notifications');
        const generalSettings = parent.querySelector('.contente_settings[setting="0"]');
        if (generalSettings) generalSettings.after(notificationSettings);
        else parent.appendChild(notificationSettings);
    }
    const generalSettings = parent.querySelector('.contente_settings[setting="0"]');
    if (generalSettings) {
        ['notify_monitor_error', 'notify_game_hidden', 'notify_monitor_stop', 'tracking_notifications_status',
         'sound_defense_invader', 'sound_arena_assembled', 'sound_invasion_started', 'sound_effect', 'sound_notifications_status'].forEach(function (id) {
            const element = generalSettings.querySelector('#' + id);
            if (!element) return;
            if (id === 'sound_defense_invader') {
                const title = generalSettings.querySelector('.sound-settings-title');
                if (title) notificationSettings.appendChild(title);
            }
            notificationSettings.appendChild(element.closest('.form_single') || element);
        });
    }
    if (!nav.querySelector('[menu="8"]')) {
        const tab = document.createElement('button');
        tab.type = 'button'; tab.className = 'btn_menu_settings overlay-settings-tab';
        tab.setAttribute('menu', '8');
        tab.dataset.i18nTitle = tab.dataset.i18nAria = 'settings_overlay_section';
        tab.dataset.i18nTitleFr = tab.dataset.i18nAriaFr = 'Overlay en jeu';
        tab.title = window.uiT ? window.uiT('settings_overlay_section', 'Overlay en jeu') : 'Overlay en jeu';
        tab.setAttribute('aria-label', tab.title);
        const icon = document.createElement('img'); icon.src = '/static/icon-overlay-bronze.svg'; icon.alt = '';
        tab.appendChild(icon);
        nav.insertBefore(tab, nav.querySelector('[menu="3"]'));
    }
    let section = parent.querySelector('.contente_settings[setting="8"]');
    if (!section) {
        section = document.createElement('section');
        section.className = 'contente_settings hide overlay-settings'; section.setAttribute('setting', '8');
        section.dataset.i18nAria = 'settings_overlay_section'; section.dataset.i18nAriaFr = 'Overlay en jeu';
        section.setAttribute('aria-label', window.uiT ? window.uiT('settings_overlay_section', 'Overlay en jeu') : 'Overlay en jeu');
        const control = document.getElementById('game_overlay_enabled');
        if (control) section.appendChild(control.closest('.form_single'));
        else section.innerHTML = '<div class="form_single"><label class="form_single_left" for="game_overlay_enabled" data-i18n="game_overlay_enabled" data-i18n-fr="Overlay en jeu">Overlay en jeu</label><div class="form_single_right"><input type="checkbox" id="game_overlay_enabled" disabled><span id="game_overlay_status" role="status" aria-live="polite"></span></div></div>';
        parent.insertBefore(section, parent.querySelector('.contente_settings[setting="3"]'));
    }
    // Keep the data tab available with an older server-cached template too.
    if (!nav.querySelector('[menu="9"]')) {
        const tab = document.createElement('button');
        tab.type = 'button'; tab.className = 'btn_menu_settings data-settings-tab';
        tab.setAttribute('menu', '9');
        tab.dataset.i18nTitle = tab.dataset.i18nAria = 'settings_tab_data';
        tab.dataset.i18nTitleFr = tab.dataset.i18nAriaFr = 'Données du tracker';
        tab.title = window.uiT ? window.uiT('settings_tab_data', 'Données du tracker') : 'Données du tracker';
        tab.setAttribute('aria-label', tab.title);
        const icon = document.createElement('img'); icon.src = '/static/icon-data-bronze.png'; icon.alt = '';
        tab.appendChild(icon);
        nav.insertBefore(tab, nav.querySelector('[menu="6"]'));
    }
    const dataIcon = nav.querySelector('.data-settings-tab img');
    if (dataIcon) {
        dataIcon.src = '/static/icon-data-bronze.png';
        if (!dataIcon.parentElement.classList.contains('data-settings-icon')) {
            const holder = document.createElement('span');
            holder.className = 'data-settings-icon';
            dataIcon.replaceWith(holder);
            holder.appendChild(dataIcon);
        }
    }
    if (!parent.querySelector('.contente_settings[setting="9"]')) {
        const dataSection = document.createElement('section');
        dataSection.className = 'contente_settings hide data-settings';
        dataSection.setAttribute('setting', '9');
        dataSection.dataset.i18nAria = 'settings_tab_data';
        dataSection.dataset.i18nAriaFr = 'Données du tracker';
        dataSection.setAttribute('aria-label', window.uiT ? window.uiT('settings_tab_data', 'Données du tracker') : 'Données du tracker');
        parent.insertBefore(dataSection, parent.querySelector('.contente_settings[setting="6"]'));
    }
    const dataSettings = parent.querySelector('.contente_settings[setting="9"]');
    ['retention_captures', 'retention_steam'].forEach(function (id) {
        const select = document.getElementById(id);
        const row = select && select.closest('.form_single');
        if (!row || dataSettings.contains(row)) return;
        const container = document.createElement('div');
        container.className = 'data-retention-row';
        container.dataset.retentionKind = id;
        container.appendChild(row);
        dataSettings.insertBefore(container, dataSettings.firstChild);
    });
    function syncSettingsButtons() {
        nav.querySelectorAll('button.btn_menu_settings[menu]').forEach(function (tab) {
            tab.setAttribute('aria-pressed', String(tab.classList.contains('active_setting')));
        });
    }
    new MutationObserver(syncSettingsButtons).observe(nav, {subtree:true, childList:true, attributes:true, attributeFilter:['class']});
    syncSettingsButtons();
    // Later scripts insert the interface selector and migrate older settings rows.
    // Group them once they are in place, without changing the tab order or breadcrumb.
    document.addEventListener('DOMContentLoaded', function () {
        function heading(section, key, french, before) {
            const root = parent.querySelector('.contente_settings[setting="' + section + '"]');
            if (!root || root.querySelector('[data-i18n="' + key + '"]')) return;
            const target = before ? root.querySelector(before)?.closest('.form_single') : root.firstElementChild;
            if (!target) return;
            const title = document.createElement(before ? 'h3' : 'h2');
            title.className = before ? 'settings-group-title' : 'settings-scene-title';
            title.dataset.i18n = key;
            title.dataset.i18nFr = french;
            title.textContent = window.uiT ? window.uiT(key, french) : french;
            target.before(title);
        }
        heading(0, 'settings_languages', 'Langues');
        heading(0, 'settings_startup', 'Démarrage', '#auto_game_start');
        heading(0, 'settings_shortcuts', 'Raccourcis', '#shortcut_desktop');
        heading(10, 'settings_tracking_alerts', 'Alertes du suivi');
        heading(1, 'settings_screen', 'Écran et interface');
        heading(3, 'settings_identity', 'Avatar et légende');
        heading(9, 'settings_retention', 'Conservation des données');
        heading(6, 'settings_health', 'État du tracker');
        dataSettings.querySelectorAll('.data-retention-row .form_single_right > p').forEach(function (note) {
            note.closest('.form_single').appendChild(note);
        });
    }, {once:true});
    // A template cached before the overlay existed has no script tag for it.
    document.addEventListener('DOMContentLoaded', function () {
        if (document.querySelector('script[src*="/overlay-settings.js"]')) return;
        const script = document.createElement('script'); script.src = '/static/overlay-settings.js'; document.body.appendChild(script);
    }, {once:true});
})();

// Keep graph labels as readable as the rest of the interface.
Chart.defaults.font.size = 18;
Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
Chart.defaults.plugins.tooltip.backgroundColor = '#201d17';
Chart.defaults.plugins.tooltip.borderColor = '#8b754e';
Chart.defaults.plugins.tooltip.borderWidth = 1;
Chart.defaults.plugins.tooltip.bodyColor = '#f3e5c7';
Chart.defaults.plugins.tooltip.boxPadding = 5;
Chart.defaults.plugins.tooltip.padding = 10;

// TRACKER_ACTION_START
// A server already running before this update still exposes these actions via GET.
function sendTrackerAction(jquery, options) {
    const originalError = options.error;
    return jquery.ajax(Object.assign({}, options, {type:'POST', error:function (xhr, status, error) {
        if (xhr && xhr.status === 405) {
            jquery.ajax(Object.assign({}, options, {type:'GET'}));
        } else if (originalError) {
            originalError(xhr, status, error);
        }
    }}));
}
// TRACKER_ACTION_END

// Garde l’ordre du menu à jour même avec un modèle HTML déjà en cache.
$('#menu_button_info').insertAfter('#menu_button_multi');

// Keep the existing click paths and expose their state to keyboard users.
// Information and Character already manage their own dialog/menu keys.
document.querySelectorAll('.main-menu > li[id]:not(#menu_button_information)').forEach(function(item) {
    item.tabIndex = 0;
    item.setAttribute('role', 'button');
    const state = item.id === 'start' ? 'aria-pressed' : 'aria-expanded';
    const update = () => item.setAttribute(state, String(item.classList.contains('active')));
    update();
    new MutationObserver(update).observe(item, {attributes:true, attributeFilter:['class']});
    item.addEventListener('keydown', function(event) {
        if (event.target !== item || event.altKey || event.ctrlKey || event.metaKey ||
            (event.key !== 'Enter' && event.key !== ' ')) return;
        event.preventDefault();
        if (!event.repeat) item.click();
    });
});

// Older pages cached by the running server receive the same separate scroll area.
const captureContainer = document.querySelector('.captures-panel');
// Replace the old result buttons when the running server has a cached template.
const oldCaptureChoices = captureContainer && captureContainer.querySelector('.choice_capture');
if (oldCaptureChoices && !captureContainer.querySelector('#capture_result')) {
    const label = document.createElement('label');
    label.className = 'capture-result-label';
    label.innerHTML = '<select id="capture_result" aria-label="Résultat des captures" data-i18n-aria="capture_result_label"><option value="all" data-i18n="capture_all_results">Tous les résultats</option><option value="victory_text" data-i18n="victories">Victoires</option><option value="defeat_text" data-i18n="defeats">Défaites</option><option value="egality_text" data-i18n="draw">Égalité</option></select>';
    oldCaptureChoices.replaceWith(label);
}
if (captureContainer && !captureContainer.querySelector('.capture-scroll')) {
    const scrollArea = document.createElement('div');
    scrollArea.className = 'capture-scroll';
    Array.from(captureContainer.children).forEach(function(child) {
        if (!child.classList.contains('capture-toolbar')) scrollArea.appendChild(child);
    });
    captureContainer.appendChild(scrollArea);
}

// Keep the home prompt available when the running server has an older template cached.
// Do not retain the home screen after it is removed when tracking starts.
{
    const homeLogo = document.querySelector('.presentation .img_eldenring');
    // Create decorative embers here so they also work with a cached HTML template.
    if (homeLogo && !homeLogo.querySelector('.home-embers')) {
        const embers = document.createElement('div');
        embers.className = 'home-embers';
        embers.setAttribute('aria-hidden', 'true');
        function varyEmber(ember) {
            ember.style.setProperty('--ember-x', (Math.random() * 100).toFixed(2) + '%');
            ember.style.setProperty('--ember-sway', ((5 + Math.random() * 13) * (Math.random() < .5 ? -1 : 1)).toFixed(1) + 'px');
            ember.style.setProperty('--ember-size', (2 + Math.random() * 1.5).toFixed(1) + 'px');
        }
        for (let index = 0; index < 16; index++) {
            const ember = document.createElement('span');
            const duration = 13 + Math.random() * 9;
            const swayDuration = 2.8 + Math.random() * 2.8;
            ember.className = 'home-ember';
            varyEmber(ember);
            ember.style.setProperty('--ember-duration', duration.toFixed(2) + 's');
            ember.style.setProperty('--ember-delay', (-Math.random() * duration).toFixed(2) + 's');
            ember.style.setProperty('--ember-sway-duration', swayDuration.toFixed(2) + 's');
            ember.style.setProperty('--ember-sway-delay', (-Math.random() * swayDuration).toFixed(2) + 's');
            embers.appendChild(ember);
        }
        embers.addEventListener('animationiteration', function (event) {
            if (event.animationName === 'home-ember-rise' && event.target.classList.contains('home-ember')) {
                varyEmber(event.target);
            }
        });
        homeLogo.appendChild(embers);
    }
    if (homeLogo && !homeLogo.querySelector('.home-start-prompt')) {
        const prompt = document.createElement('button');
        prompt.type = 'button'; prompt.className = 'home-start-prompt'; prompt.hidden = true;
        prompt.dataset.i18n = 'home_start_prompt'; prompt.textContent = 'Appuyer sur Start pour commencer';
        homeLogo.appendChild(prompt);
    }
}
document.querySelector('.presentation')?.addEventListener('click', function () {
    const start = document.getElementById('start');
    if (start && !start.classList.contains('active')) start.click();
});

$( document ).ready(function() {
    setTimeout(function() { 
        init();
    }, 500);
  
});

      function loaderInit(){  
        // $(".sprit div").fadeOut();
        $(".sprit .main").fadeOut();
        const containerWidth = $(".sprit").parent().width();
        let val = 100;
        const imageWidth = 16352, frames = 23, frameWidth = imageWidth / frames;
        const newWidth = Math.ceil((containerWidth - frameWidth) * frames) + imageWidth + (frameWidth * 2);
      
       
        let logoStarted = false;
        function startLogoFade() {
            if (logoStarted) return;
            logoStarted = true;
            $(".img_eldenring").css("display", "flex");
            requestAnimationFrame(function () {
                requestAnimationFrame(function () {
                    document.querySelector('.presentation .img_eldenring')?.classList.add('logo-ready');
                });
            });
        }
        const myloader = setInterval(loader, 60);
            function loader() {
                
                if(val >= -1){
                $(".sprit").css("background-position", val+"% 50%").css("background-size", newWidth+"px 100% ");
                val -= 4.54;
                    if (val <= 9) startLogoFade();
                    if(val > 50 && $(".app-header").css("opacity") != "1" && $(".app-header").css("opacity") != 1){
                    $(".app-header").css("opacity","1");
                  
                   
                    }
                } else {
            
                clearInterval(myloader);
                $(".sprit").remove();
                startLogoFade();
                setTimeout(function () {
                    const prompt = document.querySelector('.home-start-prompt');
                    if (prompt && !document.getElementById('start').classList.contains('active')) {
                        prompt.hidden = false;
                        requestAnimationFrame(function () {
                            requestAnimationFrame(function () {
                                if (prompt.isConnected && !document.getElementById('start').classList.contains('active')) prompt.classList.add('is-ready');
                            });
                        });
                    }
                }, 500);
                
                }
            }
            
}






var notify_top = 0;

let previewImageRequest = 0;
let previewPollGeneration = 0;
let previewPollTimer = null;
let previewStatusVersion = 0;
let previewNotification = null;
const livePreviewBox = document.querySelector('.live-preview');
let previewNotificationOutline = livePreviewBox && livePreviewBox.querySelector('.live-preview-notification');
if (livePreviewBox && !previewNotificationOutline) {
    previewNotificationOutline = document.createElement('span');
    previewNotificationOutline.className = 'live-preview-notification';
    previewNotificationOutline.setAttribute('aria-hidden', 'true');
    previewNotificationOutline.hidden = true;
    livePreviewBox.appendChild(previewNotificationOutline);
}

function positionPreviewNotification() {
    const image = livePreviewBox && livePreviewBox.querySelector('img');
    const marker = previewNotificationOutline;
    if (!marker) return;
    const box = previewNotification && previewNotification.box;
    if (!image || !livePreviewBox.classList.contains('has-image') || !previewNotification ||
        String(previewNotification.frame) !== image.dataset.previewRevision ||
        !Array.isArray(box) || box.length !== 4 || !box.every(value => Number.isFinite(value) && value >= 0 && value <= 1) ||
        box[0] >= box[2] || box[1] >= box[3] || !image.naturalWidth || !image.naturalHeight) {
        marker.hidden = true;
        return;
    }
    const frame = image.getBoundingClientRect();
    const container = livePreviewBox.getBoundingClientRect();
    const scale = Math.min(frame.width / image.naturalWidth, frame.height / image.naturalHeight);
    const width = image.naturalWidth * scale, height = image.naturalHeight * scale;
    marker.style.left = (frame.left - container.left + (frame.width - width) / 2 + box[0] * width) + 'px';
    marker.style.top = (frame.top - container.top + (frame.height - height) / 2 + box[1] * height) + 'px';
    marker.style.width = ((box[2] - box[0]) * width) + 'px';
    marker.style.height = ((box[3] - box[1]) * height) + 'px';
    marker.hidden = false;
}
if (livePreviewBox && window.ResizeObserver) new ResizeObserver(positionPreviewNotification).observe(livePreviewBox);
window.addEventListener('resize', positionPreviewNotification);

function updateLivePreview(capture, detected, revision, notification) {
    const box = document.querySelector('.live-preview');
    const image = box && box.querySelector('img');
    if (!image) return;
    previewNotification = detected ? notification : null;
    positionPreviewNotification();
    image.dataset.detected = detected ? '1' : '0';
    if (!image.dataset.previewBound) {
        image.dataset.previewBound = '1';
        image.addEventListener('load', function() {
            image.dataset.previewRevision = image.dataset.pendingPreviewRevision;
            box.classList.toggle('has-image', image.dataset.detected === '1' && image.naturalWidth > 0);
            positionPreviewNotification();
        });
        image.addEventListener('error', function() { box.classList.remove('has-image'); positionPreviewNotification(); });
    }
    if (!detected || !capture) {
        previewImageRequest++;
        box.classList.remove('has-image');
        positionPreviewNotification();
        return;
    }
    const source = 'data:image/jpg;base64,' + capture;
    if (image.getAttribute('src') === source && image.complete && image.naturalWidth > 0) {
        box.classList.add('has-image');
        image.dataset.previewRevision = String(revision);
        positionPreviewNotification();
        return;
    }
    const request = ++previewImageRequest;
    const next = new Image();
    next.onload = function() {
        if (request === previewImageRequest && image.dataset.detected === '1') {
            image.dataset.pendingPreviewRevision = String(revision);
            image.src = source;
        }
    };
    next.onerror = function() {
        if (request === previewImageRequest) { box.classList.remove('has-image'); positionPreviewNotification(); }
    };
    next.src = source;
}

function stopPreviewPolling() {
    previewPollGeneration++;
    clearTimeout(previewPollTimer);
    previewNotification = null;
    positionPreviewNotification();
}

function startPreviewPolling() {
    stopPreviewPolling();
    const generation = previewPollGeneration;
    let revision = -1;
    let latestCapture = '';
    let lastDetected = null;
    let lastBoxVersion = null;
    async function poll() {
        let delay = 0;
        try {
            const params = new URLSearchParams({after:String(revision), wait:'1'});
            if (lastDetected !== null) params.set('detected', lastDetected ? '1' : '0');
            if (lastBoxVersion !== null) params.set('boxAfter', String(lastBoxVersion));
            if (!sidebarMonitorReady) params.set('ready', '0');
            const requestedGameWindowStatusVersion = gameWindowStatusVersion;
            const response = await fetch('/live-preview?' + params.toString(), {cache:'no-store'});
            if (!response.ok) throw new Error('request');
            const data = await response.json();
            if (generation !== previewPollGeneration) return;
            if (data.monitorRunning === true && data.monitorReady === true && sidebarTracking) {
                sidebarMonitorReady = true;
                if (requestedGameWindowStatusVersion === gameWindowStatusVersion && typeof data.gameRunning === 'boolean') {
                    sidebarGameRunning = data.gameRunning;
                    if (data.gameRunning) sidebarSessionGameSeen = true;
                    gameWindowStatusVersion++;
                }
                renderSidebar();
                renderMonitorStatus();
            }
            const detected = data.gameDetected === true;
            const changed = data.revision !== revision || detected !== lastDetected ||
                (typeof data.boxVersion === 'number' && data.boxVersion !== lastBoxVersion);
            revision = data.revision;
            if (data.capture !== null) latestCapture = data.capture;
            if (changed) {
                updateLivePreview(latestCapture, detected, revision, data.notification || null);
                if (lastDetected !== detected) previewStatusVersion++;
                if (game_detection_state !== detected || (detected && steam_overlay_state)) {
                    game_detection_state = detected;
                    if (detected) steam_overlay_state = false;
                    renderGameDetection();
                }
                trackingFavicon.setDetection(detected, steam_overlay_state);
            }
            lastDetected = detected;
            lastBoxVersion = typeof data.boxVersion === 'number' ? data.boxVersion : null;
            delay = Number(data.retryAfter) || 0;
        } catch (_) { delay = 500; /* Keep the last frame during a brief connection failure. */ }
        if (generation === previewPollGeneration) previewPollTimer = setTimeout(poll, delay);
    }
    poll();
}

// Follow new feed entries only while the reader is already near the bottom.
// The flag is updated by scrolling, before a later DOM mutation increases the
// height; measuring after an insertion would mistakenly disable following.
function setupTrackingFeedScroll(feed) {
    if (!feed) return;
    const bottomTolerance = 32;
    let following = feed.clientHeight === 0 ||
        feed.scrollHeight - feed.clientHeight - feed.scrollTop <= bottomTolerance;
    let frame = null;

    feed.addEventListener('scroll', function() {
        if (feed.clientHeight > 0) {
            following = feed.scrollHeight - feed.clientHeight - feed.scrollTop <= bottomTolerance;
        }
    }, {passive:true});

    function followChanges() {
        if (!following || frame !== null) return;
        frame = requestAnimationFrame(function() {
            frame = null;
            // The user may have scrolled up while this frame was pending.
            if (following && feed.clientHeight > 0) feed.scrollTop = feed.scrollHeight;
        });
    }

    // Size changes can also come from a translated message, a status change,
    // or the capture panel resizing, without another tracking event.
    const sizes = typeof ResizeObserver === 'function' ? new ResizeObserver(followChanges) : null;
    if (sizes) {
        sizes.observe(feed);
        Array.from(feed.children).forEach(function(child) { sizes.observe(child); });
    }
    const changes = new MutationObserver(function(records) {
        if (sizes) records.forEach(function(record) {
            record.addedNodes.forEach(function(node) {
                if (node.nodeType === Node.ELEMENT_NODE && node.parentElement === feed) sizes.observe(node);
            });
            record.removedNodes.forEach(function(node) {
                if (node.nodeType === Node.ELEMENT_NODE && node.parentElement !== feed) sizes.unobserve(node);
            });
        });
        followChanges();
    });
    changes.observe(feed, {childList:true, subtree:true, characterData:true, attributes:true});
}
$(function() { setupTrackingFeedScroll(document.querySelector('.cadreStats')); });

const TRACKING_POLL_INTERVAL_MS = 1000;
let trackingPollInFlight = false;
let trackingEventsCursor = 0;
// A newly attached tab receives the current session's existing event queue.
let trackingEventsReplaying = false;
var runApp = setInterval(intervall, TRACKING_POLL_INTERVAL_MS);
clearInterval(runApp);
var interface_en = window.interface_en;
var interface_fr = window.interface_fr;
var interface_spa = window.interface_spa;
var interface_ita = window.interface_ita;
var interface_deu = window.interface_deu;
var interface_rus = window.interface_rus;
var interface_jap = window.interface_jap;
var interface_chi = window.interface_chi;
var interface_por = window.interface_por;
var interface_nld = window.interface_nld;

var interface_nor = window.interface_nor;
var interface_fin = window.interface_fin;
var interface_dan = window.interface_dan;
var interface_tur = window.interface_tur;
var interface_kor = window.interface_kor;
var interface_ell = window.interface_ell;
var interface_pol = window.interface_pol;
var interface_ces = window.interface_ces;
var interface_ron = window.interface_ron;
var interface_ara = window.interface_ara;
var interface_heb = window.interface_heb;
var interface_active = [""];



var text_en = ["Start", "Counter Off", "Stop", "Counter On", "Loading...", "Game detected", "Game not detected", "Commencing combat", "Combat ends in your victory", "Combat ends in your loss", "Victory", "Defeat", "The fight ends in a draw", "Egality"];
var text_fr = ["Start", "Détection désactivée", "Stop", "Suivi actif", "Chargement...", "Jeu au premier plan", "Jeu non visible pour la capture", "Début du combat", "Vous remportez la victoire !", "Vous avez perdu", "Victory", "Defeat", "Le combat s\'achève par une égalité", "Egality"];
var text_spa = ["Inicio", "Contador desactivado", "Parar", "Contador activado", "Cargando...", "Juego detectado", "Juego no detectado", "Comenzando combate", "El combate termina con tu victoria", "El combate termina con tu derrota", "Victoria", "Derrota", "El combate termina en empate", "Igualdad"];
var text_ita = ["Inizio", "Contatore disattivato", "Stop", "Contatore attivato", "Caricamento...", "Gioco rilevato", "Gioco non rilevato", "Inizio combattimento", "Il combattimento termina con la tua vittoria", "Il combattimento termina con la tua sconfitta", "Vittoria", "Sconfitta", "Il combattimento finisce in pareggio", "Pareggio"];
var text_deu = ["Start", "Zähler aus", "Stop", "Zähler an", "Ladevorgang...", "Spiel erkannt", "Spiel nicht erkannt", "Beginn des Kampfes", "Kampf endet mit deinem Sieg", "Kampf endet mit deiner Niederlage", "Sieg", "Niederlage", "Das Spiel endet unentschieden", "Unentschieden"];
var text_rus = ["Старт", "Счетчик выключен", "Стоп", "Счетчик включен", "Загрузка...", "Игра обнаружена", "Игра не обнаружена", "Начало боя", "Бой заканчивается твоей победой", "Бой заканчивается твоим поражением", "Победа", "Поражение", "Бой заканчивается в ничью", "Ничья"];
var text_jap = ["スタート", "カウンター オフ", "ストップ", "カウンター オン", "ローディング中...", "ゲームが検出されました", "ゲームが検出されませんでした", "戦闘を開始します", "戦闘はあなたの勝利で終わりました", "戦闘はあなたの敗北で終わりました", "勝利", "敗北", "引き分けで戦闘は終了しました"];
var text_chi = ["开始", "计数器关闭", "停止", "计数器打开", "载入中...", "检测到游戏", "未检测到游戏", "开始战斗", "战斗以你的胜利结束", "战斗以你的失败结束", "胜利", "失败", "战斗以平局结束"];
var text_por = ["Começar", "Contador desligado", "Parar", "Contador ligado", "Carregando...", "Jogo detectado", "Jogo não detectado", "Iniciando combate", "Combate termina com sua vitória", "Combate termina com sua derrota", "Vitória", "Derrota", "O combate termina em empate"];
var text_nld = ["Start", "Teller Uit", "Stop", "Teller Aan", "Bezig met laden...", "Spel gedetecteerd", "Spel niet gedetecteerd", "Beginnen met vechten", "Gevecht eindigt in jouw overwinning", "Gevecht eindigt in jouw verlies", "Overwinning", "Nederlaag", "Het gevecht eindigt in een gelijkspel"];
var text_nor = ["Start", "Teller deaktivert", "Stopp", "Teller aktivert", "Laster...", "Spill oppdaget", "Spill ikke oppdaget", "Kampen startet", "Du vinner!" , "Du har tapt", "Seier", "Nederlag", "Kampen ender med uavgjort", "Likestilling"];
var text_fin = ["Aloita", "Laskuri Pois Päältä", "Pysäytä", "Laskuri Päällä", "Ladataan...", "Peli havaittu", "Peliä ei havaittu", "Aloita taistelu", "Taistelu päättyy voittoosi", "Taistelu päättyy tappioosi", "Voitto", "Tappio", "Taistelu päättyy tasapeliin"];
var text_dan = ["Start", "Tæller Fra", "Stop", "Tæller Til", "Indlæser...", "Spil fundet", "Spil ikke fundet", "Begynd kampen", "Kampen ender i din sejr", "Kampen ender i dit nederlag", "Sejr", "Nederlag", "Kampen ender uafgjort"];
var text_tur = ["Başla", "Sayaç Kapalı", "Durdur", "Sayaç Açık", "Yükleniyor...", "Oyun Algılandı", "Oyun Algılanmadı", "Savaşı Başlat", "Savaş senin zaferinle sona eriyor", "Savaş senin yenilginle sona eriyor", "Zafer", "Yenilgi", "Savaş beraberlikle sona eriyor"];
var text_kor = ["시작", "카운터 끄기", "정지", "카운터 켜기", "로딩 중...", "게임 감지됨", "게임 감지 안됨", "전투 시작", "전투 종료 - 당신의 승리", "전투 종료 - 당신의 패배", "승리", "패배", "전투는 무승부로 끝납니다"];
var text_ell = ["Έναρξη", "Απενεργοποίηση Μετρητή", "Διακοπή", "Ενεργοποίηση Μετρητή", "Φόρτωση...", "Το παιχνίδι ανιχνεύτηκε", "Το παιχνίδι δεν ανιχνεύτηκε", "Έναρξη μάχης", "Η μάχη τελειώνει με τη νίκη σας", "Η μάχη τελειώνει με την ήττα σας", "Νίκη", "Ήττα", "Η μάχη τελειώνει ισόπαλη"];
var text_pol = ["Start", "Wyłącz licznik", "Stop", "Włącz licznik", "Ładowanie...", "Wykryto grę", "Nie wykryto gry", "Rozpocznij walkę", "Walka kończy się twoim zwycięstwem", "Walka kończy się twoją porażką", "Zwycięstwo", "Porażka", "Walka kończy się remisem"];
var text_ces = ["Start", "Vypnout čítač", "Stop", "Zapnout čítač", "Načítání...", "Detekována hra", "Hra nenalezena", "Zahájit boj", "Boj končí vaším vítězstvím", "Boj končí vaší porážkou", "Vítězství", "Porážka", "Boj končí remízou"];
var text_ron = ["Start", "Dezactivare Contor", "Stop", "Activare Contor", "Se încarcă...", "Joc detectat", "Joc negăsit", "Pornire luptă", "Lupta se încheie cu victoria ta", "Lupta se încheie cu înfrângerea ta", "Victorie", "Înfrângere", "Lupta se încheie la egalitate"];
var text_ara = ["ابدأ", "إيقاف العداد", "توقف", "تشغيل العداد", "جارٍ التحميل...", "لعبة مكتشفة", "لم يتم اكتشاف اللعبة", "بدء المعركة", "تنتهي المعركة بفوزك", "تنتهي المعركة بخسارتك", "النصر", "الهزيمة", "تنتهي المعركة بالتعادل"];
var text_heb = ["התחלה", "כיבוי מונה", "עצירה", "הפעלת מונה", "טוען...", "זוהתה משחק", "לא זוהה משחק", "התחל קרב", "הקרב מסתיים בניצחונך", "הקרב מסתיים בהפסדך", "ניצחון", "הפסד", "הקרב מסתיים בתיקו"];
var text_active = [""];
var game_detection_state = false;
var steam_overlay_state = false;

function renderGameDetection() {
    const label = steam_overlay_state ? appT('steam_overlay_open', 'Overlay Steam ouvert') :
        (game_detection_state ? appT('capture_game_active', 'Capture du jeu active') : (text_active[6] || 'Jeu non visible pour la capture'));
    const container = document.querySelector('.live b');
    if (!container) return;
    const text = document.createElement('span');
    text.className = 'game_detect';
    text.textContent = label + ' ';
    const indicator = document.createElement('span');
    indicator.className = game_detection_state ? 'live_on' : 'live_off';
    container.replaceChildren(text, indicator);
}



var day_eng= ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
var day_fra= ["lundi","mardi","mercredi", "jeudi", "vendredi", "samedi", "dimanche"];
var day_spa= ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"];
var day_ita= ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"];
var day_deu= ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"];
var day_rus= ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"];
var day_jap= ["月曜日", "火曜日", "水曜日", "木曜日", "金曜日", "土曜日", "日曜日"];
var day_chi= ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"];
var day_por = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"];
var day_nld = ["maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"];
var day_nor = ["mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag"];
var day_fin = ["maanantai", "tiistai", "keskiviikko", "torstai", "perjantai", "lauantai", "sunnuntai"];
var day_dan = ["mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag"];
var day_tur = ["pazartesi", "salı", "çarşamba", "perşembe", "cuma", "cumartesi", "pazar"];
var day_kor = ["월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일"];
var day_ell = ["Δευτέρα", "Τρίτη", "Τετάρτη", "Πέμπτη", "Παρασκευή", "Σάββατο", "Κυριακή"];
var day_pol = ["poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela"];
var day_ces = ["pondělí", "úterý", "středa", "čtvrtek", "pátek", "sobota", "neděle"];
var day_ron = ["luni", "marți", "miercuri", "joi", "vineri", "sâmbătă", "duminică"];
var day_ara = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"];
var day_heb = ["יום שני", "יום שלישי", "יום רביעי", "יום חמישי", "יום שישי", "יום שבת", "יום ראשון"];

var days_active = "";


// TABLE_LANGUAGE_START
// Ignore late translation responses after the user changes languages again.
function createTableLanguageSetter(jquery) {
    const files = {fra:'fra', spa:'spa', spaes:'spa', spaar:'spa', ita:'ita', deu:'deu',
        rus:'rus', jap:'jap', chi:'chi', por:'por', ptpt:'por', nld:'nld', nor:'nor', fin:'fin', swe:'swe',
        ukr:'ukr', ind:'ind', vie:'vie', hin:'hin',
        dan:'dan', tur:'tur', kor:'kor', ell:'ell', pol:'pol', ces:'ces', ron:'ron', hun:'hun',
        ara:'ara', heb:'heb', zht:'zht', tha:'tha'};
    let generation = 0;
    function apply(data) {
        const table = jquery('#table_multi');
        table.DataTable().destroy();
        if (typeof window !== 'undefined') window.currentLeaderboardLanguage = data;
        const options = typeof window !== 'undefined' && window.createLeaderboardTableOptions
            ? window.createLeaderboardTableOptions(data) : (data ? {language:data} : undefined);
        table.DataTable(options);
    }
    return function setTableLanguage(language) {
        const current = ++generation;
        const file = Object.prototype.hasOwnProperty.call(files, language) ? files[language] : null;
        if (!file) { apply(null); return; }
        jquery.getJSON('/static/table_' + file + '.json')
            .done(function (data) { if (current === generation) apply(data); })
            .fail(function () { if (current === generation) apply(null); });
    };
}
// TABLE_LANGUAGE_END
const setLeaderboardLanguage = createTableLanguageSetter($);

function launchLanguages(language){
    const legacyLanguages = {
        eng:[text_en, interface_en, day_eng],
        fra:[text_fr, interface_fr, day_fra],
        spa:[text_fr, interface_spa, day_spa],
        ita:[text_ita, interface_ita, day_ita],
        deu:[text_deu, interface_deu, day_deu],
        rus:[text_rus, interface_rus, day_rus],
        jap:[text_jap, interface_jap, day_jap],
        chi:[text_chi, interface_chi, day_chi],
        por:[text_por, interface_por, day_por],
        nld:[text_nld, interface_nld, day_nld],
        nor:[text_nor, interface_nor, day_nor],
        fin:[text_fin, interface_fin, day_fin],
        dan:[text_dan, interface_dan, day_dan],
        tur:[text_tur, interface_tur, day_tur],
        kor:[text_kor, interface_kor, day_kor],
        ell:[text_ell, interface_ell, day_ell],
        pol:[text_pol, interface_pol, day_pol],
        ces:[text_ces, interface_ces, day_ces],
        ron:[text_ron, interface_ron, day_ron],
        ara:[text_ara, interface_ara, day_ara],
        heb:[text_heb, interface_heb, day_heb]
    };
    const legacy = legacyLanguages[language] || legacyLanguages.eng;
    [text_active, interface_active, days_active] = legacy;
    const localePack = window.ELDEN_UI_PACKS && window.ELDEN_UI_PACKS[language];
    if (localePack) {
        interface_active = localePack.legacy;
        text_active = localePack.counter.slice();
        text_active[1] = localePack.modern.detection_disabled;
        text_active[3] = localePack.modern.monitor_tracking_active || 'Suivi actif';
        const formatter = new Intl.DateTimeFormat(localePack.html_lang, {weekday:'long', timeZone:'UTC'});
        days_active = Array.from({length:7}, (_, i) => formatter.format(new Date(Date.UTC(2024, 0, 1 + i))));
    }
    $(".languages span").addClass("hide");
    $(".languages span[lang="+language+"]").removeClass("hide");
    $(".victory").text(interface_active[0]);
    $(".defeat").text(interface_active[1]);
    $(".egality").text(interface_active[2]);
    $("#menu_button_captures").text(interface_active[3]);
    $("#menu_button_settings").text(interface_active[4]);
    $(".presentation .p-1").html(interface_active[5]);
    $(".presentation .p-2").html(interface_active[6]);
    $(".no_capture").text(interface_active[7]);
    $(".pseudo_cadre label").text(interface_active[10]);
    $(".descri_profil .d-1").html(interface_active[11]);
    $(".panel_pseudo .d-2").html(interface_active[12]);
    $(".panel_pseudo .d-3").html(interface_active[13]);
    $(".panel_pseudo .d-4").html(interface_active[14]);
    $(".panel_pseudo #save_pseudo").text(interface_active[15]);
    $(".panel_img label").text(interface_active[16]);
    $(".panel_img #capture_img_profil").text(interface_active[17]);
    $(".panel_img .dp-1").html(interface_active[18]);
   
    $(".panel_user table .t-1").text(interface_active[22]);
    $(".panel_user table .t-2").text(interface_active[23]);
    $(".panel_user table .t-3").text(interface_active[24]);
    $(".btn-chart button[mode='24h']").text(interface_active[25]);
    $(".btn-chart button[mode='48h']").text(interface_active[26]);
    $(".btn-chart button[mode='7j']").text(interface_active[27]);
    $(".btn-chart button[mode='30j']").text(interface_active[28]);
    $(".btn-chart button[mode='all']").not('[data-i18n]').text(interface_active[29]);
    // Upgrade cached leaderboard headers as well as the current template.
    // Modern labels avoid ambiguous legacy translations (e.g. draws as drawings).
    const rankingHeadings = [
        ['tb-1', 'leaderboard_rank', 'Rang', 30],
        ['tb-2', 'leaderboard_avatar', 'Avatar', 31],
        ['tb-3', 'online_name', 'Pseudo', 32],
        ['tb-4', 'leaderboard_level', 'Niveau', 33],
        ['tb-5', 'stats_score', 'Score', 34],
        ['tb-6', 'victories', 'Victoires', 35],
        ['tb-7', 'defeats', 'Défaites', 36],
        ['tb-8', 'draw', 'Égalité', 37],
        ['tb-9', 'stats_win_rate', 'Taux de victoire', 38],
        ['tb-10', 'fights', 'Combats', 39],
        ['tb-11', 'leaderboard_language', 'Langue', 40]
    ];
    rankingHeadings.forEach(function(entry) {
        document.querySelectorAll('.panel_user table .' + entry[0]).forEach(function(header) {
            if (window.uiApplyLanguage) {
                header.dataset.i18n = entry[1];
                header.dataset.i18nFr = entry[2];
            } else {
                header.textContent = interface_active[entry[3]];
            }
        });
    });
    $("#start").text($("#start").hasClass("active") ? text_active[2] : text_active[0]);
    $(".monitor-starting").text(text_active[4]);
    $(".language_tr").text(interface_active[42]);
    $(".language_tr").text(interface_active[42]);
    $(".auto_start span[auto_start='false']").text(interface_active[44]);
    $(".auto_start span[auto_start='true']").text(interface_active[45]);
    $(".reEcr_tr").text(interface_active[46]);
    $(".zoomEcr_tr").text(interface_active[47]);
    $(".md_h_tr").text(interface_active[48]);
    $(".notif_notReady").html(interface_active[49]);
    $(".notif_warn span").text(interface_active[50]);
    $(".full_screen").text(interface_active[51]);
    $(".vt_pseudo_tr").text(interface_active[52]);
    $(".vt_avatar_tr").text(interface_active[53]);
    $(".vt_niveau_tr").text(interface_active[54]);
    $("#capture_img_profil, #capture_img_level").text(interface_active[55]);
    $("#save_img, #save_lvl").text(interface_active[56]);
    $(".dp-2-tr").html(interface_active[58]);
    $(".lvl_save").text(interface_active[59]);
    $(".tr-60").text(interface_active[60]);
    $("#close_nav").text(interface_active[61]);
    $("#close_app").text(interface_active[62]);
    $(".no_capture").text(interface_active[63]);
    $(".btr_1").text(interface_active[64]);
    $(".btr_2").text(interface_active[65]);
    $(".btr_3").text(interface_active[66]);
    $(".btr_4").text(interface_active[67]);
    $(".btr_5").text(interface_active[68]);
    $(".btr_6").text(interface_active[69]);
    $(".btr_7").text(interface_active[70]);
    $(".btr_8").text(interface_active[71]);
    $(".niv_tr").html(interface_active[74]);
    $(".ratio").text(interface_active[76]);
    $(".combats").text(interface_active[77]);
    $(".noResult").text(interface_active[78]);
    $(".abandons").text(interface_active[79]);
    $(".fight_exit").text(interface_active[80]);
    $(".connexionError").text(interface_active[81]);
    $(".gameExit").text(interface_active[82]);
    $("#menu_button_info").text(interface_active[83]);
    $("#menu_button_multi").text(interface_active[84]);
    $(".score").text(interface_active[85]);
    $(".serie_victory").text(interface_active[86]);
    $(".serie_defeat").text(interface_active[87]);
    $(".avatr_save").text(interface_active[88]);
    if (window.uiApplyLanguage) window.uiApplyLanguage(language);
    setLeaderboardLanguage(language);
    renderGameDetection();
}



// list_lang = ["eng", "fra", "spa", "ita", "deu", "rus", "jap", "chi", "por", "nld", "nor", "fin", "dan", "tur", "kor", "ell", "pol", "ces", "ron", "ara", "heb"]

list_lang = ["eng", "fra", "deu", "ita", "spaes", "spaar", "por", "pol", "rus", "jap", "kor", "chi", "zht", "tha", "ara"]



let start_ready = true;
// Keep the sidebar independent from the editable profile fields, including
// when an older HTML template is still cached by the running server.
(function () {
    const heading = document.querySelector('#profile_sidebar .profile-card-header h5');
    if (!heading) return;
    const profileCard = heading.closest('.profile-card');
    const guidance = document.querySelector('#profile_sidebar .sidebar-guidance');
    if (!heading.querySelector('.sidebar-profile-name')) {
        heading.innerHTML = '<span class="sidebar-profile-name"></span><span class="sidebar-profile-level"><span class="sidebar-profile-level-label" hidden></span><span class="sidebar-profile-level-value"></span></span>';
    }
    // Older source-version servers do not yet expose the precise build flag.
    // A non-frozen source build is unambiguously a development build.
    let name = '', level = '', developmentBuild = document.body.dataset.storeBuild === 'false';
    function render() {
        const t = (key, fallback) => window.uiT ? window.uiT(key, fallback) : fallback;
        const hasName = typeof name === 'string' && name.trim().length > 0;
        const hasLevel = Number.isFinite(Number(level)) && Number(level) > 0;
        const nameNode = heading.querySelector('.sidebar-profile-name');
        if (hasName && developmentBuild) {
            const displayName = name.endsWith(' (dev)') ? name.slice(0, -6) : name;
            const badge = document.createElement('span');
            badge.className = 'sidebar-profile-dev';
            badge.textContent = ' (dev)';
            nameNode.replaceChildren(document.createTextNode(displayName), badge);
        } else {
            nameNode.textContent = hasName ? name : t('sidebar_profile_missing', 'Profil à compléter');
        }
        const label = heading.querySelector('.sidebar-profile-level-label');
        label.hidden = !hasLevel;
        label.textContent = String(interface_active[74] || 'Niveau :').replace(/<br\s*\/?\s*>/gi, '').trim() + ' ';
        heading.querySelector('.sidebar-profile-level-value').textContent = hasLevel ? String(level) : t('sidebar_level_missing', 'Niveau non renseigné');
    }
    window.updateSidebarProfile = function(nextName, nextLevel, nextDevelopmentBuild) {
        if (nextName !== undefined) name = nextName;
        if (nextLevel !== undefined) level = nextLevel;
        if (typeof nextDevelopmentBuild === 'boolean') developmentBuild = nextDevelopmentBuild;
        render();
    };
    document.addEventListener('ui-language-change', render);
    render();
    function updateAction() {
        const notice = guidance && guidance.querySelector('.carde_info[info="profile"]');
        const enabled = !!notice && !notice.hidden && getComputedStyle(notice).display !== 'none';
        profileCard.classList.toggle('profile-actionable', enabled);
        if (enabled) {
            profileCard.setAttribute('role', 'button');
            profileCard.tabIndex = 0;
            profileCard.setAttribute('aria-label', window.uiT ? window.uiT('profile_capture_start', 'Récupérer mon avatar') : 'Récupérer mon avatar');
        } else {
            profileCard.removeAttribute('role');
            profileCard.removeAttribute('tabindex');
            profileCard.removeAttribute('aria-label');
        }
    }
    function activateProfile(event) {
        if (!profileCard.classList.contains('profile-actionable') || event.target.closest('a, button, input, select, textarea')) return;
        const notice = guidance && guidance.querySelector('.carde_info[info="profile"]');
        if (notice) notice.click();
    }
    profileCard.addEventListener('click', activateProfile);
    profileCard.addEventListener('keydown', function(event) {
        if ((event.key === 'Enter' || event.key === ' ') && event.target === profileCard && profileCard.classList.contains('profile-actionable')) {
            event.preventDefault();
            activateProfile(event);
        }
    });
    if (guidance) new MutationObserver(updateAction).observe(guidance, {childList:true, subtree:true});
    document.addEventListener('ui-language-change', updateAction);
    updateAction();
})();
// Frames are prepared once so background tabs only swap small cached data URLs.
const trackingFavicon = (function () {
    const links = Array.from(document.querySelectorAll('link[rel~="icon"]'));
    if (!links.length) return {setRunning: function () {}, setDetection: function () {}};
    const originals = links.map(link => link.href);
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
    const icon = new Image();
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 64;
    const context = canvas.getContext('2d');
    let frames = {};
    let running = false;
    let detectionActive = false;
    let timer = null;
    let frame = 0;

    function show(urls) {
        links.forEach((link, index) => { link.href = urls[index] || urls[0]; });
    }
    function refreshAnimation() {
        clearInterval(timer);
        timer = null;
        const selectedFrames = frames[detectionActive ? 'active' : 'paused'];
        if (!running || !selectedFrames) {
            show(originals);
            return;
        }
        frame = 0;
        show([selectedFrames[frame]]);
        if (!reducedMotion.matches) {
            timer = setInterval(function () {
                frame = (frame + 1) % selectedFrames.length;
                show([selectedFrames[frame]]);
            }, 400);
        }
    }
    icon.onload = function () {
        if (!context) return;
        function makeFrames(color) { return [0.55, 0.75, 1, 0.75].map(function (intensity) {
            context.clearRect(0, 0, 64, 64);
            context.save();
            context.shadowColor = 'rgba(' + color + ', ' + intensity + ')';
            context.shadowBlur = 10 + 7 * intensity;
            context.drawImage(icon, 5, 5, 54, 54);
            context.restore();
            context.save();
            context.shadowColor = 'rgba(' + color + ', ' + intensity + ')';
            context.shadowBlur = 6 + 7 * intensity;
            context.fillStyle = 'rgb(' + color + ')';
            context.beginPath();
            context.arc(51, 51, 5 + intensity, 0, Math.PI * 2);
            context.fill();
            context.restore();
            return canvas.toDataURL('image/png');
        }); }
        frames = {active: makeFrames('0, 255, 0'), paused: makeFrames('255, 0, 0')};
        refreshAnimation();
    };
    icon.src = originals[0];
    if (reducedMotion.addEventListener) reducedMotion.addEventListener('change', refreshAnimation);
    return {setRunning: function (value) {
        if (running === value) return;
        running = value;
        detectionActive = false;
        refreshAnimation();
    }, setDetection: function (detected, overlay) {
        if (!running) return;
        const next = detected === true && overlay !== true;
        if (detectionActive === next) return;
        detectionActive = next;
        refreshAnimation();
    }};
})();
let monitorStatusGeneration = 0;
let trackerDisconnected = false;
let trackerInstance = null;
let trackerStatusObserved = false;
let monitorStatusPending = false;
let monitorStatusTimedOut = false;
function showTrackerDisconnected() {
    if (!trackerDisconnected) {
        trackerDisconnected = true;
        monitorStatusGeneration++;
        clearInterval(runApp);
        stopPreviewPolling();
        trackingFavicon.setRunning(false);
        $('#start').removeClass('active').text(text_active[0]).attr('aria-disabled', 'true');
        $('.monitor-status, .monitor-starting').remove();
        $('.live_on').addClass('live_off').removeClass('live_on');
        start_ready = true;
        sidebarTracking = false;
        renderSidebar();
    }
    let banner = document.getElementById('tracker-disconnected');
    if (!banner) {
        banner = document.createElement('div');
        banner.id = 'tracker-disconnected';
        banner.className = 'tracker-disconnected';
        banner.setAttribute('role', 'status');
        document.body.appendChild(banner);
    }
    banner.textContent = appT('tracker_disconnected', 'Le tracker est fermé ou inaccessible. Relancez l’application : cette page se reconnectera automatiquement.');
}
document.addEventListener('ui-language-change', function() {
    if (trackerDisconnected) showTrackerDisconnected();
});
// A monitor started in the background (or in another tab) must be reflected
// without calling /start again or consuming the pending event queue here.
function attachRunningMonitor() {
    if (!start_ready || $('#start').hasClass('active') || !text_active[2]) return;
    trackingEventsReplaying = true;
    resetGameSessionNotice(false);
    $('#start').addClass('active').text(text_active[2]);
    $('.presentation').remove();
    $('.cadreStats').fadeIn();
    $('.cadre').css('background', 'rgba(0,0,0,0.99)');
    $('.cadreStats .monitor-status').remove();
    $('.cadreStats').append($('<p class="elden-on simple monitor-status monitor-starting">').text(text_active[4]));
    clearInterval(runApp);
    runApp = setInterval(intervall, TRACKING_POLL_INTERVAL_MS);
    sidebarTracking = true;
    sidebarGameRunning = null;
    sidebarMonitorReady = false;
    renderSidebar();
    loadProfileLegend();
    startPreviewPolling();
}
function refreshMonitorStatus() {
    if (monitorStatusPending) return;
    monitorStatusPending = true;
    const generation = monitorStatusGeneration;
    $.ajax({url:'/monitor-status', type:'GET', timeout:5000}).done(function (data) {
        if (!data || data.request !== 'success' || typeof data.running !== 'boolean') return;
        monitorStatusTimedOut = false;
        const instance = data.instance || null;
        if (trackerDisconnected || (trackerStatusObserved && trackerInstance !== instance)) {
            window.location.reload();
            return;
        }
        trackerStatusObserved = true;
        trackerInstance = instance;
        if (!start_ready || generation !== monitorStatusGeneration || !data || typeof data.running !== 'boolean') return;
        trackingFavicon.setRunning(data.running);
        if (data.running) attachRunningMonitor();
    }).fail(function(xhr, reason) {
        // A busy local server or browser can miss one poll. Wait for the next
        // scheduled check before tearing down the current page on a timeout.
        if (xhr && xhr.status === 0 && reason === 'timeout' && !monitorStatusTimedOut) {
            monitorStatusTimedOut = true;
            return;
        }
        if (xhr && xhr.status === 0) showTrackerDisconnected();
        else if (xhr && xhr.status === 423) window.location.reload();
    }).always(function() { monitorStatusPending = false; });
}
refreshMonitorStatus();
setInterval(refreshMonitorStatus, 3000);
// Used when an explicit character-consent action must stop a running session.
// Resolve only once the stop request has completed; the caller separately waits
// for the monitor worker to release its character lock.
window.trackerStopForConsent = function () {
    return new Promise(function (resolve, reject) {
        if (trackerDisconnected || !start_ready) { reject(new Error('stop_unavailable')); return; }
        start_ready = false;
        monitorStatusGeneration++;
        // Never fall back to the unguarded manual stop, including on an
        // older local server which does not implement this action yet.
        $.ajax({
            url: '/stop-for-consent', type: 'POST', contentType: 'application/json', timeout:12000,
            success: function (response) {
                if (!response || response.request !== 'success') { start_ready = true; reject(new Error('stop_failed')); return; }
                clearInterval(runApp);
                stopPreviewPolling();
                $('#start').removeClass('active').text(text_active[0]);
                trackingFavicon.setRunning(false);
                $('.preview_img_profil').css('display', 'none');
                $('#capture_img_profil').show();
                $('.monitor-status').remove();
                resetGameSessionNotice(false);
                sidebarTracking = false;
                renderSidebar();
                $('.cadreStats').append($('<p class="elden-off simple tracking-stopped-event">').text(text_active[1]));
                $('.live_on').addClass('live_off').removeClass('live_on');
                start_ready = true;
                resolve();
            },
            error: function (xhr) {
                start_ready = true;
                reject(new Error(xhr.responseJSON?.error === 'active_combat' ? 'active_combat' : 'stop_failed'));
            }
        });
    });
};
$("#start").click(function(){
    if (trackerDisconnected) { showTrackerDisconnected(); return; }
    if(start_ready == true){
    if (!$(this).hasClass("active") && $(".settings-panel").is(":visible")) {
        $("#menu_button_settings").click();
    }
    start_ready = false;
    monitorStatusGeneration++;

    if($(this).hasClass("active")){
        $(this).removeClass("active").text(text_active[0]);
        if($(".pre_laod").length != 0){
            $(".pre_laod").remove();
        }
        clearInterval(runApp);
        stopPreviewPolling();
            sendTrackerAction($, {
                url: "/stop",
                type :"POST",
                contentType: "application/json"
                , success: function(response){
                    trackingFavicon.setRunning(false);
                    $(".preview_img_profil").css("display","none");
                    $("#capture_img_profil").show();
                    runUser = setInterval(intervall_user, 3000);
                    clearInterval(runUser);
                    $(".monitor-status").remove();
                    resetGameSessionNotice(false);
                    sidebarTracking = false;
                    renderSidebar();
                    $(".cadreStats").append("<p class='elden-off simple tracking-stopped-event'>"+text_active[1]+"</p>");
                    $(".live_on").addClass("live_off").removeClass("live_on");
                    start_ready = true;
                }, error:function(response){
                    start_ready = true;
                    if (response && response.status === 0) showTrackerDisconnected();
                    else if (response && (response.status === 403 || response.status === 423)) window.location.reload();
                    else $('.cadreStats').append($('<p class="elden-off simple">').text(appT('tray_stop_error', 'Impossible d’arrêter le suivi.')));
                }
            })

    } else {

    
    resetGameSessionNotice(true);
    trackingEventsReplaying = false;
    launchChart(mode_chart, 1);  
    $(".presentation").remove();
    $(this).addClass("active").text(text_active[2]);
    $(".cadreStats").fadeIn();
    $(".cadre").css("background","rgba(0,0,0,0.99)");
    $(".cadreStats .monitor-status").remove();
    $(".cadreStats").append($("<p class='elden-on simple monitor-status monitor-starting'>").text(text_active[4]));
    setTimeout(function() {
        if($(".profile-card").is(":hidden")){
            $(".profile-card").show();
        }
    }, 200);
    runApp = setInterval(intervall, TRACKING_POLL_INTERVAL_MS);
    sendTrackerAction($, {
        url: "/start",
        type :"POST",
        contentType: "application/json"
        , success: function(response){
            trackingFavicon.setRunning(true);
            start_ready = true;
            sidebarTracking = true;
            sidebarGameRunning = null;
            sidebarMonitorReady = false;
            renderSidebar();
            loadProfileLegend();
            startPreviewPolling();
        }, error:function(response){
            trackingFavicon.setRunning(false);
            clearInterval(runApp);
            $('#start').removeClass('active').text(text_active[0]);
            start_ready = true;
            $('.monitor-starting').remove();
            if (response && response.status === 0) { showTrackerDisconnected(); return; }
            if (response && (response.status === 403 || response.status === 423)) { window.location.reload(); return; }
            const code = response && response.responseJSON && response.responseJSON.error;
            if (code === 'character_selection_required') {
                $('.cadreStats').append($('<p class="elden-off simple">').text(appT('character_selection_required', 'Sélectionnez un personnage avant de continuer.')));
                $('.live_on').addClass('live_off').removeClass('live_on');
                if (window.trackerCharacterPicker) window.trackerCharacterPicker.open();
                return;
            }
            if (code === 'character_recovery_error') {
                $('.cadreStats').append($('<p class="elden-off simple">').text(appT('character_recovery_error', 'Le combat interrompu n’a pas pu être récupéré. Le suivi et la synchronisation sont suspendus pour protéger vos données.')));
                $('.live_on').addClass('live_off').removeClass('live_on');
                return;
            }
            const errorMessage = appT('monitor_start_error', 'Impossible de démarrer le suivi. Réessayez dans quelques instants.');
            $('.cadreStats').append($('<p class="elden-off simple">').text(errorMessage));
            $('.live_on').addClass('live_off').removeClass('live_on');
        }
    })
}
if($("#menu_button_captures").hasClass("active")){
    $("#menu_button_captures").click();
}    
    }
});

$( window ).resize(function() {
   
    initSetting();
});



var selected_stats_mode = 'Arena';
var detected_stats_mode = null;
var stats_request_version = 0;
var stats_last_chart_snapshot = null;
var statsLastModeRequestVersion = 0;
var statsManualModeVersion = 0;
var statsApplyingLastMode = false;
window.statsModePending = false;
window.statsModeUnavailable = false;

// A running tracker may still serve a template cached before the mode picker
// was simplified. Remove the obsolete option before binding the controls.
const obsoleteStatsHeader = document.querySelector('#stats_panel .stats-header');
if (obsoleteStatsHeader) {
    const picker = obsoleteStatsHeader.querySelector('.stats-mode-picker');
    if (picker) obsoleteStatsHeader.before(picker);
    obsoleteStatsHeader.remove();
    const statsPanel = document.getElementById('stats_panel');
    statsPanel.removeAttribute('aria-labelledby');
    statsPanel.dataset.i18nAria = 'stats_title';
    statsPanel.dataset.i18nAriaFr = 'Statistiques';
    statsPanel.setAttribute('aria-label', window.uiT ? window.uiT('stats_title', 'Statistiques') : 'Statistiques');
}
document.querySelector('#stats_mode_choice option[value="auto"]')?.remove();
document.querySelector('#stats_panel [data-stats-mode="auto"]')?.remove();
document.querySelectorAll('.chartResize, .modal_chart').forEach(node => node.remove());
const statsModeChoice = document.getElementById('stats_mode_choice');
if (statsModeChoice && !['Arena', 'Invasion', 'Defense'].includes(statsModeChoice.value)) statsModeChoice.value = 'Arena';

function selectedStatsCharacterId() {
    const selected = window.trackerSelectedCharacter;
    return selected && typeof selected.id === 'string' && selected.id ? selected.id : null;
}
function matchesStatsOwner(response, field) {
    const selected = selectedStatsCharacterId();
    return !!selected && !!response && Object.prototype.hasOwnProperty.call(response, field) && response[field] === selected;
}
function invalidateDisplayedStats() {
    stats_request_version++;
    if (typeof chart_request_version === 'number') chart_request_version++;
    stats_last_chart_snapshot = null;
    $('#stats_panel .victory_count, #stats_panel .defeat_count, #stats_panel .egality_count, #stats_panel .combats_count, #stats_panel .ratio_count, #stats_panel .score_count, #stats_panel .abandons_count, #stats_panel .noResult_count, #stats_panel .connexionError_count, #stats_panel .gameExit_count, #stats_panel .fight_exit_count, #stats_panel .serie_victory_count, #stats_panel .serie_defeat_count').text('—');
    if (typeof myChart !== 'undefined' && myChart && typeof myChart.destroy === 'function') myChart.destroy();
    myChart = 0;
    $('.chart-canvas-container canvas').remove();
    $('.chart-loader').hide().empty();
    $('.chart-status').prop('hidden', true).text('');
}

// Other tabs use the same selected character. Hide their previous statistics
// immediately after a successful change instead of waiting for the poll.
if (typeof window.BroadcastChannel === 'function') {
    try {
        const statsSelectionChannel = new BroadcastChannel('elden-tracker-character-selection');
        statsSelectionChannel.addEventListener('message', function(event) {
            if (event.data !== 'changed') return;
            invalidateDisplayedStats();
            window.dispatchEvent(new CustomEvent('tracker-stats-identity-invalid'));
            window.location.reload();
        });
    } catch (_) { /* The existing scope status check remains available. */ }
}

function appT(key, french) { return window.uiT ? window.uiT(key, french) : french; }
function appStatus(node, key, french) {
    if (!node) return;
    if (window.uiSetStatus) window.uiSetStatus(node, key, french);
    else node.textContent = key ? appT(key, french) : '';
}
function statsModeLabel(mode) {
    return mode === 'Invasion' ? appT('invasion', 'Invasions') : mode === 'Defense' ? appT('defense', 'Monde envahi') : appT('arena', 'Arène 1v1');
}

function renderInfoStats(user) {
    const fields = {
        score_count: 16, abandons_count: 12, combats_count: 9,
        noResult_count: 10, fight_exit_count: 11, victory_count: 2, defeat_count: 3,
        egality_count: 4, serie_victory_count: 13, serie_defeat_count: 14,
        connexionError_count: 17, gameExit_count: 18
    };
    Object.keys(fields).forEach(function(field) {
        $('#stats_panel .stats-details .' + field).text(user[fields[field]]);
    });
    const snapshot = {mode:selected_stats_mode, results:[user[2], user[3], user[4], user[9], user[10], user[11], user[12], user[17], user[18]].join('|')};
    if (stats_last_chart_snapshot && stats_last_chart_snapshot.mode === snapshot.mode &&
        stats_last_chart_snapshot.results !== snapshot.results && !document.getElementById('stats_panel').hidden) {
        launchChart(mode_chart, mode_window);
        window.dispatchEvent(new CustomEvent('tracker-stats-updated'));
    }
    stats_last_chart_snapshot = snapshot;
    appStatus(document.getElementById('stats_mode_error'), '');
    $('#stats_mode_error').hide();
}

function updateStatsModeVisibility() {
    $('#stats_panel .arena-draw-row').toggle(selected_stats_mode === 'Arena');
}

function refreshInfoStats() {
    if (window.statsModePending || window.statsModeUnavailable) return;
    const mode = selected_stats_mode;
    const version = ++stats_request_version;
    const expected = selectedStatsCharacterId();
    if (!expected) { invalidateDisplayedStats(); return; }
    $.get('/modeStats', {mode: mode}, function(response) {
        if (version !== stats_request_version || mode !== selected_stats_mode || selectedStatsCharacterId() !== expected) return;
        if (!response || response.request !== 'success' || !matchesStatsOwner(response, 'character_id')) {
            invalidateDisplayedStats();
            window.dispatchEvent(new CustomEvent('tracker-stats-identity-invalid'));
            window.trackerDataScope.refresh();
            return;
        }
        renderInfoStats(response.user);
    }).fail(function() {
        if (version === stats_request_version) {
            invalidateDisplayedStats();
            window.dispatchEvent(new CustomEvent('tracker-stats-identity-invalid'));
            appStatus(document.getElementById('stats_mode_error'), 'stats_unavailable', 'Statistiques indisponibles.');
            $('#stats_mode_error').show();
        }
    });
}

function initializeLastPlayedStatsMode() {
    const panel = document.getElementById('stats_panel');
    const choice = document.getElementById('stats_mode_choice');
    const expected = selectedStatsCharacterId();
    const requestVersion = ++statsLastModeRequestVersion;
    const manualVersion = statsManualModeVersion;
    window.statsModePending = !!expected && !!panel && !panel.hidden;
    window.statsModeUnavailable = false;
    invalidateDisplayedStats();
    if (!window.statsModePending || !choice) return;
    fetch('/api/statistics/last-mode', {credentials:'same-origin', cache:'no-store'})
        .then(response => response.ok ? response.json() : Promise.reject(new Error('unavailable')))
        .then(data => {
            if (requestVersion !== statsLastModeRequestVersion || manualVersion !== statsManualModeVersion ||
                panel.hidden || selectedStatsCharacterId() !== expected) return;
            if (!data || data.character_id !== expected || !['Arena','Invasion','Defense'].includes(data.mode)) throw new Error('unavailable');
            window.statsModePending = false;
            statsApplyingLastMode = true;
            try {
                choice.value = data.mode;
                choice.dispatchEvent(new Event('change', {bubbles:true}));
            } finally { statsApplyingLastMode = false; }
        })
        .catch(() => {
            if (requestVersion !== statsLastModeRequestVersion || manualVersion !== statsManualModeVersion ||
                panel.hidden || selectedStatsCharacterId() !== expected) return;
            window.statsModePending = false;
            window.statsModeUnavailable = true;
            invalidateDisplayedStats();
            window.dispatchEvent(new CustomEvent('tracker-stats-mode-unavailable'));
            appStatus(document.getElementById('stats_mode_error'), 'stats_unavailable', 'Statistiques indisponibles.');
            $('#stats_mode_error').show();
        });
}

$('#stats_mode_choice').on('change', function() {
    const choice = $(this).val();
    if (!['Arena', 'Invasion', 'Defense'].includes(choice)) return;
    if (!statsApplyingLastMode) {
        statsManualModeVersion++;
        statsLastModeRequestVersion++;
        window.statsModePending = false;
        window.statsModeUnavailable = false;
    }
    selected_stats_mode = choice;
    invalidateDisplayedStats();
    updateStatsModeVisibility();
    refreshInfoStats();
    launchChart(mode_chart, mode_window);
});

function intervall(){
    if (trackingPollInFlight) return;
    trackingPollInFlight = true;
    const pollGeneration = monitorStatusGeneration;
    const requestedPreviewStatusVersion = previewStatusVersion;
    const requestedGameWindowStatusVersion = gameWindowStatusVersion;
    $.ajax({
        url: "/interval",
        type :"GET",
        timeout:10000,
        headers: {'X-Tracker-Light': '1', 'X-Tracker-Events-After': String(trackingEventsCursor)},
        contentType: "application/json"
        , success: function(response){
            if (pollGeneration !== monitorStatusGeneration || !characterResponseMatches(response)) return;
            if (requestedPreviewStatusVersion === previewStatusVersion && response.monitor_running === true && typeof response.gameDetected === 'boolean') {
                trackingFavicon.setDetection(response.gameDetected, response.steamOverlay);
            }
            if (response.monitor_error || response.monitor_running === false) {
                trackingFavicon.setRunning(false);
                $('.monitor-status').remove();
                resetGameSessionNotice(false);
            }
            if (response.monitor_error && $('#start').hasClass('active')) {
                clearInterval(runApp);
                stopPreviewPolling();
                $('#start').removeClass('active').text(text_active[0]);
                start_ready = true;
                const monitorMessage = appT('monitor_capture_error', 'La capture s’est arrêtée à cause d’une erreur.');
                const monitorDetail = typeof response.monitor_error_detail === 'string' ? response.monitor_error_detail : '';
                $('.cadreStats').append($('<p class="elden-off simple monitor-error" role="alert">').text(monitorMessage + (monitorDetail ? '\n' + monitorDetail : '')));
                $('.live_on').addClass('live_off').removeClass('live_on');
            } else if (response.monitor_running === false && $('#start').hasClass('active') && start_ready) {
                clearInterval(runApp);
                stopPreviewPolling();
                $('#start').removeClass('active').text(text_active[0]);
                $('.cadreStats').append($('<p class="elden-off simple tracking-stopped-event">').text(appT('monitor_stopped', 'Le suivi est arrêté. Cliquez sur Start pour le relancer.')));
                $('.live_on').addClass('live_off').removeClass('live_on');
            }
            let time_actuel = response["time_actuel"];
            let time_max = 180;
            let fight = response["fight"];
            let detectedMode = response["mode_detected"] ? response["mode"] : null;
            let effectiveMode = detectedMode || 'Arena';
            let invasion = effectiveMode !== "Arena";
            detected_stats_mode = detectedMode;
            sidebarTracking = response.monitor_running === true;
            if (requestedGameWindowStatusVersion === gameWindowStatusVersion) {
                sidebarGameRunning = response.game_running;
                gameWindowStatusVersion++;
            }
            sidebarMonitorReady = response.monitor_running === true && (sidebarMonitorReady || response.monitor_ready === true);
            rememberGameSessionActivity(response);
            renderSidebar();
            // A resumed game precedes its new events, while the final events
            // of a closing game precede its waiting notice.
            renderMonitorStatus(sidebarGameRunning !== true);
            renderSessionSummary(response.session_summary);
            $('.scoreboard .egality').closest('li').toggle(effectiveMode === 'Arena');
            time_actuel = Math.ceil(invasion ? time_actuel : time_max - time_actuel)
            if(fight == true){
                $(".live i").fadeIn()
                if(time_actuel>0){
                if(invasion){
                    $(".live i .live-timer-value").text(time_actuel).css("color", "#fff").removeClass("animation_simple");
                } else if(time_actuel <= 30 && time_actuel > 10){
                    $(".live i .live-timer-value").text(time_actuel).css("color","orange");
                } else {
                    if(time_actuel <= 10 ){
                        $(".live i .live-timer-value").text(time_actuel).css("color","red");
                    }else {
                        $(".live i .live-timer-value").text(time_actuel).css("color","#fff");;
                    }
                }
            } else {
                $(".live i .live-timer-value").text("0").css("color","red").addClass("animation_simple");
            }
            } else {
                setTimeout(function() {
                    $(".live i").fadeOut();
                    $(".live i .live-timer-value").text("0");
                }, 5000);   
            }
            let text = response["datas"]["text"];
            if($(".live").is(":hidden")){
                $(".live").fadeIn();
                
            }
          
            if (requestedPreviewStatusVersion === previewStatusVersion) {
                game_detection_state = response["gameDetected"] === true;
                steam_overlay_state = response["steamOverlay"] === true;
                renderGameDetection();
            }
            let text_list = ""
            if(response["datas"]["text"] != ""){
                 text_list = text.split(",").map(function(entry) { return entry.replace(/Time:/g, appT('time', 'Temps') + ':'); })
            }
            const newEventEntries = [];
            function decorateTrackingEvent(entry) {
                // Newer trackers tag result durations with the mode recorded
                // for that event, which may differ from the current mode.
                let html = entry.html();
                if (html.includes('<!--unexpected-end-->')) {
                    html = html.replace('<!--unexpected-end-->', '');
                    entry.addClass('simple_unexpected');
                }
                const tagged = html.match(/<!--duration-mode:(Arena|Invasion|Defense)-->/);
                if (tagged) {
                    const labels = {
                        Arena:['duration_arena', 'Durée de votre duel'],
                        Invasion:['duration_invasion', 'Durée de l’invasion'],
                        Defense:['duration_defense', 'Durée de présence de l’envahisseur']
                    };
                    const [key, fallback] = labels[tagged[1]];
                    const label = $('<span>').attr('data-i18n', key).attr('data-i18n-fr', fallback)
                        .text(appT(key, fallback))[0].outerHTML;
                    html = html.replace(tagged[0], '').replace(appT('time', 'Temps') + ':', label + ' :');
                }
                entry.html(html);
            }
            function appendTrackingEvent(entry) {
                decorateTrackingEvent(entry);
                $('.cadreStats').append(entry);
                newEventEntries.push(entry);
            }
            let score = response["user"][16];
            var victory = response["user"][2]
            var defeat = response["user"][3]
            var egality = response["user"][4]
            let combats = response["user"][9];
            let noResult = response["user"][10];
            let fight_exit = response["user"][11];
            let abandons = response["user"][12];
            let serie_victoir = response["user"][13];
            let serie_defeat = response["user"][14];
            let connexionError = response["user"][17];
            let gameExit = response["user"][18];
            let ratio = response["user"][7];
            let userLvl = response["user"][19];
            $(".scoreboard .victory_count").text(victory);
            $(".scoreboard .defeat_count").text(defeat);
            $(".scoreboard .egality_count").text(egality);
            window.trackerSidebarFightCount = combats;
            $(".scoreboard .combats_count").text(combats);
            if (!document.getElementById('stats_panel').hidden) refreshInfoStats();
            $(".userLvl_count").text(userLvl);
            if (window.updateSidebarProfile) window.updateSidebarProfile(response.user[1], userLvl);
            var tampo_text = ""
            var victory_res = false;
            var defeat_res = false;
            var egality_res = false;
            var lets_go = false;
            // A game-status notice is a boundary in the feed, not an event
            // that the legacy renderer may merge a new message into.
            let last_msg = $('.cadreStats p:last-child:not(.monitor-game-closed)').text();
            for(let i =0; i< text_list.length; i++){
                const startMarker = '<!--search-start-->';
                const updateMarker = '<!--search-update-->';
                let entry = text_list[i].trimStart();
                // The monitor state now confirms readiness; this legacy startup
                // event is not a detection to show as a second counter entry.
                if (/^Let\x27s gooo !\s*\[/.test(entry)) continue;
                const noResultMarker = '<!--invasion-no-result-->';
                const connectionCorrectionMarker = '<!--connection-correction-->';
                let isSearchStart = entry.startsWith(startMarker);
                let isInvasionNoResult = entry.startsWith(noResultMarker);
                if (entry.startsWith(connectionCorrectionMarker)) {
                    const content = entry.slice(connectionCorrectionMarker.length);
                    const notice = $('#monitor_game_closed');
                    const previous = notice.length ? notice.nextAll('p.invasion-no-result-entry').last() : $('.cadreStats p.invasion-no-result-entry').last();
                    if (previous.length) { previous.html(content); decorateTrackingEvent(previous); }
                    else appendTrackingEvent($('<p class="simple">').html(content));
                    continue;
                }
                if (isInvasionNoResult) text_list[i] = entry.slice(noResultMarker.length);
                if (entry.startsWith(updateMarker)) {
                    const content = entry.slice(updateMarker.length);
                    const notice = $('#monitor_game_closed');
                    const previous = notice.length ? notice.nextAll('p.invasion-search-entry').last() : $('.cadreStats p.invasion-search-entry').last();
                    if (previous.length) previous.html(content);
                    else appendTrackingEvent($('<p class="simple invasion-search-entry">').html(content));
                    continue;
                }
                if (isSearchStart) text_list[i] = entry.slice(startMarker.length);
                last_msg = $('.cadreStats p:last-child:not(.monitor-game-closed)').text();
                if(Number.isSafeInteger(response.events_cursor) || (text_list[i] != tampo_text && last_msg != text_list[i])){
                    tampo_text = text_list[i];
                    if(text_list[i].indexOf("Let's gooo !") != -1){
                        lets_go = true;
                        start_ready = true;
                    }
                    if($(".pre_laod").length != 0){
                        $(".pre_laod").remove();
                    }

                    
                    if(last_msg == text_active[7] && text_active[7].indexOf("-") == -1){
                        if($(".notif_notReady").length != 0){
                           
                            const notify_b64 = response["notif_base64"].toString();
                         
                            notif_global = notify_b64;
                            let size = response["size_notification"];
                            size_notify = size;
                            $(".edit_notif, #rang_notify").show();
                            $(".notif_notReady").remove();
                            initSetting();
                          
                        }
                       
                    }
                       
                    if(last_msg.indexOf(text_active[4]) != -1 && text_list[i].indexOf("Let's gooo !") != -1){
                        text_list[i] = text_list[i].replace("Let's gooo ! ","").replace("[","").replace("]","");
                        $('.cadreStats p:last-child').html(text_active[3]+" <br>"+text_list[i]);

                       
                        
                    } else {
                        
                       
                            
                            if(lets_go == true && text_list[i].indexOf("]") != -1){
                                text_list[i] = text_list[i].replace("Let's gooo ! ","").replace("[","").replace("]","");
                                appendTrackingEvent($("<p class='simple pre_laod2'>").html(text_list[i]));
                                lets_go = false;
                            } else {
                                appendTrackingEvent($("<p class='simple'>").html(text_list[i]));
                            }
                        
                    }
                    
                   
                if (isSearchStart) $('.cadreStats p:last-child').addClass('invasion-search-entry');
                if (isInvasionNoResult) $('.cadreStats p:last-child').addClass('invasion-no-result-entry');
                if(text_list[i].indexOf(text_active[8]) != -1){
                    victory_res = true;
                    text_list[i] = text_list[i].replace(text_active[8],"");
                    $('.cadreStats p:last-child').addClass("simple_victory");
                }
                if(text_list[i].indexOf(text_active[9]) != -1){
                    defeat_res = true;
                    text_list[i] = text_list[i].replace(text_active[9],"");
                    $('.cadreStats p:last-child').addClass("simple_defeat");
                }
                if(text_list[i].indexOf(text_active[12]) != -1){
                    egality_res = true;
                    text_list[i] = text_list[i].replace(text_active[12],"");
                    $('.cadreStats p:last-child').addClass("simple_egality");
                }
                
                
                
                if(victory_res == true && text_list[i].indexOf(appT('time', 'Temps') + ':') != -1){
                    getCapture('Victory', text_list[i]);
              
                }
                if(defeat_res == true && text_list[i].indexOf(appT('time', 'Temps') + ':') != -1){
                    getCapture('Defeat', text_list[i]);
                  
                }
                if(egality_res == true && text_list[i].indexOf(appT('time', 'Temps') + ':') != -1){
                    getCapture('Egality', text_list[i]);
                 
                }
                }
               

            }
            last_msg = $('.cadreStats p:last-child').text();
            if (Number.isSafeInteger(response.events_cursor) && response.events_cursor >= trackingEventsCursor) {
                trackingEventsCursor = response.events_cursor;
            }
            if (!trackingEventsReplaying && newEventEntries.length === 1) {
                const entry = newEventEntries[0];
                entry.addClass('animation_simple');
                setTimeout(function() { entry.removeClass('animation_simple'); }, 3000);
            }
            trackingEventsReplaying = false;
            syncGameClosedNotice(true);
        }, error:function(xhr){
            // A missed poll is recoverable. Keep the event cursor unchanged
            // and let the independent status check handle disconnection.
            if (pollGeneration !== monitorStatusGeneration) return;
            if (xhr && (xhr.status === 403 || xhr.status === 423)) window.location.reload();
            else refreshMonitorStatus();
        }, complete:function(){ trackingPollInFlight = false; }
    })


}
var status_capture = "";
let captureFilterGeneration = 0;
let captureDisplayedOwner;
function characterResponseMatches(response) {
    if (!response || !Object.prototype.hasOwnProperty.call(response, 'character_id') || window.trackerSelectedCharacter === undefined) return true;
    const selected = window.trackerSelectedCharacter;
    const expected = selected && typeof selected.id === 'string' ? selected.id : null;
    if (response.character_id === expected) return true;
    invalidateDisplayedStats();
    window.dispatchEvent(new CustomEvent('tracker-stats-identity-invalid'));
    window.trackerDataScope.refresh();
    return false;
}
function captureCardExists(id) {
    return $('.capture-scroll .para_capture .posted').toArray().some(node => node.textContent.trim() === String(id));
}
function captureOwnerMatches(response, requestedScope) {
    if (!response || !Object.prototype.hasOwnProperty.call(response, 'capture_owner')) return true; // Older server.
    if (requestedScope === 'unassigned') return response.capture_owner === null;
    if (window.trackerSelectedCharacter === undefined) return true;
    const selected = window.trackerSelectedCharacter;
    const expected = selected && typeof selected.id === 'string' ? selected.id : null;
    if (response.capture_owner === expected) return true;
    window.trackerDataScope.refresh();
    return false;
}
var captures_posted = 0;
function captureResultKey(resultClass) {
    return {victory_text:'victory', defeat_text:'defeat', egality_text:'draw'}[resultClass] || '';
}
function renderCaptureCaption(card) {
    const title = card.querySelector(':scope > span > b');
    if (!title) return;
    const parts = [];
    if (card.dataset.captureMode === 'Arena') {
        parts.push(appT('capture_duel', 'Duel'));
    } else {
        parts.push(card.dataset.captureMode === 'Defense' ? appT('defense', 'Monde envahi') : appT('invasion', 'Invasions'));
    }
    const result = {
        victory: ['victory', 'Victoire'], defeat: ['defeat', 'Défaite'], draw: ['draw', 'Égalité']
    }[card.dataset.captureResult];
    if (result) parts.push(appT(result[0], result[1]));
    if (card.dataset.captureOpponent) parts.push(card.dataset.captureOpponent);
    else if (card.dataset.captureSteamName) {
        parts.push(card.dataset.captureMode === 'Arena' ? card.dataset.captureSteamName : appT('steam_profile', 'Profil Steam') + ' : ' + card.dataset.captureSteamName);
    }
    title.textContent = parts[0];
    if (result) {
        const outcome = document.createElement('i');
        outcome.textContent = parts[1];
        title.append(' · ', outcome);
    }
    if (parts.length > (result ? 2 : 1)) title.append(' · ', parts.at(-1));
    card.querySelectorAll('.capture-duration-label').forEach(function(label) {
        label.textContent = appT('time', 'Temps');
    });
}
function captureSteamName(names, id) {
    if (!names || typeof names !== 'object' || !Object.prototype.hasOwnProperty.call(names, id)) return '';
    return typeof names[id] === 'string' ? names[id].trim() : '';
}
function rememberCaptureCaption(card, mode, resultClass, opponent, steamName) {
    if (!card.classList.contains('capture-viewer-card')) {
        card.tabIndex = 0;
        card.setAttribute('role', 'button');
    }
    const image = card.querySelector('img');
    if (image) { image.alt = ''; image.decoding = 'async'; }
    card.dataset.captureCaption = '1';
    card.dataset.captureMode = mode;
    card.dataset.captureResult = captureResultKey(resultClass);
    card.dataset.captureOpponent = typeof opponent === 'string' ? opponent.trim() : '';
    card.dataset.captureSteamName = typeof steamName === 'string' ? steamName.trim() : '';
    renderCaptureCaption(card);
}
// Live capture messages may contain markup; mark only their duration label,
// preserving the existing message and the recorded time exactly.
function markLiveCaptureTime(card, originalLabel) {
    const caption = card.querySelector(':scope > span');
    if (!caption) return;
    const walker = document.createTreeWalker(caption, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
        const node = walker.currentNode;
        if (node.parentElement && node.parentElement.closest('b')) continue;
        const index = node.data.indexOf(originalLabel + ':');
        if (index < 0) continue;
        const word = node.splitText(index);
        word.splitText(originalLabel.length);
        const label = document.createElement('em');
        label.className = 'capture-duration-label';
        label.style.fontStyle = 'normal';
        label.textContent = originalLabel;
        word.replaceWith(label);
        return;
    }
}
document.addEventListener('ui-language-change', function() {
    document.querySelectorAll('.para_capture[data-capture-caption]').forEach(renderCaptureCaption);
    document.querySelectorAll('.capture-viewer-unavailable').forEach(message => {
        message.textContent = appT('capture_viewer_title', 'Capture agrandie') + ' : ' + appT('capture_display_unavailable', 'indisponible');
    });
});
// The event journal shows this detail; the capture title already renders it.
function captureDuration(value) {
    return value === '—' ? '—' : String(value) + ' s';
}

function captureTimeWithoutOpponentDetail(value) {
    if (typeof value !== 'string' || (!value.includes('victory-opponent-detail') && !value.includes('combat-result-text'))) return value;
    const fragment = document.createElement('template');
    fragment.innerHTML = value;
    fragment.content.querySelectorAll('.victory-opponent-detail').forEach(function(detail) {
        const previous = detail.previousSibling;
        if (previous && previous.nodeType === Node.ELEMENT_NODE && previous.tagName === 'BR') previous.remove();
        detail.remove();
    });
    fragment.content.querySelectorAll('.combat-result-text').forEach(function(result) {
        const previous = result.previousSibling;
        if (previous && previous.nodeType === Node.COMMENT_NODE) previous.remove();
        result.remove();
    });
    return fragment.innerHTML;
}
function getCapture(result, Time){
    const originalTimeLabel = appT('time', 'Temps');
    const generation = captureFilterGeneration;

    $.ajax({
        url: "/capture",
        type :"GET",
        timeout:20000,
        contentType: "application/json"
        , success: function(response){
            if (generation !== captureFilterGeneration || !characterResponseMatches(response) || !captureOwnerMatches(response, 'current')) return;
            if (response?.request !== 'success' || typeof response.datas !== 'string' || !response.datas) {
                showCaptureRetry(reloadFilteredCaptures);
                return;
            }
          $(".chart-container").show();
          launchChart(mode_chart, 1);
          window.dispatchEvent(new CustomEvent('tracker-stats-updated'));
     
          let date_select = response["date"];
          let class_text = "";
          
        if(result == "Victory"){ 
                  class_text = "victory_text";
              }
        if(result == "Defeat"){    
                  class_text = "defeat_text";
              }
        if(result == "Egality"){
                  class_text = "egality_text";
              }

              
       
           
            const last_id_find = Number(response.capture_id);
           
            if(window.trackerDataScope.get() === 'current' &&
               (status_capture == class_text || status_capture == null || status_capture == "") &&
               ($('#capture_mode').val() === 'all' || $('#capture_mode').val() === response.mode)){
                $('.capture-scroll .no_capture').hide();
                if (!Number.isSafeInteger(last_id_find) || last_id_find <= 0) {
                    reloadFilteredCaptures();
                    return;
                }
                if (captureCardExists(last_id_find)) return;
                let captureMode = response.mode === 'Invasion' ? appT('invasion', 'Invasions') + ' · ' : response.mode === 'Defense' ? appT('defense', 'Monde envahi') + ' · ' : '';
                let opponent = response.opponent ? ' · ' + $('<span>').text(response.opponent).html() : '';
                let visibleResult = result === 'Victory' ? appT('victory', 'Victoire') : result === 'Defeat' ? appT('defeat', 'Défaite') : appT('draw', 'Égalité');
                const card = $("<div class='para_capture "+class_text+" add_para'><span><b>"+captureMode+visibleResult+opponent+"</b> "+captureTimeWithoutOpponentDetail(Time)+"</span><div class='img'><img src='data:image/jpg;base64,"+response["datas"]+"'/> </div><div class='posted'>"+last_id_find+"</div><div class='datePosted'>"+date_select+"</div></div>");
                markLiveCaptureTime(card[0], originalTimeLabel);
                rememberCaptureCaption(card[0], response.mode, class_text, response.opponent, response.steam_name);
                $(".capture-scroll").prepend(card);
                
            }
           
        }, error:function(xhr){
            if (generation !== captureFilterGeneration) return;
            if (xhr && (xhr.status === 403 || xhr.status === 423)) { window.location.reload(); return; }
            if (xhr && xhr.status === 0) refreshMonitorStatus();
            // A live notification can outlast the in-memory image. Keep the
            // journal and visible list available while offering a fresh read.
            showCaptureRetry(reloadFilteredCaptures);
        }
    })



}








$(".cadre_sign img, .app-header h1").hover(function(){
    $(".app-header h1").css("filter"," drop-shadow(0 0 20px #a68d60)");
    $(".cadre_sign img").css("filter"," drop-shadow(0 0 20px #a68d60)");

}, function(){
    $(".app-header h1").css("filter"," none");
    $(".cadre_sign img").css("filter"," none");
});

// Remove obsolete sidebar fields if a running server still has the old template cached.
document.getElementById('session_streak')?.remove();
document.getElementById('sidebar_peers')?.closest('.sidebar-summary-row')?.remove();

// Profile legend and live summary are shared by all browser tabs.
let sidebarSession = null;
function renderSessionSummary(data) {
    const previous = sidebarSession?.last;
    if (data) sidebarSession = data;
    const label = document.getElementById('sidebar_last_combat');
    if (!label) return;
    const last = sidebarSession && sidebarSession.last;
    if (!last) {
        const empty = appT('last_combat_empty', 'Aucun combat enregistré.');
        if (label.textContent !== empty) label.textContent = empty;
        return;
    }
    // Keep keyboard focus on the opponent link between polls. A language
    // change calls this function without data to refresh the labels.
    if (data && previous && ['result', 'mode', 'opponent', 'opponent_source', 'opponent_id']
        .every(key => previous[key] === last[key])) return;
    const outcomes = {
        victory: appT('victory', 'Victoire'), defeat: appT('defeat', 'Défaite'),
        draw: appT('draw', 'Égalité'), no_result: appT('no_result', 'Sans résultat'),
        connection_error: appT('session_connection_error', 'Erreur de connexion')
    };
    const outcome = document.createElement('span');
    outcome.className = 'sidebar-last-outcome';
    outcome.dataset.result = Object.hasOwn(outcomes, last.result) ? last.result : 'no_result';
    outcome.textContent = outcomes[outcome.dataset.result];
    label.replaceChildren(outcome);
    const mode = statsModeLabel(last.mode);
    if (mode) {
        const modeLabel = document.createElement('span');
        modeLabel.textContent = mode;
        label.append(modeLabel);
    }
    if (typeof last.opponent === 'string' && last.opponent.trim()) {
        const player = document.createElement('span');
        player.className = 'sidebar-last-player';
        player.textContent = appT('opponent', 'Adversaire');
        const opponent = document.createElement('button');
        opponent.type = 'button';
        opponent.className = 'encounter-player-link';
        opponent.textContent = last.opponent;
        opponent.addEventListener('click', function(event) {
            event.stopPropagation();
            if (window.openEncounteredPlayer) window.openEncounteredPlayer(last.opponent, last.opponent_source || '', last.opponent_id || '');
        });
        player.append(opponent);
        label.append(player);
    }
}
function renderProfileLegend(value) {
    const node = document.getElementById('sidebar_legend');
    node.textContent = value || '';
    node.hidden = !value;
}
let legendVersion = 0;
let legendSavedVersion = 0;
let legendSaving = false;
let legendSaveTimer = null;
function loadProfileLegend() {
    $.get('/profile-legend', function(data) {
        if (data.request !== 'success') return;
        if (legendVersion === legendSavedVersion && !legendSaving) {
            $('#profile_legend').val(data.legend);
            renderProfileLegend(data.legend);
        }
        renderSessionSummary(data.session);
    });
}
function saveProfileLegend() {
    clearTimeout(legendSaveTimer);
    legendSaveTimer = null;
    if (legendSaving || legendVersion === legendSavedVersion) return;
    legendSaving = true;
    const version = legendVersion;
    const value = $('#profile_legend').val();
    $.ajax({url:'/profile-legend', type:'POST', contentType:'application/json',
        data:JSON.stringify({legend:value})
    }).done(function(data) {
        legendSavedVersion = version;
        if (legendVersion === version) {
            renderProfileLegend(data.legend);
        }
    }).fail(function() {
        if (legendVersion === version) {
            appStatus(document.getElementById('profile_legend_status'), 'profile_legend_error', 'Impossible d’enregistrer la légende.');
        }
    }).always(function() {
        legendSaving = false;
        if (legendVersion !== version) saveProfileLegend();
    });
}
$('#profile_legend').on('input', function() {
    legendVersion++;
    renderProfileLegend(this.value);
    appStatus(document.getElementById('profile_legend_status'), '');
    clearTimeout(legendSaveTimer);
    legendSaveTimer = setTimeout(saveProfileLegend, 500);
}).on('blur', saveProfileLegend);
$(loadProfileLegend);

// The profile drawer is independent from the statistics page.
let sidebarTracking = false;
let sidebarGameRunning = null;
let sidebarMonitorReady = false;
let sidebarSessionGameSeen = false;
let sidebarSessionHadEvents = false;
let sidebarSessionHistoryReady = false;
let gameWindowStatusVersion = 0;

function resetGameSessionNotice(knownEmpty) {
    sidebarSessionGameSeen = false;
    sidebarSessionHadEvents = false;
    sidebarSessionHistoryReady = knownEmpty;
    // Keep past status changes as feed history, but retire their action link.
    document.getElementById('monitor_game_closed')?.removeAttribute('id');
    translateGameStatusNotices();
}

// The current session's event queue is replayed when a new tab attaches.
// A game event is also evidence the window was detected earlier in that session.
function rememberGameSessionActivity(response) {
    if (!response || response.monitor_running !== true || response.monitor_error) return;
    sidebarSessionHistoryReady = true;
    if (response.game_running === true) sidebarSessionGameSeen = true;
    const eventText = response.datas && response.datas.text;
    const gameEvent = typeof eventText === 'string' && eventText.split(',').some(function(part) {
        const event = part.trim();
        return event && !event.startsWith("Let's gooo !");
    });
    if (gameEvent || Number(response.session_summary?.combats) > 0) {
        sidebarSessionGameSeen = true;
        sidebarSessionHadEvents = true;
    }
}

// Creation is deferred until the interval's events have been rendered.
function syncGameClosedNotice(create) {
    let notice = document.getElementById('monitor_game_closed');
    const experienced = sidebarSessionGameSeen && sidebarSessionHadEvents;
    if (!sidebarTracking) {
        notice?.removeAttribute('id');
        translateGameStatusNotices();
        return;
    }
    const waiting = sidebarMonitorReady && sidebarGameRunning === false && sidebarSessionHistoryReady;
    function newNotice(resumed) {
        const next = document.createElement('p');
        next.id = 'monitor_game_closed';
        next.className = 'elden-off simple monitor-game-closed';
        next.classList.toggle('monitor-game-resumed', resumed);
        const hint = document.createElement('span');
        hint.className = 'monitor-game-closed-hint';
        const link = document.createElement('a');
        link.className = 'monitor-launch-game';
        link.href = 'steam://run/1245620';
        next.append(hint, link);
        document.querySelector('.cadreStats')?.append(next);
        return next;
    }
    if (!notice && create && waiting && experienced) notice = newNotice(false);
    if (notice && typeof sidebarGameRunning === 'boolean') {
        const resumed = notice.classList.contains('monitor-game-resumed');
        if (resumed !== sidebarGameRunning) {
            // Once later events exist, retain the old state at its original
            // place and append the new state instead of rewriting history.
            if (notice !== notice.parentElement?.lastElementChild) {
                notice.removeAttribute('id');
                notice = newNotice(sidebarGameRunning);
            } else {
                notice.classList.toggle('monitor-game-resumed', sidebarGameRunning);
            }
        }
    }
    translateGameStatusNotices();
}
function translateGameStatusNotices() {
    document.querySelectorAll('.cadreStats .monitor-game-closed').forEach(function(notice) {
        const resumed = notice.classList.contains('monitor-game-resumed');
        notice.querySelector('.monitor-game-closed-hint').textContent = resumed
            ? appT('monitor_game_resumed_hint', 'Fenêtre du jeu détectée : le suivi de vos rencontres peut reprendre')
            : appT('monitor_game_closed_hint', 'Nous ne détectons plus la fenêtre du jeu. S’il est fermé, relancez-le pour continuer à tracker vos rencontres avec les autres joueurs');
        const link = notice.querySelector('.monitor-launch-game');
        link.textContent = appT('monitor_launch_game', 'Lancer le jeu Elden Ring');
        // Only the current red notice offers the action; older entries are
        // historical and must not invite launching an already-running game.
        link.hidden = resumed || notice.id !== 'monitor_game_closed';
    });
}
function renderMonitorStatus(deferGameNotice) {
    const node = $('.cadreStats .monitor-status');
    if (!node.length || !sidebarTracking) return;
    let label;
    if (!sidebarMonitorReady) label = text_active[4];
    else if (sidebarGameRunning === false && sidebarSessionHistoryReady) label = appT('sidebar_game_waiting', 'En attente du jeu');
    else if (sidebarGameRunning !== true) label = appT('sidebar_game_checking', 'Vérification du jeu…');
    else label = appT('monitor_tracking_active', 'Suivi actif');
    const waiting = sidebarMonitorReady && sidebarGameRunning === false && sidebarSessionHistoryReady;
    const checking = !waiting && (!sidebarMonitorReady || sidebarGameRunning !== true);
    node.toggleClass('monitor-starting', !sidebarMonitorReady)
        .toggleClass('monitor-game-waiting', waiting)
        .toggleClass('monitor-game-checking', checking);
    if (waiting && !(sidebarSessionGameSeen && sidebarSessionHadEvents)) {
        let title = node[0].querySelector('.monitor-waiting-title');
        if (!title) {
            const content = document.createDocumentFragment();
            title = document.createElement('span'); title.className = 'monitor-waiting-title';
            const hint = document.createElement('span'); hint.className = 'monitor-waiting-hint';
            const launch = document.createElement('a'); launch.className = 'monitor-launch-game'; launch.href = 'steam://run/1245620';
            content.append(title, hint, launch);
            node[0].replaceChildren(content);
        }
        title.textContent = label;
        node[0].querySelector('.monitor-waiting-hint').textContent = appT('monitor_waiting_launch_hint', 'Lancez le jeu pour commencer à tracker vos rencontres avec les autres joueurs');
        node[0].querySelector('.monitor-launch-game').textContent = appT('monitor_launch_game', 'Lancer le jeu Elden Ring');
    } else if (node[0].childElementCount || node[0].textContent !== label) {
        node.text(label);
    }
    if (deferGameNotice !== true) syncGameClosedNotice(false);
}
function renderSidebar() {
    const tracking = document.getElementById('sidebar_tracking');
    const mode = document.getElementById('sidebar_mode');
    if (!tracking || !mode) return;
    if (!sidebarTracking) {
        tracking.textContent = appT('detection_disabled', 'Détection désactivée');
    } else if (sidebarGameRunning === false) {
        tracking.textContent = appT('sidebar_game_waiting', 'En attente du jeu');
    } else if (sidebarGameRunning !== true || !sidebarMonitorReady) {
        tracking.textContent = appT('sidebar_game_checking', 'Vérification du jeu…');
    } else {
        tracking.textContent = appT('monitor_tracking_active', 'Suivi actif');
    }
    mode.textContent = detected_stats_mode ? statsModeLabel(detected_stats_mode) : appT('unknown_mode', 'Mode non déterminé');
}
const sidebarToggle = document.getElementById('sidebar_toggle');
sidebarToggle.replaceChildren(); // Remove the edge handle in cached templates.
if (!sidebarToggle.closest('.app-header')) document.querySelector('.app-header .main-menu').after(sidebarToggle);
function updateSidebarToggle() {
    const label = appT(sidebarToggle.dataset.i18nAria, sidebarToggle.dataset.i18nAriaFr);
    sidebarToggle.setAttribute('aria-label', label);
    sidebarToggle.title = label;
}
function setSidebarOpen(open, persist = true) {
    document.body.classList.toggle('profile-sidebar-open', open);
    sidebarToggle.setAttribute('aria-expanded', String(open));
    sidebarToggle.dataset.i18nAria = open ? 'sidebar_close' : 'sidebar_open';
    sidebarToggle.dataset.i18nAriaFr = open ? 'Fermer le panneau de profil' : 'Ouvrir le panneau de profil';
    updateSidebarToggle();
    if (persist) { try { localStorage.setItem('trackerProfileSidebarOpen', open ? '1' : '0'); } catch (_) {} }
    if (myChart) setTimeout(() => myChart?.resize?.(), 670);
}
// Body dimensions include the interface scale, unlike window.innerWidth.
function needsProfileOverlay() {
    return document.body.clientWidth < 920;
}
let initialSidebarOpen = !needsProfileOverlay();
try {
    const preference = localStorage.getItem('trackerProfileSidebarOpen');
    if (preference !== null) initialSidebarOpen = preference !== '0';
} catch (_) {}
document.body.classList.toggle('profile-overlay', needsProfileOverlay());
setSidebarOpen(initialSidebarOpen, false);
document.documentElement.classList.remove('sidebar-start-closed');
// Temporarily uncover the selected page without changing the saved preference.
let restoreDockedProfile = false;
function uncoverActivePage() {
    if (needsProfileOverlay() && document.querySelector('.main-menu li.active:not(#start)') &&
        document.body.classList.contains('profile-sidebar-open')) {
        restoreDockedProfile = true;
        setSidebarOpen(false, false);
    }
}
document.querySelector('.main-menu').addEventListener('click', () => queueMicrotask(uncoverActivePage));
function adaptProfileLayout() {
    const overlay = needsProfileOverlay();
    if (overlay === document.body.classList.contains('profile-overlay')) return;
    document.body.classList.toggle('profile-overlay', overlay);
    if (overlay) uncoverActivePage();
    else if (restoreDockedProfile) {
        restoreDockedProfile = false;
        setSidebarOpen(true, false);
    }
}
if (window.ResizeObserver) new ResizeObserver(adaptProfileLayout).observe(document.body);
else window.addEventListener('resize', adaptProfileLayout);
sidebarToggle.addEventListener('click', function() {
    restoreDockedProfile = false;
    setSidebarOpen(!document.body.classList.contains('profile-sidebar-open'));
});
document.addEventListener('keydown', function(event) {
    if (event.key !== 'Escape' || event.defaultPrevented || !document.body.matches('.profile-overlay.profile-sidebar-open')) return;
    if (document.querySelector('dialog[open], .capture-viewer-overlay:not([hidden])') || event.target.closest?.('input,select,textarea')) return;
    sidebarToggle.click();
    sidebarToggle.focus();
});
document.addEventListener('ui-language-change', function() {
    Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
    renderSidebar();
    renderMonitorStatus();
    translateGameStatusNotices();
    renderSessionSummary();
    updateSidebarToggle();
    if (!document.getElementById('stats_panel').hidden && typeof mode_chart !== 'undefined') launchChart(mode_chart, mode_window);
});
function closeStatistics() {
    statsLastModeRequestVersion++;
    window.statsModePending = false;
    window.statsModeUnavailable = false;
    document.getElementById('stats_panel').hidden = true;
    document.getElementById('menu_button_info').classList.remove('active');
}
$('#menu_button_info').on('click', function() {
    const panel = document.getElementById('stats_panel');
    if (!panel.hidden) { closeStatistics(); return; }
    ['menu_button_captures', 'menu_button_multi', 'menu_button_settings', 'menu_button_players', 'menu_button_history'].forEach(function(id) {
        const button = document.getElementById(id);
        if (button.classList.contains('active')) button.click();
    });
    panel.hidden = false;
    this.classList.add('active');
    updateStatsModeVisibility();
    initializeLastPlayedStatsMode();
    setTimeout(function() { if (myChart && typeof myChart.resize === 'function') myChart.resize(); }, 100);
});
['menu_button_captures', 'menu_button_multi', 'menu_button_settings', 'menu_button_players', 'menu_button_history', 'start'].forEach(function(id) {
    document.getElementById(id).addEventListener('click', closeStatistics);
});
var menu_settings = false; 
$("#menu_button_settings").click(function(){
    if(menu_settings == true){
       
        if($(".presentation").length != 0){
            $(".presentation").fadeIn();
        }
        $(".cadre_resu").fadeIn();
        $(this).removeClass("active");
        $(".settings-panel").css("display","none");
        menu_settings = false;
    } else {
        if($(".presentation").length != 0){
            $(".presentation").fadeOut();
        }
        if($("#menu_button_multi").hasClass("active")){
            $("#menu_button_multi").click();
        }
        if($("#menu_button_captures").hasClass("active")){
            $("#menu_button_captures").click();
        }
        $(".cadre_resu").hide();
        $(this).addClass("active");
        $(".settings-panel").css("display","flex");
        menu_settings = true
        $(".contente_header_settings .btn_menu_settings").first().click();
        $(".setting_user_detail").addClass("hide");
        $(".detail_pseudo").addClass("hide");
        $("#save_lvl").addClass("hide");
        $(".lvl_save").addClass("hide");
        $(".preview_img_profil").hide();
        $(".setting_user_level").addClass("hide");
        $(".detail_pseudo").addClass("hide");
        $(".detail_img").addClass("hide");
        $("#capture_img_profil").show();
        $("#save_img").addClass("hide");
        $(".avatr_save").hide();
        preview_img_profil = false;
        clearInterval(runUser);
    }
});
var menu_multi = false;
$("#menu_button_multi").click(function(){
     
    if(menu_multi == true){
        $(this).removeClass("active");
        $(".cadre_multi").hide();
        // $(".sub_carde_user .profile-card").remove();
        menu_multi = false;
    } else {
        if($("#menu_button_captures").hasClass("active")){
            $("#menu_button_captures").click();
        }
        if($("#menu_button_settings").hasClass("active")){
            $("#menu_button_settings").click();
        }
        if(!document.body.classList.contains("profile-sidebar-open")){
            $(".chart-container").show();
            launchChart(mode_chart, 1);
        }
        // $(".sub_carde_user .profile-card").remove();
        // $(".sub_carde_user").append($(".profile-card ").clone());
        $(this).addClass("active");
        $(".cadre_multi").show();
        menu_multi = true
       
        setTimeout(function() {
            $("input#pseudo").focus();
        }, 200);
    }
});
var menu_capture = false;
$("#menu_button_captures").click(function(){

    if(menu_capture == true){
        $(this).removeClass("active");
            $(".capture-toolbar").hide();
        if($(".profile-card").hasClass("hide")){
            $(".profile-card").removeClass("hide");
        }
        if($(".para_capture").length == 0){
            $(".no_capture").hide();
        }
      
        menu_capture = false;
    } else {
        if(!$(".capture-scroll .para_capture, .capture-load-error, .next_captures_loader").length){
            $(".no_capture").show();
        }
        if($("#menu_button_multi").hasClass("active")){
            $("#menu_button_multi").click();
        }
        if($("#menu_button_settings").hasClass("active")){
            $("#menu_button_settings").click();
        }
        $(".capture-toolbar").css('display', 'flex');
        $(this).addClass("active");
        menu_capture = true
       
    }
    setTimeout(function() {
        $('.capture-scroll').scrollTop(0);
    }, 100);
});



let captureViewerIndex = -1;
let captureViewerPlayer = null;
let captureViewerContext = null;

function prepareCaptureViewer(overlay) {
    const content = overlay && overlay.querySelector('.capture-viewer-content');
    if (!content) return null;
    content.setAttribute('role', 'dialog');
    content.dataset.i18nAria = 'capture_viewer_title';
    content.dataset.i18nAriaFr = 'Capture agrandie';
    content.setAttribute('aria-label', appT('capture_viewer_title', content.dataset.i18nAriaFr));
    [
        ['capture-viewer-close', '×', 'close_capture', 'Fermer la capture'],
        ['capture-viewer-prev', '‹', 'previous_capture', 'Capture précédente'],
        ['capture-viewer-next', '›', 'next_capture', 'Capture suivante']
    ].forEach(([className, symbol, key, french]) => {
        let button = content.querySelector('.' + className);
        if (!button) {
            button = document.createElement('button'); button.type = 'button';
            button.className = className === 'capture-viewer-close' ? className : 'capture-viewer-nav ' + className;
            button.textContent = symbol; content.appendChild(button);
        }
        button.dataset.i18nAria = key; button.dataset.i18nAriaFr = french;
        button.setAttribute('aria-label', appT(key, french));
    });
    return overlay;
}

function ensureCaptureViewer() {
    let overlay = document.getElementById('capture_viewer_overlay');
    if (overlay) return prepareCaptureViewer(overlay);
    // The script is loaded before the template's modal. Wait until the parser
    // has finished before deciding that a cached template needs a fallback.
    if (document.readyState === 'loading' || !document.body) return null;
    overlay = document.createElement('div'); overlay.id = 'capture_viewer_overlay';
    overlay.className = 'capture-viewer-overlay'; overlay.hidden = true;
    const content = document.createElement('div'); content.className = 'capture-viewer-content';
    overlay.appendChild(content); prepareCaptureViewer(overlay); document.body.appendChild(overlay);
    // If another component adds the real modal later, keep one instance and
    // transfer an open card rather than interrupting the viewer.
    if (typeof MutationObserver === 'function') {
        const fallback = overlay;
        const observer = new MutationObserver(() => {
            if (!fallback.isConnected) { observer.disconnect(); return; }
            const replacement = Array.from(document.querySelectorAll('[id="capture_viewer_overlay"]'))
                .find(node => node !== fallback && node.querySelector('.capture-viewer-content'));
            if (!replacement) return;
            prepareCaptureViewer(replacement);
            if (!fallback.hidden) {
                const nextContent = replacement.querySelector('.capture-viewer-content');
                const hadFocus = fallback.contains(document.activeElement);
                fallback.querySelectorAll('.capture-viewer-card').forEach(card => nextContent.appendChild(card));
                ['capture-viewer-prev', 'capture-viewer-next'].forEach(className => {
                    replacement.querySelector('.' + className).disabled = fallback.querySelector('.' + className).disabled;
                });
                replacement.hidden = false;
                fallback.remove(); observer.disconnect();
                if (hadFocus) { nextContent.tabIndex = -1; nextContent.focus(); }
            } else {
                fallback.remove(); observer.disconnect();
            }
        });
        // The template's modal is a direct child of body; ignore the frequent
        // updates inside panels while waiting for a late template insertion.
        observer.observe(document.body, {childList:true});
    }
    return overlay;
}

$(function() { ensureCaptureViewer(); });

function visibleCaptureCards() {
    return $('.captures-panel .para_capture:visible').toArray();
}

function showCaptureViewer(index) {
    if (captureViewerPlayer) {
        // Statistics references belong to one confirmed character, even if
        // another page is currently showing unattributed data.
        if (captureViewerContext && selectedStatsCharacterId() !== captureViewerContext.characterId) {
            closeCaptureViewer();
            return;
        }
        const refs = captureViewerPlayer;
        if (index < 0 || index >= refs.length) return;
        captureViewerIndex = index;
        $('.capture-viewer-card').remove();
        const ref = refs[index];
        const classes = {victory:'victory_text', defeat:'defeat_text', draw:'egality_text'};
        const resultClass = classes[ref.outcome] || '';
        const card = document.createElement('div');
        card.className = 'para_capture capture-viewer-card ' + resultClass;
        const caption = document.createElement('span');
        const title = document.createElement('b');
        const durationLabel = document.createElement('em');
        durationLabel.className = 'capture-duration-label';
        durationLabel.style.fontStyle = 'normal';
        durationLabel.textContent = appT('time', 'Temps');
        caption.append(title, document.createElement('br'), durationLabel, document.createTextNode(': ' + captureDuration(ref.duration)));
        const frame = document.createElement('div');
        frame.className = 'img';
        const img = document.createElement('img');
        img.alt = '';
        img.addEventListener('error', () => {
            if (!card.isConnected) return;
            const message = document.createElement('div');
            message.className = 'capture-viewer-unavailable';
            message.textContent = appT('capture_viewer_title', 'Capture agrandie') + ' : ' + appT('capture_display_unavailable', 'indisponible');
            frame.replaceChildren(message);
        });
        const scope = captureViewerContext ? captureViewerContext.scope : window.trackerDataScope.get();
        const expectedOwner = captureViewerContext ? '&character_id=' + encodeURIComponent(captureViewerContext.characterId) : '';
        img.src = '/players/capture/' + ref.id + '?scope=' + encodeURIComponent(scope) + expectedOwner;
        frame.appendChild(img);
        const posted = document.createElement('div');
        posted.className = 'posted'; posted.textContent = String(ref.id);
        const date = document.createElement('div');
        date.className = 'datePosted'; date.textContent = ref.date || '';
        card.append(caption, frame, posted, date);
        rememberCaptureCaption(card, ref.mode, resultClass, ref.opponent || '', '');
        $('#capture_viewer_overlay .capture-viewer-content').append(card);
        $('.capture-viewer-prev').prop('disabled', index === 0);
        $('.capture-viewer-next').prop('disabled', index === refs.length - 1);
        return;
    }
    const cards = visibleCaptureCards();
    if (index < 0 || index >= cards.length) return;
    captureViewerIndex = index;
    $('.capture-viewer-card').remove();
    $('.capture_absolute_launch').removeClass('capture_absolute_launch');
    const card = $(cards[index]);
    const copy = card.clone().addClass('capture-viewer-card').removeClass('add_para capture_absolute_launch').removeAttr('role tabindex');
    $('#capture_viewer_overlay .capture-viewer-content').append(copy);
    card.addClass('capture_absolute_launch');
    $('.capture-viewer-prev').prop('disabled', index === 0);
    $('.capture-viewer-next').prop('disabled', index === cards.length - 1);
}

function closeCaptureViewer() {
    const source = document.querySelector('.capture-scroll .capture_absolute_launch');
    const returnFocus = document.activeElement?.closest('.capture-viewer-content');
    $('#capture_viewer_overlay').prop('hidden', true);
    $('.capture-viewer-card').remove();
    $('.capture_absolute_launch').removeClass('capture_absolute_launch');
    captureViewerIndex = -1;
    captureViewerPlayer = null;
    captureViewerContext = null;
    if (source && returnFocus) source.focus({preventScroll:true});
}

// Reuse the capture viewer with a player's complete, image-free reference
// list. Images are fetched individually only when the viewer displays them.
window.openPlayerCapture = function(refs, captureId, options) {
    if (!Array.isArray(refs)) return false;
    let context = null;
    if (options !== undefined) {
        if (!options || options.scope !== 'current' || typeof options.characterId !== 'string' ||
                !options.characterId || selectedStatsCharacterId() !== options.characterId) return false;
        context = {scope:'current', characterId:options.characterId};
    }
    const items = refs.filter(ref => ref && Number.isSafeInteger(ref.id) && ref.id > 0);
    const index = items.findIndex(ref => ref.id === captureId);
    if (index < 0) return false;
    if (!ensureCaptureViewer()) return false;
    closeCaptureViewer();
    captureViewerPlayer = items;
    captureViewerContext = context;
    showCaptureViewer(index);
    $('#capture_viewer_overlay').prop('hidden', false);
    $('#capture_viewer_overlay .capture-viewer-content').attr('tabindex', '-1').trigger('focus');
    return true;
};

window.addEventListener('tracker-character-selection', function (event) {
    if (captureViewerContext && (!event.detail || event.detail.id !== captureViewerContext.characterId)) closeCaptureViewer();
});
window.addEventListener('tracker-stats-identity-invalid', function () {
    if (captureViewerContext) closeCaptureViewer();
});

$(document).on('keydown', '.captures-panel .para_capture', function(event) {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    event.preventDefault();
    if (!event.repeat) this.click();
});
$(document).on('click', '.captures-panel .para_capture', function() {
    const index = visibleCaptureCards().indexOf(this);
    if (index < 0 || !ensureCaptureViewer()) return;
    closeCaptureViewer();
    showCaptureViewer(index);
    $('#capture_viewer_overlay').prop('hidden', false);
    $('#capture_viewer_overlay .capture-viewer-content').attr('tabindex', '-1').trigger('focus');
});

function closeCaptureViewerOnOutsideEvent(event) {
    const overlay = document.getElementById('capture_viewer_overlay');
    if (!overlay || overlay.hidden) return;
    const target = event.target;
    const element = target && typeof target.closest === 'function' ? target : target && target.parentElement;
    if (!element || typeof element.closest !== 'function' || !element.closest('.capture-viewer-content')) closeCaptureViewer();
}
document.addEventListener('pointerdown', closeCaptureViewerOnOutsideEvent, true);
document.addEventListener('focusin', closeCaptureViewerOnOutsideEvent, true);
$(document).on('click', '.capture-viewer-close', closeCaptureViewer);
$(document).on('click', '.capture-viewer-prev', function() { showCaptureViewer(captureViewerIndex - 1); });
$(document).on('click', '.capture-viewer-next', function() { showCaptureViewer(captureViewerIndex + 1); });
$(document).on('keydown', function(event) {
    if ($('#capture_viewer_overlay').prop('hidden')) return;
    if (event.key === 'Escape') closeCaptureViewer();
    if (event.key === 'ArrowLeft') { event.preventDefault(); showCaptureViewer(captureViewerIndex - 1); }
    if (event.key === 'ArrowRight') { event.preventDefault(); showCaptureViewer(captureViewerIndex + 1); }
});



// Reuse the filters and scroll container, including those in cached pages.
(function initGallery() {
    const toolbar = captureContainer.querySelector('.capture-toolbar');
    const list = captureContainer.querySelector('.capture-scroll');
    const heading = document.createElement('div');
    heading.className = 'gallery-heading';
    heading.innerHTML = '<h2></h2><span></span>';
    toolbar.prepend(heading);
    const tools = document.createElement('div');
    tools.className = 'gallery-tools';
    tools.innerHTML = `
        <button type="button" class="gallery-density" aria-pressed="false">
          <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M3 3h4v4H3zm7 0h4v4h-4zm7 0h4v4h-4zM3 10h4v4H3zm7 0h4v4h-4zm7 0h4v4h-4zM3 17h4v4H3zm7 0h4v4h-4zm7 0h4v4h-4z"/></svg>
        </button>
        <button type="button" class="gallery-split" aria-pressed="false">
          <svg aria-hidden="true" viewBox="0 0 24 24"><rect x="2.5" y="3.5" width="19" height="17" rx="2" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M3 13h18v2H3z"/></svg>
        </button>`;
    toolbar.querySelector('.up_capture')?.remove();
    toolbar.append(tools);
    const density = tools.querySelector('.gallery-density');
    const split = tools.querySelector('.gallery-split');
    function translateGallery() {
        heading.querySelector('h2').textContent = document.getElementById('menu_button_captures').textContent.trim();
        density.title = appT('gallery_compact', 'Grille compacte');
        split.title = appT('gallery_split', 'Vue partagée avec le suivi');
        for (const button of [density, split]) button.setAttribute('aria-label', button.title);
    }
    function countCaptures() {
        const count = list.querySelectorAll('.para_capture').length;
        heading.querySelector('span').textContent = count + (count >= 50 && scroll_request === false ? '+' : '');
    }
    function changeLayout(button, className) {
        const top = list.getBoundingClientRect().top;
        const anchor = [...list.querySelectorAll('.para_capture')].find(card => card.getBoundingClientRect().bottom > top + 8);
        button.setAttribute('aria-pressed', String(captureContainer.classList.toggle(className)));
        if (anchor && list.scrollTop) list.scrollTop += anchor.getBoundingClientRect().top - list.getBoundingClientRect().top;
    }
    density.onclick = () => changeLayout(density, 'gallery-compact');
    split.onclick = () => changeLayout(split, 'gallery-shared');
    document.addEventListener('ui-language-change', translateGallery);
    translateGallery();
    countCaptures();
    new MutationObserver(countCaptures).observe(list, {childList:true});
})();
var firstInit = false;
var size_notify = [];
var notif_global = "";
let initIdentityRetries = 0;
function showInitializationRetry() {
    const splash = document.querySelector('.sprit');
    if (!splash || firstInit) return;
    const panel = document.createElement('div');
    panel.className = 'startup-retry';
    const message = document.createElement('p');
    message.setAttribute('role', 'alert');
    message.textContent = appT('initialization_failed', 'L’initialisation des données a échoué. Consultez le journal des erreurs s’il est disponible.');
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.textContent = appT('online_steam_retry', 'Réessayer');
    retry.addEventListener('click', () => {
        retry.disabled = true;
        initIdentityRetries = 0;
        init();
    });
    panel.append(message, retry);
    splash.querySelector('.startup-retry')?.remove();
    splash.querySelector('.main')?.setAttribute('hidden', '');
    splash.appendChild(panel);
    if (!document.querySelector('dialog[open]')) retry.focus();
}
function init(){
    const captureGenerationAtInit = captureFilterGeneration;
    const monitorAtInit = monitorStatusGeneration;
    const scopeAtInit = window.trackerDataScope.get();
    $.ajax({
        url: "/init",
        type :"GET",
        timeout:20000,
        data: {scope: scopeAtInit},
        contentType: "application/json"
        , success: function(response){
            if (!response || !Array.isArray(response.user) || !Array.isArray(response.settings) ||
                !Array.isArray(response.captures?.[0])) {
                showInitializationRetry();
                return;
            }
            if (!characterResponseMatches(response)) {
                if (initIdentityRetries++ < 3) window.setTimeout(init, 250);
                else showInitializationRetry();
                return;
            }
            initIdentityRetries = 0;
            document.querySelector('.startup-retry')?.remove();
            let size = response["size_notification"];
            size_notify = size;
            
            let notif = response["notif"];
            notif_global = notif;
            let language_default = response["language_default"];
            let captures = response["captures"];
            let user = response["user"];
            window.savedProfileSnapshot = {name:user[1], level:user[19], avatar:user[6]};
            if (window.updateSavedProfilePreview) window.updateSavedProfilePreview(window.savedProfileSnapshot);
            let score = response["user"][16];
            let victory = response["user"][2];
            let defeat = response["user"][3];
            let egality = response["user"][4];
            let ratio = response["user"][7];
            let combats = response["user"][9];
            let noResult = response["user"][10];
            let fight_exit = response["user"][11];
            let abandons = response["user"][12];
            let serie_victoir = response["user"][13];
            let serie_defeat = response["user"][14];
            let connexionError = response["user"][17];
            let gameExit = response["user"][18];
            let userLvl = response["user"][19];
          
            // Global Notify top
            notify_top = response["settings"][4];
           
            if (response["user"][1] && response["user"][6] && parseInt(response["user"][19], 10) > 0) {
                $(".carde_info[info=profile]").remove();
            }
            if(language_default == false){
                $(".carde_info[info=languages]").remove();
            }
            let autoStart = response["settings"][6];
            let resolution = response["settings"][2]+"x"+response["settings"][1];
            let zoomWindow = response["settings"][3];
            $(".score_count").not('#stats_panel .score_count').text(score);
            $(".victory_count").not('#stats_panel .victory_count').text(victory);
            $(".defeat_count").not('#stats_panel .defeat_count').text(defeat);
            $(".egality_count").not('#stats_panel .egality_count').text(egality);
            $(".abandons_count").not('#stats_panel .abandons_count').text(abandons);
            window.trackerSidebarFightCount = combats;
            $(".combats_count").not('#stats_panel .combats_count').text(combats);
            $(".noResult_count").not('#stats_panel .noResult_count').text(noResult);
            $(".ratio_count").not('#stats_panel .ratio_count').text(ratio);
            $(".fight_exit").text(fight_exit);
            $(".serie_victory_count").not('#stats_panel .serie_victory_count').text(serie_victoir);
            $(".serie_defeat_count").not('#stats_panel .serie_defeat_count').text(serie_defeat);
            $(".resolution").text(resolution);
            $(".zoomWindow").text(zoomWindow+"%");
            $(".connexionError_count").not('#stats_panel .connexionError_count').text(connexionError);
            $(".gameExit_count").not('#stats_panel .gameExit_count').text(gameExit);
            $(".userLvl_count").text(userLvl);
            if (window.updateSidebarProfile) window.updateSidebarProfile(user[1], userLvl, response.development_build);
            renderAutoStart(autoStart === 'true');
            if(autoStart === 'true'){
                if (!firstInit) setTimeout(function() {
                    // This is a toggle. A restored session or a manual action
                    // in the meantime must never be turned into a stop.
                    const start = document.getElementById('start');
                    if (start_ready && !trackerDisconnected && monitorStatusGeneration === monitorAtInit &&
                        start && !start.classList.contains('active')) start.click();
                }, 500);
               
            }
            
            if (user[1] != ''){

                $(".userName").text(user[1]).keyup();
                $("#pseudo").val(user[1]);
            }  

          
                   
              
                $(".panel_user").removeClass("hide");
               

             if(firstInit == false){

                if(user[6] != ''){
                    
                    $(".img_user .fakeImageuser").hide();
                    if($(".user_img_carde").length != 0){
                        $(".user_img_carde").attr("src","data:image/jpg;base64,"+user[6]);
                    }else {
                        $(".img_user").prepend("<img class='user_img_carde' src='data:image/jpg;base64,"+user[6]+"'>");
                    }
                    $(".panel_user p span").text(user[7]);
                }

                let langue_select = window.selectedInterfaceLanguage || response.interface_language || user[5];
        
                launchLanguages(langue_select);

                if (captureGenerationAtInit === captureFilterGeneration) {
                    if (Object.prototype.hasOwnProperty.call(response, 'capture_owner')) captureDisplayedOwner = response.capture_owner;
                    if (captureOwnerMatches(response, scopeAtInit)) appendSavedCaptures(response.captures[0], response.steam_names);
                    else window.setTimeout(reloadFilteredCaptures, 250);
                }
                loaderInit();
                
               
            }
           
          
            firstInit = true;
            window.trackerSidebarStartup?.ready('profile');
        }, error:function(response){
            if (response && response.status === 409 && initIdentityRetries++ < 3) {
                window.trackerDataScope.refresh();
                window.setTimeout(init, 250);
                return;
            }
            window.trackerSidebarStartup?.ready('profile');
            showInitializationRetry();
        }
    })

}
var scroll_request = false;
function appendSavedCaptures(rows, steamNames, filter) {
    const list = document.querySelector('.capture-scroll');
    const existing = new Set(Array.from(list.querySelectorAll('.para_capture .posted'), node => node.textContent.trim()));
    const cards = document.createDocumentFragment();
    for (let i = rows.length - 1; i >= 0; --i) {
        const row = rows[i];
        if (!Array.isArray(row) || row.length < 9 || existing.has(String(row[0]))) continue;
        const result = row[4] == 1 ? 'egality_text' : row[3] == 1 ? 'defeat_text' : row[2] == 1 ? 'victory_text' : '';
        if (filter && filter !== result) continue;
        existing.add(String(row[0]));
        const card = $('<div>').addClass('para_capture').addClass(result);
        const caption = $('<span>').append($('<b>'), $('<br>'), document.createTextNode(' '),
            $('<em>').addClass('capture-duration-label').css('font-style', 'normal'),
            document.createTextNode(': ' + captureDuration(row[5])));
        card.append(caption, $('<div>').addClass('img').append($('<img>').attr('src', 'data:image/jpg;base64,' + row[8])),
            $('<div>').addClass('posted').text(row[0]), $('<div>').addClass('datePosted').text(row[6]));
        rememberCaptureCaption(card[0], row[7], result, row[1], captureSteamName(steamNames, row[0]));
        cards.appendChild(card[0]);
    }
    list.appendChild(cards);
}

function showCaptureRetry(retry) {
    $('.capture-scroll .capture-load-error, .capture-scroll .next_captures_loader').remove();
    const message = $('<div>').addClass('capture-load-error').attr('role', 'status');
    const label = $('<span>').attr('data-i18n', 'history_action_error').text(appT('history_action_error', 'L’opération a échoué. Réessayez.'));
    const button = $('<button type="button">').attr('data-i18n', 'online_steam_retry').text(appT('online_steam_retry', 'Réessayer'));
    button.one('click', function() { message.remove(); retry(); });
    $('.capture-scroll').append(message.append(label, button));
}

function loadNextCaptures() {
    if (scroll_request !== false || $('#capture_mode').val() !== 'all' || status_capture) return;
    const generation = captureFilterGeneration;
    const requestedScope = window.trackerDataScope.get();
    const before = Number($('.capture-scroll .para_capture .posted').last().text());
    const scoped = window.trackerDataScope.supported();
    if (scoped && (!Number.isSafeInteger(before) || before <= 0)) {
        scroll_request = null;
        return;
    }
    scroll_request = true;
    $('.capture-scroll').append("<div class='next_captures_loader'><span></span><span></span><span></span></div>");
    function failed() {
        if (generation !== captureFilterGeneration) return;
        // Don't retry on every scroll event while the local server is down.
        scroll_request = null;
        showCaptureRetry(function() {
            if (generation !== captureFilterGeneration) return;
            scroll_request = false;
            loadNextCaptures();
        });
    }
    $.ajax({url:'/nextCaptures', timeout:20000, data:scoped ? {scope:requestedScope, before:before} : {}}).done(function(response) {
        if (generation !== captureFilterGeneration) return;
        if (response?.request !== 'success' || !Array.isArray(response.captures?.[0])) return failed();
        if (!captureOwnerMatches(response, requestedScope)) return reloadFilteredCaptures();
        const rows = response.captures[0];
        $('.capture-scroll .next_captures_loader').remove();
        appendSavedCaptures(rows, response.steam_names);
        scroll_request = rows.length < 50 ? null : false;
    }).fail(failed);
}

$('.capture-scroll').on('scroll', function() {
    if (this.scrollTop + this.clientHeight + 100 >= this.scrollHeight &&
        this.querySelectorAll('.para_capture').length >= 50) loadNextCaptures();
});

$(".contente_header_settings .btn_menu_settings").click(function(e){

        
        if($(this).hasClass("active_setting") == false){
            if($(this).attr("menu") == "2" ){
                
                    initSetting();
            
            }
            if($(this).attr("menu") == "3"){
                setTimeout(function() {
                    $("#pseudo").focus();
                }, 100);
                
            }
            $(".contente_header_settings .btn_menu_settings").removeClass("active_setting");
            $(this).addClass("active_setting");
            $(".contente_settings").addClass("hide");
            $(".contente_settings[setting="+$(this).attr('menu')+"]").removeClass("hide");
        }

});

$("input[type=text]#pseudo").click(function () {
    $(".setting_user_level").addClass("hide");
    $(".setting_user_detail").addClass("hide");
    $(".detail_pseudo").removeClass("hide");
});

$("input[type=text]#pseudo").keyup(function () {
 
    
    if(/^[a-zA-Z0-9]*$/.test($(this).val()) && $(this).val().length != 0) {
        $("#notcs").text("o").css("color","lime");
	    let pseudo_lengt = $(this).val().length;
      
	    if(pseudo_lengt != 0 && pseudo_lengt <= 16 && pseudo_lengt >= 3){
            $("#max21, #min3").text("o").css("color","lime");
        
            let pseudo = $(this).val();
           
            if(/^[a-zA-Z0-9]*$/.test(pseudo) && $(this).val().length != 0 && $(this).val().length <= 16 && $(this).val().length >= 3) {
                $.post("/addUser", {"pseudo": pseudo},function(response){
                    if(response["request"] == "success"){
                        
                        if (response["pseudo"] != ''){
                            $(".carde_info[info=pseudo]").fadeOut();
                            $(".userName").text(response["pseudo"]);
                            if (window.updateSidebarProfile) window.updateSidebarProfile(response["pseudo"]);
                            $(".panel_pseudo").remove();
                            $(".panel_img").removeClass("hide");
                            $("#save_pseudo").addClass("hide");
                        }
        
                    }
                    
                    
                }); 
            }

        } else {
            $("#max21, #min3").text("o").css("color","red");
            $('#save_pseudo').prop("disabled", true);
        }
    } else {

        let pseudo_lengt = $(this).val().length;
   
	    if(pseudo_lengt > 16 && pseudo_lengt < 3){
            $("#max21, #min3").text("o").css("color","red");
        }
        $("#notcs").text("o").css("color","red");
        $('#save_pseudo').prop("disabled", true);
    }
    $(".setting_user_level").addClass("hide");
    $(".setting_user_detail").addClass("hide");
    $(".detail_pseudo").removeClass("hide");
});


var runUser = setInterval(intervall_user, 3000);
clearInterval(runUser);
var preview_img_profil = false;
let runUserFor = "";
function intervall_user(){

    $.ajax({
        url: "/monitor_user",
        type :"POST",
        data: {"mode":runUserFor}
        , success: function(response){
            let interval_img = response["interval"];
           
            if(interval_img.replace(" ","") != ""){
                if($(".preview_img_profil img").length == 0 && preview_img_profil == false && runUserFor == "img_avatar"){
                    preview_img_profil = true;
                    $(".preview_img_profil .loading").hide();
                    $(".img_user .fakeImageuser").hide();
                    $(".preview_img_profil").append("<img src='data:image/jpg;base64,"+interval_img+"'>");
                    $(".carde_info[info=avatar]").fadeOut();
                    $(".avatr_save").show();
                    $(".panel_img .profile-instructions").hide();
                    if($(".user_img_carde").length != 0){
                        $(".user_img_carde").attr("src","data:image/jpg;base64,"+interval_img);
                    }else {
                        $(".img_user").prepend("<img class='user_img_carde' src='data:image/jpg;base64,"+interval_img+"'>");
                    }
                    $("#save_img").removeClass("hide").prop("disabled", false);
                    clearInterval(runUser);
                    runUserFor = "";
                }
                if(runUserFor == "img_lvl"){
                    clearInterval(runUser);
                    $(".preview_img_level .loading").hide();
                    $(".lvl_save").removeClass("hide");
                    $(".setting_user_level .profile-instructions").hide();
                    $(".preview_img_level span").remove();
                    $(".preview_img_level").append("<span>"+interval_img+"</span>");
                    $("#save_lvl").removeClass("hide").prop("disabled", false);
                    $(".carde_info[info=niveau]").remove();
                    runUserFor = "";
                }
            } 
          
        }
        });

}

$("#capture_img_profil, #capture_img_level").click(function(){
    runUserFor = $(this).attr("mode");
    if($("#start").hasClass("active") == false){
        $("#start").click();
    }
    if(runUserFor == "img_avatar"){
        $(".preview_img_profil").css("display","flex");
        $(".preview_img_profil .loading").show();
    } else {
        $(".preview_img_level").css("display","flex");
        $(".preview_img_level .loading").show();
    }



    runUser = setInterval(intervall_user, 3000);
    $(this).hide();

});


$("#save_img").click(function(){
    if($(".preview_img_profil img").length != 0){
    
                $(".panel_user").removeClass("hide");
                // $("#menu_button_settings").click();
                $(".img_user .fakeImageuser").hide();
                $(".detail_img").addClass("hide");
                $("#save_img").addClass("hide").prop("disabled", true);
                clearInterval(runUser);   
    }
});
$("#save_lvl").click(function(){
    if($(".preview_img_level span").length != 0){

                // $(".panel_user").removeClass("hide");
                // $("#menu_button_settings").click();
                // $(".fakeImageuser").hide();
                $(".setting_user_level").addClass("hide");
                $("#save_lvl").addClass("hide").prop("disabled", true);
                clearInterval(runUser);   
    }
});
$("#changeAvatar").click(function(){
    $(".preview_img_profil").hide();
    $(".setting_user_level").addClass("hide");
    $(".detail_pseudo").addClass("hide");
    $(".detail_img").removeClass("hide");
    $("#capture_img_profil").show();
    $("#save_img").addClass("hide");
    $(".avatr_save").hide();
    $(".panel_img .profile-instructions").show();
    preview_img_profil = false;
    clearInterval(runUser);
    $(".preview_img_profil img").remove();
}); 
$("#changeLvl").click(function(){
    $("#capture_img_level").show();
    $(".preview_img_level").hide();
    $(".setting_user_level").removeClass("hide");
    $(".setting_user_detail").addClass("hide");
    $(".detail_pseudo").addClass("hide");
    $("#save_lvl").addClass("hide");
    $(".lvl_save").addClass("hide");
    $(".setting_user_level .profile-instructions").show();
    $(".preview_img_level span").remove();
   
});

$('.load_fire').css("background-image", "url('/static/split1.png')")
    .css("left", function() { return $(this).width() * 21 / 22 + "px"; });



// Keep the last confirmed value visible, including on cached templates.
function renderAutoStart(value) {
    const control = $('.auto_start');
    control.find('span[auto_start]').addClass('hide').filter('[auto_start="' + value + '"]').removeClass('hide');
    const next = control.find('span[auto_start].hide').text().trim();
    control.find('button').attr('aria-label', appT('auto_tracker_start', 'Démarrer le suivi à l’ouverture du tracker') + ' · ' + next);
}
document.addEventListener('ui-language-change', function() {
    renderAutoStart($('.auto_start span[auto_start]:not(.hide)').attr('auto_start') === 'true');
});
$('.auto_start button').on('click', function() {
    const control = $(this).closest('.auto_start');
    const buttons = control.find('button');
    if (buttons.is(':disabled')) return;
    const enabled = control.find('span[auto_start]:not(.hide)').attr('auto_start') !== 'true';
    let status = control.find('.auto-start-status')[0];
    if (!status) {
        status = $('<p class="auto-start-status" role="status">').appendTo(control)[0];
    }
    window.uiSetStatus(status);
    buttons.prop('disabled', true);
    function failed() {
        window.uiSetStatus(status, 'auto_game_start_error', 'Impossible d’enregistrer ce réglage.');
    }
    $.ajax({url:'/autoStart', type:'POST', data:{auto_start:String(enabled)}, timeout:10000})
        .done(function(response) {
            if (response?.request === 'success') renderAutoStart(enabled);
            else failed();
        })
        .fail(failed)
        .always(function() { buttons.prop('disabled', false); });
});



// SETTINGS

function initSetting() {
    if (window.initNotificationRegion) window.initNotificationRegion();
}

















let captureFilterRequest = null;
let captureMismatchRetries = 0;

function reloadFilteredCaptures() {
    const generation = ++captureFilterGeneration;
    const selection = $('#capture_result').val() || 'all';
    const requestedScope = window.trackerDataScope.get();
    status_capture = selection === 'all' ? null : selection;
    const paged = window.trackerDataScope.supported() && selection === 'all' && ($('#capture_mode').val() || 'all') === 'all';
    let canLoadMore = false;
    let loaded = false;
    if (captureFilterRequest) captureFilterRequest.abort();
    $('.capture-scroll .para_capture, .capture-scroll .next_captures_loader, .capture-scroll .capture-load-error').remove();
    $('.capture-scroll .no_capture').hide();
    $('.capture-scroll').scrollTop(0).append("<div class='next_captures_loader'><span></span><span></span><span></span></div>");
    scroll_request = true;
    captureFilterRequest = $.ajax({
        url:paged ? '/nextCaptures' : '/allCaptures',
        data:paged ? {page:1, scope:requestedScope} : {mode:$('#capture_mode').val(), scope:requestedScope},
        timeout:20000
    });
    captureFilterRequest
        .done(function(response) {
            if (generation !== captureFilterGeneration) return;
            if (!captureOwnerMatches(response, requestedScope)) {
                if (captureMismatchRetries++ < 3) window.setTimeout(reloadFilteredCaptures, 250);
                return;
            }
            if (response?.request !== 'success' || !Array.isArray(response.captures) ||
                (paged && !Array.isArray(response.captures[0]))) return;
            captureMismatchRetries = 0;
            loaded = true;
            if (Object.prototype.hasOwnProperty.call(response, 'capture_owner')) captureDisplayedOwner = response.capture_owner;
            const result = response.captures;
            const captures = paged ? result[0] : result;
            canLoadMore = paged && captures.length === 50;
            appendSavedCaptures(captures, response.steam_names, status_capture);
        })
        .always(function() {
            if (generation !== captureFilterGeneration) return;
            $('.capture-scroll .next_captures_loader').remove();
            if (!$('.capture-scroll .no_capture').length) $('.capture-scroll').append($('<div>').addClass('no_capture').text(interface_active[63] || 'Aucune capture disponible'));
            $('.capture-scroll .no_capture').toggle(loaded && $('.capture-scroll .para_capture').length === 0);
            if (!loaded) showCaptureRetry(reloadFilteredCaptures);
            // Mode/result filters return their complete result; the all/all
            // view continues to use independent, explicit page numbers.
            scroll_request = canLoadMore ? false : null;
            captureFilterRequest = null;
        });
}

window.addEventListener('tracker-data-scope-change', function () {
    captureMismatchRetries = 0;
    closeCaptureViewer();
    reloadFilteredCaptures();
});
let captureCharacterId;
window.addEventListener('tracker-character-selection', function (event) {
    const next = event.detail && typeof event.detail.id === 'string' ? event.detail.id : null;
    if (captureCharacterId === next) return;
    const initialized = captureCharacterId !== undefined;
    captureCharacterId = next;
    // Statistics always belong to the confirmed selection, including the
    // first publication and deselection. Invalidate old in-flight responses.
    invalidateDisplayedStats();
    if (!$('#stats_panel').prop('hidden')) initializeLastPlayedStatsMode();
    if (!initialized && (captureDisplayedOwner === undefined || captureDisplayedOwner === next || window.trackerDataScope.get() === 'unassigned')) return;
    captureMismatchRetries = 0;
    closeCaptureViewer();
    reloadFilteredCaptures();
});

$('#capture_result').on('change', reloadFilteredCaptures);
$('#capture_mode').on('change', function() {
    const allowDraw = this.value === 'Arena' || this.value === 'all';
    const draw = document.querySelector('#capture_result option[value="egality_text"]');
    if (!allowDraw && $('#capture_result').val() === 'egality_text') $('#capture_result').val('all');
    if (draw) { draw.disabled = !allowDraw; draw.hidden = !allowDraw; }
    reloadFilteredCaptures();
});

$("#close_nav").click(function(){

    window.close();


});


// Share the profile capture route with the sidebar and leaderboard notice.
window.openProfileCapture = function () {
    if ($(".settings-panel").is(":hidden")) $("#menu_button_settings").click();
    $(".btn_menu_settings[menu=3]").click();
    const panel = document.getElementById('profile_capture_panel');
    if (!panel || panel.hidden) $("#profile_capture_start").trigger("click");
    uncoverActivePage();
    const start = document.getElementById('profile_capture_start');
    if (start) start.focus({preventScroll:true});
};

$(".carde_info").click(function(){
    let info_selected = $(this).attr("info");

    if(info_selected == "languages"){
        if($(".settings-panel").is(":hidden")){
            $("#menu_button_settings").click();
        } else {
            $(".btn_menu_settings[menu=0]").click();
        }
    }
    if(info_selected == "profile" || info_selected == "niveau"){
        window.openProfileCapture();
    }
    if(info_selected == "pseudo" || info_selected == "avatar"){
        if($(".settings-panel").is(":hidden")){
            $("#menu_button_settings").click();
            $(".btn_menu_settings[menu=3]").click();
        } else {
            $(".btn_menu_settings[menu=3]").click();
        }
        if(info_selected == "pseudo"){
            $("#profile_capture_start").trigger("click");
            
        }
        if(info_selected == "avatar"){
           $("#profile_capture_start").trigger("click");
        }
    }

});  
if($("#menu_button_multi").hasClass("active")){
    $("#menu_button_multi").click();
}
if($("#menu_button_settings").hasClass("active")){
    $("#menu_button_settings").click();
}


var mode_chart = "30j";
// Synchronize older cached templates with the default used by the chart.
$(".btn-chart button[mode]").removeClass("active");
$(".btn-chart button[mode='30j']").addClass("active");
var mode_window = 1;
$(document).on("click",".btn-chart button[mode]",function() {
    $(".btn-chart button").removeClass("active");
    let mode = $(this).attr("mode");
    $(".btn-chart button[mode="+mode+"]").addClass("active");
    mode_chart = mode;
    launchChart(mode, 1);
});





var chart_loaded = false;
var myChart = 0;
var chart_request_version = 0;
var statsChartColors = Object.fromEntries(['victory', 'defeat', 'draw', 'unknown'].map(key =>
    [key, getComputedStyle(document.getElementById('stats_panel')).getPropertyValue('--stats-' + key).trim()]
));

// The line and daily bar views share the same scale, legend and hover target.
function statsChartOptions(stacked) {
    return {
        responsive:true, maintainAspectRatio:false, animation:false,
        interaction:{mode:'index', intersect:false},
        scales:{
            x:{stacked, grid:{display:false, drawBorder:false},
                ticks:{color:'#c7baa3', maxRotation:0, autoSkipPadding:20}},
            y:{stacked, beginAtZero:true, grid:{color:'rgba(220,198,150,.13)', drawBorder:false},
                ticks:{color:'#c7baa3', precision:0, maxTicksLimit:6, padding:8}}
        },
        plugins:{legend:{position:'bottom', labels:{
            color:'#e8dfcd', usePointStyle:true, pointStyle:'rectRot', boxWidth:8, boxHeight:8, padding:16
        }}}
    };
}

function statsLine(label, values, color) {
    return {
        label, data:values, borderColor:color, borderWidth:2.5,
        cubicInterpolationMode:'monotone', fill:true,
        pointRadius:values.length > 12 ? 0 : 3, pointHoverRadius:5, pointBackgroundColor:color,
        backgroundColor({chart}) {
            const area = chart.chartArea;
            if (!area) return color;
            const wash = chart.ctx.createLinearGradient(0, area.top, 0, area.bottom);
            wash.addColorStop(0, color + '42');
            wash.addColorStop(1, color + '00');
            return wash;
        }
    };
}

// The initial template contains placeholders, not verified character totals.
invalidateDisplayedStats();
function launchChart(period, windowSize) {
    windowSize = mode_window = 1;
    const chartMode = selected_stats_mode;
    const version = ++chart_request_version;
    const container = $('.chart-container');
    const status = container.find('.chart-status');
    const loader = container.find('.chart-loader');
    const expected = selectedStatsCharacterId();
    if (myChart && typeof myChart.destroy === 'function') myChart.destroy();
    myChart = 0;
    $('.chart-canvas-container canvas').remove();
    $('.btn-chart button[mode]').each(function() {
        $(this).attr('aria-pressed', String($(this).attr('mode') === period));
    });
    appStatus(status[0], '');
    status.prop('hidden', true);
    if (window.statsModePending || window.statsModeUnavailable) { loader.hide().empty(); return; }
    if (!expected) {
        loader.hide().empty();
        appStatus(status[0], 'stats_unavailable', 'Statistiques indisponibles.');
        status.prop('hidden', false);
        return;
    }
    loader.show().html("<div class='next_captures_loader'><span></span><span></span><span></span></div>");
    $.get('/allCapturesChart', {mode: chartMode, character_required: '1'}).done(function(response) {
        if (version !== chart_request_version || chartMode !== selected_stats_mode || windowSize !== mode_window || selectedStatsCharacterId() !== expected) return;
        loader.hide().empty();
        if (!response || response.request !== 'success' || !Array.isArray(response.captures) || !matchesStatsOwner(response, 'capture_owner')) {
            invalidateDisplayedStats();
            window.dispatchEvent(new CustomEvent('tracker-stats-identity-invalid'));
            window.trackerDataScope.refresh();
            if (myChart && typeof myChart.destroy === 'function') myChart.destroy();
            myChart = 0;
            $('.chart-canvas-container canvas').remove();
            appStatus(status[0], 'stats_chart_error', 'Impossible de charger le graphique.');
            status.prop('hidden', false);
            return;
        }
        const data = window.TrackerStats.aggregate(response.captures, period, new Date(), document.documentElement.lang);
        if (myChart && typeof myChart.destroy === 'function') myChart.destroy();
        $('.chart-canvas-container canvas').remove();
        chart_loaded = false;
        if (!data.total) {
            myChart = 0;
            appStatus(status[0], 'stats_chart_empty', 'Aucune capture de résultat sur cette période.');
            status.prop('hidden', false);
            return;
        }
        const canvas = $('<canvas id="stats_user" role="img">').attr('aria-label', appT('stats_evolution', 'Évolution des résultats'));
        container.find('.chart-canvas-container').append(canvas);
        const datasets = [
            statsLine(appT('victories', 'Victoires'), data.victories, statsChartColors.victory),
            statsLine(appT('defeats', 'Défaites'), data.defeats, statsChartColors.defeat)
        ];
        if (chartMode === 'Arena') datasets.push(statsLine(appT('draw', 'Égalité'), data.draws, statsChartColors.draw));
        myChart = new Chart(canvas[0].getContext('2d'), {
            type:'line', data:{labels:data.labels, datasets}, options:statsChartOptions(false)
        });
        chart_loaded = true;
    }).fail(function() {
        if (version !== chart_request_version) return;
        loader.hide().empty();
        invalidateDisplayedStats();
        window.dispatchEvent(new CustomEvent('tracker-stats-identity-invalid'));
        appStatus(status[0], 'stats_chart_error', 'Impossible de charger le graphique.');
        status.prop('hidden', false);
    });
}

$('.full_screen').on('click', function(){
    // if already full screen; exit
    // else go fullscreen
    if (document.fullscreenElement) {
      document.exitFullscreen();
    } else {
      $('.contente_settings[setting=2]').get(0).requestFullscreen();
    }
  });


  $("#close_app").click(function(){

  
    sendTrackerAction($, {
        url: "/exit",
        type :"POST"
        , success: function(response){
            window.close();
        }, error:function(response){
            window.close();
        }
    })


  });

// Notification-area shortcuts may also change the hash in an existing tab.
function openShortcutSection() {
    if (window.location.hash === '#home') {
        ['menu_button_captures', 'menu_button_multi', 'menu_button_info', 'menu_button_players',
            'menu_button_history', 'menu_button_settings', 'menu_button_information'].forEach(function(id) {
            const button = document.getElementById(id);
            if (button && button.classList.contains('active')) button.click();
        });
        return;
    }
    const section = { '#statistics': 'menu_button_info', '#settings': 'menu_button_settings',
        '#captures': 'menu_button_captures', '#history': 'menu_button_history' }[window.location.hash];
    const button = section && document.getElementById(section);
    if (button && !button.classList.contains('active')) button.click();
}
$(window).on('load hashchange', openShortcutSection);

// A Store update notice is offered only when a newer version is running.
// Add it here so already cached HTML templates also display it.
$(window).on('load', function() {
    fetch('/store-update-confirmation', {credentials:'same-origin', cache:'no-store'})
        .then(function(response) {
            if (!response.ok) throw new Error('Update notice unavailable');
            return response.json();
        }).then(function(data) {
            const version = data && data.notice && data.notice.version;
            if (typeof version !== 'string' || !/^\d{1,5}(?:\.\d{1,5}){3}$/.test(version)) return;
            const panel = document.createElement('div');
            panel.className = 'initialization-notice';
            panel.setAttribute('role', 'status');
            const message = document.createElement('p');
            const close = document.createElement('button');
            close.type = 'button';
            close.addEventListener('click', function() {
                document.removeEventListener('ui-language-change', translate);
                panel.remove();
            });
            panel.append(message, close);
            function translate() {
                message.textContent = appT('store_update_installed_notice', 'Mise à jour installée. Version {version}.').replace('{version}', version);
                close.textContent = appT('initialization_close', 'Fermer');
            }
            document.addEventListener('ui-language-change', translate);
            translate();
            document.body.appendChild(panel);
            // A failed request leaves the marker available on the next visit.
            fetch('/store-update-confirmation', {method:'POST', credentials:'same-origin',
                headers:{'Content-Type':'application/json'}, body:JSON.stringify({version:version})}).catch(function() {});
        }).catch(function() {});
});

// The server offers this notice only for a newly initialized data directory.
$(window).on('load', function() {
    fetch('/initialization-notice', {method:'POST', credentials:'same-origin'}).then(function(response) {
        if (!response.ok) throw new Error('Initialization notice unavailable');
        return response.json();
    }).then(function(data) {
        const notice = data && data.notice;
        if (!notice || !['ready', 'failed'].includes(notice.state)) return;
        if (notice.state === 'ready') {
            window.pendingInitializationSuccess = true;
            window.dispatchEvent(new Event('tracker-initialization-success'));
            return;
        }
        const panel = document.createElement('div');
        panel.className = 'initialization-notice';
        panel.setAttribute('role', 'alert');
        const message = document.createElement('p');
        panel.appendChild(message);
        const close = document.createElement('button');
        close.type = 'button';
        close.addEventListener('click', function() { panel.remove(); });
        let logButton = null;
        if (notice.state === 'failed' && notice.log_available) {
            logButton = document.createElement('button');
            logButton.type = 'button';
            logButton.addEventListener('click', function() {
                fetch('/initialization-error-log', {method:'POST', credentials:'same-origin'})
                    .then(function(response) { return response.ok ? response.json() : {opened:false}; })
                    .then(function(result) { if (!result.opened) message.textContent = appT('initialization_log_unavailable', 'Impossible d’ouvrir le journal d’erreurs.'); })
                    .catch(function() { message.textContent = appT('initialization_log_unavailable', 'Impossible d’ouvrir le journal d’erreurs.'); });
            });
            panel.appendChild(logButton);
        }
        panel.appendChild(close);
        function translate() {
            message.textContent = appT('initialization_failed', 'L’initialisation des données a échoué. Consultez le journal d’erreurs s’il est disponible.');
            if (logButton) logButton.textContent = appT('initialization_open_log', 'Ouvrir le journal d’erreurs');
            close.textContent = appT('initialization_close', 'Fermer');
        }
        document.addEventListener('ui-language-change', translate);
        translate();
        document.body.appendChild(panel);
    }).catch(function() {});
});

// Reuse one live tracker tab when a notification-area shortcut is selected.
(function () {
    const tab = (window.crypto && window.crypto.randomUUID) ? window.crypto.randomUUID() :
        Date.now().toString(36) + Math.random().toString(36).slice(2);
    let acknowledged = null;
    let lastCommand = null;
    let inFlight = false;
    function poll() {
        if (inFlight) return;
        inFlight = true;
        const sentAck = acknowledged;
        let replyImmediately = false;
        fetch('/tray-navigation', {
            method: 'POST', credentials: 'same-origin',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({tab: tab, visible: !document.hidden,
                focused: document.hasFocus(), ack: sentAck})
        }).then(function(response) {
            if (response.status === 403 || response.status === 423) {
                window.location.reload();
                throw new Error('Tracker session changed');
            }
            if (!response.ok) throw new Error('Navigation unavailable');
            return response.json();
        }).then(function(data) {
            if (acknowledged === sentAck) acknowledged = null;
            const command = data && data.command;
            if (!command || typeof command.id !== 'string' ||
                !['home', 'captures', 'statistics', 'history', 'settings'].includes(command.section)) return;
            if (command.id !== lastCommand) {
                lastCommand = command.id;
                window.location.hash = '#' + command.section;
                openShortcutSection();
            }
            acknowledged = command.id;
            replyImmediately = true;
        }).catch(function() {}).finally(function() {
            inFlight = false;
            if (replyImmediately) poll();
        });
    }
    setInterval(poll, 2000);
    window.addEventListener('focus', poll);
    document.addEventListener('visibilitychange', poll);
    poll();
})();


// Redistribute the active-tab sparks whenever the selected section changes.
(function () {
    const nav = document.querySelector('.settings-panel .contente_header_settings');
    if (!nav) return;
    let current = null;
    const effect = document.createElement('span');
    effect.className = 'settings-active-sparks';
    effect.setAttribute('aria-hidden', 'true');
    function update() {
        const active = nav.querySelector('.btn_menu_settings.active_setting');
        if (!active || active === current) return;
        current = active;
        effect.replaceChildren();
        const field = document.createElement('span');
        field.className = 'settings-spark-field';
        effect.appendChild(field);
        for (let i = 0; i < 22; i++) {
            const spark = document.createElement('i');
            spark.style.left = (27 + Math.random() * 46).toFixed(2) + '%';
            spark.style.top = (22 + Math.random() * 56).toFixed(2) + '%';
            spark.style.setProperty('--spark-size', (.7 + Math.random() * 1.5).toFixed(2) + 'px');
            spark.style.setProperty('--spark-opacity', (.3 + Math.random() * .55).toFixed(2));
            field.appendChild(spark);
        }
        active.appendChild(effect);
    }
    new MutationObserver(update).observe(nav, {subtree:true, attributes:true, attributeFilter:['class']});
    update();
})();
// Load the online section even when the running server has cached an older template.
(function () {
    if (document.querySelector('script[data-online-leaderboard]')) return;
    const script = document.createElement('script'); script.src = '/static/online-leaderboard.js'; script.dataset.onlineLeaderboard = '1'; document.body.appendChild(script);
})();

// Introductory guide: the previews are cropped copies of the current UI,
// so their labels follow the selected language without exposing profile data.
(function () {
    const container = document.querySelector('.profile-sidebar .cadreInfo');
    if (!container) return;
    const sidebarDetails = Array.from(container.querySelectorAll('.sidebar-scoreboard, .sidebar-last, .sidebar-summary'));
    sidebarDetails.forEach(function(node) { node.hidden = true; });
    const t = (key, fallback) => window.uiT ? window.uiT(key, fallback) : fallback;
    const card = document.createElement('button');
    card.type = 'button'; card.className = 'onboarding-card'; card.hidden = true;
    card.innerHTML = '<strong></strong><span></span>';
    container.insertBefore(card, container.querySelector('.sidebar-guidance'));
    const dialog = document.createElement('dialog');
    dialog.className = 'onboarding-dialog';
    dialog.setAttribute('aria-labelledby', 'onboarding-dialog-title');
    dialog.innerHTML = '<div class="onboarding-dialog-inner"><header><p class="onboarding-progress" aria-live="polite"></p><button type="button" class="onboarding-close" aria-label="Fermer">×</button></header><div class="onboarding-body"><h3 id="onboarding-dialog-title"></h3><p class="onboarding-description"></p><div class="onboarding-visual" aria-hidden="true"></div></div><nav><button type="button" class="onboarding-previous"></button><button type="button" class="onboarding-next"></button></nav></div>';
    document.body.appendChild(dialog);
    const descriptions = [
        ['onboarding_profile', 'Choisissez la langue du jeu et votre personnage à partir d’une copie de la sauvegarde. Démarrez le suivi et chargez votre partie. Dans Configuration → Profil, lancez la récupération de l’avatar, puis ouvrez dans le jeu l’onglet « Quitter la partie » sans quitter. Vérifiez le pseudo, le niveau et l’image, puis enregistrez.'],
        ['onboarding_steam', 'Pour participer au classement en ligne, activez la participation, acceptez les conditions et connectez Steam. La confirmation peut être automatique ; saisissez le code si nécessaire. La participation est facultative.'],
        ['onboarding_duel', 'Avec le suivi activé et le jeu au premier plan, commencez par un duel d’arène 1 contre 1 pour aider le tracker à repérer les notifications. Le rappel disparaîtra après votre premier combat enregistré pour le personnage sélectionné en arène, invasion ou défense.']
    ];
    const headings = [['profile_capture_title','Profil du personnage'], ['online_title','Classement en ligne'],
        ['arena','Arène 1v1']];
    let step = 0;
    const previous = dialog.querySelector('.onboarding-previous');
    const next = dialog.querySelector('.onboarding-next');
    const close = dialog.querySelector('.onboarding-close');
    const visual = dialog.querySelector('.onboarding-visual');
    const shortcut = document.createElement('button');
    shortcut.type = 'button'; shortcut.className = 'onboarding-shortcut';
    visual.before(shortcut);
    function destination() {
        if (step === 2) return null;
        if (!window.trackerSelectedCharacter && window.trackerCharacterPicker) {
            return {label:t('character_select_title', 'Choisir un personnage'), open:() => window.trackerCharacterPicker.open()};
        }
        const menu = document.getElementById('menu_button_settings');
        const tab = document.querySelector('.btn_menu_settings[menu="' + (step === 0 ? 3 : 7) + '"]');
        if (!menu || !tab) return null;
        return {
            label:menu.textContent.trim() + (dialog.dir === 'rtl' ? ' ← ' : ' → ') + t(...headings[step]),
            open() {
                if (!menu.classList.contains('active')) menu.click();
                tab.click();
                uncoverActivePage();
                tab.focus({preventScroll:true});
            }
        };
    }
    shortcut.addEventListener('click', function() {
        const target = destination();
        if (!target) return;
        dialog.close();
        target.open();
    });
    function crop(selector) {
        const source = document.querySelector(selector);
        if (!source) return;
        const clone = source.cloneNode(true);
        [clone, ...clone.querySelectorAll('*')].forEach(function(node) {
            node.removeAttribute('id'); node.removeAttribute('name'); node.removeAttribute('for');
            node.removeAttribute('tabindex');
            node.removeAttribute('data-i18n'); node.removeAttribute('data-online');
            node.removeAttribute('data-i18n-aria'); node.removeAttribute('data-i18n-title');
            if (node.matches('input')) { node.checked = false; node.value = ''; node.disabled = true; }
            if (node.matches('button,select,a')) { node.tabIndex = -1; node.setAttribute('disabled', ''); }
        });
        clone.hidden = false;
        visual.appendChild(clone);
    }
    function render() {
        const language = window.uiCurrentLanguage ? window.uiCurrentLanguage() : 'fra';
        card.dir = dialog.dir = language === 'ara' ? 'rtl' : 'ltr';
        const target = destination();
        shortcut.hidden = !target;
        shortcut.textContent = target ? target.label : '';
        card.querySelector('strong').textContent = t('onboarding_title', 'Bien démarrer');
        card.querySelector('span').textContent = t('onboarding_hint', 'Découvrez comment préparer votre première capture.');
        dialog.querySelector('h3').textContent = t(headings[step][0], headings[step][1]);
        dialog.querySelector('.onboarding-description').textContent = t(descriptions[step][0], descriptions[step][1]);
        const progress = dialog.querySelector('.onboarding-progress');
        // Keep the current/total order stable inside right-to-left languages.
        progress.dir = 'ltr';
        progress.textContent = (step + 1) + ' / ' + descriptions.length;
        previous.textContent = t('online_previous', 'Précédent');
        next.textContent = step === descriptions.length - 1 ? t('initialization_close', 'Fermer') : t('online_next', 'Suivant');
        close.setAttribute('aria-label', t('initialization_close', 'Fermer'));
        previous.disabled = step === 0;
        visual.replaceChildren();
        if (step === 0) crop('.setting_user .form_single:has(#profile_capture_start)');
        if (step === 1) { crop('.online-settings .form_single:has(#online_enabled)'); crop('.online-settings .online-steam-state-row'); }
        if (step === 2) {
            crop('.main-menu #start');
            const start = visual.querySelector('li');
            if (start) start.textContent = text_active[0] || 'Start';
        }
        if (dialog.open) dialog.querySelector('.onboarding-body').scrollTop = 0;
    }
    card.addEventListener('click', function() {
        step = 0;
        render();
        dialog.showModal();
        close.focus({preventScroll:true});
        dialog.querySelector('.onboarding-body').scrollTop = 0;
    });
    close.addEventListener('click', function() { dialog.close(); });
    previous.addEventListener('click', function() { if (step > 0) { step--; render(); } });
    next.addEventListener('click', function() { if (step < descriptions.length - 1) { step++; render(); } else dialog.close(); });
    // Other sections translate their controls during this event as well.
    document.addEventListener('ui-language-change', function() { setTimeout(render, 0); });
    render();
    let legacy = false;
    let lastLegacyPoll = 0;
    let requestSerial = 0;
    let selectedCharacter;
    function hasResult(captures) {
        const truthy = value => ['1', 'true'].includes(String(value).trim().toLowerCase());
        return Array.isArray(captures) && captures.some(function(row) {
            return Array.isArray(row) && ['arena', 'invasion', 'defense'].includes(String(row[7]).trim().toLowerCase()) && truthy(row[2]) !== truthy(row[3]);
        });
    }
    function refresh() {
        if (legacy && Date.now() - lastLegacyPoll < 15000) return;
        const serial = ++requestSerial;
        fetch('/onboarding-status', {credentials:'same-origin'}).then(function(response) {
            if (response.status === 404) {
                legacy = true;
                lastLegacyPoll = Date.now();
                return fetch('/allCapturesChart', {credentials:'same-origin'}).then(function(oldResponse) {
                    if (!oldResponse.ok) throw new Error('Capture state unavailable');
                    return oldResponse.json();
                }).then(function(data) {
                    if (!data || !Array.isArray(data.captures)) throw new Error('Invalid capture state');
                    const result = hasResult(data.captures);
                    if (result) return {first_capture:true, first_event:true};
                    return Promise.all(['Arena', 'Invasion', 'Defense', 'Unknown'].map(function(mode) {
                        return fetch('/detection-history?mode=' + mode, {credentials:'same-origin'})
                            .then(function(r) { return r.ok ? r.json() : {events:[]}; })
                            .catch(function() { return {events:[]}; });
                    })).then(function(histories) {
                        const found = histories.some(function(history) {
                            return Array.isArray(history.events) && history.events.some(function(event) {
                                return event.kind === 'detection' && event.mode !== 'System';
                            });
                        });
                        return {first_capture:false, first_event:found || data.captures.length > 0};
                    });
                });
            }
            if (!response.ok) throw new Error('Onboarding state unavailable');
            legacy = false;
            return response.json();
        }).then(function(state) {
            if (serial !== requestSerial) return;
            if (typeof state.first_event === 'boolean') sidebarDetails.forEach(function(node) { node.hidden = !state.first_event; });
            window.trackerSidebarStartup?.ready('onboarding');
            if (typeof state.first_capture !== 'boolean') {
                // Unknown or inconsistent character data is not a zero count.
                card.hidden = true;
                return;
            }
            card.hidden = state.first_capture;
        }).catch(function() { if (serial === requestSerial) window.trackerSidebarStartup?.ready('onboarding'); });
    }
    window.addEventListener('tracker-character-selection', function(event) {
        const selection = event.detail;
        const next = selection && typeof selection.id === 'string' ? selection.id : null;
        if (next === selectedCharacter) return;
        selectedCharacter = next;
        // A previous request may still belong to a different character.
        requestSerial++;
        card.hidden = true;
        legacy = false;
        lastLegacyPoll = 0;
        refresh();
    });
    setInterval(refresh, 5000);
    refresh();
})();

// Upgrade the sidebar even when a running server retains an older HTML template.
(function () {
    if (document.querySelector('script[data-sidebar-minimal-grace]')) return;
    const script = document.createElement('script');
    script.src = '/static/sidebar-minimal-grace.js';
    script.dataset.sidebarMinimalGrace = 'true';
    document.body.appendChild(script);
})();

// Older cached templates still receive the character picker after refresh.
(function () {
    if (!document.querySelector('link[data-character-selection]')) {
        const style = document.createElement('link');
        style.rel = 'stylesheet'; style.href = '/static/character-selection.css';
        style.dataset.characterSelection = 'true'; document.head.appendChild(style);
    }
    if (document.querySelector('script[data-character-selection]')) return;
    const script = document.createElement('script');
    script.src = '/static/character-selection.js';
    script.dataset.characterSelection = 'true'; document.body.appendChild(script);
})();

// Load dashboard enhancements separately; cached older templates safely skip them.
(function () {
    if (document.querySelector('script[data-stats-dashboard]')) return;
    const script = document.createElement('script');
    script.src = '/static/stats-dashboard.js';
    script.dataset.statsDashboard = 'true';
    document.body.appendChild(script);
})();
