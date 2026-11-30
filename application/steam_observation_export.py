"""Bounded extraction of Steam observations for the future directory sync.

The history does not identify which character produced an old observation;
callers decide whether historic outcomes may be sent. This module does not
start a worker, write user data, or perform network requests.
"""
import json
import hashlib
import logging
import re
import time
from datetime import datetime

from cryptography.fernet import InvalidToken

_OUTCOMES = frozenset(('victory', 'defeat', 'draw', 'no_result', 'opponent_left',
                       'abandon', 'connection_error', 'game_closed'))
_CONFLICT_RETRY_SECONDS = 15 * 60


class ObservationConflict(Exception):
    """The server identified observations conflicting with immutable identities."""

    def __init__(self, event_ids):
        super().__init__('steam_observation_conflict')
        self.event_ids = event_ids


def _remove_purged_conflicts(history, state, origin):
    """Forget only events absent from both the active and archived history."""
    archived = history.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='history_archive_events'").fetchone()
    after = 0
    while True:
        ids = [row[0] for row in state.execute(
            'SELECT event_id FROM observation_conflict WHERE origin=? AND event_id>? ORDER BY event_id LIMIT 100',
            (origin, after))]
        if not ids:
            break
        marks = ','.join('?' for _ in ids)
        present = {row[0] for row in history.execute(
            "SELECT id FROM detection_history WHERE kind='steam_encounter' AND id IN (" + marks + ')', ids)}
        if archived:
            present.update(row[0] for row in history.execute(
                "SELECT original_id FROM history_archive_events WHERE kind='steam_encounter' AND original_id IN (" + marks + ')', ids))
        with state:
            state.executemany('DELETE FROM observation_conflict WHERE origin=? AND event_id=?',
                              [(origin, ident) for ident in ids if ident not in present])
        after = ids[-1]


def _consistent_provenance(db, ident, archived, decrypt):
    """Reject reused IDs whose active/archive copies disagree on ownership."""
    query = 'SELECT kind,metadata FROM detection_history WHERE id=?'
    params = [ident]
    if archived:
        query += ' UNION ALL SELECT kind,metadata FROM history_archive_events WHERE original_id=?'
        params.append(ident)
    provenance = None
    for kind, encrypted in db.execute(query, params):
        if kind != 'steam_encounter' or not encrypted:
            return False
        try:
            raw = decrypt(encrypted)
            metadata = json.loads(raw.decode('utf-8') if isinstance(raw, bytes) else raw)
        except (InvalidToken, ValueError, TypeError, AttributeError, UnicodeError):
            return False
        if not isinstance(metadata, dict):
            return False
        fields = []
        for key in ('_directory_character', '_directory_origin'):
            value = metadata.get(key)
            if key in metadata and not (value is False or isinstance(value, str)):
                return False
            fields.append((key in metadata, value))
        candidate = tuple(fields)
        if provenance is not None and provenance != candidate:
            return False
        provenance = candidate
    return provenance is not None


