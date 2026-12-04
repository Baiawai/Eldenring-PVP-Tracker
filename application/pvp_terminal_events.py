"""Translate confirmed tracker endings to per-player PvP events.

This module does not infer a death from a disappearing Steam connection. The
caller supplies a confirmed tracker outcome and the role tracker freezes the
corresponding participant snapshot before the combat is sealed.
"""
import logging
import time
import uuid


def terminal_spec(mode, outcome):
    """Return the event kind, subject, reporter flag and known reason."""
    if mode == 'Invasion':
        return {
            'victory': ('death', 'host', False, None),
            'defeat': ('death', 'invader', True, None),
            'no_result': ('return', 'invader', True, None),
            'connection_error': ('departure', 'invader', True, 'connection_error'),
            'game_closed': ('departure', 'invader', True, 'game_closed'),
        }.get(outcome)
    if mode == 'Defense':
        # A defense victory is already recorded against the recognized
        # invader's death, including its original event UUID.
        return {
            'defeat': ('death', 'host', True, None),
            'no_result': ('session_end', 'host', True, None),
            'connection_error': ('session_end', 'host', True, 'connection_error'),
            'game_closed': ('session_end', 'host', True, 'game_closed'),
        }.get(outcome)
    return None


def record_terminal(mode, outcome, history, role_tracker, *, clock=time.time, new_id=uuid.uuid4):
    """Record one independently confirmed ending, or return None if unavailable."""
    spec = terminal_spec(mode, outcome)
    if spec is None:
        return None
    getter = getattr(history, 'pvp_terminal_token', None)
    capture = getattr(role_tracker, 'with_pvp_terminal_snapshot', None)
    record = getattr(history, 'record_pvp_terminal_event', None)
    if not callable(getter) or not callable(capture) or not callable(record):
        return None
    token = getter(mode)
    if token is None:
        return None
    event_type, subject_role, subject_is_reporter, reason = spec
    event_id = str(new_id())
    occurred_at = clock()

    def persist(snapshot):
        if not isinstance(snapshot, dict):
            return None
        host_id = snapshot.get('host_id') if subject_role == 'host' and not subject_is_reporter else None
        accepted = record(token, snapshot, event_type=event_type, subject_role=subject_role,
                          subject_is_reporter=subject_is_reporter, subject_steam_id=host_id,
                          reason=reason, event_id=event_id, occurred_at=occurred_at)
        return event_id if accepted else None

    return capture(mode, persist)


def record_invasion_victory_and_finish(history, role_tracker, match_date, *,
                                       before_record=None, before_finish=None,
                                       clock=time.time, new_id=uuid.uuid4):
    """Freeze a confirmed victory and seal its session under the same role lock.

    A new Steam snapshot updates roles before it updates history.  Keeping the
    role snapshot locked until history is sealed prevents a lobby transfer
    after the OCR result from revoking the result's already observed owner.
    ``None`` means no usable snapshot was available and the caller may fall
    back to the legacy finalization path.
    """
    getter = getattr(history, 'pvp_terminal_token', None)
    capture = getattr(role_tracker, 'with_pvp_terminal_snapshot', None)
    record = getattr(history, 'record_pvp_terminal_event', None)
    finish = getattr(history, 'finish_pvp_encounter', None)
    if not all(callable(value) for value in (getter, capture, record, finish)):
        return None
    token = getter('Invasion')
    if token is None:
        return None
    event_id, occurred_at = str(new_id()), clock()

    def persist(snapshot):
        if not isinstance(snapshot, dict):
            return None
        try:
            if callable(before_record):
                before_record()
        except Exception:
            logging.getLogger(__name__).exception('Unable to capture invasion duration')
        accepted = False
        try:
            accepted = bool(record(token, snapshot, event_type='death', subject_role='host',
                subject_is_reporter=False, subject_steam_id=snapshot.get('host_id'),
                reason=None, event_id=event_id, occurred_at=occurred_at))
        except Exception:
            logging.getLogger(__name__).exception('Unable to record confirmed invasion victory')
        try:
            if callable(before_finish):
                before_finish()
        except Exception:
            logging.getLogger(__name__).exception('Unable to finalize pending PvP departures')
        try:
            if accepted:
                return finish('victory', match_date, 'Invasion', pvp_result_event_id=event_id)
            return finish('victory', match_date, 'Invasion')
        except Exception:
            # Do not retry the already-recorded event with another UUID.
            logging.getLogger(__name__).exception('Unable to seal confirmed invasion victory')
            return '', None, None

    # Freeze the visible host under the same lock as the event snapshot;
    # a post-victory lobby transfer cannot slip between those two decisions.
    result = capture('Invasion', persist, freeze_host_for_display=True)
    return result if isinstance(result, tuple) and len(result) == 3 else None


def stage_return(history, role_tracker, *, clock=time.time, new_id=uuid.uuid4):
    """Freeze a generic return, but do not publish before its result window."""
    getter = getattr(history, 'pvp_terminal_token', None)
    capture = getattr(role_tracker, 'with_pvp_terminal_snapshot', None)
    stage = getattr(history, 'stage_pvp_terminal_event', None)
    if not callable(getter) or not callable(capture) or not callable(stage):
        return None
    token = getter('Invasion')
    if token is None:
        return None
    event_id = str(new_id())
    occurred_at = clock()

    def persist(snapshot):
        if not isinstance(snapshot, dict):
            return None
        accepted = stage(token, snapshot, event_type='return', subject_role='invader',
                         subject_is_reporter=True, subject_steam_id=None, reason=None,
                         event_id=event_id, occurred_at=occurred_at)
        return event_id if accepted else None

    return capture('Invasion', persist)


def commit_return(history, event_id):
    commit = getattr(history, 'commit_pvp_terminal_event', None)
    return bool(event_id and callable(commit) and commit(event_id))


def cancel_return(history, event_id):
    cancel = getattr(history, 'cancel_pvp_terminal_event', None)
    return bool(event_id and callable(cancel) and cancel(event_id))


def correct_return(history, event_id, reason):
    """Revise only a specifically identified earlier return, never infer cause."""
    correct = getattr(history, 'correct_pvp_terminal_event', None)
    if not event_id or reason != 'connection_error' or not callable(correct):
        return False
    return bool(correct(event_id, reason=reason))
