"""Pure per-player PvP event rules; identities and presence are caller evidence.

This module does not read game data, infer a killer, write a database or send
anything.  A caller must freeze the set of proved participants at the event
time and must treat uncertain roles as unknown.
"""

from datetime import datetime, timezone
import math
import uuid

ROLES = frozenset(('host', 'invader', 'ally', 'hunter', 'unknown'))
EVENT_TYPES = frozenset(('death', 'departure', 'return', 'session_end'))
REASONS = frozenset(('left', 'dismissed', 'disconnected', 'game_closed', 'connection_error'))
FIELDS = frozenset(('event_id', 'event_type', 'occurred_at', 'participant_role', 'outcome',
                    'duration_seconds', 'reporter_role', 'reporter_outcome', 'reporter_duration_seconds',
                    'subject_role', 'subject_steam_id', 'subject_is_reporter', 'reason'))


def validate_wire_event(item):
    """Strictly validate the optional versioned observation enrichment."""
    if not isinstance(item, dict) or set(item) != FIELDS:
        return False
    try:
        parsed = uuid.UUID(item['event_id'])
        stamp = datetime.strptime(item['occurred_at'], '%Y-%m-%dT%H:%M:%SZ')
        if (parsed.version != 4 or str(parsed) != item['event_id']
                or stamp.strftime('%Y-%m-%dT%H:%M:%SZ') != item['occurred_at']):
            return False
    except (TypeError, ValueError, AttributeError):
        return False
    if (item['event_type'] not in EVENT_TYPES or item['participant_role'] not in ROLES
            or item['reporter_role'] not in ROLES or item['subject_role'] not in ROLES
            or item['outcome'] not in ('victory', 'defeat', 'neutral', None)
            or item['reporter_outcome'] not in ('victory', 'defeat', 'neutral', None)
            or type(item['subject_is_reporter']) is not bool
            or (item['subject_steam_id'] is not None and not _steam_id(item['subject_steam_id']))
            or (item['subject_is_reporter'] and item['subject_steam_id'] is not None)
            or (item['reason'] is not None and item['reason'] not in REASONS)
            or (item['event_type'] == 'death' and item['reason'] is not None)
            or (item['event_type'] != 'death' and (item['outcome'] != 'neutral'
                                                  or item['reporter_outcome'] not in ('neutral', None)))
            or (item['outcome'] is None and item['participant_role'] != 'unknown')
            or (item['participant_role'] == 'unknown' and item['outcome'] not in ('neutral', None))
            or (item['reporter_role'] == 'unknown' and item['reporter_outcome'] not in ('neutral', None))):
        return False
    for field in ('duration_seconds', 'reporter_duration_seconds'):
        value = item[field]
        if value is not None and (type(value) is not int or not 0 <= value <= 86400):
            return False
    return True


