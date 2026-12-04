"""Local, offline translations for application-generated counter messages."""
import html
import json
import re
from functools import lru_cache
from pathlib import Path
from application.game_language import UI_TO_GAME
from application.locale_catalog import messages, _THAI_GAME_GLYPHS


def display_game_text(text):
    """Convert game-font glyph variants in a catalog template for the UI."""
    return text.translate(_THAI_GAME_GLYPHS)

@lru_cache(maxsize=1)
def packs():
    return json.loads((Path(__file__).with_name('locales') / 'ui_packs.json').read_text(encoding='utf-8'))


def localize_overlay_time(text, language, *, mode=None):
    """Translate only a generated result-duration suffix for overlay display.

    History and the live browser translate their own display; their persisted
    canonical messages must retain the existing Time: marker.
    """
    modern = packs().get(language, {}).get('modern', {})
    key = {'Arena': 'duration_arena', 'Invasion': 'duration_invasion', 'Defense': 'duration_defense'}.get(mode, 'time')
    fallback = {'Arena': 'Durée de votre duel', 'Invasion': 'Durée de l’invasion',
                'Defense': 'Durée de présence de l’envahisseur'}.get(mode, 'Temps')
    label = modern.get(key, fallback)
    suffix = r'(<br\s*/?>)\s*Time:\s*(?=(?:—|-?\d+\s*s)\s*(?:$|<))'
    return re.sub(suffix, lambda match: match.group(1) + ' ' + html.escape(label, quote=False) + ': ', text)


# Generic return has priority over host-objective notices, and ordinary
# host-objective notices over the more specific distant-location variant.  If
# a source locale uses identical strings, never invent the extra detail.
_RETURN_NOTICE_KEYS = (
    ('2631200', 'tracking_return_world'), ('2631210', 'tracking_return_world'),
    ('2661210', 'tracking_host_objective_return'), ('2661220', 'tracking_host_objective_return'),
    ('2661225', 'tracking_host_objective_return'), ('2611010', 'tracking_host_objective_far_return'),
)


def _return_notice_text(text):
    return ' '.join(html.unescape(re.sub(r'<br\s*/?>', '\n', text, flags=re.IGNORECASE)).split())


@lru_cache(maxsize=1)
def _return_notice_index():
    """Build one bounded exact-match index; never inspect or store user data."""
    index = {}
    catalogs = messages()
    for ident, key in _RETURN_NOTICE_KEYS:
        for catalog in catalogs.values():
            value = display_game_text(catalog.get(ident, ''))
            if value:
                index.setdefault(_return_notice_text(value), (ident, key))
        for pack in packs().values():
            value = pack.get('modern', {}).get(key, '')
            if value:
                index.setdefault(_return_notice_text(value), (ident, key))
    return index


def return_notice_key(text):
    """Identify a whole known notice for translating a historical event."""
    if not isinstance(text, str):
        return None
    match = _return_notice_index().get(_return_notice_text(text))
    return match[1] if match else None


def localize_return_notice(text, language, *, source_locale=None):
    """Translate a complete known game return notice without guessing OCR text.

    The optional source locale keeps matching confined to the original game
    catalog. None also recognizes known UI-only translations so the overlay
    can update an already-published notice when the UI language changes.
    Returns None when the text is not an exact, known notice.
    """
    if not isinstance(text, str):
        return None
    normalized = _return_notice_text(display_game_text(text))
    catalogs = messages()
    if source_locale is None:
        match = _return_notice_index().get(normalized)
    else:
        source = catalogs.get(source_locale, {})
        match = next(((ident, key) for ident, key in _RETURN_NOTICE_KEYS
                      if source.get(ident) and _return_notice_text(display_game_text(source[ident])) == normalized), None)
    if not match:
        return None
    ident, key = match
    target_locale = UI_TO_GAME.get(language)
    if target_locale and target_locale in catalogs:
        return display_game_text(catalogs[target_locale][ident])
    return packs().get(language, packs().get('eng', {})).get('modern', {}).get(key)


