"""Bounded extraction of Steam observations for the future directory sync.

The history does not identify which character produced an old observation;
callers decide whether historic outcomes may be sent. This module does not
start a worker, write user data, or perform network requests.
"""
import json
import hashlib
import logging
import os
import re
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError

from cryptography.fernet import InvalidToken
from application.pvp_event_rules import validate_wire_event
from application.steam_game_names import SCOPE as _GAME_NAMES_SCOPE, shareable_names as _validated_game_names

_OUTCOMES = frozenset(('victory', 'defeat', 'draw', 'no_result', 'opponent_left',
                       'abandon', 'connection_error', 'game_closed'))
_LIVE_DEFENSE_SCOPE = 'observed_during_defense_v1'
_CONFLICT_RETRY_SECONDS = 15 * 60


def _validated_participant_results(value):
    if not isinstance(value, list) or len(value) > 256:
        return None
    seen, results = set(), []
    for item in value:
        if (not isinstance(item, dict)
                or set(item) != {'event_id', 'role', 'outcome', 'basis', 'occurred_at'}
                or item.get('basis') != 'defense_death_inference_v1'
                or (item.get('role'), item.get('outcome')) not in
                    (('invader', 'defeat'), ('ally', 'victory'), ('hunter', 'victory'))):
            return None
        try:
            death_id = uuid.UUID(item['event_id'])
            stamp = datetime.strptime(item['occurred_at'], '%Y-%m-%dT%H:%M:%SZ')
        except (ValueError, TypeError, AttributeError):
            return None
        if (death_id.version != 4 or str(death_id) != item['event_id'] or item['event_id'] in seen
                or stamp.strftime('%Y-%m-%dT%H:%M:%SZ') != item['occurred_at']):
            return None
        seen.add(item['event_id'])
        results.append(dict(item))
    return results


def _validated_invasion_results(value):
    if not isinstance(value, list) or len(value) > 256:
        return None
    seen, results = set(), []
    for item in value:
        if (not isinstance(item, dict)
                or set(item) != {'event_id', 'role', 'outcome', 'basis', 'occurred_at'}
                or item.get('role') != 'cooperator' or item.get('outcome') != 'defeat'
                or item.get('basis') != 'invasion_cooperator_death_v1'):
            return None
        try:
            parsed = uuid.UUID(item['event_id'])
            stamp = datetime.strptime(item['occurred_at'], '%Y-%m-%dT%H:%M:%SZ')
        except (ValueError, TypeError, AttributeError):
            return None
        if (parsed.version != 4 or str(parsed) != item['event_id'] or item['event_id'] in seen
                or stamp.strftime('%Y-%m-%dT%H:%M:%SZ') != item['occurred_at']):
            return None
        seen.add(item['event_id'])
        results.append(dict(item))
    return results


def _validated_pvp_events(value):
    if not isinstance(value, list) or len(value) > 256:
        return None
    result, seen = [], set()
    for item in value:
        if not validate_wire_event(item) or item['event_id'] in seen:
            return None
        seen.add(item['event_id'])
        result.append(dict(item))
    return result


def _unscoped_host_death_witness(metadata, events):
    """Recover a lost event scope from one independently retained witness.

    A prior result update could remove only ``_session_host_scope`` while
    leaving the actual host, local event and both subject/host references
    intact.  Keep recovery deliberately narrower than ordinary export: a
    single identical local/network host-death event with matching internal
    references, and a host that has not been explicitly revoked.  Never
    mutate history or let one event establish a host for other events.
    """
    if (metadata.get('_session_host_scope') is not None
            or metadata.get('_pvp_managed') is not True
            or metadata.get('session_host') != 'peer'
            or metadata.get('session_host_basis') != 'steam_lobby_v1'
            or metadata.get('_local_pvp_events_scope') != 'local_pvp_event_v1'
            or not isinstance(events, list) or len(events) != 1
            or metadata.get('local_pvp_events') != events):
        return False
    event = events[0]
    if (not validate_wire_event(event) or event['event_type'] != 'death'
            or event['subject_role'] != 'host' or event['subject_is_reporter']
            or event['reporter_role'] != 'invader' or event['reporter_outcome'] != 'victory'):
        return False
    ident = metadata.get('session_host_peer_id')
    ref = metadata.get('_session_host_peer_event_id')
    event_id = event['event_id']
    if (event['subject_steam_id'] != ident or type(ref) is not int or ref <= 0
            or not isinstance(metadata.get('_pvp_event_subject_refs'), dict)
            or metadata['_pvp_event_subject_refs'].get(event_id) != ref
            or not isinstance(metadata.get('_local_pvp_event_subject_refs'), dict)
            or metadata['_local_pvp_event_subject_refs'].get(event_id) != ref
            or not isinstance(metadata.get('_local_pvp_event_host_refs'), dict)
            or metadata['_local_pvp_event_host_refs'].get(event_id) != {'event_id': ref, 'steam_id': ident}):
        return False
    return True


