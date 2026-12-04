"""Read-only projection of confirmed PvP events for local Steam profiles.

This module deliberately does not infer a Steam identity from a game name.
Only the participant and subject IDs already recorded by the tracker are used.
"""
from datetime import datetime, timezone
import re
from uuid import UUID

from application.pvp_event_rules import validate_wire_event


_ROLES = frozenset(('host', 'invader', 'ally', 'hunter', 'unknown'))
_TYPES = frozenset(('death', 'departure', 'return', 'session_end'))
_OUTCOMES = frozenset(('victory', 'defeat', 'neutral'))
_REASONS = frozenset(('left', 'dismissed', 'disconnected', 'game_closed', 'connection_error'))
_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
_MODES = {'host': 'Defense', 'invader': 'Invasion', 'ally': 'Ally',
          'hunter': 'Hunter', 'unknown': 'Unknown'}


def _steam_id(value):
    return (value if isinstance(value, str) and len(value) == 17 and
            value.isascii() and value.isdigit() else None)


def _utc(value):
    if not isinstance(value, str) or not _DATE.fullmatch(value):
        return None
    try:
        return datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc).astimezone()
    except (ValueError, OverflowError, OSError):
        return None


def _clean(item):
    if not validate_wire_event(item):
        return None
    ident = item.get('event_id')
    try:
        if not isinstance(ident, str) or str(UUID(ident)) != ident.lower():
            return None
    except (ValueError, TypeError, AttributeError):
        return None
    date = _utc(item.get('occurred_at'))
    role, subject = item.get('participant_role'), item.get('subject_role')
    kind, outcome = item.get('event_type'), item.get('outcome')
    if (date is None or role not in _ROLES or subject not in _ROLES or
            kind not in _TYPES or outcome not in _OUTCOMES or
            (kind != 'death' and outcome != 'neutral')):
        return None
    subject_id = item.get('subject_steam_id')
    if subject_id is not None and _steam_id(subject_id) is None:
        return None
    is_reporter = item.get('subject_is_reporter', False)
    if type(is_reporter) is not bool or (is_reporter and subject_id is not None):
        return None
    duration = item.get('duration_seconds')
    if duration is not None and (type(duration) is not int or not 0 <= duration <= 86400):
        return None
    reporter_outcome = item.get('reporter_outcome')
    if reporter_outcome is not None and reporter_outcome not in _OUTCOMES:
        return None
    reporter_role = item.get('reporter_role', 'unknown')
    if reporter_role not in _ROLES:
        return None
    reason = item.get('reason')
    if reason is not None and (reason not in _REASONS or kind == 'death'):
        return None
    return {'event_id': ident.lower(), 'event_type': kind, 'occurred_at': item['occurred_at'],
            'date': date.strftime('%Y-%m-%d %H:%M:%S'), 'participant_role': role,
            'mode': _MODES[role], 'outcome': outcome, 'subject_role': subject,
            'subject_steam_id': subject_id, 'subject_is_reporter': is_reporter,
            'duration_seconds': duration, 'reporter_outcome': reporter_outcome,
            'reporter_role': reporter_role, 'reason': reason}


def _legacy_results(steam, mode, ident):
    """Project only historically scoped per-player results already recorded.

    They do not prove an unknown opponent, a game name, or a tracker outcome.
    Existing UUIDs let a later comprehensive PvP event replace the same death
    without presenting a second activity.
    """
    if mode == 'Defense' and steam.get('_participant_results_scope') == 'defense_death_inference_v1':
        values = steam.get('participant_results')
        basis, reporter = 'defense_death_inference_v1', 'host'
    elif mode == 'Invasion' and steam.get('_invasion_participant_results_scope') == 'invasion_cooperator_death_v1':
        values = steam.get('invasion_participant_results')
        basis, reporter = 'invasion_cooperator_death_v1', 'invader'
    else:
        return []
    if not isinstance(values, list) or len(values) > 256:
        return []
    result = []
    for item in values:
        if (not isinstance(item, dict) or set(item) != {'event_id', 'role', 'outcome', 'basis', 'occurred_at'}
                or item.get('basis') != basis):
            return []
        role, outcome = item.get('role'), item.get('outcome')
        if basis == 'defense_death_inference_v1':
            if (role, outcome) not in (('invader', 'defeat'), ('ally', 'victory'), ('hunter', 'victory')):
                return []
            subject_role, subject_id = 'invader', ident if role == 'invader' else None
        else:
            if (role, outcome) != ('cooperator', 'defeat'):
                return []
            role, subject_role, subject_id = 'ally', 'ally', ident
        result.append({'event_id': item['event_id'], 'event_type': 'death',
                       'occurred_at': item['occurred_at'], 'participant_role': role, 'outcome': outcome,
                       'duration_seconds': None, 'reporter_role': reporter, 'reporter_outcome': None,
                       'reporter_duration_seconds': None, 'subject_role': subject_role,
                       'subject_steam_id': subject_id, 'subject_is_reporter': False, 'reason': None})
    return result


