(function () {
    'use strict';
    // Older cached templates may still contain the former P2P controls.
    ['steam_show_name', 'steam_show_country', 'steam_show_ping'].forEach(id => {
        document.getElementById(id)?.closest('.form_single')?.remove();
    });
    document.body.classList.remove('hide-steam-name', 'hide-steam-country', 'hide-steam-ping');
    const motion = document.getElementById('display_reduce_motion');
    const ornament = document.getElementById('display_arabesques');
    const value = document.getElementById('display_arabesques_value');
    const legend = document.getElementById('display_legend');
    const scale = document.getElementById('display_scale');
    if (!motion || !ornament || !value || !legend || !scale) return;
    const key = 'trackerDisplayPreferences';
    let stored = {};
    try { stored = JSON.parse(localStorage.getItem(key) || '{}') || {}; } catch (_) {}
    motion.checked = stored.reduceMotion === true;
    legend.checked = stored.showLegend !== false;
    if ([100, 115, 130].includes(stored.scale)) scale.value = String(stored.scale);
    if (Number.isInteger(stored.ornament) && stored.ornament >= 0 && stored.ornament <= 100) ornament.value = stored.ornament;
    function apply() {
        document.body.classList.toggle('reduce-motion', motion.checked);
        document.body.classList.toggle('hide-sidebar-legend', !legend.checked);
        document.documentElement.style.setProperty('--sidebar-ornament-opacity', String(Number(ornament.value) / 100));
        document.documentElement.style.zoom = String(Number(scale.value) / 100);
        value.textContent = ornament.value + ' %';
        try { localStorage.setItem(key, JSON.stringify({reduceMotion:motion.checked, showLegend:legend.checked, ornament:Number(ornament.value), scale:Number(scale.value)})); } catch (_) {}
    }
    motion.addEventListener('change', apply);
    legend.addEventListener('change', apply);
    scale.addEventListener('change', apply);
    ornament.addEventListener('input', apply);
    apply();
    // Remove the obsolete setting from cached HTML as well.
    document.getElementById('steam_hide_ip')?.closest('.form_single')?.remove();
})();