def _unscoped_host_participant_witness(metadata, events, current_id, *, allow_unknown_without_host=False):
    """Recover an old host scope only from matching per-event local evidence."""
    ident = metadata.get('session_host_peer_id')
    ref = metadata.get('_session_host_peer_event_id')
    host_refs = metadata.get('_local_pvp_event_host_refs')
    if (metadata.get('_session_host_scope') is not None
            or metadata.get('_pvp_managed') is not True
            or metadata.get('session_host') != 'peer'
            or metadata.get('session_host_basis') != 'steam_lobby_v1'
            or ident != metadata.get('id')
            or type(ref) is not int or ref != current_id
            or metadata.get('_local_pvp_events_scope') != 'local_pvp_event_v1'
            or not isinstance(events, list) or not events
            or metadata.get('local_pvp_events') != events
            or not isinstance(host_refs, dict)):
        return False
    witnessed = False
    for event in events:
        if (not validate_wire_event(event)
                or event['participant_role'] not in ('host', 'unknown')
                or event['reporter_role'] != 'invader'
                or (event['subject_role'] == 'host' and event['subject_is_reporter'])):
            return False
        event_host = host_refs.get(event['event_id'])
        expected = {'event_id': ref, 'steam_id': ident}
        if event['participant_role'] == 'host':
            if event_host != expected:
                return False
            witnessed = True
        elif event_host != expected and not (allow_unknown_without_host and event_host is None):
            return False
        if (event['subject_role'] == 'host' and not event['subject_is_reporter']
                and event['subject_steam_id'] is not None):
            if event['subject_steam_id'] != ident:
                return False
            if (not isinstance(metadata.get('_pvp_event_subject_refs'), dict)
                    or metadata['_pvp_event_subject_refs'].get(event['event_id']) != ref
                    or not isinstance(metadata.get('_local_pvp_event_subject_refs'), dict)
                    or metadata['_local_pvp_event_subject_refs'].get(event['event_id']) != ref):
                return False
    return witnessed


class ObservationStateChanged(RuntimeError):
    """Discard this unsent page and rebuild it from current local evidence."""


class ObservationConflict(Exception):
    """The server identified observations conflicting with immutable identities."""

    def __init__(self, event_ids):
        super().__init__('steam_observation_conflict')
        self.event_ids = event_ids


