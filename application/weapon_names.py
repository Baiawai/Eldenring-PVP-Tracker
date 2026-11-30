"""Offline names for weapon IDs read from the copied Elden Ring save.

The game stores the selected weapon's item ID, not its display name. See
``locales/weapon_names.README.md`` for the pinned source and its limits.
This module performs no network or filesystem writes.
"""
from functools import lru_cache
import json
from pathlib import Path

from application.locale_catalog import _THAI_GAME_GLYPHS

CATALOG = Path(__file__).with_name('locales') / 'weapon_names.json'
SOURCE_REVISION = '4c9b6171e1820af9d3a75a740fd8a9ebe1e806ff'

# Equipment added by the Tarnished Pack. Only individually verified base IDs
# and affinity IDs are included. See the catalog README for sources and the
# English fallback policy.
_TARNISHED_PACK_NAMES = {
    'eng': {
        '3560000': "Leontiel's Greatsword",
        '8530000': 'Hefty Scimitar',
        '13510000': 'Golden Order Flail',
        '31540000': 'Silver Grooved Shield',
        '62520000': 'Ritual Thrusting Shield',
        '64530000': 'Reverse-Bladed Sword',
        '66530000': 'Reed Great Katana',
        '67530000': 'Idus Sword',
    },
    'fra': {'67530000': "Épée d'Idus"},
    'chi': {
        '67530000': '伊德斯剑', '67530100': '厚重伊德斯剑',
        '67530200': '锋利伊德斯剑', '67530300': '优质伊德斯剑',
        '67530400': '火焰伊德斯剑', '67530500': '焰术伊德斯剑',
        '67530600': '雷电伊德斯剑', '67530700': '神圣伊德斯剑',
        '67530800': '魔力伊德斯剑', '67530900': '寒冷伊德斯剑',
        '67531000': '毒伊德斯剑', '67531100': '血伊德斯剑',
        '67531200': '神秘伊德斯剑',
    },
}
_TARNISHED_PACK_NAMES['eng'].update({
    '67530100': 'Heavy Idus Sword', '67530200': 'Keen Idus Sword',
    '67530300': 'Quality Idus Sword', '67530400': 'Fire Idus Sword',
    '67530500': 'Flame Art Idus Sword', '67530600': 'Lightning Idus Sword',
    '67530700': 'Sacred Idus Sword', '67530800': 'Magic Idus Sword',
    '67530900': 'Cold Idus Sword', '67531000': 'Poison Idus Sword',
    '67531100': 'Blood Idus Sword', '67531200': 'Occult Idus Sword',
})


@lru_cache(maxsize=1)
def _catalog():
    try:
        value = json.loads(CATALOG.read_text(encoding='utf-8'))
        if (not isinstance(value, dict) or value.get('revision') != SOURCE_REVISION or
                not isinstance(value.get('languages'), dict) or
                not isinstance(value['languages'].get('eng'), dict)):
            return {}
        languages = value['languages']
        for language, entries in _TARNISHED_PACK_NAMES.items():
            target = languages.setdefault(language, {})
            if isinstance(target, dict):
                # The pinned, fully localized catalog wins if updated later.
                for item_id, label in entries.items():
                    target.setdefault(item_id, label)
        return languages
    except (OSError, UnicodeError, ValueError):
        # An optional or damaged catalog must not prevent tracking.
        return {}


def names(weapon_id):
    """Return available UI-language labels for an equipped weapon ID.

    Exact entries win. For IDs with a plausible reinforcement suffix (+1 to
    +25), the exact affinity entry is looked up and the suffix is appended.
    Never infer a different affinity from the base weapon when that entry is
    absent. Missing translations are intentionally omitted so the caller can
    use the English label, and unknown/empty IDs yield an empty mapping.
    """
    if type(weapon_id) is not int or not 0 < weapon_id < 100_000_000:
        return {}
    catalog = _catalog()
    english = catalog.get('eng', {})
    if not isinstance(english, dict):
        return {}
    key = str(weapon_id)
    upgrade = 0
    if key not in english:
        upgrade = weapon_id % 100
        if not 1 <= upgrade <= 25:
            return {}
        key = str(weapon_id - upgrade)
        if key not in english:
            return {}
    result = {}
    for language, entries in catalog.items():
        label = entries.get(key) if isinstance(entries, dict) else None
        if (not isinstance(language, str) or not isinstance(label, str) or not label.strip() or
                '[error]' in label.casefold() or '%null%' in label.casefold()):
            continue
        label = label.translate(_THAI_GAME_GLYPHS)
        result[language] = label + (' +' + str(upgrade) if upgrade else '')
    return result if result.get('eng') else {}
