"""Recognize and store observed cooperator and hunter notifications."""
import hashlib
import hmac
import re
import sqlite3
import sys
import time
import unicodedata
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from application.init import database_capture
from application.secur import decrypt_value, encrypt_value, encryption_key


def _connect():
    con = sqlite3.connect(database_capture, timeout=10, uri=True)
    con.execute('BEGIN IMMEDIATE')
    existed = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='player_sightings'").fetchone() is not None
    con.execute('''CREATE TABLE IF NOT EXISTS player_sightings (
        id INTEGER PRIMARY KEY, name BLOB NOT NULL, name_key TEXT NOT NULL,
        role TEXT NOT NULL, relation TEXT NOT NULL, mode TEXT NOT NULL,
        event TEXT NOT NULL, observed_at TEXT NOT NULL, character_id TEXT,
        legacy_candidate INTEGER NOT NULL DEFAULT 0
    )''')
    if 'character_id' not in {row[1] for row in con.execute('PRAGMA table_info(player_sightings)')}:
        try:
            con.execute('ALTER TABLE player_sightings ADD COLUMN character_id TEXT')
        except sqlite3.OperationalError as error:
            if 'duplicate column' not in str(error).lower():
                raise
    if 'legacy_candidate' not in {row[1] for row in con.execute('PRAGMA table_info(player_sightings)')}:
        con.execute('ALTER TABLE player_sightings ADD COLUMN legacy_candidate INTEGER NOT NULL DEFAULT 0')
        if existed:
            # Freeze exactly the rows present before this schema upgrade.
            con.execute('UPDATE player_sightings SET legacy_candidate=1 WHERE character_id IS NULL')
    if con.execute('SELECT 1 FROM player_sightings WHERE legacy_candidate=1 LIMIT 1').fetchone():
        try:
            from application.character_data_scope import legacy_character
            legacy = legacy_character()
        except ValueError:
            legacy = None
        if legacy is not None:
            con.execute('UPDATE player_sightings SET character_id=?,legacy_candidate=0 '
                        'WHERE legacy_candidate=1 AND character_id IS NULL', (legacy,))
    con.execute('CREATE INDEX IF NOT EXISTS player_sightings_lookup ON player_sightings (name_key, role, relation, mode, observed_at)')
    con.execute('CREATE INDEX IF NOT EXISTS player_sightings_event_lookup ON player_sightings (name_key, role, event, observed_at DESC)')
    con.commit()
    return con


