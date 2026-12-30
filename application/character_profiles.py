"""Explicit local bindings between save slots and tracker character IDs.

A save slot is reusable and has no documented immutable character ID.  A
matching name, class and play time can therefore only be a *candidate*, not
proof of identity.  This module never imports or moves existing statistics;
it records the user's explicit choice for a later, separately guarded migration.

Callers must hold the tracker/leaderboard locks and prevent a selection while a
combat or synchronization is in progress. CharacterService coordinates this
module with startup, HTTP selection and the separately guarded score migration.
"""
from __future__ import annotations

from contextlib import closing
import base64
import binascii
import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
import unicodedata
import uuid

from application.elden_save_reader import CharacterSummary, SaveSummary, _CLASS_KEYS
from application.profile_name_layout import arabic_order_alias


class CharacterProfileError(ValueError):
    """A selection cannot be applied safely; ``code`` is not personal data."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


_SCORE_COLUMNS = ('victory', 'defeat', 'egality', 'combats', 'noResult',
                  'fight_exit', 'abandon', 'maxVictory', 'maxDefeat',
                  'ratioTime', 'score', 'connexionError', 'gameExit')
# Accept exactly the classes the save reader can produce. Keeping separate
# hard-coded lists caused one new class to invalidate the entire save.
_CLASSES = frozenset(_CLASS_KEYS)


def _encrypt(value):
    from application.secur import encrypt_value
    return encrypt_value(value)


def _decrypt(value):
    from application.secur import decrypt_value
    return decrypt_value(value)


def _validate_summary(summary):
    if not isinstance(summary, SaveSummary) or type(summary.steam_id) is not int:
        raise CharacterProfileError('invalid_save')
    if not 76561197960265729 <= summary.steam_id <= 76561202255233023:
        raise CharacterProfileError('invalid_account')
    if not isinstance(summary.characters, tuple) or len(summary.characters) > 10:
        raise CharacterProfileError('invalid_save')
    seen = set()
    for char in summary.characters:
        if not isinstance(char, CharacterSummary) or type(char.slot_index) is not int or not 0 <= char.slot_index < 10:
            raise CharacterProfileError('invalid_save')
        if char.slot_index in seen:
            raise CharacterProfileError('invalid_save')
        seen.add(char.slot_index)
        if (not isinstance(char.name, str) or not char.name.strip() or len(char.name) > 32 or
                any(unicodedata.category(c) == 'Cc' for c in char.name)):
            raise CharacterProfileError('invalid_save')
        if (char.summary_name is not None and
                (not isinstance(char.summary_name, str) or not char.summary_name.strip() or
                 len(char.summary_name) > 32 or char.summary_name == char.name or
                 any(unicodedata.category(c) == 'Cc' for c in char.summary_name))):
            raise CharacterProfileError('invalid_save')
        if type(char.level) is not int or not 1 <= char.level <= 713:
            raise CharacterProfileError('invalid_save')
        if char.starting_class is not None and char.starting_class not in _CLASSES:
            raise CharacterProfileError('invalid_save')
        if type(char.seconds_played) is not int or not 0 <= char.seconds_played <= 0xffffffff:
            raise CharacterProfileError('invalid_save')
        # The save reader supplies an item ID, never a translated name. Keep
        # empty/uncertain equipment as None and reject non-weapon identifiers.
        if char.main_weapon is not None and (type(char.main_weapon) is not int or
                                             not 0 < char.main_weapon < 0x10000000):
            raise CharacterProfileError('unsupported_equipment')


def _payload(summary, char):
    payload = {'account_id': str(summary.steam_id), 'slot_index': char.slot_index,
               'name': char.name, 'level': char.level,
               'starting_class': char.starting_class, 'seconds_played': char.seconds_played,
               'main_weapon': char.main_weapon}
    # A reversed Latin/Arabic pair can produce identical pixels. Retain only
    # the conflict flag, not the other slot's name, in the encrypted profile.
    alias = arabic_order_alias(unicodedata.normalize('NFC', char.name))
    if alias and any(other.slot_index != char.slot_index and other.level == char.level
                     and unicodedata.normalize('NFC', other.name) == alias for other in summary.characters):
        payload['avatar_name_ambiguous'] = True
    if char.summary_name is not None:
        # An explicit selection confirms only this exact disagreement. The
        # encrypted profile stores a digest instead of a second character name.
        pair = json.dumps([char.name, char.summary_name], ensure_ascii=False,
                          separators=(',', ':')).encode('utf-8')
        payload['name_mismatch_ack'] = hashlib.sha256(pair).hexdigest()
    return payload


def _table_exists(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _open_existing(db_path, *, write=False):
    # Do not silently create a new user database at a wrong or missing path.
    uri = Path(db_path).resolve().as_uri() + ('?mode=rw' if write else '?mode=ro')
    return sqlite3.connect(uri, uri=True, timeout=10)


def _schema(db):
    db.execute('CREATE TABLE IF NOT EXISTS tracker_characters '
               '(id TEXT PRIMARY KEY, payload BLOB NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS tracker_character_selection '
               '(id INTEGER PRIMARY KEY CHECK(id=1), selected_id TEXT, '
               'legacy_state TEXT NOT NULL CHECK(legacy_state IN (\'associated\',\'none\')), '
               'legacy_character_id TEXT)')


def _decode(blob):
    try:
        raw = _decrypt(blob)
        obj = json.loads(raw.decode('utf-8') if isinstance(raw, bytes) else raw)
        if not isinstance(obj, dict):
            raise ValueError('Invalid profile')
        return obj
    except Exception as exc:
        raise CharacterProfileError('profile_unreadable') from exc


def _encode(payload):
    return _encrypt(json.dumps(payload, ensure_ascii=False, separators=(',', ':')))


def _profile_rows(db):
    if not _table_exists(db, 'tracker_characters'):
        return []
    return [(ident, _decode(blob)) for ident, blob in
            db.execute('SELECT id, payload FROM tracker_characters ORDER BY rowid')]


def _legacy_has_scores(db):
    """Inspect legacy totals without changing them; reject unreadable data."""
    try:
        for table, encrypted in (('tabel_user', True), ('mode_stats', False)):
            if not _table_exists(db, table):
                continue
            columns = {row[1] for row in db.execute('PRAGMA table_info(' + table + ')')}
            names = [name for name in _SCORE_COLUMNS if name in columns]
            if not {'victory', 'defeat', 'combats'}.issubset(columns):
                raise ValueError('Incomplete legacy statistics schema')
            for row in db.execute('SELECT ' + ','.join(names) + ' FROM ' + table):
                for value in row:
                    if value is None or value == '':
                        continue
                    if encrypted:
                        raw = value.decode('ascii') if isinstance(value, bytes) else str(value)
                        if not re.fullmatch(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)', raw):
                            value = _decrypt(value)
                            if isinstance(value, bytes):
                                value = value.decode('utf-8')
                    number = float(value)
                    if not (-100000000 <= number <= 100000000):
                        raise ValueError('Invalid legacy score')
                    if number != 0:
                        return True
        return False
    except Exception as exc:
        # Inability to prove absence must not silently assign data.
        raise CharacterProfileError('legacy_scores_unreadable') from exc


def _legacy_text(value):
    """Read one historical encrypted field; an unreadable field is not empty."""
    if value is None or value == '' or value == b'':
        return ''
    try:
        from application.secur import clean_decrypted
        raw = _decrypt(value)
        text = raw.decode('utf-8') if isinstance(raw, bytes) else raw
        if not isinstance(text, str):
            raise ValueError('Invalid legacy profile')
        return clean_decrypted(text)
    except Exception as exc:
        raise CharacterProfileError('legacy_profile_unreadable') from exc


def _associate_legacy_profile(db, character_id, character_name, *, has_scores, copy_avatar=True):
    """Verify the old name and copy the old avatar in the caller's transaction.

    The old record is preserved. A blank initial profile is not considered a
    historical identity, but existing data without a name cannot be verified.
    A previously captured per-character avatar is never replaced.
    """
    try:
        row = db.execute('SELECT name,base64,userLevel FROM tabel_user WHERE id=1').fetchone()
        if row is None:
            raise ValueError('Missing legacy profile')
        name, avatar, level = (_legacy_text(value) for value in row)
    except CharacterProfileError:
        raise
    except (sqlite3.Error, ValueError) as exc:
        raise CharacterProfileError('legacy_profile_unreadable') from exc
    if not name.strip():
        if has_scores or avatar.strip() or level.strip() not in ('', '0'):
            raise CharacterProfileError('legacy_name_missing')
        return
    if unicodedata.normalize('NFC', name) != unicodedata.normalize('NFC', character_name):
        raise CharacterProfileError('legacy_name_mismatch')
    if not avatar.strip():
        return
    try:
        data = base64.b64decode(avatar, validate=True)
        if not data.startswith(b'\xff\xd8\xff'):
            raise ValueError('Invalid legacy avatar')
    except (binascii.Error, ValueError) as exc:
        raise CharacterProfileError('legacy_profile_unreadable') from exc
    if not copy_avatar:
        return not bool(avatar_for(db, character_id))
    db.execute('CREATE TABLE IF NOT EXISTS tracker_character_avatars '
               '(character_id TEXT PRIMARY KEY, avatar BLOB NOT NULL)')
    db.execute('INSERT OR IGNORE INTO tracker_character_avatars(character_id,avatar) VALUES(?,?)',
               (character_id, _encrypt(avatar)))


def _legacy_character_id(db, state):
    """Find an existing unambiguous association made by the earlier version."""
    existing = state[2] if state and state[1] == 'associated' else None
    if _table_exists(db, 'tracker_character_legacy_stats'):
        row = db.execute('SELECT character_id FROM tracker_character_legacy_stats WHERE id=1').fetchone()
        if row:
            if existing and existing != row[0]:
                raise CharacterProfileError('legacy_profile_unreadable')
            existing = row[0]
    return existing


def _durable_legacy_binding(db, state, ident, *, namespace=None):
    """Accept a historical identity only when all recorded bindings agree."""
    from application.leaderboard_namespaces import LeaderboardNamespace
    namespace = LeaderboardNamespace.production() if namespace is None else namespace
    if not isinstance(namespace, LeaderboardNamespace):
        raise CharacterProfileError('legacy_profile_unreadable')
    if not namespace.network_allowed:
        if (not state or state[1] not in ('associated', 'none') or
                (state[1] == 'associated' and state[2] != ident) or
                (state[1] == 'none' and state[2] is not None) or
                not _table_exists(db, 'tracker_character_legacy_stats') or
                not _table_exists(db, 'tracker_characters')):
            return False
        legacy = db.execute('SELECT character_id FROM tracker_character_legacy_stats WHERE id=1').fetchone()
        return bool(legacy and legacy[0] == ident and db.execute(
            'SELECT 1 FROM tracker_characters WHERE id=?', (ident,)).fetchone())
    if (namespace.origin is not None and
            not _table_exists(db, namespace.table('leaderboard_character_protocol'))):
        # A verified historical binding is evidence of local identity only;
        # it conveys no consent, credential or queue to this new origin.
        namespace = LeaderboardNamespace.production()
    if (not state or state[1] not in ('associated', 'none') or
            (state[1] == 'associated' and state[2] != ident) or
            (state[1] == 'none' and state[2] is not None) or
            not _table_exists(db, 'tracker_character_legacy_stats') or
            not _table_exists(db, namespace.table('leaderboard_character_protocol'))):
        return False
    legacy = db.execute('SELECT character_id FROM tracker_character_legacy_stats WHERE id=1').fetchone()
    columns = 'legacy_character_id,phase' + (',server,installation' if namespace.origin is not None else '')
    protocol = db.execute('SELECT ' + columns + ' FROM ' + namespace.quoted('leaderboard_character_protocol') + ' WHERE id=1').fetchone()
    valid = bool(legacy and legacy[0] == ident and protocol and protocol[0] == ident and
                 protocol[1] in ('pending', 'adopted'))
    if not valid or namespace.origin is None:
        return valid
    server, installation = protocol[2:]
    return bool((server is None and installation is None and protocol[1] == 'pending') or
                (server == namespace.origin and isinstance(installation, str) and bool(installation)))


def _legacy_rename_proof(db, state, ident, saved, *, namespace=None):
    """Read a previously confirmed rename; inconsistent proof fails closed."""
    if not _table_exists(db, 'tracker_character_legacy_renames'):
        return None
    row = db.execute('SELECT proof FROM tracker_character_legacy_renames WHERE character_id=?', (ident,)).fetchone()
    if not row:
        return None
    if not _durable_legacy_binding(db, state, ident, namespace=namespace):
        raise CharacterProfileError('legacy_profile_unreadable')
    try:
        proof = _decode(row[0])
    except CharacterProfileError as exc:
        raise CharacterProfileError('legacy_profile_unreadable') from exc
    fields = {'version', 'character_id', 'account_id', 'legacy_name'}
    version = proof.get('version')
    if (type(version) is not int or version not in (1, 2) or
            set(proof) != (fields if version == 1 else fields | {'previous_names'}) or
            proof['character_id'] != ident or proof['account_id'] != saved.get('account_id') or
            not isinstance(proof['legacy_name'], str) or len(proof['legacy_name']) > 128 or
            (not proof['legacy_name'].strip() and (version == 1 or state[1] != 'none'))):
        raise CharacterProfileError('legacy_profile_unreadable')
    names = [] if version == 1 else proof['previous_names']
    if (not isinstance(names, list) or len(names) > 1024 or
            any(not isinstance(name, str) or not name.strip() or len(name) > 32 or
                any(unicodedata.category(char) == 'Cc' for char in name) for name in names)):
        raise CharacterProfileError('legacy_profile_unreadable')
    proof['previous_names'] = names
    return proof


def _legacy_name(db):
    """Read the original name without treating an unreadable profile as empty."""
    try:
        row = db.execute('SELECT name FROM tabel_user WHERE id=1').fetchone()
        if row is None:
            raise ValueError('Missing legacy profile')
        return _legacy_text(row[0])
    except CharacterProfileError:
        raise
    except (sqlite3.Error, ValueError) as exc:
        raise CharacterProfileError('legacy_profile_unreadable') from exc


def legacy_name_for_confirmation(db_path):
    """Return a readable original name only while the initial choice is pending."""
    with closing(_open_existing(db_path)) as db:
        if _selection(db) is not None:
            return None
        name = _legacy_name(db)
        return name if name.strip() and len(name) <= 128 else None


def _verify_legacy_association(db, state, ident, saved, *, copy_avatar, namespace=None):
    """Check the original profile without importing an unverified later avatar."""
    proof = _legacy_rename_proof(db, state, ident, saved, namespace=namespace)
    name = proof['legacy_name'] if proof else saved['name']
    if proof:
        original = _legacy_name(db)
        if name.strip() and not original.strip():
            raise CharacterProfileError('legacy_name_missing')
        if (name.strip() and unicodedata.normalize('NFC', original) != unicodedata.normalize('NFC', name) or
                not name.strip() and original.strip()):
            raise CharacterProfileError('legacy_name_mismatch')
    needs_avatar = _associate_legacy_profile(db, ident, name if name.strip() else saved['name'],
                                             has_scores=state[1] == 'associated',
                                             copy_avatar=copy_avatar and not proof)
    # A newly added legacy avatar after the confirmed rename is not proof of
    # ownership. The user can capture a fresh avatar for this character.
    return False if proof else bool(needs_avatar)


def _same_character_except_name(saved, current):
    """Conservatively permit a user-confirmed rename, not a reused slot."""
    return (isinstance(saved.get('name'), str) and saved['name'] != current['name'] and
            saved.get('account_id') == current['account_id'] and
            saved.get('slot_index') == current['slot_index'] and
            saved.get('starting_class') == current['starting_class'] and
            type(saved.get('seconds_played')) is int and current['seconds_played'] >= saved['seconds_played'] and
            type(saved.get('level')) is int and current['level'] >= saved['level'])


def _store_legacy_rename_proof(db, ident, account_id, legacy_name, previous_names=(), *, namespace=None):
    if not db.in_transaction or not _durable_legacy_binding(db, _selection(db), ident, namespace=namespace):
        raise CharacterProfileError('legacy_profile_unreadable')
    original = _legacy_name(db)
    if not original.strip() and (_selection(db)[1] != 'none' or legacy_name.strip()):
        raise CharacterProfileError('legacy_name_missing')
    if (original.strip() and unicodedata.normalize('NFC', original) != unicodedata.normalize('NFC', legacy_name) or
            not original.strip() and legacy_name.strip()):
        raise CharacterProfileError('legacy_name_mismatch')
    db.execute('CREATE TABLE IF NOT EXISTS tracker_character_legacy_renames '
               '(character_id TEXT PRIMARY KEY, proof BLOB NOT NULL)')
    db.execute('INSERT INTO tracker_character_legacy_renames(character_id,proof) VALUES(?,?)',
               (ident, _encode({'version': 2, 'character_id': ident,
                                'account_id': account_id, 'legacy_name': legacy_name,
                                'previous_names': list(previous_names)})))


def _append_legacy_rename_transition(db, ident, proof, previous_name):
    """Add only a separately confirmed previous character name atomically."""
    names = list(proof['previous_names'])
    existing = {unicodedata.normalize('NFC', item) for item in names}
    if proof['legacy_name'].strip():
        existing.add(unicodedata.normalize('NFC', proof['legacy_name']))
    if unicodedata.normalize('NFC', previous_name) not in existing:
        if len(names) >= 1024:
            raise CharacterProfileError('legacy_profile_unreadable')
        names.append(previous_name)
    updated = {'version': 2, 'character_id': ident, 'account_id': proof['account_id'],
               'legacy_name': proof['legacy_name'], 'previous_names': names}
    db.execute('UPDATE tracker_character_legacy_renames SET proof=? WHERE character_id=?', (_encode(updated), ident))


def _selection(db):
    if not _table_exists(db, 'tracker_character_selection'):
        return None
    return db.execute('SELECT selected_id,legacy_state,legacy_character_id '
                      'FROM tracker_character_selection WHERE id=1').fetchone()


def _unique_legacy_slot(db, summary):
    """Match historical identity by exact name and level, never by slot alone."""
    if not _table_exists(db, 'tabel_user'):
        return None
    row = db.execute('SELECT name,userLevel FROM tabel_user WHERE id=1').fetchone()
    if not row:
        return None
    name, level = (_legacy_text(value) for value in row)
    # Older OCR captures could store a literal label along with the level.
    # Only accept an entire known label + decimal number; never extract digits
    # from an arbitrary or otherwise ambiguous string.
    found = re.fullmatch(r'\s*(?:(?:niveau|level)\s*:\s*)?([0-9]+)\s*', level, re.IGNORECASE)
    if not name.strip() or not found:
        return None
    level = int(found.group(1))
    if not 1 <= level <= 713:
        return None
    name = unicodedata.normalize('NFC', name)
    matches = [char for char in summary.characters
               if unicodedata.normalize('NFC', char.name) == name and char.level == level]
    return matches[0].slot_index if len(matches) == 1 and matches[0].summary_name is None else None


def legacy_unique_slot(db_path, summary):
    """Read a unique legacy match only before any character was registered."""
    _validate_summary(summary)
    with closing(_open_existing(db_path)) as db:
        db.execute('BEGIN')
        if _selection(db) is not None or _profile_rows(db):
            return None
        if _legacy_character_id(db, None) is not None:
            return None
        return _unique_legacy_slot(db, summary)


def verified_legacy_character(db_path, summary):
    """Return an already-bound legacy UUID only if the exact match is unique."""
    _validate_summary(summary)
    with closing(_open_existing(db_path)) as db:
        db.execute('BEGIN')
        state = _selection(db)
        if state is None or not _table_exists(db, 'tracker_character_legacy_stats'):
            return None
        legacy_id = _legacy_character_id(db, state)
        row = db.execute('SELECT character_id FROM tracker_character_legacy_stats WHERE id=1').fetchone()
        if not row or not legacy_id or row[0] != legacy_id:
            return None
        slot = _unique_legacy_slot(db, summary)
        if slot is None:
            return None
        char = next(item for item in summary.characters if item.slot_index == slot)
        current = _payload(summary, char)
        candidates = [(ident, saved) for ident, saved in _profile_rows(db)
                      if saved.get('account_id') == current['account_id'] and saved.get('slot_index') == slot]
        if len(candidates) != 1 or candidates[0][0] != legacy_id:
            return None
        saved = candidates[0][1]
        # A previously unsupported class was persisted as None. Newly naming
        # it does not contradict the already confirmed legacy association;
        # this exception only applies to the historical usage migration and
        # never changes the stricter selection/slot matching rules.
        if saved.get('starting_class') is None and current['starting_class'] is not None:
            saved = {**saved, 'starting_class': current['starting_class']}
        if _candidate_status(saved, current) != 'consistent_unverified':
            return None
        return legacy_id


def _candidate_status(saved, current):
    consistent = (saved.get('account_id') == current['account_id'] and
                  saved.get('slot_index') == current['slot_index'] and
                  saved.get('name') == current['name'] and
                  (current.get('name_mismatch_ack') is None or
                   saved.get('name_mismatch_ack') == current['name_mismatch_ack']) and
                  saved.get('starting_class') == current['starting_class'] and
                  type(saved.get('seconds_played')) is int and
                  current['seconds_played'] >= saved['seconds_played'] and
                  type(saved.get('level')) is int and current['level'] >= saved['level'])
    return 'consistent_unverified' if consistent else 'ambiguous'


def observe(db_path, summary):
    """Return selectable slots and candidates; do not associate or write data."""
    _validate_summary(summary)
    with closing(_open_existing(db_path)) as db:
        existing = _profile_rows(db)
        state = _selection(db)
        legacy_required = state is None and _legacy_has_scores(db)
    characters = []
    for char in summary.characters:
        current = _payload(summary, char)
        candidates = [{'id': ident, 'match': _candidate_status(saved, current)}
                      for ident, saved in existing
                      if saved.get('account_id') == current['account_id'] and
                      saved.get('slot_index') == current['slot_index']]
        characters.append({'slot_index': char.slot_index, 'name': char.name,
                           'level': char.level, 'seconds_played': char.seconds_played,
                           'starting_class': char.starting_class,
                           'main_weapon': char.main_weapon, 'candidates': candidates})
    known = [{'id': ident, 'slot_index': value.get('slot_index'), 'name': value.get('name'),
              'level': value.get('level'), 'starting_class': value.get('starting_class')}
             for ident, value in existing if value.get('account_id') == str(summary.steam_id)]
    return {'selected_id': state[0] if state else None,
            'legacy_state': state[1] if state else 'pending' if legacy_required else 'none',
            'legacy_association_required': legacy_required,
            'characters': characters, 'known_characters': known}


def _preview_jpeg(value):
    """Bound and validate an optional local image before exposing it to the UI."""
    if not isinstance(value, str) or not value or len(value) > 2 * 1024 * 1024:
        return ''
    try:
        from PIL import Image
        data = base64.b64decode(value, validate=True)
        if not data.startswith(b'\xff\xd8\xff'):
            return ''
        with Image.open(io.BytesIO(data), formats=('JPEG',)) as image:
            if image.width < 1 or image.height < 1 or image.width > 4096 or image.height > 4096:
                return ''
            image.verify()
        return value
    except (binascii.Error, OSError, ValueError, Image.DecompressionBombError):
        return ''


def avatar_previews(db_path, summary, *, namespace=None):
    """Read safe previews without changing any profile or associating a slot.

    A saved UUID is used only if it is the sole candidate for a slot and its
    saved identity remains consistent with the current save. Slots can still
    be reused with indistinguishable metadata, so a preview is not proof of
    identity and never replaces the explicit confirmation flow.
    """
    _validate_summary(summary)
    with closing(_open_existing(db_path)) as db:
        db.execute('BEGIN')
        existing = _profile_rows(db)
        state = _selection(db)
        previews = {}
        try:
            legacy_id = _legacy_character_id(db, state)
        except (sqlite3.Error, CharacterProfileError):
            legacy_id = None
            # An inconsistent association must not expose any stored avatar.
            return previews
        if state is None and legacy_id is not None:
            return previews
        for char in summary.characters:
            current = _payload(summary, char)
            candidates = [(ident, saved) for ident, saved in existing
                          if saved.get('account_id') == current['account_id'] and
                          saved.get('slot_index') == current['slot_index']]
            if len(candidates) != 1:
                continue
            ident, saved = candidates[0]
            if _candidate_status(saved, current) != 'consistent_unverified':
                continue
            try:
                if legacy_id == ident:
                    _verify_legacy_association(db, state, ident, saved, copy_avatar=False, namespace=namespace)
                preview = _preview_jpeg(avatar_for(db, ident))
            except (sqlite3.Error, CharacterProfileError):
                continue
            if preview:
                previews[char.slot_index] = preview

        # Before the first selection, the legacy avatar is only a *preview*.
        # No UUID or data is created and the later explicit consent remains.
        if state is None and not existing and _table_exists(db, 'tabel_user'):
            try:
                row = db.execute('SELECT name,base64,userLevel FROM tabel_user WHERE id=1').fetchone()
                if row:
                    name, image, level = (_legacy_text(value) for value in row)
                    normalized = unicodedata.normalize('NFC', name)
                    matches = [char for char in summary.characters if normalized and
                               unicodedata.normalize('NFC', char.name) == normalized]
                    if len(matches) == 1 and matches[0].summary_name is None and (level in ('', '0') or
                            (level.isdecimal() and int(level) <= matches[0].level)):
                        preview = _preview_jpeg(image)
                        if preview:
                            previews[matches[0].slot_index] = preview
            except (sqlite3.Error, CharacterProfileError, ValueError):
                pass
        return previews


def stats_previews(db_path, summary, *, namespace=None):
    """Return existing counters only for a unique, consistent saved profile.

    Read all associations and counters in one SQLite transaction, without
    creating rows or importing legacy data. Reused slots remain candidates,
    so missing, ambiguous or inconsistent bindings do not receive statistics.
    """
    from application import character_stats

    _validate_summary(summary)
    with closing(_open_existing(db_path)) as db:
        db.execute('BEGIN')
        if not _table_exists(db, 'tracker_character_stats'):
            return {}
        state = _selection(db)
        if state is None:
            return {}
        try:
            # A partial protocol or conflicting legacy identity must never
            # expose one character's counters as another's.
            if character_stats.selected_character(db, namespace=namespace) != state[0]:
                return {}
            legacy_id = _legacy_character_id(db, state)
            existing = _profile_rows(db)
        except (sqlite3.Error, ValueError, CharacterProfileError):
            return {}

        previews = {}
        for char in summary.characters:
            current = _payload(summary, char)
            candidates = [(ident, saved) for ident, saved in existing
                          if saved.get('account_id') == current['account_id'] and
                          saved.get('slot_index') == current['slot_index']]
            if len(candidates) != 1:
                continue
            ident, saved = candidates[0]
            if _candidate_status(saved, current) != 'consistent_unverified':
                continue
            try:
                if legacy_id == ident:
                    _verify_legacy_association(db, state, ident, saved, copy_avatar=False, namespace=namespace)
                if not db.execute('SELECT 1 FROM tracker_character_stats WHERE character_id=? LIMIT 1',
                                  (ident,)).fetchone():
                    continue
                values = character_stats.snapshot(db, ident)
                previews[char.slot_index] = {
                    mode: {key: values[mode][key] for key in ('victory', 'defeat', 'egality', 'combats')}
                    for mode in character_stats.MODES
                }
            except (sqlite3.Error, ValueError, CharacterProfileError):
                # A corrupt optional record hides only this profile's preview.
                continue
        return previews


def select(db_path, summary, slot_index, *, existing_id=None,
           confirm_ambiguous=False, associate_legacy=False, on_selected=None,
           automatic_legacy=False, confirm_legacy_rename=False, legacy_name_confirmation=None, namespace=None):
    """Explicitly select a slot; caller must hold tracking/synchronization locks.

    ``existing_id=None`` creates a new UUID. An existing ID can only be reused
    in its original Steam account; a changed slot/name/class or regressed
    level/playtime requires an additional explicit ambiguity confirmation.
    On a database with old scores, the first choice additionally requires
    ``associate_legacy=True``. An optional caller callback may prepare related
    statistics and synchronization in this same transaction. If it fails, the
    selection and all callback writes are rolled back together.
    """
    _validate_summary(summary)
    if (type(slot_index) is not int or type(confirm_ambiguous) is not bool or
            type(associate_legacy) is not bool or type(automatic_legacy) is not bool or
            type(confirm_legacy_rename) is not bool or
            (confirm_legacy_rename and (not isinstance(legacy_name_confirmation, str) or
                                        not legacy_name_confirmation.strip() or len(legacy_name_confirmation) > 128)) or
            (not confirm_legacy_rename and legacy_name_confirmation is not None) or
            (on_selected is not None and not callable(on_selected))):
        raise CharacterProfileError('invalid_request')
    char = next((item for item in summary.characters if item.slot_index == slot_index), None)
    if char is None:
        raise CharacterProfileError('slot_unavailable')
    current = _payload(summary, char)
    with closing(_open_existing(db_path, write=True)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            _schema(db)
            state = _selection(db)
            if confirm_legacy_rename and (state is not None or existing_id is not None or
                                          not associate_legacy or automatic_legacy):
                raise CharacterProfileError('invalid_request')
            if automatic_legacy:
                if (not associate_legacy or existing_id is not None or state is not None or
                        _profile_rows(db) or _legacy_character_id(db, None) is not None or
                        _unique_legacy_slot(db, summary) != slot_index):
                    raise CharacterProfileError('legacy_auto_match_changed')
            legacy_required = state is None and _legacy_has_scores(db)
            if legacy_required and not associate_legacy:
                raise CharacterProfileError('legacy_association_required')
            if existing_id is None:
                ident = str(uuid.uuid4())
                db.execute('INSERT INTO tracker_characters(id,payload) VALUES(?,?)', (ident, _encode(current)))
            else:
                try:
                    parsed = uuid.UUID(existing_id)
                    if parsed.version != 4 or str(parsed) != existing_id:
                        raise ValueError('Invalid ID')
                except (ValueError, TypeError, AttributeError) as exc:
                    raise CharacterProfileError('invalid_character') from exc
                row = db.execute('SELECT payload FROM tracker_characters WHERE id=?', (existing_id,)).fetchone()
                if not row:
                    raise CharacterProfileError('unknown_character')
                saved = _decode(row[0])
                if saved.get('account_id') != current['account_id']:
                    raise CharacterProfileError('account_mismatch')
                if _candidate_status(saved, current) == 'ambiguous' and not confirm_ambiguous:
                    raise CharacterProfileError('confirmation_required')
                ident = existing_id
                db.execute('UPDATE tracker_characters SET payload=? WHERE id=?', (_encode(current), ident))
            if state is None:
                legacy_state = 'associated' if legacy_required else 'none'
                db.execute('INSERT INTO tracker_character_selection '
                           '(id,selected_id,legacy_state,legacy_character_id) VALUES(1,?,?,?)',
                           (ident, legacy_state, ident if legacy_required else None))
            else:
                db.execute('UPDATE tracker_character_selection SET selected_id=? WHERE id=1', (ident,))
            # An earlier tracker version could already have staged scores but
            # omitted the avatar. Recover it only for its recorded legacy ID.
            initial_rename = None
            if state is None or _legacy_character_id(db, state) == ident:
                # Once a choice exists, the aggregate counters keep growing as
                # characters play. The recorded legacy flag, frozen at first
                # choice, describes pre-migration data instead of those later
                # combats and avoids blocking a previously blank profile.
                had_legacy_scores = legacy_required if state is None else state[1] == 'associated'
                if state is None:
                    if confirm_legacy_rename:
                        original = _legacy_name(db)
                        if not original.strip():
                            raise CharacterProfileError('legacy_name_missing')
                        if unicodedata.normalize('NFC', original) != unicodedata.normalize('NFC', legacy_name_confirmation):
                            raise CharacterProfileError('legacy_name_mismatch')
                        if unicodedata.normalize('NFC', original) == unicodedata.normalize('NFC', char.name):
                            raise CharacterProfileError('invalid_request')
                        _associate_legacy_profile(db, ident, original, has_scores=had_legacy_scores)
                        initial_rename = original
                    else:
                        _associate_legacy_profile(db, ident, char.name, has_scores=had_legacy_scores)
                else:
                    proof = _legacy_rename_proof(db, state, ident, current, namespace=namespace)
                    if proof:
                        if (existing_id is not None and saved.get('name') != current['name'] and
                                (not confirm_ambiguous or not _same_character_except_name(saved, current))):
                            raise CharacterProfileError('legacy_profile_unreadable')
                        _verify_legacy_association(db, state, ident, current, copy_avatar=False, namespace=namespace)
                        if existing_id is not None and saved.get('name') != current['name']:
                            _append_legacy_rename_transition(db, ident, proof, saved['name'])
                    elif (existing_id is not None and confirm_ambiguous and
                          _durable_legacy_binding(db, state, ident, namespace=namespace) and
                          _same_character_except_name(saved, current)):
                        # Verify against the previously stored name before
                        # updating the binding; a later avatar is not imported.
                        if not _legacy_name(db).strip():
                            # Keep an explicit transition for new profiles too,
                            # but only after proving the original profile empty.
                            _associate_legacy_profile(db, ident, char.name, has_scores=had_legacy_scores,
                                                      copy_avatar=False)
                            _store_legacy_rename_proof(db, ident, current['account_id'], '', [saved['name']], namespace=namespace)
                        else:
                            _associate_legacy_profile(db, ident, saved['name'], has_scores=had_legacy_scores,
                                                      copy_avatar=False)
                            _store_legacy_rename_proof(db, ident, current['account_id'], saved['name'], namespace=namespace)
                    else:
                        _associate_legacy_profile(db, ident, char.name, has_scores=had_legacy_scores)
            if on_selected is not None:
                on_selected(db, ident)
            if initial_rename is not None:
                _store_legacy_rename_proof(db, ident, current['account_id'], initial_rename, namespace=namespace)
            db.commit()
            return ident
        except BaseException:
            db.rollback()
            raise


def selected_on_connection(db):
    """Read selection and payload in the caller's SQLite transaction."""
    if not isinstance(db, sqlite3.Connection) or not db.in_transaction:
        raise CharacterProfileError('read_transaction_required')
    state = _selection(db)
    if state is None:
        return None
    row = db.execute('SELECT payload FROM tracker_characters WHERE id=?', (state[0],)).fetchone()
    if not row:
        raise CharacterProfileError('profile_unreadable')
    return {'id': state[0], **_decode(row[0]), 'legacy_state': state[1],
            'legacy_character_id': state[2]}


