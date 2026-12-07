(function () {
    'use strict';
    if (window.trackerBrowserDiagnosticsReady) return;
    window.trackerBrowserDiagnosticsReady = true;

    // Send only fixed error kinds and known local script locations. Browser
    // messages, stacks, URLs and rejection values can contain personal data.
    const sources = new Set([
        'auto-game-start.js', 'app.js', 'browser-diagnostics.js', 'capture-backend.js',
        'capture-speed.js', 'character-selection.js', 'country.js', 'display-preferences.js',
        'chart.min.js', 'datatables.min.js', 'game-language.js', 'history.js',
        'information.js', 'interface-mode.js', 'jquery.js',
        'notification-region.js', 'online-leaderboard.js', 'overlay-settings.js', 'players.js',
        'preference-migration.js', 'profile-capture.js', 'retention.js', 'settings-yes-no.js',
        'sidebar-minimal-grace.js', 'sound-notifications.js', 'stats-calculations.js',
        'stats-dashboard.js', 'steam-game-launch.js', 'steam-log-auto.js', 'steam-peers.js',
        'store-update.js', 'system-details.js', 'tracker-presence.js', 'tracking-notifications.js',
        'translate.js', 'ui-i18n.js', 'ui-packs.js', 'usage-metrics.js'
    ]);
    const exceptionTypes = new Set(['Error', 'TypeError', 'SyntaxError', 'ReferenceError',
                                    'RangeError', 'URIError', 'EvalError']);
    const lastSent = new Map();
    let sent = 0;

    function localSource(value) {
        if (typeof value !== 'string' || !value) return null;
        try {
            const url = new URL(value, window.location.href), prefix = '/static/';
            if (url.origin !== window.location.origin || !url.pathname.startsWith(prefix)) return null;
            const name = url.pathname.slice(prefix.length);
            return sources.has(name) ? name : null;
        } catch (_) { return null; }
    }

    function submit(data) {
        if (typeof window.fetch !== 'function' || sent >= 40) return;
        const key = [data.reason, data.source || '', data.line || '', data.exception || ''].join(':');
        const now = Date.now(), previous = lastSent.get(key);
        if (previous !== undefined && now >= previous && now - previous < 60000) return;
        sent += 1;
        lastSent.set(key, now);
        try {
            const result = window.fetch('/browser-diagnostics', {
                method: 'POST', credentials: 'same-origin', keepalive: true,
                headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)
            });
            if (result && typeof result.catch === 'function') result.catch(function () {});
        } catch (_) { /* Diagnostics must not cause another browser error. */ }
    }

    window.addEventListener('error', function (event) {
        try {
            if (typeof ErrorEvent === 'undefined' || !(event instanceof ErrorEvent)) {
                const target = event && event.target;
                const source = target && target.tagName === 'SCRIPT' ? localSource(target.src) : null;
                if (source) submit({reason: 'script_load_failed', source: source});
                return;
            }
            const data = {reason: 'uncaught'};
            const source = localSource(event.filename);
            if (source) {
                data.source = source;
                if (Number.isSafeInteger(event.lineno) && event.lineno > 0 && event.lineno <= 100000) {
                    data.line = event.lineno;
                }
            }
            const kind = event.error && event.error.name;
            if (typeof kind === 'string' && exceptionTypes.has(kind)) data.exception = kind;
            submit(data);
        } catch (_) { /* A diagnostic handler must never interrupt the UI. */ }
    }, true);
    window.addEventListener('unhandledrejection', function () {
        submit({reason: 'unhandled_rejection'});
    });
})();
