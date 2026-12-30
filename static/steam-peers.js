(function () {
    const list = document.getElementById('steam_peer_list');
    const status = document.getElementById('steam_peer_status');
    const profileStatus = document.getElementById('steam_profile_status');
    const settingsStatus = document.getElementById('steam_settings_status');
    const enabled = document.getElementById('steam_peer_enabled');
    const pingStatus = document.getElementById('steam_ping_status');
    const pingButton = document.getElementById('steam_ping_activate');
    const pingHelp = document.getElementById('steam_ping_help');
    // Keep an older cached page's manual command in sync with this script.
    const steamCommand = document.getElementById('steam_command');
    if (steamCommand) steamCommand.textContent = 'log_ipc "BeginAuthSession,EndAuthSession,LeaveLobby,SendClanChatMessage,GetLobbyOwner"';
    // Construct this row dynamically so a cached template also gets the
    // explicit retry. The server still enforces the cooldown and permissions.
    const autoSetting = document.getElementById('steam_log_auto');
    const diagnostic = document.createElement('div');
    diagnostic.className = 'form_single steam-log-diagnostic';
    diagnostic.hidden = true;
    diagnostic.style.display = 'none';
    const diagnosticLabel = document.createElement('span'); diagnosticLabel.className = 'form_single_left';
    const diagnosticRight = document.createElement('div'); diagnosticRight.className = 'form_single_right';
    const diagnosticState = document.createElement('span'); diagnosticState.setAttribute('role', 'status');
    diagnosticState.setAttribute('aria-live', 'polite');
    const retry = document.createElement('button'); retry.type = 'button'; retry.className = 'steam-log-retry';
    const retryHelp = document.createElement('p');
    const retryStatus = document.createElement('span'); retryStatus.setAttribute('role', 'status');
    retryStatus.setAttribute('aria-live', 'polite');
    diagnosticRight.append(diagnosticState, retry, retryHelp, retryStatus);
    diagnostic.append(diagnosticLabel, diagnosticRight);
    const autoRow = autoSetting && autoSetting.closest('.form_single');
    if (autoRow) autoRow.insertAdjacentElement('afterend', diagnostic);
    let state = null;
    let pingPending = false;
    let playerOptions = Object.assign({}, window.trackerOverlayOptions || {});
    const optionDefaults = {show_steam_id:false, show_jitter:false, show_ping_average:false,
                            show_player_count:false};
    const cards = new Map();
    function tr(key, fallback) { return window.uiT ? window.uiT(key, fallback) : fallback; }
    const logDiagnostics = {
        unknown:['steam_diag_log_unknown', 'Pas encore vérifié.'],
        missing:['steam_diag_log_missing', 'Fichier introuvable.'],
        unreadable:['steam_diag_log_unreadable', 'Le tracker ne peut pas vérifier le fichier avec ses droits actuels.'],
        waiting:['steam_diag_log_waiting', 'Aucune mise à jour récente du fichier observée.'],
        receiving:['steam_diag_log_receiving', 'Une mise à jour récente du fichier a été observée.']
    };
    const autoDiagnostics = {
        unknown:['steam_diag_auto_unknown', 'Pas encore vérifiée.'],
        disabled:['steam_diag_auto_disabled', 'Désactivée.'],
        paused:['steam_diag_auto_paused', 'En pause : la détection des joueurs est désactivée.'],
        waiting_steam:['steam_diag_auto_waiting_steam', 'En attente de Steam.'],
        requesting:['steam_diag_auto_requesting', 'Demande en cours.'],
        requested:['steam_diag_auto_requested', 'Demande envoyée à Steam ; son résultat n’est pas confirmé.'],
        refused:['steam_diag_auto_refused', 'Autorisation Windows refusée.'],
        failed:['steam_diag_auto_failed', 'La demande à Steam n’a pas pu être confirmée.']
    };
    function diagnosticText(options, value) {
        const item = Object.prototype.hasOwnProperty.call(options, value) ? options[value] : options.unknown;
        return item ? tr(item[0], item[1]) : '';
    }
    function visible(key) {
        // Old cached settings or events cannot hide the essential player data.
        if (['show_player_name', 'show_country', 'show_ping'].includes(key)) return true;
        return typeof playerOptions[key] === 'boolean' ? playerOptions[key] : optionDefaults[key] !== false;
    }
    function formatDuration(value) {
        if (!Number.isFinite(value) || value < 0 || value > 86400 * 365) return '';
        const seconds = Math.floor(value);
        const h = Math.floor(seconds / 3600), m = Math.floor(seconds / 60) % 60, s = seconds % 60;
        return [h, m, s].map(n => String(n).padStart(2, '0')).join(':');
    }
    function renderNetwork(n, network) {
        const {risk, stability, spikes, samples, delivery} = network || {};
        const level = value => Number.isInteger(value) && value >= 0 && value <= 3;
        const riskText = level(risk) ? [
            tr('network_risk_0', 'Très faible'), tr('network_risk_1', 'Modéré'),
            tr('network_risk_2', 'Élevé'), tr('network_risk_3', 'Très élevé')
        ][risk] :
            (samples ? tr('network_analyzing', 'Analyse en cours') : tr('network_unknown', 'Indéterminé'));
        n.risk.hidden = !network || !visible('show_latency_risk');
        n.risk.dataset.level = level(risk) ? String(risk) : 'unknown';
        n.risk.textContent = tr('network_risk', 'Risque de latence') + ' · ' + riskText;
        n.stability.hidden = !visible('show_stability') || !level(stability);
        n.stability.textContent = n.stability.hidden ? '' : tr('network_stability', 'Stabilité') + ' · ' + [
            tr('network_stability_0', 'Stable'), tr('network_stability_1', 'Variable'),
            tr('network_stability_2', 'Instable'), tr('network_stability_3', 'Très instable')
        ][stability];
        n.spikes.hidden = !visible('show_ping_spikes') || !Number.isInteger(samples) || samples < 1 || samples > 10 ||
            !Number.isInteger(spikes) || spikes < 0 || spikes > samples;
        n.spikes.textContent = n.spikes.hidden ? '' : tr('network_spikes', 'Pics de latence') + ' · ' + spikes + '/' + samples;
        n.delivery.hidden = !visible('show_packet_delivery') || !Number.isFinite(delivery) || delivery < 0 || delivery > 100;
        n.delivery.textContent = n.delivery.hidden ? '' : tr('network_delivery', 'Paquets reçus dans l’ordre') + ' · ' +
            delivery.toLocaleString(document.documentElement.lang || undefined, {maximumFractionDigits:1}) + ' %';
    }
    function createCard(id) {
        const item = document.createElement('li');
        item.className = 'steam-peer-item';
        item.dataset.steamId = id;
        const identity = document.createElement('div'); identity.className = 'steam-peer-identity';
        const avatar = document.createElement('div');
        avatar.className = 'steam-peer-avatar';
        avatar.setAttribute('aria-hidden', 'true');
        const fallback = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        fallback.setAttribute('viewBox', '0 0 64 64');
        fallback.innerHTML = '<circle cx="32" cy="23" r="12"/><path d="M10 58c1-13 9-20 22-20s21 7 22 20z"/>';
        avatar.append(fallback);
        const info = document.createElement('div'); info.className = 'steam-peer-info';
        const heading = document.createElement('div'); heading.className = 'steam-peer-heading';
        const name = document.createElement('button'); name.type = 'button'; name.className = 'steam-peer-name';
        const trackerUser = document.createElement('div'); trackerUser.className = 'steam-peer-tracker-user';
        const gameName = document.createElement('div'); gameName.className = 'steam-peer-game-name';
        const hostRole = document.createElement('div'); hostRole.className = 'steam-peer-host';
        const steamId = document.createElement('div'); steamId.className = 'steam-peer-id';
        const encounters = document.createElement('div'); encounters.className = 'steam-peer-encounters';
        const country = document.createElement('div'); country.className = 'steam-peer-country';
        const ping = document.createElement('span'); ping.className = 'steam-peer-ping';
        const details = document.createElement('div'); details.className = 'steam-peer-details';
        const duration = document.createElement('span'); duration.className = 'steam-peer-duration';
        const average = document.createElement('span'); average.className = 'steam-peer-ping-detail';
        const jitter = document.createElement('span'); jitter.className = 'steam-peer-jitter';
        const risk = document.createElement('span'); risk.className = 'steam-peer-latency-risk';
        const stability = document.createElement('span'); stability.className = 'steam-peer-stability';
        const spikes = document.createElement('span'); spikes.className = 'steam-peer-ping-spikes';
        const delivery = document.createElement('span'); delivery.className = 'steam-peer-packet-delivery';
        details.append(duration, average, jitter, risk, stability, spikes, delivery, encounters);
        identity.append(avatar);
        heading.append(name, ping);
        info.append(heading, gameName, hostRole, trackerUser, steamId);
        item.append(identity, info, details, country);
        name.addEventListener('click', async function() {
            window.uiSetStatus(profileStatus);
            try {
                const response = await fetch('/steam-profile', {method:'POST', body:new URLSearchParams({steam_id:item.dataset.steamId})});
                if (!response.ok) throw new Error('request');
                window.uiSetStatus(profileStatus, 'steam_profile_sent', 'Profil demandé : revenez dans le jeu pour voir Steam.');
            } catch (_) { window.uiSetStatus(profileStatus, 'steam_profile_error', 'Impossible d’ouvrir ce profil Steam.'); }
        });
        item._peerNodes = {identity, avatar, info, name, gameName, hostRole, trackerUser, steamId, ping, country,
                           details, risk, stability, spikes, delivery, duration, average, jitter, encounters};
        item._avatarState = {wanted:null, loaded:null, pending:false, nextTry:0, token:0};
        return item;
    }
    function renderCard(item, peer) {
        const n = item._peerNodes;
        n.identity.hidden = !visible('show_avatars');
        n.name.hidden = !visible('show_player_name');
        n.ping.hidden = !visible('show_ping');
        n.country.hidden = !visible('show_country');
        n.name.textContent = peer.name && peer.name !== peer.id ? peer.name : tr('steam_world_host_unknown', 'Non identifié');
        n.name.title = tr('steam_profile_open', 'Ouvrir le profil dans Steam');
        const gameName = typeof peer.game_name === 'string' ? peer.game_name.trim() : '';
        const possibleName = typeof peer.possible_game_name === 'string' ? peer.possible_game_name.trim() : '';
        n.gameName.hidden = !visible('show_player_name') || !(gameName || possibleName);
        n.gameName.textContent = gameName || (possibleName ? '≈ ' + possibleName : '');
        n.gameName.title = !gameName && possibleName ? tr('player_possible_game_names', 'Pseudos en jeu possibles') : '';
        const roles = {ally:['ally', 'Allié'], cooperator:['enemy_cooperator', 'Allié adverse'],
                       hunter:['hunter', 'Chasseur'], invader:['invader', 'Envahisseur'], duelist:['duelist', 'Duelliste'],
                       host:['steam_host_probable', 'Hôte']};
        // The badge requires Steam owner proof for this encounter; a finished
        // invasion can retain that label while the same peer remains visible.
        const roleKey = peer.role === 'host' && peer.lobby_host !== true ? null : peer.role;
        const role = visible('show_role') && typeof roleKey === 'string' && Object.prototype.hasOwnProperty.call(roles, roleKey) ? roles[roleKey] : null;
        const showHost = visible('show_role') && peer.lobby_host === true;
        if (role) {
            item.dataset.peerRole = roleKey;
        } else {
            delete item.dataset.peerRole;
        }
        const labels = role ? [tr(role[0], role[1])] : [];
        if (showHost && roleKey !== 'host') labels.push(tr('steam_host_probable', 'Hôte'));
        if (labels.length) item.setAttribute('aria-label', n.name.textContent + ' · ' + labels.join(' · '));
        else item.removeAttribute('aria-label');
        n.hostRole.hidden = !showHost;
        n.hostRole.textContent = showHost ? tr('steam_host_probable', 'Hôte') : '';
        n.trackerUser.hidden = !visible('show_tracker_user') || peer.tracker_member !== true;
        n.trackerUser.textContent = tr('tracker_user_badge', 'Utilisateur du tracker');
        n.steamId.hidden = !visible('show_steam_id');
        n.steamId.textContent = 'SteamID : ' + peer.id;
        const ping = Number.isFinite(peer.ping) && peer.ping >= 0 && peer.ping <= 60000 ? Math.round(peer.ping) : null;
        n.ping.textContent = ping === null ? '—' : ping + ' ms';
        const pingClass = ping === null ? 'unknown' : peer.ping < 100 ? 'good' : peer.ping < 180 ? 'fair' : 'poor';
        n.ping.className = 'steam-peer-ping is-' + pingClass;
        n.country.replaceChildren(); window.appendIpCountry(n.country, peer.country_code);
        n.duration.hidden = !visible('show_duration');
        n.duration.textContent = tr('steam_peer_duration', 'Connexion') + ' : ' + (formatDuration(peer.connected_seconds) || '—');
        n.average.hidden = !visible('show_ping_average');
        n.average.textContent = tr('steam_peer_ping_average', 'Ping moyen') + ' : ' +
            (Number.isFinite(peer.average_ping) && peer.average_ping >= 0 && peer.average_ping <= 60000 ? Math.round(peer.average_ping) + ' ms' : '—');
        n.jitter.hidden = !visible('show_jitter');
        n.jitter.textContent = tr('steam_peer_jitter', 'Variation du ping') + ' : ' +
            (Number.isFinite(peer.jitter) && peer.jitter >= 0 && peer.jitter <= 60000 ? Math.round(peer.jitter) + ' ms' : '—');
        renderNetwork(n, peer.network);
        n.encounters.hidden = !visible('show_player_stats');
        n.details.hidden = Array.from(n.details.children).every(node => node.hidden);
        const count = Number.isSafeInteger(peer.encounters) && peer.encounters >= 0 ? peer.encounters : '—';
        n.encounters.textContent = tr('overlay_encounter_count', 'Nombre de rencontres') + ' : ' + count;
        // Read only the local cache. A new revision triggers one refresh;
        // failed requests retry at most every 30 seconds, never on every ping.
        const available = visible('show_avatars') && peer.avatar_available === true && /^\d{17}$/.test(peer.id);
        const avatarState = item._avatarState;
        if (!available) {
            avatarState.wanted = avatarState.loaded = null;
            avatarState.pending = false; avatarState.nextTry = 0; avatarState.token++;
            n.avatar.querySelectorAll('img').forEach(img => img.remove());
            n.avatar.classList.remove('has-image');
        } else {
            const revision = Number.isSafeInteger(peer.avatar_revision) && peer.avatar_revision > 0
                ? String(peer.avatar_revision) : 'legacy';
            if (avatarState.wanted !== revision) {
                avatarState.wanted = revision;
                avatarState.nextTry = 0;
            }
            if (avatarState.loaded !== revision && !avatarState.pending && Date.now() >= avatarState.nextTry) {
                const img = document.createElement('img'); img.alt = '';
                const token = ++avatarState.token;
                avatarState.pending = true;
                img.addEventListener('error', function() {
                    if (token !== avatarState.token) return;
                    avatarState.pending = false;
                    avatarState.nextTry = Date.now() + 30000;
                });
                img.addEventListener('load', function() {
                    if (token !== avatarState.token) return;
                    avatarState.pending = false;
                    if (avatarState.wanted !== revision) return;
                    n.avatar.querySelectorAll('img').forEach(old => old.remove());
                    n.avatar.append(img);
                    n.avatar.classList.add('has-image');
                    avatarState.loaded = revision;
                    avatarState.nextTry = 0;
                });
                img.src = '/steam-peer-avatar/' + peer.id + '?revision=' + encodeURIComponent(revision);
            }
        }
    }
    function message(name) {
        const log = state && state.diagnostic && state.diagnostic.log;
        if (name === 'waiting_log' && ['missing', 'unreadable', 'waiting'].includes(log)) {
            return tr('steam_diag_log_label', 'Journal Steam') + ' : ' + diagnosticText(logDiagnostics, log);
        }
        return ({
            starting: tr('steam_starting', 'Connexion à Steam…'),
            game_closed: tr('steam_game_closed', 'Lancez Elden Ring pour détecter les joueurs.'),
            waiting_log: tr('steam_waiting_log', 'En attente du journal Steam…'),
            steam_unavailable: tr('steam_unavailable', 'Steam est indisponible ou non connecté.'),
            helper_error: tr('steam_error', 'La connexion à Steam a échoué.'),
            disabled: tr('steam_off', 'Détection désactivée.'),
            active: tr('steam_empty', 'Aucun autre joueur détecté.')
        })[name] || tr('steam_error', 'La connexion à Steam a échoué.');
    }
    function render() {
        if (!state) return;
        const peers = Array.isArray(state.peers) ? state.peers : [];
        const auto = state.diagnostic && state.diagnostic.auto;
        const log = state.diagnostic && state.diagnostic.log;
        const needsRetry = state.enabled && ['failed', 'refused', 'requested', 'requesting'].includes(auto) &&
            ['waiting', 'missing', 'unreadable'].includes(log);
        diagnostic.hidden = !needsRetry;
        diagnostic.style.display = needsRetry ? '' : 'none';
        diagnosticLabel.textContent = tr('steam_diag_auto_label', 'Activation automatique');
        diagnosticState.textContent = diagnosticText(autoDiagnostics, auto);
        retry.textContent = tr('steam_diag_retry', 'Redemander l’activation');
        retryHelp.textContent = tr('steam_diag_retry_help', 'Ce bouton renvoie la commande à Steam, ce qui peut réinitialiser le journal. Utilisez-le seulement si nécessaire.');
        retry.disabled = retryPending || auto === 'requesting';
        settingsStatus.textContent = state.status === 'active' ? tr('detection_enabled', 'Détection activée') : message(state.status);
        enabled.value = state.enabled ? 'true' : 'false';
        if (['active', 'steam_only', 'unavailable', 'denied'].includes(state.ping_mode)) pingPending = false;
        const pingMessages = {
            steam_only: tr('steam_ping_steam_only', 'Le ping Steam est affiché lorsqu’il est disponible.'),
            active: tr('steam_ping_active', 'Mesure avancée des pings active.'),
            unavailable: tr('steam_ping_unavailable', 'La mesure réseau Windows est indisponible.'),
            denied: tr('steam_ping_denied', 'Autorisation administrateur refusée ou mesure indisponible.'),
            requesting: tr('steam_ping_requesting', 'Confirmez la demande administrateur Windows.'),
            admin_required: tr('steam_ping_required', 'Mesure avancée désactivée.')
        };
        const pingMode = state.ping_mode;
        const pingMessage = pingPending ? pingMessages.requesting : (pingMessages[pingMode] || pingMessages.admin_required);
        const p2pReady = state.status === 'active' && ['active', 'steam_only'].includes(pingMode) && !pingPending;
        status.textContent = state.status !== 'active' ? message(state.status) :
            (peers.length === 0 ? message('active') : (p2pReady ? '' : pingMessage));
        status.classList.toggle('steam-empty', state.status === 'starting' || (state.status === 'active' && peers.length === 0));
        pingStatus.textContent = pingMessage;
        pingHelp.hidden = pingMode === 'steam_only';
        pingButton.hidden = pingMode === 'steam_only';
        pingButton.disabled = pingPending || pingMode === 'active' || pingMode === 'requesting';
        const current = new Set();
        let position = 0;
        peers.forEach(function(peer) {
            if (!peer || typeof peer.id !== 'string' || !/^\d{17}$/.test(peer.id)) return;
            current.add(peer.id);
            let item = cards.get(peer.id);
            if (!item) { item = createCard(peer.id); cards.set(peer.id, item); }
            renderCard(item, peer);
            const existing = list.children[position++];
            if (existing !== item) list.insertBefore(item, existing || null);
        });
        cards.forEach(function(item, id) {
            if (!current.has(id)) { item.remove(); cards.delete(id); }
        });
    }
    let refreshing = false;
    let retryPending = false;
    async function refresh() {
        if (refreshing) return;
        refreshing = true;
        try {
            const r = await fetch('/steam-peers', {cache:'no-store'});
            if (!r.ok) throw new Error('request');
            state = await r.json(); render();
        } catch (_) { state = {status:'helper_error', peers:[], enabled:true}; render(); }
        finally { refreshing = false; }
    }
    enabled.addEventListener('change', async function() {
        enabled.disabled = true;
        try {
            const r = await fetch('/steam-peers', {method:'POST', body:new URLSearchParams({enabled:enabled.value})});
            if (!r.ok) throw new Error('request');
            state = await r.json(); render();
        } catch (_) { settingsStatus.textContent = message('helper_error'); }
        finally { enabled.disabled = false; }
    });
    retry.addEventListener('click', async function() {
        if (retryPending) return;
        retryPending = true; retry.disabled = true;
        retryStatus.textContent = '';
        try {
            const response = await fetch('/steam-log-auto/retry', {method:'POST'});
            if (!response.ok) throw new Error('request');
            const result = await response.json();
            const messages = {
                queued:['steam_diag_retry_queued', 'Une nouvelle demande a été programmée.'],
                cooldown:['steam_diag_retry_cooldown', 'Patientez avant de réessayer.'],
                disabled:['steam_diag_retry_disabled', 'Activez la détection des joueurs et l’activation automatique.'],
                waiting_steam:['steam_diag_retry_waiting_steam', 'Démarrez Steam avant de réessayer.'],
                unavailable:['steam_diag_retry_unavailable', 'Impossible de vérifier la session Steam pour le moment.']
            };
            const item = messages[result.state] || ['steam_diag_retry_error', 'Impossible de démarrer cette demande.'];
            retryStatus.textContent = tr(item[0], item[1]);
            await refresh();
        } catch (_) {
            retryStatus.textContent = tr('steam_diag_retry_error', 'Impossible de démarrer cette demande.');
        } finally { retryPending = false; if (state) render(); }
    });
    pingButton.addEventListener('click', async function() {
        pingButton.disabled = true;
        try {
            const r = await fetch('/steam-ping', {method:'POST'});
            if (!r.ok) throw new Error('request');
            pingPending = true;
            pingStatus.textContent = tr('steam_ping_requesting', 'Confirmez la demande administrateur Windows.');
            setTimeout(function() { pingPending = false; refresh(); }, 30000);
        } catch (_) {
            pingPending = false;
            pingStatus.textContent = tr('steam_ping_start_game', 'Lancez le jeu et activez la détection Steam avant de continuer.');
            pingButton.disabled = false;
        }
    });
    document.getElementById('steam_copy_command').addEventListener('click', async function() {
        try { await navigator.clipboard.writeText(document.getElementById('steam_command').textContent); settingsStatus.textContent = tr('steam_copied', 'Commande copiée.'); }
        catch (_) { settingsStatus.textContent = tr('steam_copy_error', 'Sélectionnez et copiez la commande.'); }
    });
    document.addEventListener('ui-language-change', render);
    document.addEventListener('tracker-overlay-options-change', function (event) {
        if (!event.detail || typeof event.detail !== 'object') return;
        playerOptions = Object.assign({}, event.detail);
        render();
    });
    refresh(); setInterval(refresh, 1000);
})();