def parse_sightings(text, mode, mode_detected, in_combat=True):
    """Only use phrases observed in actual game OCR; preserve uncertain context."""
    text = unicodedata.normalize('NFKC', text or '')
    context = mode if mode_detected and in_combat and mode in ('Arena', 'Invasion', 'Defense') else 'Unknown'
    result = []
    ally = re.search(r'\bdoigt\s+crochu\s+alli[ée]\s+([^\r\n]{1,64}?)\s+invoqu[ée]\b', text, re.IGNORECASE)
    if ally and context != 'Arena':
        name = ' '.join(ally.group(1).split()).strip(' .!…')
        if name and any(char.isalnum() for char in name):
            if context == 'Invasion':
                result.append({'name': name, 'role': 'cooperator', 'relation': 'opponent',
                               'mode': 'Invasion', 'event': 'joined'})
            else:
                result.append({'name': name, 'role': 'ally', 'relation': 'ally',
                               'mode': 'Defense', 'event': 'joined'})
    departure = re.search(r'\bdoigt\s+crochu(?:\s+alli[ée])?\s+([^\r\n]{1,64}?)\s+(est\s+retourn[ée]|a\s+[ée]t[ée]\s+renvoy[ée])\s+dans\s+son\s+monde\b', text, re.IGNORECASE)
    if departure and context != 'Arena':
        name = ' '.join(departure.group(1).split()).strip(' .!…')
        if name and any(char.isalnum() for char in name):
            hostile = context == 'Invasion'
            result.append({'name': name, 'role': 'cooperator' if hostile else 'ally',
                           'relation': 'opponent' if hostile else 'ally',
                           'mode': 'Invasion' if hostile else 'Defense',
                           'event': 'dismissed' if re.search(r'renvoy[ée]', departure.group(2), re.IGNORECASE) else 'left'})
    hunter = re.search(r'\binvocation\s+du\s+chasseur\s+([^\r\n]{1,64})', text, re.IGNORECASE)
    if hunter:
        name = ' '.join(hunter.group(1).split()).strip(' .!…')
        if name and any(char.isalnum() for char in name):
            relation = 'opponent' if context == 'Invasion' else 'ally' if context == 'Defense' else 'unknown'
            result.append({'name': name, 'role': 'hunter', 'relation': relation,
                           'mode': context, 'event': 'summoning'})
    completed_hunter = re.search(
        r"\bson\s+objectif\s+accompli\s*,?\s*le\s+chasseur\s+([^\r\n]{1,64}?)\s+"
        r"s['’]en\s+est\s+retourn[ée]\s+dans\s+son\s+monde\b", text, re.IGNORECASE)
    hunter_event = re.search(r'\bchasseur\s+([^\r\n]{1,64}?)\s+(est\s+mort|est\s+retourn[ée]\s+dans\s+son\s+monde|a\s+[ée]t[ée]\s+renvoy[ée]\s+dans\s+son\s+monde|invoqu[ée]|a\s+rejoint\s+votre\s+monde)\b', text, re.IGNORECASE)
    if hunter_event and not (completed_hunter and hunter_event.start() < completed_hunter.end()
                             and completed_hunter.start() < hunter_event.end()):
        name = ' '.join(hunter_event.group(1).split()).strip(' .!…')
        if name and any(char.isalnum() for char in name):
            action = hunter_event.group(2).casefold()
            event = 'died' if 'mort' in action else 'dismissed' if 'renvoy' in action else 'left' if 'retourn' in action else 'joined'
            relation = 'opponent' if context == 'Invasion' else 'ally' if context == 'Defense' else 'unknown'
            result.append({'name': name, 'role': 'hunter', 'relation': relation, 'mode': context, 'event': event})
    if completed_hunter:
        name = ' '.join(completed_hunter.group(1).split()).strip(' .!…')
        if name and any(char.isalnum() for char in name):
            relation = 'opponent' if context == 'Invasion' else 'ally' if context == 'Defense' else 'unknown'
            result.append({'name': name, 'role': 'hunter', 'relation': relation,
                           'mode': context, 'event': 'completed'})
    if context in ('Invasion', 'Defense', 'Unknown'):
        # A death identifies a participant, not who dealt the final blow.
        cooperator_death = re.search(r'\bdoigt\s+crochu(?:\s+alli[ée])?\s+([^\r\n]{1,64}?)\s+est\s+mort\b', text, re.IGNORECASE)
        if cooperator_death:
            name = ' '.join(cooperator_death.group(1).split()).strip(' .!…')
            # The same game text describes a friendly cooperator during a
            # defense and the host's cooperator while invading. Outside a
            # combat, a previously identified Defense still tracks the ally
            # summoned before an invasion; otherwise the side is uncertain.
            death_context = context
            if death_context == 'Unknown' and mode_detected and mode == 'Defense':
                death_context = 'Defense'
            if name and any(char.isalnum() for char in name) and death_context in ('Invasion', 'Defense'):
                friendly = death_context == 'Defense'
                result.append({'name': name, 'role': 'ally' if friendly else 'cooperator',
                               'relation': 'ally' if friendly else 'opponent',
                               'mode': death_context, 'event': 'died'})
        invader = re.search(
            r'\b(?:doigt\s+sanglant|(?:doigt\s+)?r[ée]fractaire)\s+([^\r\n]{1,64}?)\s+'
            r'(est\s+mort|a\s+p[ée]ri|a\s+envahi\s+votre\s+monde)\b', text, re.IGNORECASE)
        arrival = re.search(
            r'\binvasion\s+par\s+(?:le\s+)?(?:doigt\s+sanglant|r[ée]fractaire)\s+([^\r\n]{1,64})',
            text, re.IGNORECASE)
        if invader or (arrival and context != 'Unknown'):
            match = invader or arrival
            name = ' '.join(match.group(1).split()).strip(' .!…')
            if name and any(char.isalnum() for char in name):
                action = invader.group(2).casefold() if invader else ''
                event = 'died' if action.startswith(('est', 'a péri', 'a peri')) else 'invaded'
                if context != 'Unknown' or event == 'died':
                    relation = 'coinvader' if context == 'Invasion' else 'opponent' if context == 'Defense' else 'unknown'
                    result.append({'name': name, 'role': 'invader', 'relation': relation,
                                   'mode': context, 'event': event})
    return result


