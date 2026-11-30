(function () {
    'use strict';
    const row = document.getElementById('steam_game_launch_row');
    const setting = document.getElementById('steam_game_launch');
    const status = document.getElementById('steam_game_launch_status');
    // A cached older template does not yet contain this setting.
    if (!row || !setting || !status) return;

    // The page may have been rendered by an older, cached Flask template.
    // Add the recovery controls dynamically in that case.
    function recoveryControl(id, tag, key, fallback) {
        let node = document.getElementById(id);
        if (!node && document.createElement && setting.parentElement) {
            node = document.createElement(tag);
            node.id = id;
            if (tag === 'button') node.type = 'button';
            node.dataset.i18n = key;
            node.textContent = window.uiT ? window.uiT(key, fallback) : fallback;
            node.hidden = true;
            node.classList.add('hide');
            setting.parentElement.appendChild(node);
        }
        return node;
    }
    const retry = recoveryControl('steam_game_launch_retry', 'button', 'online_steam_retry', 'Réessayer');
    const help = 'Un petit lanceur démarre avec Windows. « Quitter » reste valable jusqu’à la prochaine ouverture du jeu.';
    const retryHint = recoveryControl('steam_game_launch_retry_hint', 'span', 'game_launcher_help', help);
    if (retryHint) {
        if (!retryHint.dataset) retryHint.dataset = {};
        retryHint.dataset.i18n = 'game_launcher_help';
        retryHint.dataset.i18nFr = help;
        retryHint.textContent = window.uiT ? window.uiT('game_launcher_help', help) : help;
    }

    const endpoint = '/game-launcher';
    let confirmed = null;
    let pending = false;
    function render() {
        setting.dispatchEvent(new Event('tracker-setting-render'));
    }
    function visible(node, value) {
        if (!node) return;
        node.hidden = !value;
        node.classList?.toggle('hide', !value);
    }
    function showControl(value) {
        const group = setting.nextElementSibling;
        if (group && group.classList.contains('yes-no-control')) {
            group.classList.toggle('hide', !value);
            setting.hidden = true;
        } else {
            setting.hidden = !value;
        }
    }
    function hide() {
        confirmed = null;
        setting.checked = false;
        setting.disabled = true;
        row.hidden = true;
        row.classList.add('hide');
        showControl(false);
        visible(retry, false);
        visible(retryHint, false);
        render();
    }
    function show(enabled) {
        confirmed = enabled;
        setting.checked = enabled;
        setting.disabled = false;
        row.hidden = false;
        row.classList.remove('hide');
        showControl(true);
        visible(retry, false);
        visible(retryHint, true);
        render();
    }
    function setStatus(reason) {
        visible(retry, !!reason);
        if (!reason) {
            window.uiSetStatus(status);
        } else if (reason === 'disabled_by_user' || reason === 'disabled_by_policy' || reason === 'startup_disabled') {
            window.uiSetStatus(status, 'game_launcher_windows_blocked', 'Windows bloque le lancement automatique. Vérifiez Applications > Démarrage dans les paramètres Windows.');
        } else if (reason === 'steam_open') {
            window.uiSetStatus(status, 'steam_game_launch_steam_open', 'Fermez Steam puis réessayez.');
        } else if (reason === 'incompatible') {
            window.uiSetStatus(status, 'steam_game_launch_incompatible', 'Les options de lancement Steam existantes ne peuvent pas être modifiées automatiquement.');
        } else if (['unavailable', 'helper_missing', 'helper_stopped', 'launch_failed', 'detection_unavailable', 'invalid_configuration'].includes(reason)) {
            window.uiSetStatus(status, 'online_steam_status_unavailable', 'Indisponible');
        } else {
            window.uiSetStatus(status, 'steam_game_launch_error', 'Impossible de modifier ce réglage.');
        }
    }
    function unknown(reason) {
        confirmed = null;
        setting.checked = false;
        setting.disabled = true;
        row.hidden = false;
        row.classList.remove('hide');
        showControl(false);
        visible(retry, true);
        visible(retryHint, true);
        setStatus(reason || 'unavailable');
        render();
    }
    async function readState() {
        const response = await fetch(endpoint, {credentials:'same-origin', cache:'no-store'});
        if (!response.ok) {
            let reason = null;
            try { reason = (await response.json())?.reason; } catch (_) { /* Keep a neutral status. */ }
            const error = new Error('unavailable');
            error.status = response.status;
            error.reason = reason;
            throw error;
        }
        const data = await response.json();
        if (!data || typeof data.enabled !== 'boolean') throw new Error('invalid');
        return data;
    }
    async function initialise() {
        if (pending) return;
        pending = true;
        if (retry) retry.disabled = true;
        try {
            const data = await readState();
            show(data.enabled);
            setStatus(data.reason);
        } catch (error) {
            if (error.status === 404) hide();
            else unknown(error.reason || 'unavailable');
        } finally {
            if (retry) retry.disabled = false;
            pending = false;
        }
    }
    retry?.addEventListener('click', () => confirmed === true ? writeState(true) : initialise());
    async function writeState(requested) {
        if (pending || confirmed === null) return;
        pending = true;
        // Keep the last confirmed value until the server accepts the change.
        setting.checked = confirmed;
        setting.disabled = true;
        render();
        let reason = null;
        try {
            const response = await fetch(endpoint, {
                method:'POST', credentials:'same-origin',
                headers:{'Content-Type':'application/json'},
                body:JSON.stringify({enabled:requested})
            });
            let data = null;
            try { data = await response.json(); } catch (_) { /* Re-read the effective state below. */ }
            if (!response.ok) {
                reason = data && typeof data.reason === 'string' ? data.reason : 'error';
                if (response.status === 404) {
                    hide();
                    return;
                }
                throw new Error('setting_rejected');
            }
            if (!data || typeof data.enabled !== 'boolean') throw new Error('invalid_response');
            show(data.enabled);
            setStatus(data.reason);
        } catch (_) {
            // A failed response may have followed a successful write. Read the
            // actual state again rather than guessing what Windows accepted.
            try {
                const data = await readState();
                show(data.enabled);
                setStatus(reason || data.reason || 'error');
            } catch (error) {
                if (error.status === 404) hide();
                else unknown(reason || error.reason || 'unavailable');
            }
        } finally {
            pending = false;
        }
    }
    setting.addEventListener('change', () => writeState(setting.checked));
    initialise();
})();
