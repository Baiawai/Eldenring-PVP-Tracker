"""Normalize and recognize translated game notification templates.

Catalog matches are converted into the tracker’s existing PvP event transitions.
Real-game OCR quality still depends on the selected language and image.
"""
import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

CATALOG = Path(__file__).with_name('locales') / 'network_messages.json'
PLACEHOLDER = re.compile(r'<\?([A-Za-z][A-Za-z0-9_]*)\?>')
# Thai game fonts use private-use glyph variants for these ordinary characters.
_THAI_GAME_GLYPHS = str.maketrans({'\uf712':'ป', '\uf716':'่', '\uf717':'้', '\uf722':'็', '\uf724':'้'})


def _normalize_with_offsets(text):
    chars, offsets = [], []
    for index, char in enumerate(text):
        char = char.translate(_THAI_GAME_GLYPHS)
        if char in '’‘ʼ':
            char = "'"
        for piece in unicodedata.normalize('NFKD', unicodedata.normalize('NFKC', char).casefold()):
            if unicodedata.combining(piece) or unicodedata.category(piece) == 'Cf':
                continue
            if piece.isspace():
                piece = '\n' if piece in '\r\n' else ' '
                if chars and chars[-1] == ' ':
                    continue
            chars.append(piece)
            offsets.append(index)
    return ''.join(chars), offsets


def _literal_pattern(text):
    normalized, _ = _normalize_with_offsets(text)
    # OCR may omit punctuation around otherwise distinctive words.
    chunks = []
    for char in normalized:
        if char.isspace():
            chunks.append(r'\s*')
        elif char in '.。…!！?？:：,，،؟':
            chunks.append(r'[\s.。!！?？:：,，،؟…]*')
        elif char in '()':
            chunks.append(r'\s*' + re.escape(char) + r'\s*')
        else:
            chunks.append(re.escape(char))
    return ''.join(chunks)


@lru_cache(maxsize=1)
def messages():
    return json.loads(CATALOG.read_text(encoding='utf-8'))


@lru_cache(maxsize=32)
def _patterns(language):
    result = []
    for identifier, template in messages().get(language, {}).items():
        parts, fields, previous = [], [], 0
        for match in PLACEHOLDER.finditer(template):
            parts.append(_literal_pattern(template[previous:match.start()]))
            field = match.group(1)
            group = 'value' + str(len(fields))
            fields.append((field, group))
            suffix = template[match.end():]
            if any(char.isalnum() for char in PLACEHOLDER.sub('', suffix)):
                parts.append(r'(?P<' + group + r'>[^\n]{1,80}?)')
            else:
                # Preserve punctuation inside a player name and constrain
                # the capture to the OCR line.
                parts.append(r'(?P<' + group + r'>[^\n]{1,80})')
            previous = match.end()
        parts.append(_literal_pattern(template[previous:]))
        pattern = ''.join(parts)
        if language == 'frafr' and identifier in ('2411200', '2411210', '2521200', '2521210'):
            # An OCR read may miss the apostrophe in « l'invasion ». Both
            # distinctive clauses remain required; unrelated matchmaking
            # failures must not be interpreted as an invasion failure.
            pattern = pattern.replace("l'invasion", "l'?invasion")
        if language == 'frafr' and identifier in ('dialogue:334510', 'dialogue:334511', 'dialogue:334520'):
            # Missing apostrophes are a common OCR artefact. Keep both the
            # acquisition and inventory-limit clauses mandatory.
            pattern = pattern.replace("d'acquerir", "d'?acquerir").replace("d'inventaire", "d'?inventaire")
        if language == 'frafr' and identifier == '2120201':
            # The OCR has been observed splitting the plural and omitting
            # the final t of « seront ». Require the distinctive complete
            # automatic-summoning clause, so a cropped hunter name cannot
            # become this setting notification.
            degraded = (r'(?<!\w)les\s+chasseur\s*s\s+ne\s+seront?\s+'
                        r'plus\s+invoques?\s+automatiquement\b[\s.。!！?？:：,，،؟…]*')
            pattern = '(?:' + pattern + '|' + degraded + ')'
        if pattern:
            result.append((identifier, re.compile(pattern), fields))
    return result