def selected(db_path):
    """Return the stored selection and legacy intent; does not prove identity."""
    with closing(_open_existing(db_path)) as db:
        db.execute('BEGIN')
        return selected_on_connection(db)


def verify_selected_legacy(db_path, character_id, *, namespace=None):
    """Read-only check; return (is legacy, historical avatar needs recovery)."""
    with closing(_open_existing(db_path)) as db:
        db.execute('BEGIN')
        state = _selection(db)
        if state is None or state[0] != character_id:
            raise CharacterProfileError('character_selection_changed')
        if _legacy_character_id(db, state) != character_id:
            return False, False
        selected = selected_on_connection(db)
        needs_avatar = _verify_legacy_association(db, state, character_id, selected, copy_avatar=False, namespace=namespace)
        return True, bool(needs_avatar)


def checked_legacy_rename_proof(db_path, character_id, account_id, current_name, *, namespace=None):
    """Validate the legacy binding and return any confirmed rename proof."""
    try:
        with closing(_open_existing(db_path)) as db:
            db.execute('BEGIN')
            state = _selection(db)
            if (not state or _legacy_character_id(db, state) != character_id or
                    not _durable_legacy_binding(db, state, character_id, namespace=namespace)):
                raise CharacterProfileError('legacy_profile_unreadable')
            row = db.execute('SELECT payload FROM tracker_characters WHERE id=?', (character_id,)).fetchone()
            if not row:
                raise CharacterProfileError('legacy_profile_unreadable')
            saved = _decode(row[0])
            if saved.get('account_id') != account_id or saved.get('name') != current_name:
                raise CharacterProfileError('legacy_profile_unreadable')
            proof = _legacy_rename_proof(db, state, character_id, saved, namespace=namespace)
            _verify_legacy_association(db, state, character_id, saved, copy_avatar=False, namespace=namespace)
            if not proof:
                return None
            return {'legacy_name': proof['legacy_name'], 'previous_names': tuple(proof['previous_names'])}
    except CharacterProfileError:
        raise
    except (OSError, sqlite3.Error, ValueError, TypeError, AttributeError) as exc:
        raise CharacterProfileError('legacy_profile_unreadable') from exc


