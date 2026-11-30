(function () {
    'use strict';
    const fields = {
        defense_invader: document.getElementById('sound_defense_invader'),
        arena_assembled: document.getElementById('sound_arena_assembled'),
        invasion_started: document.getElementById('sound_invasion_started')
    };
    const select = document.getElementById('sound_effect');
    const status = document.getElementById('sound_notifications_status');
    if (!select || !status || Object.values(fields).some(node => !node)) return;
    let saved = null;
    function busy(value) {
        Object.values(fields).forEach(node => {
            node.disabled = value;
            node.dispatchEvent(new Event('tracker-setting-render'));
        });
        select.disabled = value;
    }
    function apply(settings) {
        saved = settings;
        Object.entries(fields).forEach(([name, node]) => {
            node.checked = settings[name] === true;
            node.dispatchEvent(new Event('tracker-setting-render'));
        });
        select.value = settings.sound;
    }
    async function update(name, value) {
        busy(true);
        try {
            const response = await fetch('/sound-notifications', {
                method: 'POST', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({name, value})
            });
            if (!response.ok) throw new Error('save');
            apply((await response.json()).settings);
            window.uiSetStatus(status);
            if (name === 'sound') {
                try {
                    const preview = await fetch('/sound-notifications/preview', {
                        method: 'POST', headers: {'Content-Type': 'application/json'},
                        body: JSON.stringify({sound: value})
                    });
                    if (!preview.ok) throw new Error('preview');
                } catch (_) {
                    window.uiSetStatus(status, 'sound_preview_error', 'Impossible de jouer l’aperçu sonore.');
                }
            }
        } catch (_) {
            if (saved) apply(saved);
            window.uiSetStatus(status, 'sound_settings_error', 'Impossible d’enregistrer les réglages sonores.');
        } finally { busy(false); }
    }
    Object.entries(fields).forEach(([name, node]) => node.addEventListener('change', () => update(name, node.checked)));
    select.addEventListener('change', () => update('sound', select.value));
    fetch('/sound-notifications', {cache: 'no-store'}).then(response => {
        if (!response.ok) throw new Error('load');
        return response.json();
    }).then(data => { apply(data.settings); busy(false); }).catch(() => {
        window.uiSetStatus(status, 'sound_settings_error', 'Impossible d’enregistrer les réglages sonores.');
    });
})();