def page(db, after=0, limit=100, *, decrypt, include_outcomes=False, allow_metadata=None, allow_observation=None,
         require_consistent_provenance=False):
    """Read a page of active and archived observations without duplicating restores."""
    if not isinstance(after, int) or after < 0 or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise ValueError('invalid_page')
    archived = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='history_archive_events'").fetchone()
    owner_column = ',character_id' if allow_observation is not None else ''
    query = "SELECT id,recorded_at,mode,metadata" + owner_column + " FROM detection_history WHERE kind='steam_encounter' AND id>?"
    params = [after]
    if archived:
        query += (" UNION ALL SELECT a.original_id,a.recorded_at,a.mode,a.metadata" + (',a.character_id' if allow_observation is not None else '') + " FROM history_archive_events a "
                  "WHERE a.kind='steam_encounter' AND a.original_id>? "
                  "AND NOT EXISTS (SELECT 1 FROM detection_history d WHERE d.id=a.original_id) "
                  "AND a.archive_id=(SELECT MIN(b.archive_id) FROM history_archive_events b "
                  "WHERE b.original_id=a.original_id AND b.kind='steam_encounter')")
        params.append(after)
    rows = db.execute(query + ' ORDER BY 1 LIMIT ?', (*params, limit)).fetchall()
    observations = []
    decrypted_formats = set()
    invalid_formats = set()
    for row in rows:
        ident, recorded_at, mode, encrypted = row[:4]
        owner = row[4] if allow_observation is not None else None
        if not encrypted:
            continue
        encrypted_format = 'v2' if ((isinstance(encrypted, bytes) and encrypted.startswith(b'v2:')) or
                                    (isinstance(encrypted, str) and encrypted.startswith('v2:'))) else 'legacy'
        try:
            plaintext = decrypt(encrypted)
        except (InvalidToken, ValueError, TypeError, AttributeError, UnicodeError):
            invalid_formats.add(encrypted_format)
            continue
        decrypted_formats.add(encrypted_format)
        try:
            metadata = json.loads(plaintext.decode('utf-8'))
            if allow_metadata is not None and not allow_metadata(metadata):
                continue
            if allow_observation is not None:
                # A restored or multiply archived event must not acquire a
                # different owner depending on which copy happens to be read.
                if archived:
                    owners = {item[0] for item in db.execute(
                        'SELECT character_id FROM detection_history WHERE id=? '
                        'UNION SELECT character_id FROM history_archive_events WHERE original_id=?',
                        (ident, ident))}
                    if len(owners) != 1 or owner not in owners:
                        continue
                if require_consistent_provenance and not _consistent_provenance(db, ident, archived, decrypt):
                    continue
                if not allow_observation(metadata, owner, ident):
                    continue
            steam_id = str(metadata.get('id', ''))
            if (len(steam_id) != 17 or not steam_id.isascii() or not steam_id.isdigit()
                    or not '76561197960265729' <= steam_id <= '76561202255233023'):
                continue
            name = str(metadata.get('name') or steam_id).strip()[:128] or steam_id
            # Historical arena results were already associated by the live
            # duel tracker. Other modes are exported only if this tracker
            # explicitly recorded the result with the observed encounter.
            trusted = (mode == 'Arena' or (mode in ('Invasion', 'Defense') and
                       metadata.get('result_scope') == 'tracker_encounter_v1'))
            outcome = metadata.get('outcome') if include_outcomes and trusted else None
            if outcome not in _OUTCOMES or (outcome == 'draw' and mode != 'Arena'):
                outcome = None
            # This is the result of the tracker's combat, not an assertion
            # about any observed Steam participant's team or personal result.
            tracker_outcome = (metadata.get('tracker_outcome') if include_outcomes and
                               mode in ('Arena', 'Invasion', 'Defense') and
                               metadata.get('tracker_outcome_scope') == 'observed_during_fight_v1' else None)
            if tracker_outcome not in _OUTCOMES or (tracker_outcome == 'draw' and mode != 'Arena'):
                tracker_outcome = None
            match_at = metadata.get('match_date') if outcome or tracker_outcome else None
            match_at_utc = metadata.get('match_at_utc') if outcome or tracker_outcome else None
            try:
                if match_at_utc is not None:
                    match_at_utc = datetime.strptime(match_at_utc, '%Y-%m-%dT%H:%M:%SZ').strftime('%Y-%m-%dT%H:%M:%SZ')
            except (ValueError, TypeError):
                match_at_utc = None
            try:
                if match_at is not None:
                    match_at = datetime.strptime(match_at, '%Y-%m-%d %H:%M:%S').strftime('%Y-%m-%d %H:%M:%S')
            except (ValueError, TypeError):
                match_at = None
            observation = {'event_id': ident, 'steam_id': steam_id, 'name': name,
                           'mode': mode if mode in ('Arena', 'Invasion', 'Defense') else 'Unknown',
                           'outcome': outcome, 'observed_at': recorded_at, 'match_at': match_at,
                           'match_at_utc': match_at_utc}
            if tracker_outcome:
                observation['tracker_outcome'] = tracker_outcome
            country_code = metadata.get('country_code')
            if isinstance(country_code, str) and re.fullmatch(r'[A-Z]{2}', country_code.upper()):
                observation['country_code'] = country_code.upper()
            observations.append(observation)
        except (ValueError, TypeError, AttributeError, UnicodeError):
            continue
    if invalid_formats - decrypted_formats:
        # Do not silently treat a wrong key or an entirely unreadable page as
        # synchronized. It will be retried without acknowledging any records.
        raise RuntimeError('steam_observations_unreadable')
    return observations, (rows[-1][0] if rows else after), len(rows) == limit


