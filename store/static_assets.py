"""Select the static resources needed in the Store package.

The excluded files are unused artwork variants and an unused chart library
version kept in the source tree. Dynamic
assets, including country flags, page icons and notification sounds, remain in
the package even where their individual names do not appear in source code.
"""
from pathlib import Path


EXCLUDED_STATIC_ASSETS = frozenset((
    'tracker-eye-loader-transparent.png',
    'home-logo-eye.png',
    'home-logo-elden-runes-fidele.png',
    'menu-logo-eye-bronze.png',
    'menu-logo-eye-bronze-v2.png',
    'menu-logo-transparent.png',
    'tracker-eye-emblem.png',
    'home-logo-eye-arabesques.png',
    'home-logo-elden-pvp-tracker-equal.png',
    'home-logo-elden-pvp-tracker-clean.png',
    'home-logo-elden-pvp-tracker-bronze.png',
    'home-logo-elden-runes-transparent.png',
    'split2.png',
    'onboarding-ornate-frame.png',
    'onboarding-card-frame.png',
    'albino.png',
    'elden-pvp-tracker-logo.png',
    'footer-corner.png',
    'EldenRing_logo.png',
    'tracker-loader-eye-black.png',
    'start-stop-frame-v2.png',
    'home-logo-elden-runes.png',
    'back4.jpg',
    'back3.jpg',
    'chartJS_4_2_0.js',
))


def store_static_entries(root):
    """Return PyInstaller source/destination pairs without touching sources."""
    static = Path(root) / 'static'
    excluded = {name.casefold() for name in EXCLUDED_STATIC_ASSETS}
    entries = []
    for path in sorted(static.iterdir()):
        if path.is_file() and path.name.casefold() in excluded:
            continue
        if path.is_file():
            entries.append((str(path), 'static'))
        elif path.is_dir():
            entries.append((str(path), 'static/' + path.name))
    return entries