@lru_cache(maxsize=32)
def _hunter_assistance_fragments(language):
    """Distinctive character sequences from the game's actual guide text."""
    # A long phrase is required: isolated words such as a player's name must
    # never become a reason to discard a real individual notification.
    result = []
    for identifier in ('2120200', '2120201'):
        guide = messages().get(language, {}).get(identifier, '')
        normalized, _ = _normalize_with_offsets(guide.split('\n', 1)[0])
        compact = ''.join(char for char in normalized if char.isalnum())
        if len(compact) < 8:
            continue
        width = min(32, len(compact))
        result.extend(compact[i:i + width] for i in range(len(compact) - width + 1))
    return tuple(result)


def _hunter_assistance_spans(normalized, language):
    """Find long guide fragments, tolerating OCR-inserted word breaks."""
    pairs = [(index, char) for index, char in enumerate(normalized) if char.isalnum()]
    compact = ''.join(char for _, char in pairs)
    spans = []
    for fragment in _hunter_assistance_fragments(language):
        start = compact.find(fragment)
        while start >= 0:
            first = pairs[start][0]
            last = pairs[start + len(fragment) - 1][0] + 1
            # A guide fragment cannot start halfway through a player's word;
            # a long but legitimate name may contain similar letters.
            # A short, complete guide also must not end inside a longer name.
            if ((first == 0 or not normalized[first - 1].isalnum()) and
                    (len(fragment) == 32 or last == len(normalized) or not normalized[last].isalnum())):
                spans.append((first, last))
            start = compact.find(fragment, start + 1)
    if language == 'frafr':
        # OCR can split « Chasseurs » and omit the final t of « seront ».
        # Require either the guide's initial article or its distinctive
        # automatic-summoning suffix; a player's name alone is not enough.
        disabled = re.compile(
            r'\b(?:les\s+chasseur\s*s\s+ne\s+seront?\s+plus\s+invoques?\b'
            r'|chasseur\s*s\s+ne\s+seront?\s+plus\s+invoques?\s+automatiquement\b)')
        spans.extend(match.span() for match in disabled.finditer(normalized))
    return spans


def french_hunter_assistance_overlaps(text, start, end):
    """Check a complete candidate against guide spans without altering OCR."""
    normalized, offsets = _normalize_with_offsets(text or '')
    return any(start < offsets[right - 1] + 1 and offsets[left] < end
               for left, right in _hunter_assistance_spans(normalized, 'frafr'))


@lru_cache(maxsize=32)
def _hunter_notice_separator(language):
    catalog = messages().get(language, {})
    prefixes = {template.split('<?joinName?>', 1)[0] for identifier in ('2600304', '2602304', '2602354')
                if isinstance((template := catalog.get(identifier)), str) and '<?joinName?>' in template}
    patterns = [_literal_pattern(prefix) for prefix in prefixes if any(char.isalnum() for char in prefix)]
    if not patterns:
        return None
    return re.compile(r'(?<=[.!?。！])\s+(?=(?:' + '|'.join(patterns) + '))')