def visible_conflict_count(state, history_path, origin):
    """Count conflicts except those proven absent from active and archived history.

    This is a read-only presentation check. It never removes conflict markers,
    guesses at export eligibility, or treats an unreadable history as empty.
    A row with the same ID but an unexpected kind is still counted: its
    relationship to the original encounter cannot be established safely.
    """
    # Read the count and inspected IDs in one state snapshot, *before* opening
    # the history snapshot. Otherwise a newly recorded conflict could be read
    # against an older history snapshot and mistakenly look purged.
    limit = 1000
    conflicts = state.execute(
        'WITH scoped AS (SELECT event_id FROM observation_conflict WHERE origin=?) '
        'SELECT event_id,(SELECT COUNT(*) FROM scoped) FROM scoped LIMIT ?',
        (origin, limit)).fetchall()
    raw = conflicts[0][1] if conflicts else 0
    if not raw or history_path is None:
        return raw
    try:
        history_file = Path(history_path).absolute()
        if not history_file.is_file():
            return raw
        resolved = history_file.resolve(strict=True)
        # The history UI reads the logical path, while the export worker uses
        # its resolved path. MSIX can virtualize either view. If the two do not
        # demonstrably refer to the same file, a missing ID is not proof that
        # the user's active/archived history no longer contains it.
        if not os.path.samefile(history_file, resolved):
            return raw
        with closing(sqlite3.connect(history_file.as_uri() + '?mode=ro', uri=True, timeout=.2)) as history:
            # Inspect both tables in one snapshot so an archive/restore
            # cannot move an event between the two independent reads.
            history.execute('BEGIN')
            tables = {row[0] for row in history.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('detection_history','history_archive_events')")}
            if tables != {'detection_history', 'history_archive_events'}:
                return raw
            active_columns = {row[1]: row[2] for row in history.execute('PRAGMA table_info(detection_history)')}
            archive_columns = {row[1]: row[2] for row in history.execute('PRAGMA table_info(history_archive_events)')}
            if ('INT' not in str(active_columns.get('id', '')).upper() or
                    'INT' not in str(archive_columns.get('original_id', '')).upper()):
                return raw
            # Keep malformed IDs visible rather than making assumptions about
            # old or corrupted databases. Bound the work on each UI refresh;
            # uninspected conflicts remain visible until a later change.
            ids = [row[0] for row in conflicts if type(row[0]) is int and row[0] > 0]
            unknown = raw - len(ids)
            present = set()
            for start in range(0, len(ids), 200):
                part = ids[start:start + 200]
                placeholders = ','.join('?' for _ in part)
                for sql in ('SELECT id FROM detection_history WHERE id IN (',
                            'SELECT original_id FROM history_archive_events WHERE original_id IN ('):
                    for row in history.execute(sql + placeholders + ')', part):
                        if type(row[0]) is not int:
                            return raw
                        present.add(row[0])
            return unknown + sum(ident in present for ident in ids)
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return raw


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


def _authorized_host_peer(db, event_id, host_id, current_id, current_metadata, current_owner,
                          archived, decrypt, allow_metadata, allow_observation,
                          require_consistent_provenance):
    """Recheck a host's same-session event without exporting its internal ID."""
    if type(event_id) is not int or event_id <= 0:
        return False
    current_steam = current_metadata.get('id')
    if event_id == current_id:
        return host_id == current_steam
    # A host linked to a different participant is only exportable when both
    # observations retain the same explicit installation/character binding.
    character = current_metadata.get('_directory_character')
    origin = current_metadata.get('_directory_origin')
    if not isinstance(character, str) or not character or not isinstance(origin, str) or not origin:
        return False
    owner_column = ',character_id' if allow_observation is not None else ''
    query = 'SELECT kind,metadata' + owner_column + ' FROM detection_history WHERE id=?'
    params = [event_id]
    if archived:
        query += ' UNION ALL SELECT kind,metadata' + owner_column + ' FROM history_archive_events WHERE original_id=?'
        params.append(event_id)
    seen = False
    for row in db.execute(query, params):
        seen = True
        if row[0] != 'steam_encounter' or not row[1]:
            return False
        try:
            plain = decrypt(row[1])
            metadata = json.loads(plain.decode('utf-8') if isinstance(plain, bytes) else plain)
            if (not isinstance(metadata, dict) or metadata.get('id') != host_id
                    or metadata.get('_directory_character') != character
                    or metadata.get('_directory_origin') != origin
                    or (allow_metadata is not None and not allow_metadata(metadata))):
                return False
            if allow_observation is not None:
                if row[2] != current_owner or not allow_observation(metadata, row[2], event_id):
                    return False
        except (InvalidToken, ValueError, TypeError, AttributeError, UnicodeError):
            return False
    if not seen or (require_consistent_provenance and
                    not _consistent_provenance(db, event_id, archived, decrypt)):
        return False
    return True


def page(db, after=0, limit=100, *, decrypt, include_outcomes=False, allow_metadata=None, allow_observation=None,
         require_consistent_provenance=False, pending_revocation=None, pending_pvp_revocation=None,
         allow_game_names=None, observation_scope=None, allow_unknown_host_scope=False):
    """Read a page of active and archived observations without duplicating restores."""
    if not isinstance(after, int) or after < 0 or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise ValueError('invalid_page')
    if observation_scope is not None and allow_observation is None:
        raise ValueError('observation_scope_requires_authorization')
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
            blocked_host, blocked_role = (pending_revocation(metadata, owner, ident)
                                          if pending_revocation is not None else (False, False))
            if type(blocked_host) is not bool or type(blocked_role) is not bool:
                continue
            blocked_host = blocked_host or metadata.get('_session_host_revoked') is True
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
            if mode in ('Invasion', 'Defense') and metadata.get('_pvp_managed') is True:
                # New per-player PvP events replace the reporter-only legacy
                # result. Never send that result first: an old site could
                # otherwise display a host win before the victim is known,
                # and a new site would count the same encounter twice.
                outcome = tracker_outcome = None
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
            if observation_scope is not None:
                # The callback must independently confirm the epochs recorded
                # when this observation was captured, not merely current
                # consent. Uncertain or stale events are never sent.
                epochs = observation_scope(metadata, owner, ident)
                if not isinstance(epochs, tuple) or len(epochs) != 2:
                    continue
                try:
                    parsed_owner = uuid.UUID(owner)
                    parsed_epochs = [uuid.UUID(epoch) for epoch in epochs]
                except (ValueError, TypeError, AttributeError):
                    continue
                if (parsed_owner.version != 4 or str(parsed_owner) != owner or
                        any(parsed.version != 4 or str(parsed) != original
                            for parsed, original in zip(parsed_epochs, epochs))):
                    continue
                observation.update(observation_character_id=owner,
                                   observation_global_epoch=epochs[0],
                                   observation_character_epoch=epochs[1])
            live_role = (metadata.get('_peer_role_scope') == _LIVE_DEFENSE_SCOPE)
            if (not blocked_role and include_outcomes and mode == 'Defense' and (outcome or tracker_outcome or live_role)
                    and metadata.get('peer_role') == 'invader'
                    and metadata.get('peer_role_basis') == 'session_inference_v1'):
                observation.update(peer_role='invader', peer_role_basis='session_inference_v1')
            if tracker_outcome:
                observation['tracker_outcome'] = tracker_outcome
            if (include_outcomes and mode == 'Defense'
                    and metadata.get('_participant_results_scope') == 'defense_death_inference_v1'):
                results = _validated_participant_results(metadata.get('participant_results'))
                if results is not None:
                    observation['participant_results'] = results
            live_invasion = (mode == 'Invasion'
                             and metadata.get('_invasion_participant_results_scope') == 'invasion_cooperator_death_v1')
            if include_outcomes and live_invasion:
                results = _validated_invasion_results(metadata.get('invasion_participant_results'))
                if results is not None:
                    observation['invasion_participant_results'] = results
            live_pvp = (include_outcomes and mode in ('Defense', 'Invasion')
                        and metadata.get('_pvp_events_scope') == 'pvp_event_v1')
            if live_pvp:
                if pending_pvp_revocation is not None and pending_pvp_revocation(metadata, owner, ident):
                    continue
                results = _validated_pvp_events(metadata.get('pvp_events'))
                refs = metadata.get('_pvp_event_subject_refs', {})
                if results is None or not isinstance(refs, dict):
                    # Do not silently clear a previously published array when
                    # local data is corrupt or its evidence cannot be read.
                    continue
                for event in results:
                    subject = event['subject_steam_id']
                    if subject is not None and not _authorized_host_peer(
                            db, refs.get(event['event_id']), subject, ident, metadata, owner,
                            archived, decrypt, allow_metadata, allow_observation,
                            require_consistent_provenance):
                        break
                else:
                    observation['pvp_events'] = results
                    results = None
                if results is not None:
                    continue
            duration = metadata.get('session_duration_seconds')
            if (include_outcomes and (outcome or tracker_outcome)
                    and metadata.get('_session_duration_scope') == 'tracker_ocr_v1'
                    and type(duration) is int and 0 <= duration <= 86400):
                observation['session_duration_seconds'] = duration
            average_ping = metadata.get('average_ping_ms')
            # A measured peer ping is independent of the reporter's result.
            # Modern PvP observations intentionally suppress legacy outcomes,
            # so requiring one here would silently drop valid measurements.
            if (include_outcomes and mode in ('Arena', 'Invasion', 'Defense')
                    and metadata.get('_average_ping_scope') == 'tracker_peer_samples_v1'
                    and type(average_ping) is int and 0 <= average_ping <= 60000):
                observation['average_ping_ms'] = average_ping
            tokens = (allow_game_names(metadata, owner, ident) if include_outcomes and allow_observation is not None
                      and require_consistent_provenance and allow_game_names is not None else None)
            if isinstance(tokens, tuple) and len(tokens) == 2:
                names = _validated_game_names(metadata, tokens)
                if names:
                    observation.update(game_names=names, game_names_scope=_GAME_NAMES_SCOPE,
                                       game_names_character_id=owner, game_names_global_epoch=tokens[0],
                                       game_names_character_epoch=tokens[1])
            # A confirmed live defense can establish the reporter's world
            # before its result; older rows still need a trusted fight result.
            live_defense = (mode == 'Defense' and metadata.get('_session_host_scope') == _LIVE_DEFENSE_SCOPE
                            and metadata.get('session_host') == 'reporter'
                            and metadata.get('session_host_basis') == 'defense_world_v1'
                            and metadata.get('session_host_peer_id') is None)
            live_invasion_host = (live_invasion and metadata.get('_session_host_scope') == 'observed_during_invasion_death_v1'
                                  and 'invasion_participant_results' in observation)
            live_pvp_host = (live_pvp and metadata.get('_session_host_scope') in
                             ('observed_during_pvp_event_v1', 'observed_during_invasion_death_v1')
                             and 'pvp_events' in observation)
            if (not live_pvp_host and mode == 'Invasion' and live_pvp
                    and 'pvp_events' in observation):
                # Compatibility with the result-sealing path which removed
                # only this scope after recording an authenticated host.
                # Remaining ownership/ref checks below still apply normally.
                live_pvp_host = (_unscoped_host_death_witness(metadata, observation['pvp_events'])
                                 or _unscoped_host_participant_witness(metadata, observation['pvp_events'], ident,
                                    allow_unknown_without_host=allow_unknown_host_scope))
                if live_pvp_host and allow_unknown_host_scope:
                    refs = metadata.get('_local_pvp_event_host_refs', {})
                    unknown = [event['event_id'] for event in observation['pvp_events']
                               if event['participant_role'] == 'unknown' and refs.get(event['event_id']) is None]
                    if unknown:
                        observation['_internal_unknown_host_events'] = unknown
            if not blocked_host and include_outcomes and (outcome or tracker_outcome or live_defense or live_invasion_host or live_pvp_host):
                if mode == 'Defense':
                    observation.update(session_host='reporter', session_host_basis='defense_world_v1')
                elif mode in ('Arena', 'Invasion') and metadata.get('session_host_basis') == 'steam_lobby_v1':
                    host = metadata.get('session_host')
                    host_id = metadata.get('session_host_peer_id')
                    if host == 'reporter' and mode == 'Arena' and host_id is None:
                        observation.update(session_host='reporter', session_host_basis='steam_lobby_v1')
                    elif (host == 'peer' and isinstance(host_id, str) and len(host_id) == 17
                          and host_id.isascii() and host_id.isdigit()
                          and '76561197960265729' <= host_id <= '76561202255233023'
                          and (mode != 'Arena' or host_id == steam_id)
                          and _authorized_host_peer(db, metadata.get('_session_host_peer_event_id'),
                              host_id, ident, metadata, owner, archived, decrypt, allow_metadata,
                              allow_observation, require_consistent_provenance)):
                        observation.update(session_host='peer', session_host_basis='steam_lobby_v1',
                                           session_host_peer_id=host_id)
            if any(event['participant_role'] == 'host' for event in observation.get('pvp_events', [])):
                if not (mode == 'Invasion' and observation.get('session_host') == 'peer'
                        and observation.get('session_host_basis') == 'steam_lobby_v1'
                        and observation.get('session_host_peer_id') == steam_id):
                    if blocked_host:
                        # Explicit revocation also retracts dependent events.
                        # The sync layer issues the normal PvP clear if shared.
                        observation.pop('pvp_events', None)
                    else:
                        # An incomplete/ambiguous proof is not a revocation.
                        # Do not publish a contradictory host event or clear.
                        continue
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


def _wire_observation(observation):
    observation = dict(observation)
    guarded = set(observation.pop('_internal_unknown_host_events', ()))
    if guarded and 'pvp_events' in observation:
        observation['pvp_events'] = [dict(event, **({'host_scope_guard': 'event_v1'}
                                     if event['event_id'] in guarded else {}))
                                     for event in observation['pvp_events']]
    return observation


def sync_page(history, state, origin_key, after, *, decrypt, send, allowed, include_outcomes=False, allow_metadata=None,
              allow_observation=None, require_consistent_provenance=False, now=None, cleanup_purged=None,
              pending_revocation=None, pending_pvp_revocation=None, allow_game_names=None, observation_scope=None):
    """Send changed observations and only acknowledge an explicitly accepted batch."""
    if not allowed():
        return after, False
    # The per-event guard is an atomic capability negotiation: the previous
    # server schema rejects the extra key before storing anything. It must be
    # attempted even when no other observation can advertise capability.
    allow_unknown_host_scope = True
    observations, cursor, more = page(history, after, decrypt=decrypt, include_outcomes=include_outcomes,
                                      allow_metadata=allow_metadata, allow_observation=allow_observation,
                                      require_consistent_provenance=require_consistent_provenance,
                                      pending_revocation=pending_revocation,
                                      pending_pvp_revocation=pending_pvp_revocation,
                                      allow_game_names=allow_game_names, observation_scope=observation_scope,
                                      allow_unknown_host_scope=allow_unknown_host_scope)
    state.execute('CREATE TABLE IF NOT EXISTS observation_ack (origin TEXT NOT NULL, event_id INTEGER NOT NULL, digest TEXT NOT NULL, PRIMARY KEY(origin,event_id))')
    state.execute('CREATE TABLE IF NOT EXISTS observation_conflict (origin TEXT NOT NULL, event_id INTEGER NOT NULL, digest TEXT NOT NULL, retry_at REAL NOT NULL, PRIMARY KEY(origin,event_id))')
    state.execute('CREATE TABLE IF NOT EXISTS observation_host_ack (origin TEXT NOT NULL, event_id INTEGER NOT NULL, PRIMARY KEY(origin,event_id))')
    state.execute('CREATE TABLE IF NOT EXISTS observation_role_ack (origin TEXT NOT NULL, event_id INTEGER NOT NULL, PRIMARY KEY(origin,event_id))')
    state.execute('CREATE TABLE IF NOT EXISTS observation_participant_results_ack (origin TEXT NOT NULL, event_id INTEGER NOT NULL, PRIMARY KEY(origin,event_id))')
    state.execute('CREATE TABLE IF NOT EXISTS observation_duration_ack (origin TEXT NOT NULL, event_id INTEGER NOT NULL, PRIMARY KEY(origin,event_id))')
    state.execute('CREATE TABLE IF NOT EXISTS observation_ping_ack (origin TEXT NOT NULL, event_id INTEGER NOT NULL, PRIMARY KEY(origin,event_id))')
    state.execute('CREATE TABLE IF NOT EXISTS observation_pvp_events_ack (origin TEXT NOT NULL, event_id INTEGER NOT NULL, PRIMARY KEY(origin,event_id))')
    if (after == 0 if cleanup_purged is None else cleanup_purged):
        _remove_purged_conflicts(history, state, origin_key)
    now = time.time() if now is None else now
    changed = []
    for observation in observations:
        observation = _wire_observation(observation)
        encoded = json.dumps(observation, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        digest = hashlib.sha256(encoded).hexdigest()
        row = state.execute('SELECT digest FROM observation_ack WHERE origin=? AND event_id=?', (origin_key, observation['event_id'])).fetchone()
        conflict = state.execute('SELECT digest,retry_at FROM observation_conflict WHERE origin=? AND event_id=?', (origin_key, observation['event_id'])).fetchone()
        previously_shared_host = (include_outcomes and state.execute(
            'SELECT 1 FROM observation_host_ack WHERE origin=? AND event_id=?',
            (origin_key, observation['event_id'])).fetchone() is not None)
        clear_host = previously_shared_host and 'session_host' not in observation
        previously_shared_role = (include_outcomes and state.execute(
            'SELECT 1 FROM observation_role_ack WHERE origin=? AND event_id=?',
            (origin_key, observation['event_id'])).fetchone() is not None)
        clear_role = previously_shared_role and 'peer_role' not in observation
        previously_shared_duration = (include_outcomes and state.execute(
            'SELECT 1 FROM observation_duration_ack WHERE origin=? AND event_id=?',
            (origin_key, observation['event_id'])).fetchone() is not None)
        clear_duration = previously_shared_duration and 'session_duration_seconds' not in observation
        previously_shared_ping = (include_outcomes and state.execute(
            'SELECT 1 FROM observation_ping_ack WHERE origin=? AND event_id=?',
            (origin_key, observation['event_id'])).fetchone() is not None)
        clear_ping = previously_shared_ping and 'average_ping_ms' not in observation
        previously_shared_pvp = (include_outcomes and state.execute(
            'SELECT 1 FROM observation_pvp_events_ack WHERE origin=? AND event_id=?',
            (origin_key, observation['event_id'])).fetchone() is not None)
        clear_pvp = previously_shared_pvp and 'pvp_events' not in observation
        # A clear requires a supported encounter mode on the server. Keep an
        # unclassifiable event pending locally instead of rejecting its batch.
        if (clear_host or clear_duration or clear_ping) and observation['mode'] not in ('Arena', 'Invasion', 'Defense'):
            continue
        if clear_role and observation['mode'] != 'Defense':
            continue
        if clear_pvp and observation['mode'] not in ('Invasion', 'Defense'):
            continue
        wire = dict(observation)
        if clear_host:
            wire['session_host_action'] = 'clear'
        if clear_role:
            wire['peer_role_action'] = 'clear'
        if clear_duration:
            wire['session_duration_action'] = 'clear'
        if clear_ping:
            wire['average_ping_action'] = 'clear'
        if clear_pvp:
            wire['pvp_events'] = []
        # A previous acknowledgement never clears a later conflict: even a
        # reversion to the old digest needs a fresh server acceptance.
        if (clear_host or clear_role or clear_duration or clear_ping or clear_pvp or conflict or row is None or row[0] != digest) and not (conflict and conflict[0] == digest and now < conflict[1] <= now + _CONFLICT_RETRY_SECONDS):
            # The digest describes the natural observation, not the one-time
            # clear instruction, so a successful clear is not sent twice.
            changed.append((wire, digest))
    # A server rolled back after advertising the new event scope will reject
    # its guarded event with 422. Send ordinary encounters first so that this
    # single unsupported event cannot block their acknowledgements.
    deferred = [(item, digest) for item, digest in changed
                if any('host_scope_guard' in event for event in item.get('pvp_events', []))]
    changed = [(item, digest) for item, digest in changed
               if not any('host_scope_guard' in event for event in item.get('pvp_events', []))]
    if not changed:
        changed, deferred = deferred, []
    while changed:
        if not allowed():
            return after, False
        expected = {observation['event_id'] for observation, _ in changed}
        protected = {observation['event_id']: digest for observation, digest in changed
                     if observation.get('session_host') == 'peer' and observation.get('pvp_events')}
        if protected:
            # Recheck persisted evidence and transient revocation guards just
            # before transmission. Never acknowledge or send an older proof
            # when a local revocation completed after the initial page read.
            current, _, _ = page(history, after, decrypt=decrypt, include_outcomes=include_outcomes,
                                 allow_metadata=allow_metadata, allow_observation=allow_observation,
                                 require_consistent_provenance=require_consistent_provenance,
                                 pending_revocation=pending_revocation,
                                 pending_pvp_revocation=pending_pvp_revocation,
                                 allow_game_names=allow_game_names, observation_scope=observation_scope,
                                 allow_unknown_host_scope=allow_unknown_host_scope)
            current_digests = {item['event_id']: hashlib.sha256(json.dumps(
                _wire_observation(item), sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()
                for item in current if item['event_id'] in protected}
            if current_digests != protected or not allowed():
                raise ObservationStateChanged('steam_observation_evidence_changed')
        try:
            response = send([observation for observation, _ in changed])
        except HTTPError as error:
            if error.code != 422 or not all(any('host_scope_guard' in event for event in item.get('pvp_events', []))
                                             for item, _ in changed):
                raise
            error.close()
            # Keep conflicts and acknowledgements untouched. A 422 may have
            # another cause; do not infer a capability or erase evidence.
            logging.getLogger(__name__).warning('Guarded Steam observations rejected; encounters remain pending')
            changed, deferred = deferred, []
            continue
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
            if not changed and deferred:
                changed, deferred = deferred, []
            continue
        accepted = response.get('accepted') if isinstance(response, dict) else None
        if not isinstance(accepted, list) or any(type(ident) is not int for ident in accepted) or set(accepted) != expected or len(accepted) != len(expected):
            raise ValueError('invalid_acknowledgement')
        if observation_scope is not None and response.get('observation_consent_supported') is not True:
            raise ValueError('observation_consent_capability_missing')
        # Older APIs can silently ignore an unknown field while accepting the
        # event. Keep enriched records pending until the server explicitly
        # confirms it understands their tracker-specific result and country. A later full
        # scan retries them without blocking unrelated observations.
        supports_tracker_outcome = response.get('tracker_outcome_supported') is True
        supports_country = response.get('country_supported') is True
        supports_peer_role = response.get('peer_role_supported') is True
        supports_session_host = response.get('session_host_supported') is True
        supports_session_duration = response.get('session_duration_supported') is True
        supports_average_ping = response.get('average_ping_supported') is True
        supports_game_names = response.get('game_names_supported') is True
        supports_participant_results = response.get('participant_results_supported') is True
        supports_invasion_results = response.get('invasion_participant_results_supported') is True
        supports_pvp_events = response.get('pvp_events_supported') is True
        supports_event_host_scope = response.get('pvp_event_host_scope_supported') is True
        acknowledged = [(observation, digest) for observation, digest in changed
                        if ('tracker_outcome' not in observation or supports_tracker_outcome)
                        and ('country_code' not in observation or supports_country)
                        and ('peer_role' not in observation or supports_peer_role)
                        and ('peer_role_action' not in observation or supports_peer_role)
                        and ('session_host' not in observation or supports_session_host)
                        and ('session_host_action' not in observation or supports_session_host)
                        and ('session_duration_seconds' not in observation or supports_session_duration)
                        and ('session_duration_action' not in observation or supports_session_duration)
                        and ('average_ping_ms' not in observation or supports_average_ping)
                        and ('average_ping_action' not in observation or supports_average_ping)
                        and ('game_names' not in observation or supports_game_names)
                        and ('participant_results' not in observation or supports_participant_results)
                        and ('invasion_participant_results' not in observation or supports_invasion_results)
                        and ('pvp_events' not in observation or supports_pvp_events)
                        and (supports_event_host_scope or not any('host_scope_guard' in event for event in observation.get('pvp_events', [])))]
        with state:
            state.executemany('INSERT OR REPLACE INTO observation_ack(origin,event_id,digest) VALUES(?,?,?)',
                              [(origin_key, observation['event_id'], digest) for observation, digest in acknowledged])
            state.executemany('DELETE FROM observation_conflict WHERE origin=? AND event_id=?',
                              [(origin_key, observation['event_id']) for observation, _ in acknowledged])
            # Host capability is acknowledged separately: the server may have
            # applied this field even when another enrichment is unsupported.
            state.executemany('INSERT OR IGNORE INTO observation_host_ack(origin,event_id) VALUES(?,?)',
                              [(origin_key, observation['event_id']) for observation, _ in changed
                               if supports_session_host and 'session_host' in observation
                               and (supports_event_host_scope or not any('host_scope_guard' in event
                                    for event in observation.get('pvp_events', [])))])
            state.executemany('DELETE FROM observation_host_ack WHERE origin=? AND event_id=?',
                              [(origin_key, observation['event_id']) for observation, _ in changed
                               if supports_session_host and observation.get('session_host_action') == 'clear'])
            state.executemany('INSERT OR IGNORE INTO observation_role_ack(origin,event_id) VALUES(?,?)',
                              [(origin_key, observation['event_id']) for observation, _ in changed
                               if supports_peer_role and 'peer_role' in observation])
            state.executemany('DELETE FROM observation_role_ack WHERE origin=? AND event_id=?',
                              [(origin_key, observation['event_id']) for observation, _ in changed
                               if supports_peer_role and observation.get('peer_role_action') == 'clear'])
            state.executemany('INSERT OR IGNORE INTO observation_participant_results_ack(origin,event_id) VALUES(?,?)',
                              [(origin_key, observation['event_id']) for observation, _ in changed
                               if supports_participant_results and observation.get('participant_results')])
            state.executemany('DELETE FROM observation_participant_results_ack WHERE origin=? AND event_id=?',
                              [(origin_key, observation['event_id']) for observation, _ in changed
                               if supports_participant_results and observation.get('participant_results') == []])
            state.executemany('INSERT OR IGNORE INTO observation_duration_ack(origin,event_id) VALUES(?,?)',
                              [(origin_key, observation['event_id']) for observation, _ in changed
                               if supports_session_duration and 'session_duration_seconds' in observation])
            state.executemany('DELETE FROM observation_duration_ack WHERE origin=? AND event_id=?',
                              [(origin_key, observation['event_id']) for observation, _ in changed
                               if supports_session_duration and observation.get('session_duration_action') == 'clear'])
            state.executemany('INSERT OR IGNORE INTO observation_ping_ack(origin,event_id) VALUES(?,?)',
                              [(origin_key, observation['event_id']) for observation, _ in changed
                               if supports_average_ping and 'average_ping_ms' in observation])
            state.executemany('DELETE FROM observation_ping_ack WHERE origin=? AND event_id=?',
                              [(origin_key, observation['event_id']) for observation, _ in changed
                               if supports_average_ping and observation.get('average_ping_action') == 'clear'])
            state.executemany('INSERT OR IGNORE INTO observation_pvp_events_ack(origin,event_id) VALUES(?,?)',
                              [(origin_key, observation['event_id']) for observation, _ in changed
                               if supports_pvp_events and observation.get('pvp_events')
                               and (supports_event_host_scope or not any('host_scope_guard' in event
                                    for event in observation['pvp_events']))])
            state.executemany('DELETE FROM observation_pvp_events_ack WHERE origin=? AND event_id=?',
                              [(origin_key, observation['event_id']) for observation, _ in changed
                               if supports_pvp_events and observation.get('pvp_events') == []])
        changed, deferred = deferred, []
    return cursor, more
