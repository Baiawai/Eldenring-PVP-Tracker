"""Private categories and favourites for locally observed players."""
import sqlite3
import re
import threading
import unicodedata
import uuid
from contextlib import closing

from application.init import database_setting
from application.secur import decrypt_value, encrypt_value

DEFAULTS = ('steam_friend', 'tracker_user')
AUTOMATIC = frozenset(('steam_friend', 'tracker_user'))
DEFAULT_COLOURS = {'steam_friend':'#3b8db7', 'friend':'#69c37b', 'rival':'#dc6a6a', 'tracker_user':'#c9a96b'}
FORMER_DEFAULTS = {'friend': ('Ami', '#69c37b'), 'rival': ('Rival', '#dc6a6a'), 'partner': ('Partenaire', '#d4af37')}
CUSTOM_COLOUR = '#c9a96b'
_revision = 0
_revision_lock = threading.Lock()


def revision():
    with _revision_lock:
        return _revision


def _changed():
    global _revision
    with _revision_lock:
        _revision += 1


def _connect():
    con = sqlite3.connect(database_setting, timeout=10)
    con.execute('PRAGMA foreign_keys=ON')
    con.execute('BEGIN IMMEDIATE')
    existed = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='player_preferences'").fetchone() is not None
    con.execute('CREATE TABLE IF NOT EXISTS player_categories (id TEXT PRIMARY KEY, name BLOB NOT NULL)')
    con.execute('CREATE TABLE IF NOT EXISTS player_hidden_categories (id TEXT PRIMARY KEY)')
    con.execute('CREATE TABLE IF NOT EXISTS player_category_colours (category_id TEXT PRIMARY KEY, colour TEXT NOT NULL)')
    con.execute('CREATE TABLE IF NOT EXISTS player_preferences (id INTEGER PRIMARY KEY, identity BLOB NOT NULL, category TEXT, favourite INTEGER NOT NULL DEFAULT 0, character_id TEXT, legacy_candidate INTEGER NOT NULL DEFAULT 0)')
    if 'character_id' not in {row[1] for row in con.execute('PRAGMA table_info(player_preferences)')}:
        try:
            con.execute('ALTER TABLE player_preferences ADD COLUMN character_id TEXT')
        except sqlite3.OperationalError as error:
            if 'duplicate column' not in str(error).lower():
                raise
    if 'legacy_candidate' not in {row[1] for row in con.execute('PRAGMA table_info(player_preferences)')}:
        con.execute('ALTER TABLE player_preferences ADD COLUMN legacy_candidate INTEGER NOT NULL DEFAULT 0')
        if existed:
            con.execute('UPDATE player_preferences SET legacy_candidate=1 WHERE character_id IS NULL')
    con.execute('''CREATE TABLE IF NOT EXISTS player_preference_categories (
        preference_id INTEGER NOT NULL REFERENCES player_preferences(id) ON DELETE CASCADE,
        category TEXT NOT NULL, PRIMARY KEY(preference_id,category))''')
    if con.execute('SELECT 1 FROM player_preferences WHERE legacy_candidate=1 LIMIT 1').fetchone():
        try:
            from application.character_data_scope import legacy_character
            legacy = legacy_character()
        except ValueError:
            legacy = None
        if legacy is not None:
            # A user may have edited a new preference while the legacy owner
            # was temporarily unavailable. Never overwrite that newer choice
            # or create two conflicting rows for one identity: retain the old
            # row in the unattributed view until the conflict can be resolved.
            keys = set()
            for (encrypted,) in con.execute('SELECT identity FROM player_preferences WHERE character_id=?', (legacy,)):
                try:
                    keys.add(decrypt_value(encrypted).decode('utf-8'))
                except Exception:
                    # A corrupted existing preference makes its identity
                    # unknown, so migrating could overwrite an unseen match.
                    keys = None
                    break
            if keys is not None:
                candidates = con.execute('SELECT id,identity FROM player_preferences '
                                         'WHERE legacy_candidate=1 AND character_id IS NULL').fetchall()
                for pref_id, encrypted in candidates:
                    try:
                        key = decrypt_value(encrypted).decode('utf-8')
                    except Exception:
                        continue
                    if key in keys:
                        continue
                    con.execute('UPDATE player_preferences SET character_id=?,legacy_candidate=0 WHERE id=?', (legacy, pref_id))
                    keys.add(key)
    con.commit()
    return con