def verified_legacy_rename_reference(db_path, character_id, account_id, current_name, *, namespace=None):
    """Return the original old name only while every local binding agrees."""
    try:
        proof = checked_legacy_rename_proof(db_path, character_id, account_id, current_name, namespace=namespace)
        return proof['legacy_name'] or None if proof else None
    except CharacterProfileError:
        return None


def get_character(db_path, character_id):
    """Read one explicitly registered character without changing the database."""
    try:
        parsed = uuid.UUID(character_id)
        if parsed.version != 4 or str(parsed) != character_id:
            raise ValueError
    except (ValueError, TypeError, AttributeError) as exc:
        raise CharacterProfileError('invalid_character') from exc
    with closing(_open_existing(db_path)) as db:
        if not _table_exists(db, 'tracker_characters'):
            raise CharacterProfileError('unknown_character')
        row = db.execute('SELECT payload FROM tracker_characters WHERE id=?', (character_id,)).fetchone()
        if not row:
            raise CharacterProfileError('unknown_character')
        return {'id': character_id, **_decode(row[0])}


def avatar_for(db, character_id):
    """Read only this character's encrypted capture, if it exists."""
    if not _table_exists(db, 'tracker_character_avatars'):
        return ''
    row = db.execute('SELECT avatar FROM tracker_character_avatars WHERE character_id=?',
                     (character_id,)).fetchone()
    if not row:
        return ''
    try:
        raw = _decrypt(row[0])
        return raw.decode('ascii') if isinstance(raw, bytes) else str(raw)
    except Exception as exc:
        raise CharacterProfileError('profile_unreadable') from exc