def record_sighting(sighting, observed_at=None):
    """Coalesce repeated frames without merging separate arrivals."""
    # Selection takes this guard before monitor locks. Never wait for it here:
    # on contention an observation is retained in the unattributed view.
    online = sys.modules.get('application.online_leaderboard')
    guard = getattr(online, '_CHARACTER_SELECTION_LOCK', None)
    guarded = bool(guard and guard.acquire(blocking=False))
    try:
        return _record_sighting(sighting, observed_at, guarded)
    finally:
        if guarded:
            guard.release()


def _record_sighting(sighting, observed_at, guarded):
    if sighting['role'] == 'ally' and (sighting['relation'] != 'ally' or sighting['mode'] != 'Defense'):
        raise ValueError('An invoked ally must belong to Defense')
    observed = datetime.fromisoformat(observed_at) if observed_at else datetime.now()
    timestamp = observed.strftime('%Y-%m-%d %H:%M:%S')
    name = unicodedata.normalize('NFKC', sighting['name']).strip()
    key = hmac.new(encryption_key(), name.casefold().encode('utf-8'), hashlib.sha256).hexdigest()
    with closing(_connect()) as con:
        attached = False
        try:
            if not guarded:
                raise ImportError('selection guard unavailable')
            from application.init import database_user
            uri = Path(database_user).resolve().as_uri() + '?mode=ro'
            con.execute('ATTACH DATABASE ? AS sighting_owner', (uri,))
            attached = True
        except (ImportError, AttributeError, sqlite3.Error, OSError):
            # Preserve the observation as unattributed when ownership cannot
            # be verified; never guess from a name or from historical scores.
            pass
        con.execute('BEGIN IMMEDIATE')
        owner = None
        if attached:
            try:
                from application.character_data_scope import current_character_on_connection
                owner = current_character_on_connection(con, 'sighting_owner')
            except ValueError:
                pass
        previous = con.execute('''SELECT id, observed_at, relation, mode FROM player_sightings
            WHERE name_key=? AND role=? AND event=? AND observed_at<=? AND character_id IS ?
            ORDER BY observed_at DESC, id DESC LIMIT 1''',
            (key, sighting['role'], sighting['event'], timestamp, owner)).fetchone()
        new_defense_cycle = False
        if (previous and sighting['role'] == 'invader' and sighting['relation'] == 'opponent'
                and sighting['mode'] == 'Defense' and sighting['event'] in ('invaded', 'died')):
            # A separately confirmed opposite event is evidence of a new
            # arrival/death cycle, not another frame of the prior notification.
            intervening = 'invaded' if sighting['event'] == 'died' else 'died'
            new_defense_cycle = bool(con.execute('''SELECT 1 FROM player_sightings
                WHERE name_key=? AND role='invader' AND relation='opponent' AND mode='Defense'
                AND event=? AND id>? AND observed_at<=? AND character_id IS ? LIMIT 1''',
                (key, intervening, previous[0], timestamp, owner)).fetchone())
        if previous and not new_defense_cycle and 0 <= (observed - datetime.fromisoformat(previous[1])).total_seconds() < 45:
            if previous[2] == 'unknown' and sighting['relation'] != 'unknown':
                con.execute('UPDATE player_sightings SET relation=?, mode=? WHERE id=?',
                            (sighting['relation'], sighting['mode'], previous[0]))
                con.commit()
                return True
            if previous[2] == sighting['relation']:
                if previous[3] == 'Unknown' and sighting['mode'] != 'Unknown':
                    con.execute('UPDATE player_sightings SET mode=? WHERE id=?', (sighting['mode'], previous[0]))
                    con.commit()
                    return True
                con.commit()
                return False
        con.execute('''INSERT INTO player_sightings
            (name, name_key, role, relation, mode, event, observed_at, character_id) VALUES (?,?,?,?,?,?,?,?)''',
            (encrypt_value(name), key, sighting['role'], sighting['relation'], sighting['mode'], sighting['event'], timestamp, owner))
        con.commit()
    return True