def recognize(text, language):
    """Return matching message IDs and original player names from OCR text."""
    normalized, offsets = _normalize_with_offsets(text or '')
    if not offsets:
        return []
    result = []
    guide_spans = _hunter_assistance_spans(normalized, language)
    separator = _hunter_notice_separator(language)
    boundaries = [(0, len(normalized))]
    if separator:
        boundaries, start = [], 0
        for split in separator.finditer(normalized):
            boundaries.append((start, split.start()))
            start = split.end()
        boundaries.append((start, len(normalized)))
    # Some languages end the deactivation notice without punctuation. OCR
    # may join that exact notice and a real arrival on one line. Keep each
    # complete notice separate without splitting a guide-like player name.
    patterns = _patterns(language)
    arrivals = [pattern for identifier, pattern, _ in patterns
                if identifier in ('2600304', '2602304', '2602354')]
    disabled = next((pattern for identifier, pattern, _ in patterns if identifier == '2120201'), None)
    cuts = set()
    if disabled:
        for guide in disabled.finditer(normalized):
            start, end = guide.span()
            # A matching prefix followed immediately by more letters can be
            # part of a player's name, rather than a complete notice.
            if end < len(normalized) and normalized[end].isalnum() and not normalized[end - 1].isspace():
                continue
            left = next((low for low, high in boundaries if low <= start < high), 0)
            before_end = start
            while before_end > left and normalized[before_end - 1].isspace():
                before_end -= 1
            separate = (before_end == left or normalized[before_end - 1] in '.!?。！\n' or
                        any(pattern.fullmatch(normalized, left, before_end) for pattern in arrivals))
            if separate:
                cuts.update((start, end))
    if cuts:
        divided = []
        for left, right in boundaries:
            points = [left] + sorted(cut for cut in cuts if left < cut < right) + [right]
            divided.extend(zip(points, points[1:]))
        boundaries = divided
    for identifier, pattern, fields in patterns:
        hunter_arrival = identifier in ('2600304', '2602304', '2602354')
        matches = (match for left, right in boundaries for match in pattern.finditer(normalized, left, right)) if hunter_arrival else (pattern.search(normalized),)
        for match in matches:
            if not match:
                continue
            if hunter_arrival:
                # The guide may also be literal text inside a real name. A
                # non-greedy placeholder can stop at the guide's own word
                # « summoned », before the actual end of the notification.
                # Retry only this ambiguous case within the same notice.
                if any(match.start() < end and start < match.end() for start, end in guide_spans):
                    source = pattern.pattern
                    for field, group in fields:
                        if field == 'joinName':
                            source = source.replace('(?P<' + group + r'>[^\n]{1,80}?)',
                                                    '(?P<' + group + r'>[^\n]{1,80})')
                    boundary_end = next((right for left, right in boundaries
                                         if left <= match.start() < right), len(normalized))
                    retry = re.compile(source).match(normalized, match.start(), boundary_end)
                    if retry:
                        match = retry
                name_ranges = [match.span(group) for field, group in fields if field == 'joinName']
                if any(match.start() < end and start < match.end() and
                       not any(left <= start and end <= right for left, right in name_ranges)
                       for start, end in guide_spans):
                    continue
            values, name_spans = {}, []
            for field, group in fields:
                start, end = match.span(group)
                values[field] = text[offsets[start]:offsets[end - 1] + 1].strip().rstrip('.。…!?！？，,:：،؟')
                if field == 'joinName':
                    name_spans.append((start, end))
            result.append({'id': identifier, 'values': values, 'span': match.span(), '_name_spans': name_spans})
    # A full guide phrase can itself be part of a legitimate character name,
    # particularly where game scripts do not separate words with spaces.
    names = [span for item in result if item['id'] in ('2600304', '2602304', '2602354')
             for span in item['_name_spans']]
    result = [item for item in result if item['id'] not in ('2120200', '2120201') or
              not any(left <= item['span'][0] and item['span'][1] <= right for left, right in names)]
    for item in result:
        item.pop('_name_spans')
    return result