def localize_overlay_event(text, source_backend, target_backend, language, *, opponent='', outcome='', mode=None):
    """Render one in-memory event in another UI language without touching history."""
    return_notice = localize_return_notice(text, language)
    if return_notice is not None:
        return html.escape(return_notice, quote=False).replace('\n', '<br>')
    if opponent and outcome in ('victory', 'defeat', 'draw'):
        keys = {'victory': ('victory_against', 'Vous remportez la victoire contre {opponent} !'),
                'defeat': ('defeat_against', 'Vous avez perdu contre {opponent}.'),
                'draw': ('draw_against', 'Le combat s’achève par une égalité avec {opponent}.')}
        key, fallback = keys[outcome]
        template = packs().get(language, {}).get('modern', {}).get(key, fallback)
        result = html.escape(template, quote=False).replace('{opponent}', html.escape(str(opponent), quote=False))
        duration = text.partition('<br>')[2]
        return localize_overlay_time(result + ('<br>' + duration if duration else ''), language, mode=mode)
    # Backend messages may already be translated. Match complete known phrases
    # only; never rewrite player names or arbitrary OCR text by resemblance.
    candidates = sorted(((len(value), index, value) for index, value in enumerate(source_backend)
                         if isinstance(value, str) and value), reverse=True)
    for _, index, value in candidates:
        if index >= len(target_backend) or not text.startswith(value):
            continue
        suffix = text[len(value):]
        if suffix.strip() and not suffix.lstrip().startswith('<br>'):
            continue
        translated = target_backend[index] + suffix
        return localize_overlay_time(translated, language, mode=mode)
    return localize_overlay_time(localize_counter(text, language), language, mode=mode)