def sync_page(history, state, origin_key, after, *, decrypt, send, allowed, include_outcomes=False, allow_metadata=None,
              allow_observation=None, require_consistent_provenance=False, now=None, cleanup_purged=None):
    """Send changed observations and only acknowledge an explicitly accepted batch."""
    if not allowed():
        return after, False
    observations, cursor, more = page(history, after, decrypt=decrypt, include_outcomes=include_outcomes,
                                      allow_metadata=allow_metadata, allow_observation=allow_observation,
                                      require_consistent_provenance=require_consistent_provenance)
    state.execute('CREATE TABLE IF NOT EXISTS observation_ack (origin TEXT NOT NULL, event_id INTEGER NOT NULL, digest TEXT NOT NULL, PRIMARY KEY(origin,event_id))')
    state.execute('CREATE TABLE IF NOT EXISTS observation_conflict (origin TEXT NOT NULL, event_id INTEGER NOT NULL, digest TEXT NOT NULL, retry_at REAL NOT NULL, PRIMARY KEY(origin,event_id))')
    if (after == 0 if cleanup_purged is None else cleanup_purged):
        _remove_purged_conflicts(history, state, origin_key)
    now = time.time() if now is None else now
    changed = []
    for observation in observations:
        encoded = json.dumps(observation, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        digest = hashlib.sha256(encoded).hexdigest()
        row = state.execute('SELECT digest FROM observation_ack WHERE origin=? AND event_id=?', (origin_key, observation['event_id'])).fetchone()
        conflict = state.execute('SELECT digest,retry_at FROM observation_conflict WHERE origin=? AND event_id=?', (origin_key, observation['event_id'])).fetchone()
        # A previous acknowledgement never clears a later conflict: even a
        # reversion to the old digest needs a fresh server acceptance.
        if (conflict or row is None or row[0] != digest) and not (conflict and conflict[0] == digest and now < conflict[1] <= now + _CONFLICT_RETRY_SECONDS):
            changed.append((observation, digest))
    while changed:
        if not allowed():
            return after, False
        expected = {observation['event_id'] for observation, _ in changed}
        try:
            response = send([observation for observation, _ in changed])
        except ObservationConflict as error:
            ids = error.event_ids
            if (not isinstance(ids, list) or not ids or len(ids) > len(changed) or
                    any(type(ident) is not int or ident <= 0 for ident in ids) or
                    len(set(ids)) != len(ids) or not set(ids) <= expected):
                raise ValueError('invalid_observation_conflict') from error
            failed = set(ids)
            with state:
                state.executemany('INSERT OR REPLACE INTO observation_conflict(origin,event_id,digest,retry_at) VALUES(?,?,?,?)',
                                  [(origin_key, observation['event_id'], digest, now + _CONFLICT_RETRY_SECONDS)
                                   for observation, digest in changed if observation['event_id'] in failed])
            logging.getLogger(__name__).warning('Steam observation synchronization: %d conflicting encounter(s) awaiting retry', len(failed))
            changed = [(observation, digest) for observation, digest in changed if observation['event_id'] not in failed]
            continue
        accepted = response.get('accepted') if isinstance(response, dict) else None
        if not isinstance(accepted, list) or any(type(ident) is not int for ident in accepted) or set(accepted) != expected or len(accepted) != len(expected):
            raise ValueError('invalid_acknowledgement')
        # Older APIs can silently ignore an unknown field while accepting the
        # event. Keep enriched records pending until the server explicitly
        # confirms it understands their tracker-specific result and country. A later full
        # scan retries them without blocking unrelated observations.
        supports_tracker_outcome = response.get('tracker_outcome_supported') is True
        supports_country = response.get('country_supported') is True
        acknowledged = [(observation, digest) for observation, digest in changed
                        if ('tracker_outcome' not in observation or supports_tracker_outcome)
                        and ('country_code' not in observation or supports_country)]
        with state:
            state.executemany('INSERT OR REPLACE INTO observation_ack(origin,event_id,digest) VALUES(?,?,?)',
                              [(origin_key, observation['event_id'], digest) for observation, digest in acknowledged])
            state.executemany('DELETE FROM observation_conflict WHERE origin=? AND event_id=?',
                              [(origin_key, observation['event_id']) for observation, _ in acknowledged])
        changed = []
    return cursor, more