def _resolve_hunter_episodes(sightings):
    """Fill missing hunter context only within one observed arrival/departure.

    This is a read-time interpretation: the original observations are never
    rewritten, and names from the game's OCR are not linked to Steam IDs.
    """
    by_name = {}
    for index, item in enumerate(sightings):
        if item['role'] != 'hunter':
            continue
        try:
            observed = datetime.fromisoformat(item['date'])
        except (ValueError, TypeError):
            continue
        name = unicodedata.normalize('NFKC', item['name']).strip().casefold()
        by_name.setdefault(name, []).append((observed, index))

    def resolve(episode):
        if not episode or not any(sightings[i]['event'] in ('summoning', 'joined') for _, i in episode):
            return
        modes = set()
        for _, i in episode:
            item = sightings[i]
            if item['mode'] in ('Invasion', 'Defense'):
                modes.add(item['mode'])
            elif item['mode'] != 'Unknown':
                return
            if item['relation'] in ('ally', 'opponent'):
                modes.add('Defense' if item['relation'] == 'ally' else 'Invasion')
            elif item['relation'] != 'unknown':
                return
        if len(modes) != 1:
            return
        mode = modes.pop()
        relation = 'ally' if mode == 'Defense' else 'opponent'
        for _, i in episode:
            if sightings[i]['mode'] == 'Unknown' or sightings[i]['relation'] == 'unknown':
                sightings[i] = {**sightings[i], 'mode': mode, 'relation': relation}

    for events in by_name.values():
        events.sort()
        episode, starts, closed = [], set(), False
        for observed, index in events:
            event = sightings[index]['event']
            starts_new = (not episode or closed or observed - episode[0][0] > timedelta(minutes=30)
                          or event in ('summoning', 'joined') and
                          (event in starts or event == 'summoning' and 'joined' in starts))
            if starts_new:
                resolve(episode)
                episode, starts, closed = [], set(), False
            episode.append((observed, index))
            if event in ('summoning', 'joined'):
                starts.add(event)
            elif event in ('left', 'dismissed', 'died', 'completed'):
                closed = True
        resolve(episode)
    return sightings


_ALL_CHARACTERS = object()


def read_sightings(character_id=_ALL_CHARACTERS):
    with closing(_connect()) as con:
        query = 'SELECT name, role, relation, mode, event, observed_at FROM player_sightings'
        params = ()
        if character_id is not _ALL_CHARACTERS:
            query += ' WHERE character_id IS ?'
            params = (character_id,)
        rows = con.execute(query + ' ORDER BY id', params).fetchall()
    sightings = [{'name': decrypt_value(row[0]).decode('utf-8'), 'role': row[1], 'relation': row[2],
                  'mode': row[3], 'event': row[4], 'date': row[5]} for row in rows]
    return _resolve_hunter_episodes(sightings)


class SightingTracker:
    """Confirm a name using both OCR readings or two successive frames."""
    def __init__(self):
        self.pending = {}

    def observe(self, primary, alternate, mode, mode_detected, now=None, in_combat=True):
        now = time.monotonic() if now is None else now
        self.pending = {key: seen for key, seen in self.pending.items() if now - seen <= 15}
        first = parse_sightings(primary, mode, mode_detected, in_combat)
        second = parse_sightings(alternate, mode, mode_detected, in_combat)
        key_for = lambda item: (item['name'].casefold(), item['role'], item['relation'], item['mode'], item['event'])
        primary_keys = {key_for(item) for item in first}
        secondary_keys = {key_for(item) for item in second}
        roles_in_second = {item['role'] for item in second}
        candidates = second + [item for item in first if item['role'] not in roles_in_second]
        confirmed = []
        for candidate in candidates:
            key = key_for(candidate)
            if (key in primary_keys and key in secondary_keys) or key in self.pending:
                self.pending.pop(key, None)
                confirmed.append(candidate)
            else:
                self.pending[key] = now
        return confirmed