def identity(source, value):
    if not isinstance(value, str) or not isinstance(source, str):
        raise ValueError('invalid_player')
    value = unicodedata.normalize('NFKC', value).strip()
    if source == 'steam':
        if len(value) != 17 or not value.isascii() or not value.isdigit():
            raise ValueError('invalid_player')
    elif source == 'game':
        if not value or len(value) > 128 or not any(c.isalnum() for c in value):
            raise ValueError('invalid_player')
        value = value.casefold()
    else:
        raise ValueError('invalid_player')
    return source + ':' + value


def player_identity(player):
    steam = player.get('steam')
    return identity('steam', str(steam['id'])) if steam else identity('game', player['name'])


def _categories(con):
    # Retired default categories remain available only while an existing
    # preference still uses them. Check both old single-category rows and
    # multi-category assignments, including other/unattributed characters.
    used = {row[0] for row in con.execute("""SELECT category FROM player_preferences
        WHERE category IN ('friend','rival','partner') UNION SELECT category
        FROM player_preference_categories WHERE category IN ('friend','rival','partner')""")}
    legacy = [{'id':key, 'name':name, 'builtin':False, 'former_default':True, 'color':color}
              for key, (name, color) in FORMER_DEFAULTS.items() if key in used]
    return [{'id': key, 'builtin': True, 'automatic':key in AUTOMATIC, 'color': DEFAULT_COLOURS[key]} for key in DEFAULTS] + legacy + [
        {'id': row[0], 'name': decrypt_value(row[1]).decode('utf-8'), 'builtin': False,
         'color': row[2] or CUSTOM_COLOUR}
        for row in con.execute('SELECT c.id,c.name,col.colour FROM player_categories c LEFT JOIN player_category_colours col ON col.category_id=c.id ORDER BY c.rowid')]


def categories():
    with closing(_connect()) as con:
        return _categories(con)