def localize_counter(text, language):
    if language == 'fra' or language not in packs():
        return text
    pack = packs()[language]
    modern = pack['modern']
    locale = UI_TO_GAME.get(language, 'engus')
    game = messages()[locale]
    ui_only = language not in UI_TO_GAME
    if text == 'VOUS AVEZ PÉRI':
        # This is the game's neutral death notice, not a PvP result. Interface
        # languages absent from the game use their own translated label.
        value = modern['tracking_player_died'] if ui_only else game['game:331305']
        return html.escape(display_game_text(value), quote=False)
    hunter_prefix = 'Son objectif accompli, le Chasseur '
    hunter_suffix = " s'en est retourné dans son monde."
    if text.startswith(hunter_prefix) and text.endswith(hunter_suffix):
        name = text[len(hunter_prefix):-len(hunter_suffix)]
        if name:
            template = html.escape(modern['hunter_objective_completed_message'], quote=False)
            return template.replace('{name}', name).replace('\n', '<br>')
    invasion_suffix = ' a envahi votre monde'
    if text.endswith(invasion_suffix) and len(text) > len(invasion_suffix):
        # The name is already escaped by the tracker; keep it escaped.
        value = text[:-len(invasion_suffix)]
        template = html.escape(modern['tracking_defending_against'], quote=False)
        return template.replace('{name}', value).replace('\n', '<br>')
    exact = {
        'Invocation de l’allié…': ('game', '2300000'),
        "Impossible d'invoquer l'allié.": ('game', '2490000'),
        "Invasion d'un autre monde…": ('game', '2301200'),
        "Échec de l'invasion.<br>Impossible de rejoindre la session.": ('game', '2411200'),
        'Retour dans votre monde · Combat sans résultat': ('modern', 'return_without_result'),
        'Une erreur de connexion est survenue.<br>Retour dans votre monde…': ('game', '2701200'),
    }
    if text in exact:
        kind, key = exact[text]
        ui_key = {
            '2300000': 'tracking_summoning_ally', '2490000': 'tracking_ally_summon_failed',
            '2301200': 'tracking_invading', '2411200': 'tracking_invasion_failed',
            '2701200': 'tracking_connection_return',
        }.get(key)
        value = modern[ui_key] if ui_only and kind == 'game' else display_game_text(game[key]) if kind == 'game' else modern[key]
        return html.escape(value, quote=False).replace('\n', '<br>')
    if text == 'Vous avez envahi un autre monde':
        # The second line of this game notification contains the host name.
        # When OCR cannot recover it, use only the complete introductory line.
        value = modern['tracking_invaded_world'] if ui_only else display_game_text(game['2601200'].split('\n', 1)[0])
        return html.escape(value, quote=False)
    mode_prefix = 'MODE : DUEL - '
    if text.startswith(mode_prefix):
        prefix = html.escape(modern['online_mode'], quote=False) + ' : ' + html.escape(modern['capture_duel'], quote=False) + ' - '
        return prefix + text[len(mode_prefix):]
    search_prefix = "Vous tentez d'envahir un autre monde"
    if text.startswith(search_prefix):
        if 'proches uniquement' in text:
            result = modern['tracking_search_near'] if ui_only else game['2331200']
        elif 'proches et distants' in text:
            result = modern['tracking_search_far'] if ui_only else game['2331201']
        else:
            result = modern['tracking_search_general'] if ui_only else re.split(r'\s*[(（]', game['2331200'], maxsplit=1)[0].strip()
        return html.escape(display_game_text(result), quote=False).replace('\n', '<br>')
    named = (("Vous avez envahi le monde de ", '2601200', 'hostName'),
             ('Monde envahi : combat contre ', '2600200', 'joinName'))
    for prefix, ident, field in named:
        if text.startswith(prefix):
            # The captured name was escaped by the caller; never unescape it.
            value = text[len(prefix):]
            if ui_only:
                key = 'tracking_invaded_host' if field == 'hostName' else 'tracking_defending_against'
                template = html.escape(modern[key], quote=False)
                return template.replace('{name}', value).replace('\n', '<br>')
            template = html.escape(display_game_text(game[ident]), quote=False)
            return template.replace(html.escape('<?' + field + '?>', quote=False), value).replace('\n', '<br>')
    if text == "Impossible d'acquérir certains objets sans dépasser la limite d'inventaire et de stockage.":
        value = modern['tracking_some_items_unavailable'] if ui_only else game['dialogue:334520']
        return html.escape(display_game_text(value), quote=False).replace('\n', '<br>')
    if text.startswith('Impossible d’acquérir ') and '<br>' in text:
        first = text.split('<br>', 1)[0]
        item = first[len('Impossible d’acquérir '):].rstrip('.')
        partial = item.endswith(' en totalité')
        if partial:
            item = item[:-len(' en totalité')]
        if ui_only:
            key = 'tracking_item_partially_unavailable' if partial else 'tracking_item_unavailable'
            translated = html.escape(modern[key], quote=False).replace('{item}', item).replace('\n', '<br>')
        else:
            template = html.escape(display_game_text(game['dialogue:334511' if partial else 'dialogue:334510']), quote=False)
            translated = template.replace(html.escape('<?itemName?>', quote=False), item).replace('\n', '<br>')
        return translated + '<br><span class="inventory-warning">' + html.escape(modern['inventory_warning'], quote=False) + '</span>'
    role_prefixes = {
        'Allié arrivé': 'summoned_ally', 'Allié reparti': 'ally_left',
        'Allié renvoyé dans son monde': 'ally_dismissed', 'Allié mort':'ally_died',
        'Allié adverse arrivé':'cooperator_summoned', 'Allié adverse reparti':'cooperator_left',
        'Allié adverse renvoyé dans son monde':'cooperator_dismissed', 'Allié adverse mort':'cooperator_died',
        'Coopérateur adverse arrivé':'cooperator_summoned', 'Coopérateur adverse reparti':'cooperator_left',
        'Coopérateur adverse renvoyé dans son monde':'cooperator_dismissed',
        'Coopérateur adverse mort':'cooperator_died', 'Chasseur arrivé':'hunter_arrived',
        'Chasseur en cours d’invocation':'hunter_summoning', 'Chasseur reparti':'hunter_left',
        'Objectif du chasseur accompli':'hunter_objective_completed',
        'Chasseur renvoyé dans son monde':'hunter_dismissed', 'Chasseur mort':'hunter_died',
        'Autre envahisseur arrivé':'coinvader_arrived', 'Autre envahisseur mort':'coinvader_died',
        'Envahisseur arrivé':'invasion_detected', 'Envahisseur mort':'invader_died',
    }
    for prefix, key in role_prefixes.items():
        marker = prefix + ' : '
        if text.startswith(marker):
            return html.escape(modern[key], quote=False) + ' : ' + text[len(marker):]
    return text