def exact_hunter_notification(texts, language, *, name=None, assistance_id='2120200'):
    """Rebuild only a uniquely recognized original game notification.

    For a named hunter, an ID and that same OCR name must match in one of the
    original readings. Different visible variants are left ambiguous rather
    than choosing a text that the game may not have displayed.
    """
    if not isinstance(texts, (tuple, list)):
        return None
    catalog = messages().get(language, {})
    # Keep the original activation default for existing callers; the inverse
    # setting is a separate, explicitly requested game message.
    if assistance_id not in ('2120200', '2120201') or (name is not None and assistance_id != '2120200'):
        return None
    ids = (assistance_id,) if name is None else ('2600304', '2602304', '2602354')
    key = ' '.join(unicodedata.normalize('NFKC', name).split()).casefold() if isinstance(name, str) else None
    if name is not None and not key:
        return None
    found = set()
    for text in texts:
        if not isinstance(text, str) or not text:
            continue
        for item in recognize(text, language):
            if item['id'] not in ids:
                continue
            template = catalog.get(item['id'])
            if not isinstance(template, str):
                continue
            if name is None:
                found.add(template)
            else:
                observed = item['values'].get('joinName', '')
                observed_key = ' '.join(unicodedata.normalize('NFKC', observed).split()).casefold()
                if observed_key == key:
                    found.add(template.replace('<?joinName?>', name))
    return next(iter(found)) if len(found) == 1 else None


def hunter_notification_templates(texts, language):
    """Return uniquely recognized hunter templates, keyed by OCR name.

    A value of None records contradictory variants for the same name. The
    caller must preserve that ambiguity instead of picking an arbitrary ID.
    """
    if not isinstance(texts, (tuple, list)):
        return {}
    catalog = messages().get(language, {})
    groups = {}
    for text in texts:
        if not isinstance(text, str) or not text:
            continue
        for item in recognize(text, language):
            if item['id'] not in ('2600304', '2602304', '2602354'):
                continue
            name, template = item['values'].get('joinName', ''), catalog.get(item['id'])
            key = ' '.join(unicodedata.normalize('NFKC', name).split()).casefold()
            if key and isinstance(template, str) and '<?joinName?>' in template:
                groups.setdefault(key, set()).add(template)
    return {key: next(iter(templates)) if len(templates) == 1 else None
            for key, templates in groups.items()}

# A semantic event is intentionally separate from the game text and from UI
# translations. Several IDs are the same event in different network roles.
_EVENTS = {
    'hunter_assistance_enabled': ('2120200',),
    'hunter_assistance_disabled': ('2120201',),
    'ally_summoning': ('2300000',),
    'ally_summon_failed': ('2460000', '2490000'),
    'invasion_loading': ('2301200',),
    'arena_assembled': ('2311413',),
    'invasion_search_near': ('2331200',),
    'invasion_search_any': ('2331201',),
    'invasion_failed': ('2411200', '2411210', '2521200', '2521210'),
    'arena_waiting': ('2341413',),
    'ally_joined': ('2600000',),
    'defense_invaded': ('2600200','2600210','2602200','2602210','2602250','2602260'),
    'hunter_joined': ('2600304','2602304','2602354'),
    'hunter_objective_completed': ('2610304','2612304'),
    'invasion_started': ('2601200','2601210'),
    'invasion_victory': ('2611200','2611210'),
    'cooperator_died': ('2620000','2622000'),
    'invader_died': ('2620200','2620210','2622200','2622210'),
    'hunter_died': ('2620304','2622304'),
    'invasion_defeat': ('2621200','2621210'),
    'cooperator_left': ('2630000','2632000'),
    'hunter_left': ('2630304','2632304'),
    'returned_to_world': ('2631200','2631210','2611010','2661210','2661220','2661225'),
    'cooperator_dismissed': ('2640000','2642000'),
    'hunter_dismissed': ('2640304','2642304'),
    'connection_error': ('2701200',),
    'hunter_victory': ('2712200','2712210'),
    'arena_all_left': ('2760413',),
    'arena_started': tuple('arena:' + str(i) for i in range(88000,88007)),
    'arena_victory': ('arena:88050',),
    'arena_draw': ('arena:88051',),
    'arena_defeat': ('arena:88052',),
    'player_died': ('game:331305',),
    'inventory_limit': ('dialogue:334510','dialogue:334511','dialogue:334520'),
}
_EVENT_BY_ID = {identifier: event for event, ids in _EVENTS.items() for identifier in ids}