def create_category(name, color=CUSTOM_COLOUR):
    if not isinstance(name, str):
        raise ValueError('invalid_category')
    name = unicodedata.normalize('NFKC', name).strip()
    if not name or len(name) > 50 or any(unicodedata.category(c).startswith('C') for c in name):
        raise ValueError('invalid_category')
    if not isinstance(color, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', color):
        raise ValueError('invalid_color')
    with closing(_connect()) as con, con:
        con.execute('BEGIN IMMEDIATE')
        existing = _categories(con)
        if len(existing) >= 104 or any(not c['builtin'] and c['name'].casefold() == name.casefold() for c in existing):
            raise ValueError('invalid_category')
        category = {'id': uuid.uuid4().hex, 'name': name, 'builtin': False, 'color':color.lower()}
        con.execute('INSERT INTO player_categories(id,name) VALUES(?,?)', (category['id'], encrypt_value(name)))
        con.execute('INSERT INTO player_category_colours(category_id,colour) VALUES(?,?)', (category['id'], category['color']))
        con.commit()
        _changed()
        return category


def delete_category(category_id, character_id=None):
    """Remove the category and its assignments, keeping independent favourites."""
    if category_id in DEFAULTS:
        raise ValueError('default_category')
    with closing(_connect()) as con:
        con.execute('BEGIN IMMEDIATE')
        if category_id not in {category['id'] for category in _categories(con)}:
            return False
        # Category definitions are shared, but removing one must never erase
        # another character's (or an unattributed historical) assignments.
        used_elsewhere = con.execute('''SELECT 1 FROM player_preferences p
            LEFT JOIN player_preference_categories c ON c.preference_id=p.id
            WHERE p.character_id IS NOT ? AND (p.category=? OR c.category=?) LIMIT 1''',
            (character_id, category_id, category_id)).fetchone()
        if used_elsewhere:
            raise ValueError('category_used_by_other_character')
        con.execute('DELETE FROM player_preference_categories WHERE category=?', (category_id,))
        con.execute('''UPDATE player_preferences SET category=(
            SELECT category FROM player_preference_categories WHERE preference_id=player_preferences.id ORDER BY rowid LIMIT 1)
            WHERE category=?''', (category_id,))
        con.execute('''DELETE FROM player_preferences WHERE category IS NULL AND favourite=0 AND NOT EXISTS
            (SELECT 1 FROM player_preference_categories WHERE preference_id=player_preferences.id)''')
        con.execute('DELETE FROM player_categories WHERE id=?', (category_id,))
        con.execute('DELETE FROM player_category_colours WHERE category_id=?', (category_id,))
        con.commit()
        _changed()
        return True


def read_preferences(character_id=None):
    with closing(_connect()) as con:
        # Read the assignments and preference rows from the same snapshot.
        con.execute('BEGIN')
        by_id = {}
        for pref_id, category in con.execute('SELECT preference_id,category FROM player_preference_categories ORDER BY rowid'):
            by_id.setdefault(pref_id, []).append(category)
        result = {}
        for pref_id, key, category, favourite in con.execute('SELECT id,identity,category,favourite FROM player_preferences WHERE character_id IS ?', (character_id,)):
            values = by_id.get(pref_id, [category] if category else [])
            result[decrypt_value(key).decode('utf-8')] = {'category':values[0] if values else None,
                'categories':values, 'favourite':bool(favourite)}
        return result


def category_counts(character_id=None):
    """Count assigned identities, including those absent from active history."""
    counts = {}
    for preference in read_preferences(character_id).values():
        for category in preference['categories']:
            counts[category] = counts.get(category, 0) + 1
    return counts


def set_preference(source, value, category, favourite, *, legacy=False, character_id=None):
    key = identity(source, value)
    if legacy:
        if category is not None and not isinstance(category, str):
            raise ValueError('invalid_category')
        values = [category] if category else []
    elif not isinstance(category, list) or len(category) > 103 or any(not isinstance(c, str) or not c for c in category):
        raise ValueError('invalid_category')
    else:
        values = list(dict.fromkeys(category))
    if not isinstance(favourite, bool):
        raise ValueError('invalid_favourite')
    with closing(_connect()) as con:
        con.execute('BEGIN IMMEDIATE')
        if set(values) - {c['id'] for c in _categories(con) if not c.get('automatic')}:
            raise ValueError('invalid_category')
        existing = next(((rowid, primary, bool(old_favourite)) for rowid, encrypted, primary, old_favourite in con.execute('SELECT id,identity,category,favourite FROM player_preferences WHERE character_id IS ?', (character_id,))
                         if decrypt_value(encrypted).decode('utf-8') == key), None)
        previous = ([row[0] for row in con.execute('SELECT category FROM player_preference_categories WHERE preference_id=? ORDER BY rowid', (existing[0],))] if existing else [])
        if existing and not previous and existing[1]:
            previous = [existing[1]]
        previous_favourite = existing[2] if existing else False
        if legacy and existing and values == ([existing[1]] if existing[1] else []):
            # An older client toggling a favourite must not erase extra tags.
            values = previous
        if existing is None:
            if values or favourite:
                cursor = con.execute('INSERT INTO player_preferences(identity,category,favourite,character_id) VALUES(?,?,?,?)',
                                     (encrypt_value(key), values[0] if values else None, int(favourite), character_id))
                existing = (cursor.lastrowid, None)
        elif not values and not favourite:
            con.execute('DELETE FROM player_preferences WHERE id=?', (existing[0],))
            existing = None
        else:
            con.execute('UPDATE player_preferences SET category=?,favourite=? WHERE id=?', (values[0] if values else None, int(favourite), existing[0]))
        if existing is not None:
            con.execute('DELETE FROM player_preference_categories WHERE preference_id=?', (existing[0],))
            con.executemany('INSERT INTO player_preference_categories(preference_id,category) VALUES(?,?)',
                            [(existing[0], item) for item in values])
        con.commit()
        _changed()
        return {'categories':values, 'favourite':favourite,
                'previous_categories':previous, 'category_changed':set(previous) != set(values),
                'favourite_changed':previous_favourite != favourite}


def automatic_categories(player):
    """Derive automatic categories only for a confirmed Steam identity."""
    if not player.get('steam'):
        return []
    result = []
    if player.get('steam_friend') is True:
        result.append('steam_friend')
    if player.get('tracker_member') is True:
        result.append('tracker_user')
    return result


def annotate(players, character_id=None):
    preferences = read_preferences(character_id)
    result = []
    for player in players:
        try:
            preference = preferences.get(player_identity(player), {})
        except (KeyError, TypeError, ValueError):
            preference = {}
        automatic = automatic_categories(player)
        result.append({**player, 'category': preference.get('category'), 'categories':automatic + preference.get('categories', []),
                       'favourite': bool(preference.get('favourite'))})
    return result