def project_steam_events(observations):
    """Return per-Steam-profile activities without inferring names or outcomes.

    Duplicate copies of a UUID are consolidated within the same Steam profile.
    Conflicting copies are withheld rather than selecting a possibly wrong role
    or result. The currently available local Steam name is presentation only.
    """
    names, grouped, local_refs = {}, {}, {}
    for observed in observations:
        if not isinstance(observed, dict) or not isinstance(observed.get('steam'), dict):
            continue
        steam = observed['steam']
        ident = _steam_id(steam.get('id'))
        name = steam.get('name')
        if ident and isinstance(name, str) and name.strip() and name.strip() != ident:
            # read_steam_history is ordered newest first.
            names.setdefault(ident, name.strip())
        if ident and type(observed.get('id')) is int and observed['id'] > 0:
            local_refs[observed['id']] = ident
    for observed in observations:
        if not isinstance(observed, dict) or not isinstance(observed.get('steam'), dict):
            continue
        steam = observed['steam']
        ident = _steam_id(steam.get('id'))
        legacy = _legacy_results(steam, observed.get('mode'), ident) if ident else []
        lists = [(steam.get('local_pvp_events'), True, False), (steam.get('pvp_events'), False, False),
                 (legacy, False, True)]
        if not ident or not any(isinstance(events, list) and events for events, _, _ in lists):
            continue
        host_id = (_steam_id(steam.get('session_host_peer_id'))
                   if steam.get('session_host') == 'peer' and
                   steam.get('session_host_basis') == 'steam_lobby_v1' else None)
        host_refs = steam.get('_local_pvp_event_host_refs')
        subject_refs = steam.get('_local_pvp_event_subject_refs')
        for events, local, legacy_source in lists:
            if not isinstance(events, list):
                continue
            for raw in events:
                event = _clean(raw)
                if event is not None:
                    subject_ref = subject_refs.get(event['event_id']) if isinstance(subject_refs, dict) else None
                    if (local and event['subject_steam_id'] is not None and
                            (type(subject_ref) is not int or local_refs.get(subject_ref) != event['subject_steam_id'])):
                        # A local reference must identify the same Steam event
                        # inside this character's already scoped history.
                        continue
                    # Local event ownership is established independently for
                    # each UUID. A current or network host on this observation
                    # is not evidence that the earlier local event shared it.
                    event_host_id = None if local else host_id
                    if local and isinstance(host_refs, dict):
                        host_ref = host_refs.get(event['event_id'])
                        if isinstance(host_ref, dict) and type(host_ref.get('event_id')) is int:
                            ref_id = _steam_id(host_ref.get('steam_id'))
                            if ref_id and local_refs.get(host_ref['event_id']) == ref_id:
                                event_host_id = ref_id
                    local_host = ((steam.get('session_host') == 'reporter' and
                                   steam.get('session_host_basis') == 'defense_world_v1' and
                                   observed.get('mode') == 'Defense') or
                                  ((local or legacy_source) and event['reporter_role'] == 'host' and
                                   observed.get('mode') == 'Defense'))
                    grouped.setdefault((ident, event['event_id']), []).append(
                        (event, event_host_id, local_host))
    projected = {}
    for (ident, _), candidates in grouped.items():
        first = candidates[0][0]
        # A late identity enrichment may fill a previously unknown subject;
        # incompatible identities or differing event facts are not guessed.
        facts = ('event_type', 'occurred_at', 'participant_role', 'outcome',
                 'subject_role', 'reporter_role')
        if any(any(item[key] != first[key] for key in facts) for item, _, _ in candidates):
            continue
        subject_ids = {item['subject_steam_id'] for item, _, _ in candidates if item['subject_steam_id']}
        subject_is_reporter = any(item['subject_is_reporter'] for item, _, _ in candidates)
        if len(subject_ids) > 1 or (subject_is_reporter and subject_ids):
            continue
        durations = {item['duration_seconds'] for item, _, _ in candidates if item['duration_seconds'] is not None}
        reporter_outcomes = {item['reporter_outcome'] for item, _, _ in candidates if item['reporter_outcome'] is not None}
        reasons = {item['reason'] for item, _, _ in candidates if item['reason'] is not None}
        host_ids = {host for _, host, _ in candidates if host}
        host_is_reporter = any(local for _, _, local in candidates)
        if (len(durations) > 1 or len(reporter_outcomes) > 1 or len(reasons) > 1 or
                len(host_ids) > 1 or (host_is_reporter and host_ids)):
            continue
        subject_id = next(iter(subject_ids), None)
        host_id = next(iter(host_ids), None)
        entry = {'kind': 'participant_event', 'date': first['date'], 'mode': first['mode'],
                 'event_id': first['event_id'], 'event_type': first['event_type'],
                 'outcome': first['outcome'], 'participant_role': first['participant_role'],
                 'subject_role': first['subject_role'], 'subject_is_reporter': subject_is_reporter,
                 'subject_name': names.get(subject_id), 'host_name': names.get(host_id), 'host_is_reporter': host_is_reporter,
                 'duration_seconds': next(iter(durations), None),
                 'reporter_outcome': next(iter(reporter_outcomes), None),
                 'reporter_role': first['reporter_role'], 'reason': next(iter(reasons), None)}
        projected.setdefault(ident, []).append(entry)
    return projected