def _when(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError('invalid_timestamp')
    try:
        return datetime.fromtimestamp(value, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    except (OverflowError, OSError, ValueError):
        raise ValueError('invalid_timestamp') from None


def _duration(started_at, occurred_at):
    if (started_at is None or isinstance(started_at, bool) or not isinstance(started_at, (int, float))
            or not math.isfinite(started_at) or started_at > occurred_at):
        return None
    seconds = int(occurred_at - started_at)
    return seconds if 0 <= seconds <= 86400 else None


def _steam_id(value):
    return (isinstance(value, str) and len(value) == 17 and value.isascii() and value.isdigit()
            and '76561197960265729' <= value <= '76561202255233023')


def _outcome(role, subject_role, is_subject, *, subject_known, survives_subject):
    """Return the confirmed consequence for one participant, or no line."""
    if is_subject:
        return 'defeat'
    if role == 'unknown':
        return None
    if subject_role == 'invader':
        if role in ('host', 'ally', 'hunter'):
            return 'victory'
        # A known surviving invader receives a neutral line, but do not
        # assume an unidentified deceased invader is someone else.
        if role == 'invader' and (subject_known or survives_subject):
            return 'neutral'
    elif subject_role in ('ally', 'hunter'):
        if role == 'invader':
            return 'victory'
        if role in ('host', 'ally', 'hunter'):
            if role != subject_role or subject_known or survives_subject:
                return 'neutral'
    elif subject_role == 'host':
        if role == 'invader':
            return 'victory'
        if role in ('ally', 'hunter'):
            return 'defeat'
    return None


def project_event(*, event_id, event_type, occurred_at, reporter, peers,
                  subject_role, subject_steam_id=None, subject_is_reporter=False, reason=None):
    """Project one session event onto proved participants.

    ``reporter`` and each peer contain ``role`` and ``since``. Each peer also
    has ``steam_id``. Optional ``survives_subject`` is explicit evidence that
    this peer is not the unidentified deceased; absence never implies it.
    Results contain only wire fields. No participant absent from this frozen
    snapshot gets an event. ``subject_steam_id`` is supplied only when the
    caller has established and authorized that exact identity.
    """
    try:
        parsed_id = uuid.UUID(event_id)
        if parsed_id.version != 4 or str(parsed_id) != event_id:
            raise ValueError('invalid_event_id')
    except (TypeError, AttributeError, ValueError):
        raise ValueError('invalid_event_id') from None
    if (event_type not in EVENT_TYPES or subject_role not in ROLES
            or (reason is not None and reason not in REASONS) or (event_type == 'death' and reason is not None)):
        raise ValueError('invalid_event')
    if (not isinstance(reporter, dict) or reporter.get('role') not in ROLES
            or not isinstance(peers, (list, tuple)) or len(peers) > 16
            or type(subject_is_reporter) is not bool):
        raise ValueError('invalid_participants')
    if subject_steam_id is not None and not _steam_id(subject_steam_id):
        raise ValueError('invalid_subject')
    stamp = _when(occurred_at)
    seen = set()
    for peer in peers:
        if (not isinstance(peer, dict) or not _steam_id(peer.get('steam_id'))
                or peer.get('role') not in ROLES or peer['steam_id'] in seen):
            raise ValueError('invalid_participants')
        seen.add(peer['steam_id'])
    if subject_is_reporter and subject_steam_id is not None:
        raise ValueError('invalid_subject')
    if subject_steam_id is not None and not subject_is_reporter and subject_steam_id not in seen:
        raise ValueError('invalid_subject')
    if event_type == 'death' and subject_role == 'unknown':
        return {}
    if event_type == 'death' and subject_is_reporter and reporter['role'] != subject_role:
        raise ValueError('subject_role_mismatch')
    if event_type == 'death' and subject_steam_id is not None and not subject_is_reporter:
        observed = next(peer for peer in peers if peer['steam_id'] == subject_steam_id)
        if observed['role'] != subject_role:
            raise ValueError('subject_role_mismatch')
    # A host death without a confirmed present invader is not a PvP result.
    if event_type == 'death' and subject_role == 'host' and not (
            reporter['role'] == 'invader' or any(peer['role'] == 'invader' for peer in peers)):
        return {}
    subject_known = bool(subject_is_reporter or subject_steam_id)
    if event_type == 'death':
        reporter_result = _outcome(reporter['role'], subject_role, subject_is_reporter,
                                   subject_known=subject_known,
                                   survives_subject=reporter.get('survives_subject') is True)
        # The local host scores immediately, but the site must wait for the
        # defeated invader's identity before publishing that host victory.
        if reporter['role'] == 'host' and subject_role == 'invader' and not subject_known:
            reporter_result = None
    else:
        reporter_result = 'neutral'
    common = {'event_id': event_id, 'event_type': event_type, 'occurred_at': stamp,
              'reporter_role': reporter['role'], 'reporter_outcome': reporter_result,
              'reporter_duration_seconds': _duration(reporter.get('since'), occurred_at),
              'subject_role': subject_role, 'subject_steam_id': subject_steam_id,
              'subject_is_reporter': subject_is_reporter, 'reason': reason}
    projected = {}
    for peer in peers:
        own = not subject_is_reporter and subject_steam_id == peer['steam_id']
        result = (_outcome(peer['role'], subject_role, own, subject_known=subject_known,
                           survives_subject=peer.get('survives_subject') is True)
                  if event_type == 'death' else 'neutral')
        projected[peer['steam_id']] = dict(common, participant_role=peer['role'] if result is not None else 'unknown', outcome=result,
                                           duration_seconds=_duration(peer.get('since'), occurred_at))
    return projected
