(function () {
    'use strict';
    // Prepare the drawer before the body is painted, including on cached templates.
    const root = document.documentElement;
    root.classList.add('sidebar-initializing');
    let open = !window.matchMedia('(max-width: 760px)').matches;
    try {
        const preference = localStorage.getItem('trackerProfileSidebarOpen');
        if (preference !== null) open = preference !== '0';
    } catch (_) {}
    root.classList.toggle('sidebar-start-closed', !open);
    const pending = new Set(['layout', 'profile', 'onboarding']);
    let released = false;
    function release() {
        if (released) return;
        released = true;
        root.classList.remove('sidebar-initializing', 'sidebar-start-closed');
    }
    window.trackerSidebarStartup = {
        ready: function (part) {
            pending.delete(part);
            if (!pending.size) setTimeout(release, 0);
        }
    };
    // A failed request or script must not leave the drawer inaccessible.
    setTimeout(release, 4000);

    if (location.hostname !== 'elden-tracker.localhost') return;
    const keys = ['trackerDisplayPreferences', 'trackerSteamDisplayPreferences', 'trackerProfileSidebarOpen'];
    let absent;
    try {
        if (localStorage.getItem('trackerPreferencesMigrated') === '1') return;
        absent = keys.filter(key => localStorage.getItem(key) === null);
    } catch (_) { return; }
    if (!absent.length) { localStorage.setItem('trackerPreferencesMigrated', '1'); return; }
    const frame = document.createElement('iframe');
    frame.hidden = true;
    frame.src = 'http://localhost:5000/preference-migration';
    const finish = () => { frame.remove(); removeEventListener('message', receive); };
    function receive(event) {
        if (event.origin !== 'http://localhost:5000' || event.source !== frame.contentWindow || event.data?.type !== 'tracker-preferences-response') return;
        let changed = false;
        try {
            for (const key of absent) {
                const value = event.data.values?.[key];
                if (typeof value === 'string' && value.length < 4096) { localStorage.setItem(key, value); changed = true; }
            }
            localStorage.setItem('trackerPreferencesMigrated', '1');
        } catch (_) {}
        finish();
        if (changed) location.reload();
    }
    addEventListener('message', receive);
    frame.onload = () => frame.contentWindow.postMessage('tracker-preferences-request', 'http://localhost:5000');
    document.addEventListener('DOMContentLoaded', () => document.body.appendChild(frame), {once:true});
    setTimeout(finish, 5000);
})();