def classify(text, language):
    """Identify semantic game events without updating application state."""
    found, accepted = [], []
    catalog = messages().get(language, {})
    matches = recognize(text, language)
    matches.sort(key=lambda item: len(PLACEHOLDER.sub('', catalog[item['id']])), reverse=True)
    for match in matches:
        event = _EVENT_BY_ID.get(match['id'])
        if not event:
            continue
        start, end = match['span']
        if any(event == other and start < right and end > left for other, left, right in accepted):
            continue
        accepted.append((event, start, end))
        found.append({'event': event, 'values': match['values'], '_span': (start, end)})

    def overlaps(a, b):
        return a['_span'][0] < b['_span'][1] and b['_span'][0] < a['_span'][1]

    # The generic return-to-world message is contained in result and error
    # messages. A loading message can also be part of the invasion start.
    specific_results = {'invasion_victory', 'invasion_defeat', 'connection_error', 'hunter_victory'}
    found = [item for item in found if not (
        item['event'] == 'returned_to_world' and any(
            other['event'] in specific_results and overlaps(item, other) for other in found))]
    found = [item for item in found if not (
        item['event'] == 'player_died' and any(
            other['event'] == 'invasion_defeat' and overlaps(item, other) for other in found))]
    found = [item for item in found if not (
        item['event'] == 'invasion_loading' and any(
            other['event'] in ('invasion_started', 'invasion_search_near', 'invasion_search_any')
            and overlaps(item, other) for other in found))]
    found = [item for item in found if not (
        item['event'] in ('cooperator_left', 'hunter_left') and any(
            other['event'] == item['event'].replace('_left', '_dismissed')
            and overlaps(item, other) for other in found))]
    found = [item for item in found if not (
        item['event'] == 'hunter_left' and any(
            other['event'] == 'hunter_objective_completed' and overlaps(item, other)
            for other in found))]

    return [{'event': item['event'], 'values': item['values']} for item in found]


def inventory_limit_notifications(text, language):
    """Return complete inventory-limit notices with their actual game IDs.

    A short « unable to acquire » fragment alone does not establish that the
    inventory limit was reached. Keep each OCR reading independent and use
    the complete game templates, including the clause explaining the limit.
    Prefer the more specific template where a partial-acquisition notice is
    also matched by the generic item placeholder.
    """
    catalog = messages().get(language, {})
    ids = set(_EVENTS['inventory_limit'])
    normalized, offsets = _normalize_with_offsets(text or '')
    if not offsets:
        return []
    # recognize() intentionally returns only the first occurrence of most
    # message IDs. Inventory warnings need all of them: two item messages
    # on the same OCR frame must remain distinguishable to the caller.
    matches = []
    for identifier, pattern, fields in _patterns(language):
        if identifier not in ids:
            continue
        for match in pattern.finditer(normalized):
            values = {}
            for field, group in fields:
                start, end = match.span(group)
                source_end = offsets[end - 1] + 1
                # Normalization drops combining marks, so the final grapheme
                # can extend past its last recorded character offset.
                while source_end < len(text) and unicodedata.category(text[source_end]).startswith('M'):
                    source_end += 1
                values[field] = text[offsets[start]:source_end].strip().rstrip('.。…!?！？，,:：،؟')
            matches.append({'id': identifier, 'values': values, 'span': match.span()})
    matches.sort(key=lambda item: len(PLACEHOLDER.sub('', catalog[item['id']])), reverse=True)
    accepted = []
    for match in matches:
        start, end = match['span']
        if any(start < other['span'][1] and end > other['span'][0] for other in accepted):
            continue
        item = match['values'].get('itemName')
        if match['id'] != 'dialogue:334520' and not (item and any(c.isalnum() for c in item)):
            continue
        accepted.append(match)
    return [{'id': match['id'], 'item': match['values'].get('itemName')}
            for match in sorted(accepted, key=lambda match: match['span'][0])]