def save_captured_avatar(db, character_id, profile):
    """Save a verified OCR capture only to its explicitly selected character.

    The caller must own an active write transaction. Matching the selected ID,
    name and level inside that transaction prevents a stale capture token from
    assigning an image after a character change. The legacy profile is never
    changed by this function.
    """
    if not db.in_transaction:
        raise CharacterProfileError('write_transaction_required')
    if not isinstance(profile, dict):
        raise CharacterProfileError('captured_character_mismatch')
    state = _selection(db)
    if not state or state[0] != character_id:
        raise CharacterProfileError('character_selection_changed')
    row = db.execute('SELECT payload FROM tracker_characters WHERE id=?', (character_id,)).fetchone()
    if not row:
        raise CharacterProfileError('character_selection_changed')
    selected = _decode(row[0])
    name, level, avatar = profile.get('name'), profile.get('level'), profile.get('avatar')
    if (selected.get('avatar_name_ambiguous') or not isinstance(name, str) or not isinstance(selected.get('name'), str) or
            unicodedata.normalize('NFC', name) != unicodedata.normalize('NFC', selected['name']) or
            type(level) is not int or level != selected.get('level')):
        raise CharacterProfileError('captured_character_mismatch')
    if not isinstance(avatar, str) or not avatar or len(avatar) > 2 * 1024 * 1024:
        raise CharacterProfileError('invalid_avatar')
    try:
        image = base64.b64decode(avatar, validate=True)
        if not image.startswith(b'\xff\xd8\xff'):
            raise ValueError('Invalid image')
    except (binascii.Error, ValueError) as exc:
        raise CharacterProfileError('invalid_avatar') from exc
    db.execute('CREATE TABLE IF NOT EXISTS tracker_character_avatars '
               '(character_id TEXT PRIMARY KEY, avatar BLOB NOT NULL)')
    db.execute('INSERT INTO tracker_character_avatars(character_id,avatar) VALUES(?,?) '
               'ON CONFLICT(character_id) DO UPDATE SET avatar=excluded.avatar',
               (character_id, _encrypt(avatar)))