def tracker_notifications(text, language):
    """Produce internal French compatibility messages for existing detectors.

    This adapter is deliberately side-effect free. The tracker uses these
    messages with its existing event detectors for non-French game languages.
    """
    result = []
    for item in classify(text, language):
        event, values = item['event'], item['values']
        name = values.get('joinName') or values.get('deadName') or values.get('leaveName') or ''
        host = values.get('hostName', '')
        inventory_item = values.get('itemName') or 'certains objets'
        variants = {
            'ally_summoning': "Invocation de l'allié…",
            'invasion_loading': "Invasion d'un autre monde…",
            'arena_assembled': 'Tous les combattants sont rassemblés.',
            'invasion_search_near': "Vous tentez d'envahir un autre monde… (Étendue : proches uniquement)",
            'invasion_search_any': "Vous tentez d'envahir un autre monde… (Étendue : proches/distants)",
            'invasion_failed': "Échec de l'invasion.\nImpossible de rejoindre la session.",
            'arena_waiting': 'Veuillez attendre que tous les combattants soient rassemblés.',
            'ally_joined': 'Doigt crochu allié ' + name + ' invoqué.',
            'defense_invaded': 'Le Doigt sanglant ' + name + ' a envahi votre monde !',
            'hunter_joined': 'Chasseur ' + name + ' invoqué.',
            'hunter_summoning': 'Invocation du Chasseur ' + name + '.',
            'hunter_observed': 'Invocation du Chasseur ' + name + '.',
            'hunter_objective_completed': "Son objectif accompli, le Chasseur " + name + " s'en est retourné dans son monde.",
            'invasion_started': "Invasion d'un autre monde.\nTerrassez " + host + ', Hôte des Doigts !',
            'invasion_victory': 'Hôte des Doigts vaincu. Retour dans votre monde.',
            'cooperator_died': 'Le Doigt crochu ' + name + ' est mort.',
            'invader_died': 'Le Doigt sanglant ' + name + ' est mort.',
            'hunter_died': 'Le Chasseur ' + name + ' est mort.',
            'invasion_defeat': 'Vous avez péri. Retour dans votre monde.',
            'cooperator_left': 'Le Doigt crochu ' + name + ' est retourné dans son monde.',
            'hunter_left': 'Le Chasseur ' + name + ' est retourné dans son monde.',
            'returned_to_world': 'Retour dans votre monde…',
            'cooperator_dismissed': 'Le Doigt crochu ' + name + ' a été renvoyé dans son monde.',
            'hunter_dismissed': 'Le Chasseur ' + name + ' a été renvoyé dans son monde.',
            'connection_error': 'Une erreur de connexion est survenue. Retour dans votre monde…',
            'arena_all_left': 'Tous les combattants ont quitté le combat.',
            'arena_started': 'Début du combat.',
            'arena_victory': 'Vous remportez la victoire !',
            'arena_draw': "Le combat s'achève par une égalité.",
            'arena_defeat': 'Vous avez perdu.',
            'player_died': 'VOUS AVEZ PÉRI',
            'inventory_limit': "Impossible d'acquérir " + inventory_item + '.',
        }
        value = variants.get(event)
        # Never invent a name or falsely mark a hunter-mode objective as ours.
        if value and ((event != 'invasion_started' or host) and
                      (event not in {'ally_joined', 'defense_invaded', 'hunter_joined',
                                     'hunter_summoning', 'hunter_observed', 'hunter_objective_completed', 'cooperator_died',
                                     'invader_died', 'hunter_died', 'cooperator_left',
                                     'hunter_left', 'cooperator_dismissed', 'hunter_dismissed'} or name)):
            result.append(value)
    return list(dict.fromkeys(result))
