"""Persist Steam connection observations without guessing character identity."""
import logging
import math
import queue
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from application.detection_history import record_detection, update_detection
try:
    from application.detection_history import revoke_live_defense_evidence, append_defense_participant_results
except ImportError:  # Older isolated test doubles do not provide this helper.
    revoke_live_defense_evidence = None
    append_defense_participant_results = None
try:
    from application.detection_history import append_invasion_cooperator_death, revoke_invasion_death_host
except ImportError:
    append_invasion_cooperator_death = None
    revoke_invasion_death_host = None
try:
    from application.detection_history import append_pvp_events
except ImportError:
    append_pvp_events = None
try:
    from application.detection_history import revoke_pvp_events
except ImportError:
    revoke_pvp_events = None
try:
    from application.detection_history import mark_pvp_observation
except ImportError:
    mark_pvp_observation = None
try:
    from application.detection_history import store_steam_peer_ping
except ImportError:
    store_steam_peer_ping = None
from application.pvp_event_rules import project_event
from application import steam_avatar_store
from application.defense_live_evidence import SCOPE as _LIVE_DEFENSE_SCOPE, without_revoked_evidence
from application.leaderboard_namespaces import active_namespace
from application.steam_session_host import SessionHost

_lock = threading.Lock()
_known = {}
_arena = None
_pvp_encounter = None
_defense_world = None
_defense_ping_context = None
_unknown_ping_context = None
_ping_gap_observations = set()
_defense_finalizing = None
_invasion_finalizing = None
_pending_live_revocations = {}
_pending_defense_deaths = {}
_pending_invasion_deaths = {}
_pending_invasion_host_revocations = {}
_pending_pvp_correlations = {}
_pending_pvp_writes = {}
_pending_pvp_revocations = {}
_pvp_terminal_events = {}
_pvp_staged_terminal_events = {}
# No participant can be established until a reliable Steam observation exists.
_observation_available = False
# Opaque helper revision last seen in a completed/cancelled fight.  It is
# process-local and never persisted; a helper restart resets its numbering.
_last_finished_owner_revision = None
_avatar_queue = queue.Queue(maxsize=32)
_avatar_worker_lock = threading.Lock()
_avatar_worker_started = False
_ping_queue = queue.Queue(maxsize=256)
_ping_worker_lock = threading.Lock()
_ping_worker_started = False
_ping_retry_lock = threading.Lock()
_ping_retry_wake = threading.Event()
_ping_retry_pending = {}
_ping_retry_attempts = {}
_ping_retry_worker_started = False
_ping_retry_overflow = 0
_ping_epoch_lock = threading.Lock()
_ping_epoch = 0


def invalidate_peer_ping_authorization():
    """Discard queued measurements from a withdrawn authorization epoch."""
    global _ping_epoch
    with _ping_epoch_lock:
        _ping_epoch += 1


def _current_ping_epoch():
    with _ping_epoch_lock:
        return _ping_epoch


def _ping_current_provenance(namespace):
    """Revalidate without collapsing SQLite contention into revoked consent."""
    from application import steam_observation_sync
    if namespace is None:
        return {'_directory_character': steam_observation_sync.capture_character_for_retry()}
    candidate = steam_observation_sync.capture_provenance_for_retry(namespace)
    if candidate:
        return {'_directory_character': candidate['character_id'], '_directory_origin': candidate['origin_key']}
    return {'_directory_character': False, '_directory_origin': False}


def _ping_task_key(task):
    event_id, sid, mode, _namespace, provenance, _average, epoch, _count = task
    return (event_id, sid, mode, provenance.get('_directory_character'), provenance.get('_directory_origin'), epoch)


def _ping_retry_worker():
    global _ping_retry_overflow
    while True:
        _ping_retry_wake.wait(.5)
        _ping_retry_wake.clear()
        now = time.monotonic()
        with _ping_retry_lock:
            overflow, _ping_retry_overflow = _ping_retry_overflow, 0
            for key, (task, retry_at) in list(_ping_retry_pending.items()):
                if now < retry_at:
                    continue
                try:
                    _ping_queue.put_nowait(task)
                except queue.Full:
                    break
                del _ping_retry_pending[key]
        if overflow:
            logging.getLogger(__name__).error('Measured peer ping retry backlog was full (%d deferred writes)', overflow)


def _defer_ping(task):
    """Keep a failed/full-queue measurement for later revalidation."""
    global _ping_retry_worker_started, _ping_retry_overflow
    key = _ping_task_key(task)
    with _ping_retry_lock:
        old = _ping_retry_pending.get(key)
        if old is None and len(_ping_retry_pending) >= 4096:
            _ping_retry_overflow += 1
            _ping_retry_wake.set()
            return False
        if old is None or old[0][-1] <= task[-1]:
            attempts = _ping_retry_attempts.get(key, 0) + 1
            _ping_retry_attempts[key] = attempts
            delay = min(30.0, .5 * 2 ** min(attempts - 1, 6))
            _ping_retry_pending[key] = (task, time.monotonic() + delay)
        if not _ping_retry_worker_started:
            threading.Thread(target=_ping_retry_worker, name='steam-peer-ping-retry', daemon=True).start()
            _ping_retry_worker_started = True
    _ping_retry_wake.set()
    return True


def _clear_ping_retry(task):
    key = _ping_task_key(task)
    with _ping_retry_lock:
        old = _ping_retry_pending.get(key)
        if old is not None and old[0][-1] <= task[-1]:
            del _ping_retry_pending[key]
            old = None
        if old is None:
            _ping_retry_attempts.pop(key, None)


def flush_pending_peer_pings(timeout=2.0):
    """Bound the wait at user-initiated stop/exit; never hold tracking locks."""
    deadline = time.monotonic() + max(0.0, min(float(timeout), 5.0))
    while True:
        with _ping_retry_lock:
            pending_retry = bool(_ping_retry_pending)
            # Keep the same retry -> queue order as the worker: checking
            # these separately could miss a task moving between the two.
            with _ping_queue.mutex:
                pending_queue = bool(_ping_queue.unfinished_tasks)
                if not pending_retry and not pending_queue:
                    return True
            # Give delayed retries one immediate opportunity at shutdown.
            for key, (task, _retry_at) in list(_ping_retry_pending.items()):
                _ping_retry_pending[key] = (task, 0.0)
        if time.monotonic() >= deadline:
            logging.getLogger(__name__).warning('Some measured peer pings remain pending at shutdown')
            return False
        _ping_retry_wake.set()
        time.sleep(.025)


def queue_active_peer_pings(timeout=.25):
    """Freeze current samples at shutdown without database I/O under the lock."""
    if not _lock.acquire(timeout=max(0.0, min(float(timeout), 1.0))):
        logging.getLogger(__name__).warning('Unable to snapshot active peer pings before shutdown')
        return False
    try:
        for session in (_arena, _pvp_encounter, _defense_ping_context):
            if session:
                for state in session.get('participants', {}).values():
                    _enqueue_session_ping(session, state)
        return True
    finally:
        _lock.release()


class _PingWriteBusy(BlockingIOError):
    """Selection or network settings are changing. Revalidate on retry."""


def _write_pending_ping(task):
    """Recheck consent/character under the normal synchronization guards."""
    event_id, sid, mode, namespace, provenance, average_ms, epoch, sample_count = task
    online = sys.modules.get('application.online_leaderboard')
    selection_guard = getattr(online, '_CHARACTER_SELECTION_LOCK', None)
    network_guard = getattr(online, '_LOCK', None)
    if not selection_guard or not network_guard:
        return False
    if not selection_guard.acquire(timeout=.1):
        raise _PingWriteBusy('character selection is busy')
    try:
        if not network_guard.acquire(timeout=.1):
            raise _PingWriteBusy('network settings are busy')
        try:
            # Selection, consent and origin cannot be changed through the
            # application's normal paths while these guards are held.
            if epoch != _current_ping_epoch() or _ping_current_provenance(namespace) != provenance:
                return False
            return store_steam_peer_ping(event_id, sid, mode, provenance, average_ms, sample_count)
        finally:
            network_guard.release()
    finally:
        selection_guard.release()


def _ping_worker():
    """Write captured measurements without holding the Steam history lock."""
    while True:
        task = _ping_queue.get()
        try:
            for attempt in range(3):
                try:
                    _write_pending_ping(task)
                    # A False result means the observation or authorization
                    # no longer matches; do not retry under another context.
                    _clear_ping_retry(task)
                    break
                except _PingWriteBusy:
                    # Do not keep the entire writer queue waiting for this
                    # setting. Deferred writes recheck the epoch and owner.
                    _defer_ping(task)
                    break
                except Exception:
                    if attempt == 2:
                        logging.getLogger(__name__).exception('Unable to persist measured peer ping')
                        _defer_ping(task)
                    else:
                        time.sleep(.25 * (attempt + 1))
        finally:
            _ping_queue.task_done()


def _enqueue_session_ping(session, state):
    """Freeze one peer's samples and enqueue a nonblocking, scoped write."""
    global _ping_worker_started
    if store_steam_peer_ping is None or not session or not state:
        return False
    mode, provenance = session.get('mode'), session.get('provenance')
    steam = state.get('steam') or {}
    epoch = _current_ping_epoch()
    if session.get('ping_epoch', epoch) != epoch:
        return False
    if (mode not in ('Arena', 'Invasion', 'Defense') or not isinstance(provenance, dict)
            or not isinstance(provenance.get('_directory_character'), str)
            or not provenance['_directory_character']
            or state.get('namespace') != session.get('namespace')
            or any(steam.get(key) != value for key, value in provenance.items())):
        return False
    event_id, sid = state.get('id'), steam.get('id')
    total, count = (session.get('ping_samples') or {}).get(event_id, (0, 0))
    if type(event_id) is not int or event_id <= 0 or not isinstance(sid, str) or type(count) is not int or count <= 0:
        return False
    queued = session.setdefault('ping_queued_counts', {})
    if queued.get(event_id, 0) >= count:
        return False
    value = math.floor(total / count + .5)
    task = (event_id, sid, mode, session.get('namespace'), dict(provenance), value, epoch, count)
    with _ping_worker_lock:
        if not _ping_worker_started:
            threading.Thread(target=_ping_worker, name='steam-peer-ping-save', daemon=True).start()
            _ping_worker_started = True
        try:
            _ping_queue.put_nowait(task)
        except queue.Full:
            if not _defer_ping(task):
                return False
    queued[event_id] = count
    return True


def _defense_ping_session(namespace, provenance):
    """Keep measured samples for one defense context across individual fights."""
    global _defense_ping_context
    current = _defense_ping_context
    epoch = _current_ping_epoch()
    if current and (current.get('namespace') != namespace or current.get('provenance') != provenance
                    or current.get('ping_epoch') != epoch):
        if current.get('ping_epoch') != epoch:
            _ping_gap_observations.update(state.get('id') for state in current.get('participants', {}).values())
        for state in current.get('participants', {}).values():
            _enqueue_session_ping(current, state)
        current = None
    if current is None:
        current = {'mode': 'Defense', 'namespace': namespace, 'provenance': dict(provenance or {}),
                   'participants': {}, 'ping_samples': {}, 'ping_queued_counts': {}, 'ping_epoch': epoch}
        _defense_ping_context = current
    return current


def _close_defense_ping_session():
    global _defense_ping_context
    current, _defense_ping_context = _defense_ping_context, None
    if current:
        for state in current.get('participants', {}).values():
            _enqueue_session_ping(current, state)


def _unknown_ping_session(namespace, provenance):
    """Hold measurements locally until the observation's mode is proved."""
    global _unknown_ping_context
    current = _unknown_ping_context
    epoch = _current_ping_epoch()
    if current and (current.get('namespace') != namespace or current.get('provenance') != provenance
                    or current.get('ping_epoch') != epoch):
        if current.get('ping_epoch') != epoch:
            _ping_gap_observations.update(state.get('id') for state in current.get('participants', {}).values())
        current = None
    if current is None:
        current = {'mode': 'Unknown', 'namespace': namespace, 'provenance': dict(provenance or {}),
                   'participants': {}, 'ping_samples': {}, 'ping_queued_counts': {}, 'ping_epoch': epoch}
        _unknown_ping_context = current
    return current


def _promote_unknown_ping_samples(session):
    """Move only same-observation samples into a now-proved combat mode."""
    global _unknown_ping_context
    if not session or session.get('mode') not in ('Arena', 'Invasion', 'Defense'):
        return []
    source, _unknown_ping_context = _unknown_ping_context, None
    if (not source or not session or source.get('namespace') != session.get('namespace')
            or source.get('provenance') != session.get('provenance')
            or source.get('ping_epoch') != session.get('ping_epoch')):
        return []
    promoted = []
    destination = session.setdefault('ping_samples', {})
    for sid, state in session.get('participants', {}).items():
        prior = source.get('participants', {}).get(sid)
        ident = state.get('id')
        if (not prior or prior.get('id') != ident or ident in _ping_gap_observations
                or ident in destination or ident not in source['ping_samples']):
            continue
        destination[ident] = source['ping_samples'][ident]
        promoted.append(state)
    return promoted


def _consume_session_host(session):
    global _last_finished_owner_revision
    evidence = session.get('host_evidence') if session else None
    if evidence is not None and evidence.last_revision is not None:
        _last_finished_owner_revision = evidence.last_revision


def previous_session_owner_revision():
    """Keep pre-combat presentation from reusing a finished lobby proof."""
    with _lock:
        return _last_finished_owner_revision


def _avatar_worker():
    while True:
        sid, event_id, revision, image, on_changed = _avatar_queue.get()
        try:
            changed = steam_avatar_store.save(sid, event_id, image)
        except Exception:
            logging.getLogger(__name__).exception('Unable to save a Steam avatar')
            with _lock:
                state = _known.get(sid)
                if state and state.get('id') == event_id and state.get('avatar_revision') == revision:
                    state.pop('avatar_revision', None)
        else:
            if changed and on_changed:
                try:
                    on_changed()
                except Exception:
                    logging.getLogger(__name__).exception('Unable to refresh Steam avatar presentation')
        finally:
            _avatar_queue.task_done()


def _queue_avatar(sid, event_id, revision, image, on_changed):
    global _avatar_worker_started
    with _avatar_worker_lock:
        if not _avatar_worker_started:
            threading.Thread(target=_avatar_worker, name='steam-avatar-save', daemon=True).start()
            _avatar_worker_started = True
    try:
        _avatar_queue.put_nowait((sid, event_id, revision, image, on_changed))
        return True
    except queue.Full:
        return False


def clear_history_transaction(operation):
    """Serialize clearing history with Steam observations and forget stale IDs."""
    global _arena, _pvp_encounter, _defense_world, _defense_ping_context, _unknown_ping_context, _defense_finalizing, _invasion_finalizing, _observation_available
    with _lock:
        # Invalidate queued names before the transaction, including if the
        # operation later fails, so a delayed write cannot cross a restore.
        names = sys.modules.get('application.steam_game_names')
        if names is not None:
            names.invalidate(clear_observations=True)
        result = operation()
        if result:
            invalidate_peer_ping_authorization()
            _consume_session_host(_arena)
            _consume_session_host(_pvp_encounter)
            _known.clear()
            _ping_gap_observations.clear()
            _arena = None
            _pvp_encounter = None
            _defense_world = None
            _defense_ping_context = None
            _unknown_ping_context = None
            _defense_finalizing = None
            _invasion_finalizing = None
            _observation_available = False
        return result


def character_changed():
    """Forget live peer associations after a confirmed character switch.

    Persisted events and queued avatar writes remain intact. A peer still
    connected at the next observation becomes a new encounter for the newly
    selected character, rather than modifying an earlier character's event.
    """
    global _arena, _pvp_encounter, _defense_world, _defense_ping_context, _unknown_ping_context, _defense_finalizing, _invasion_finalizing, _observation_available
    names = sys.modules.get('application.steam_game_names')
    if names is not None:
        names.invalidate(clear_observations=True)
    invalidate_peer_ping_authorization()
    with _lock:
        _retry_pending_defense_revocations()
        _retry_pending_defense_deaths()
        _retry_pending_pvp_revocations()
        _retry_pending_pvp_writes()
        _consume_session_host(_arena)
        _consume_session_host(_pvp_encounter)
        _known.clear()
        _ping_gap_observations.clear()
        _arena = None
        _pvp_encounter = None
        _defense_world = None
        _defense_ping_context = None
        _unknown_ping_context = None
        _defense_finalizing = None
        _invasion_finalizing = None
        _observation_available = False

def _clean(peer):
    sid = str(peer.get('id', ''))
    if len(sid) != 17 or not sid.isascii() or not sid.isdigit():
        return None
    name = str(peer.get('name') or sid).strip()[:128] or sid
    item = {'id':sid, 'name':name, 'country_code':peer.get('country_code')}
    if type(peer.get('steam_friend')) is bool:
        item['steam_friend'] = peer['steam_friend']
    return item


def _directory_character():
    try:
        from application import steam_observation_sync
        return steam_observation_sync.capture_character()
    except Exception:
        return False


def _directory_metadata(namespace):
    if namespace is None:
        return {'_directory_character': _directory_character()}
    try:
        from application import steam_observation_sync
        candidate = steam_observation_sync.capture_provenance(namespace)
        if candidate:
            return {'_directory_character': candidate['character_id'], '_directory_origin': candidate['origin_key']}
    except Exception:
        pass
    return {'_directory_character': False, '_directory_origin': False}


def _namespace(namespace):
    namespace = active_namespace() if namespace is None else namespace
    return None if namespace.origin is None else namespace


def _record_peer(item, mode, namespace):
    # Freeze the empty modern stream in the initial transaction. Otherwise
    # the asynchronous directory sender could observe an apparent arrival
    # between record_detection's notification and a subsequent marker write.
    if (mode in ('Defense', 'Invasion') and 'pvp_events' not in item
            and '_pvp_events_scope' not in item
            and all(isinstance(item.get(key), str) and item[key]
                    for key in ('_directory_character', '_directory_origin'))):
        item.update(pvp_events=[], _pvp_events_scope='pvp_event_v1')
    message = 'Joueur Steam rencontré : ' + item['name']
    if namespace is None:
        return record_detection(message, mode, 'steam_encounter', item)
    return record_detection(message, mode, 'steam_encounter', item, namespace=namespace)


def live_game_name_candidates(names):
    """Resolve live OCR bindings to current history IDs while holding the history lock."""
    if not isinstance(names, dict):
        return []
    with _lock:
        return [(state['id'], sid, value[0], value[1], state.get('namespace'),
                 {key: state['steam'].get(key) for key in ('_directory_character', '_directory_origin')})
                for sid, value in names.items()
                if (state := _known.get(sid)) and type(state.get('id')) is int
                and state['id'] > 0 and state.get('steam', {}).get('id') == sid
                and isinstance(value, tuple) and len(value) == 2]


def _mark_active_pvp_observation(state, *, promote_mode=None):
    """Publish an empty event list for a new authorized PvP observation."""
    if not state or (promote_mode or state.get('mode')) not in ('Defense', 'Invasion') or mark_pvp_observation is None:
        return False
    item = state.get('steam') or {}
    if item.get('_pvp_events_scope') == 'pvp_event_v1' and promote_mode is None:
        return False
    provenance = {key: item.get(key) for key in ('_directory_character', '_directory_origin')}
    if not all(isinstance(value, str) and value for value in provenance.values()):
        return False
    try:
        result = mark_pvp_observation(provenance, state.get('id'), item.get('id'), promote_mode=promote_mode)
    except Exception:
        logging.getLogger(__name__).exception('Unable to mark the active PvP observation')
        return False
    if result is None:
        return False
    state['steam'] = result
    if promote_mode is not None:
        state['mode'] = promote_mode
    return True


def _has_pvp_network_candidate(state):
    item = state.get('steam') or {}
    return (mark_pvp_observation is not None
            and all(isinstance(item.get(key), str) and item[key]
                    for key in ('_directory_character', '_directory_origin')))


def _revoke_live_defense(session, *, host=False, role=False, event_ids=None):
    """Withdraw only provisional evidence created for this exact defense."""
    if not session or session.get('mode') != 'Defense':
        return
    for event_id, state in list(session.get('live_proofs', {}).items()):
        if event_ids is not None and event_id not in event_ids:
            continue
        previous = dict(state.get('steam') or {})
        remove_host = host and previous.get('_session_host_scope') == _LIVE_DEFENSE_SCOPE
        remove_role = role and previous.get('_peer_role_scope') == _LIVE_DEFENSE_SCOPE
        item = without_revoked_evidence(previous, host=host, role=role)
        if item != previous:
            provenance = session.get('provenance') or {}
            namespace = session.get('namespace')
            same_context = (namespace is not None and isinstance(provenance.get('_directory_character'), str)
                            and isinstance(provenance.get('_directory_origin'), str)
                            and all(previous.get(key) == value for key, value in provenance.items())
                            and _directory_metadata(namespace) == provenance)
            try:
                if same_context and revoke_live_defense_evidence is not None:
                    saved, fresh = revoke_live_defense_evidence(event_id, provenance, host=remove_host, role=remove_role)
                    if saved and fresh is not None:
                        item = fresh
                else:
                    saved = same_context and update_detection(event_id, 'Joueur Steam rencontré : ' + item['name'], 'Defense', item)
            except Exception:
                saved = False
                logging.getLogger(__name__).exception('Unable to revoke live defense evidence')
            if not saved:
                pending = _pending_live_revocations.setdefault(event_id, {'state': state, 'host': False, 'role': False,
                                                                           'namespace': namespace, 'provenance': dict(provenance)})
                newly_pending = (remove_host and not pending['host']) or (remove_role and not pending['role'])
                pending['host'] |= remove_host
                pending['role'] |= remove_role
                sync = sys.modules.get('application.steam_observation_sync')
                if sync is not None and newly_pending:
                    try:
                        sync.notify(event_id)
                    except Exception:
                        logging.getLogger(__name__).exception('Unable to queue defense evidence revocation')
                continue
            state['steam'] = item
            current = _known.get(item.get('id'))
            if current and current.get('id') == event_id:
                current['steam'] = item
        pending = _pending_live_revocations.get(event_id)
        if pending:
            if host:
                pending['host'] = False
            if role:
                pending['role'] = False
            if not pending['host'] and not pending['role']:
                _pending_live_revocations.pop(event_id, None)


def _retry_pending_defense_revocations():
    for event_id, pending in list(_pending_live_revocations.items()):
        temporary = {'mode': 'Defense', 'live_proofs': {event_id: pending['state']},
                     'namespace': pending['namespace'], 'provenance': pending['provenance']}
        _revoke_live_defense(temporary, host=pending['host'], role=pending['role'])


def _retry_pending_invasion_deaths():
    _retry_pending_invasion_host_revocations()
    if append_invasion_cooperator_death is None:
        return set()
    committed = set()
    for death_id, pending in list(_pending_invasion_deaths.items()):
        if _directory_metadata(pending['namespace']) != pending['provenance']:
            continue
        try:
            item = append_invasion_cooperator_death(pending['provenance'], pending['record'])
        except Exception:
            logging.getLogger(__name__).exception('Unable to persist invasion participant result')
            continue
        if item is not None:
            state = pending['state']
            state.update(steam=item, mode='Invasion')
            current = _known.get(item.get('id'))
            if current and current.get('id') == state['id']:
                current.update(steam=item, mode='Invasion')
            _pending_invasion_deaths.pop(death_id, None)
            committed.add(death_id)
    return committed


def _retry_pending_invasion_host_revocations():
    if revoke_invasion_death_host is None:
        return
    for event_id, pending in list(_pending_invasion_host_revocations.items()):
        try:
            item = revoke_invasion_death_host(pending['provenance'], event_id, pending['steam_id'])
        except Exception:
            logging.getLogger(__name__).exception('Unable to revoke invasion host')
            continue
        if item is not None:
            state = pending['state']
            state.update(steam=item)
            current = _known.get(item.get('id'))
            if current and current.get('id') == event_id:
                current.update(steam=item)
            _pending_invasion_host_revocations.pop(event_id, None)


def _invalidate_invasion_death_hosts(session):
    if not session or session.get('mode') != 'Invasion':
        return
    for death_id, pending in list(_pending_invasion_deaths.items()):
        if pending.get('session') is session:
            _pending_invasion_deaths.pop(death_id, None)
    for death_id, pending in list(session.get('pvp_host_events', {}).items()):
        _pending_pvp_correlations.pop(death_id, None)
        _pending_pvp_writes.pop(death_id, None)
        _pending_pvp_revocations[death_id] = pending
    for death_id, pending in list(_pending_pvp_writes.items()):
        if pending.get('session') is session and pending.get('host'):
            _pending_pvp_correlations.pop(death_id, None)
            _pending_pvp_writes.pop(death_id, None)
            _pending_pvp_revocations[death_id] = pending
    for death_id, pending in list(_pvp_terminal_events.items()):
        if pending.get('session') is session and pending.get('host'):
            _pvp_terminal_events.pop(death_id, None)
            _pending_pvp_revocations[death_id] = pending
    session['pvp_host_events'] = {}
    _retry_pending_pvp_revocations()
    for event_id, state in session.get('invasion_host_events', {}).items():
        _pending_invasion_host_revocations[event_id] = {
            'provenance': dict(session.get('provenance') or {}),
            'steam_id': state.get('steam', {}).get('id'), 'state': state}
    session['invasion_host_events'] = {}
    _retry_pending_invasion_host_revocations()


def _retry_pending_defense_deaths():
    _retry_pending_invasion_deaths()
    committed = set()
    if append_defense_participant_results is None:
        return committed
    for death_id, pending in list(_pending_defense_deaths.items()):
        if _directory_metadata(pending['namespace']) != pending['provenance']:
            continue
        try:
            updated = append_defense_participant_results(pending['provenance'], pending['records'])
        except Exception:
            logging.getLogger(__name__).exception('Unable to persist defense participant result')
            continue
        if updated is not None:
            committed.add(death_id)
            for event_id, item in updated.items():
                state = pending['states'].get(event_id)
                if state:
                    state['steam'] = item
                    current = _known.get(item.get('id'))
                    if current and current.get('id') == event_id:
                        current['steam'] = item
        # A missing or changed history event fails closed; the death must not
        # be moved to another participant or character.
        _pending_defense_deaths.pop(death_id, None)
    return committed


def record_defense_death(token, evidence, *, sighting=None, sighting_reference=None,
                         event_id=None, occurred_at=None):
    """Record an already validated OCR death and its exact live participants."""
    supplied_event_id = event_id
    if token is None or not isinstance(evidence, dict):
        return False
    with _lock:
        _retry_pending_defense_deaths()
        world = _defense_world
        finalizing = False
        if (not world and _defense_finalizing and time.monotonic() <= _defense_finalizing['deadline']):
            world = _defense_finalizing['world']
            finalizing = True
        if (not world or world.get('role_token') is not token or world.get('mode') != 'Defense'
                or world.get('observation_gap') or world.get('live_invalid') or world.get('role_uncertain')
                or not _observation_available or append_defense_participant_results is None):
            return False
        namespace, provenance = world.get('namespace'), world.get('provenance') or {}
        peers, invader, allies = evidence.get('peers'), evidence.get('invader_id'), evidence.get('allies')
        departed = evidence.get('departed') is True
        unidentified = evidence.get('unidentified') is True
        if (namespace is None or not isinstance(provenance.get('_directory_character'), str)
                or not isinstance(provenance.get('_directory_origin'), str)
                or _directory_metadata(namespace) != provenance
                or not isinstance(peers, (set, frozenset)) or peers != set(_known)
                or (not unidentified and (not isinstance(invader, str) or (not departed and invader not in peers)))
                or (unidentified and (invader is not None or departed or finalizing))
                or (finalizing and not departed)
                or not isinstance(allies, (list, tuple))):
            return False
        if (not isinstance(sighting_reference, tuple) or len(sighting_reference) != 4
                or type(sighting_reference[0]) is not int or sighting_reference[0] <= 0
                or sighting_reference[1] != provenance['_directory_character']
                or (sighting_reference[2] is not None and
                    (type(sighting_reference[2]) is not int or sighting_reference[2] <= 0))):
            return False
        sighting_id, previous_sighting = sighting_reference[0], sighting_reference[2]
        try:
            stamp = sighting_reference[3]
            timestamp_format = '%Y-%m-%d %H:%M:%S.%f' if isinstance(stamp, str) and '.' in stamp else '%Y-%m-%d %H:%M:%S'
            recorded_at = datetime.strptime(stamp, timestamp_format).timestamp()
        except (ValueError, TypeError, OverflowError, OSError):
            return False
        if not world.get('world_started_at') or not world['world_started_at'] <= recorded_at <= time.time() + 5:
            return False
        if (unidentified and (not isinstance(sighting, dict) or sighting.get('mode') != 'Defense'
                              or sighting.get('relation') != 'opponent' or sighting.get('role') != 'invader'
                              or sighting.get('event') != 'died' or not allies)):
            return False
        if departed:
            departed_at, previous_peers = evidence.get('departed_at'), evidence.get('previous_peers')
            now = time.monotonic()
            if (isinstance(departed_at, bool) or not isinstance(departed_at, (int, float))
                    or not math.isfinite(departed_at) or not 0 <= now - departed_at <= 15
                    or not isinstance(previous_peers, (set, frozenset)) or invader not in previous_peers
                    or invader in peers or not peers <= previous_peers - {invader}):
                return False
        selected = [] if unidentified else [(invader, 'invader')]
        seen = set() if unidentified else {invader}
        for pair in allies:
            if (not isinstance(pair, (list, tuple)) or len(pair) != 2 or pair[1] not in ('ally', 'hunter')
                    or pair[0] not in peers or pair[0] in seen):
                return False
            seen.add(pair[0])
            selected.append((pair[0], pair[1]))
        states = {}
        for ident, _role in selected:
            state = world.get('participants', {}).get(ident)
            current = _known.get(ident)
            item = state.get('steam') if isinstance(state, dict) else None
            event_id = state.get('id') if isinstance(state, dict) else None
            if (not isinstance(item, dict) or item.get('id') != ident or type(event_id) is not int or event_id <= 0
                    or ((ident != invader or not departed) and (not current or current.get('id') != event_id))
                    or (ident == invader and departed and current is not None)
                    or state.get('namespace') != namespace
                    or state.get('mode') not in ('Unknown', 'Defense')
                    or any(item.get(key) != value for key, value in provenance.items())):
                return False
            states[event_id] = state
        death_key = None
        if not unidentified:
            invader_event = world['participants'][invader]['id']
            if (world.get('role_evidence', {}).get(invader) != invader_event
                    or invader in world.get('role_rejected', ())):
                return False
            death_key = (invader, invader_event)
        recorded_sightings = world.setdefault('recorded_death_sightings', set())
        if (death_key is not None and death_key in world.setdefault('recorded_deaths', set())):
            recorded_sightings.add(sighting_id)
            return False
        if unidentified and previous_sighting is not None and previous_sighting not in recorded_sightings:
            # A repeated OCR notification from an earlier world is not proof
            # of a new death. A confirmed intervening arrival clears this link.
            recorded_sightings.add(sighting_id)
            return False
        if sighting_id in recorded_sightings or previous_sighting in recorded_sightings:
            recorded_sightings.add(sighting_id)
            return False
        try:
            parsed = uuid.uuid4() if supplied_event_id is None else uuid.UUID(supplied_event_id)
            if parsed.version != 4 or (supplied_event_id is not None and str(parsed) != supplied_event_id):
                return False
            stamp = (datetime.now(timezone.utc) if occurred_at is None
                     else datetime.fromtimestamp(occurred_at, timezone.utc))
            death_id = str(parsed)
            occurred_at = stamp.strftime('%Y-%m-%dT%H:%M:%SZ')
        except (ValueError, TypeError, OverflowError, OSError, AttributeError):
            return False
        records = []
        for ident, role in selected:
            event_id = world['participants'][ident]['id']
            records.append({'event_id': event_id, 'steam_id': ident, 'result': {
                'event_id': death_id, 'role': role, 'outcome': 'defeat' if role == 'invader' else 'victory',
                'basis': 'defense_death_inference_v1', 'occurred_at': occurred_at}})
        if death_key is not None:
            world.setdefault('recorded_deaths', set()).add(death_key)
        recorded_sightings.add(sighting_id)
        _pending_defense_deaths[death_id] = {'namespace': namespace, 'provenance': dict(provenance),
                                             'records': records, 'states': states}
        return death_id in _retry_pending_defense_deaths()


def _pvp_session_for_mode(mode):
    if mode == 'Defense':
        if _defense_world:
            return _defense_world
        if _defense_finalizing and time.monotonic() <= _defense_finalizing['deadline']:
            return _defense_finalizing['world']
        return None
    if mode == 'Invasion':
        if _pvp_encounter:
            return _pvp_encounter
        if _invasion_finalizing and time.monotonic() <= _invasion_finalizing['deadline']:
            return _invasion_finalizing['session']
    return None


def _write_frozen_pvp_death(pending):
    """Publish an event using only roles and presence frozen at its death."""
    if append_pvp_events is None:
        return False
    session = pending['session']
    namespace, provenance = session.get('namespace'), session.get('provenance') or {}
    if pending.get('host') and (not session.get('host_evidence') or session['host_evidence'].invalid):
        return False
    owner = pending.get('local_character')
    if not isinstance(owner, str) or not owner:
        return False
    roles, states = pending['roles'], pending['states']
    subject = pending.get('subject')
    subject_ref = None
    if subject is not None:
        state = states.get(subject)
        if not state or type(state.get('id')) is not int:
            return False
        subject_ref = (state['id'], subject)
    host = pending.get('host')
    host_ref = None
    if host is not None:
        state = states.get(host)
        if not state or type(state.get('id')) is not int:
            return False
        host_ref = (state['id'], host)
    peers = []
    for ident, info in roles.items():
        state = states.get(ident)
        if not state or type(state.get('id')) is not int or state['id'] <= 0:
            return False
        role = pending['subject_role'] if ident == subject else info['role']
        peers.append({'steam_id': ident, 'role': role,
                      'since': state.get('first_seen_at'),
                      'survives_subject': bool(info.get('survives_subject'))})
    try:
        projected = project_event(event_id=pending['event_id'], event_type=pending.get('event_type', 'death'),
                                  occurred_at=pending['occurred_at'],
                                  reporter={'role': 'host' if session['mode'] == 'Defense' else 'invader',
                                            'since': session.get('world_started_at'),
                                            'survives_subject': session['mode'] == 'Invasion'},
                                  peers=peers, subject_role=pending['subject_role'],
                                  subject_steam_id=subject,
                                  subject_is_reporter=pending.get('subject_is_reporter', False),
                                  reason=pending.get('reason'))
        records = [{'event_id': states[ident]['id'], 'steam_id': ident, 'result': event}
                   for ident, event in projected.items()]
        if not records:
            return False
        local = append_pvp_events({'_local_character': owner}, records,
                                  subject_ref=subject_ref, host_ref=host_ref)
        if local is None:
            return False
        updated = local
        network_required = (namespace is not None and isinstance(provenance.get('_directory_character'), str)
                            and provenance.get('_directory_character') == owner
                            and isinstance(provenance.get('_directory_origin'), str)
                            and _directory_metadata(namespace) == provenance)
        network = None
        if network_required:
            network = append_pvp_events(provenance, records, subject_ref=subject_ref, host_ref=host_ref)
            if network is not None:
                updated = network
        for ident, state in states.items():
            item = updated.get(state.get('id'))
            if item is not None:
                state['steam'] = item
                current = _known.get(ident)
                if current and current.get('id') == state.get('id'):
                    current['steam'] = item
            _enqueue_session_ping(session, state)
        if pending.get('host') and session.get('mode') == 'Invasion':
            # A contradiction may invalidate both the host and inferred roles.
            session.setdefault('pvp_host_events', {})[pending['event_id']] = pending
            if network_required:
                for state in states.values():
                    session.setdefault('invasion_host_events', {})[state['id']] = state
        return not network_required or network is not None
    except Exception:
        logging.getLogger(__name__).exception('Unable to persist general PvP event')
        return False


def _retry_pending_pvp_writes():
    for event_id, pending in list(_pending_pvp_writes.items()):
        if _write_frozen_pvp_death(pending):
            _pending_pvp_writes.pop(event_id, None)


def _retry_pending_pvp_revocations():
    if revoke_pvp_events is None:
        return
    for event_id, pending in list(_pending_pvp_revocations.items()):
        records = [{'event_id': state['id'], 'steam_id': ident, 'pvp_event_id': event_id}
                   for ident, state in pending['states'].items()]
        if not records:
            _pending_pvp_revocations.pop(event_id, None)
            continue
        session = pending['session']
        provenance = session.get('provenance') or {}
        try:
            local = revoke_pvp_events({'_local_character': pending['local_character']}, records)
            if local is None:
                continue
            network = local
            if (isinstance(provenance.get('_directory_character'), str)
                    and provenance.get('_directory_character') == pending['local_character']
                    and isinstance(provenance.get('_directory_origin'), str)):
                network = revoke_pvp_events(provenance, records)
                if network is None:
                    continue
            for ident, state in pending['states'].items():
                fresh = network.get(state.get('id'))
                if fresh is not None:
                    state['steam'] = fresh
                    current = _known.get(ident)
                    if current and current.get('id') == state.get('id'):
                        current['steam'] = fresh
            _pending_pvp_revocations.pop(event_id, None)
        except Exception:
            logging.getLogger(__name__).exception('Unable to revoke PvP event evidence')


def pending_pvp_revocation(metadata, character_id, event_id):
    """Keep stale event arrays off the wire until exact revocation commits."""
    with _lock:
        for pending in _pending_pvp_revocations.values():
            if (pending.get('local_character') == character_id
                    and any(state.get('id') == event_id for state in pending.get('states', {}).values())):
                return True
        return False


def _pending_host_from_snapshot_locked(session, namespace, peers, roles, witness, *, subject, subject_role):
    """Reconcile an incoming snapshot with the same already-proven owner."""
    if not isinstance(witness, dict):
        return None
    candidate, revision, seen_at = (witness.get(key) for key in ('peer_id', 'revision', 'seen_at'))
    proof = session.get('host_evidence')
    now = time.time()
    current = _known.get(candidate) if isinstance(candidate, str) else None
    state = session.get('participants', {}).get(candidate) if isinstance(candidate, str) else None
    candidate_role = roles.get(candidate, {}) if isinstance(candidate, str) else {}
    if (isinstance(candidate, str) and candidate in peers and isinstance(current, dict) and isinstance(state, dict)
            and isinstance(candidate_role, dict) and candidate_role.get('role') == 'unknown'
            and not any(isinstance(role, dict) and role.get('role') == 'host' for role in roles.values())
            and proof and not proof.invalid and not proof.departed and not proof.expired
            and proof.kind == 'peer' and proof.peer_id == candidate
            and type(revision) is int and revision > 0 and revision == getattr(proof, 'revision', None)
            and isinstance(seen_at, (int, float)) and not isinstance(seen_at, bool)
            and math.isfinite(seen_at) and proof.seen_at is not None
            and proof.seen_at <= seen_at <= now + 5 and -5 <= now - seen_at
            and -5 <= now - proof.seen_at
            and current.get('id') == state.get('id') == proof.peer_event_id
            and state.get('namespace') == namespace
            and (subject is None or (subject == candidate) == (subject_role == 'host'))):
        return candidate
    return None


def record_pvp_death(token, evidence, *, sighting, sighting_reference, event_id, occurred_at):
    """Record all proved participants without copying the reporter's result."""
    if not isinstance(evidence, dict) or not isinstance(sighting, dict):
        return False
    mode, raw_role = sighting.get('mode'), sighting.get('role')
    subject_role = 'ally' if raw_role in ('ally', 'cooperator') else raw_role
    if (sighting.get('event') != 'died' or subject_role not in ('invader', 'ally', 'hunter')
            or mode not in ('Defense', 'Invasion')
            or (mode == 'Defense' and (raw_role, sighting.get('relation')) not in
                (('invader', 'opponent'), ('ally', 'ally'), ('hunter', 'ally')))
            or (mode == 'Invasion' and (raw_role, sighting.get('relation')) not in
                (('invader', 'coinvader'), ('cooperator', 'opponent'), ('hunter', 'opponent')))):
        return False
    with _lock:
        session = _pvp_session_for_mode(mode)
        if (not session or session.get('role_token') is not token or session.get('observation_gap')
                or not _observation_available or session.get('mode') != mode):
            return False
        provenance, namespace = session.get('provenance') or {}, session.get('namespace')
        if (not isinstance(sighting_reference, tuple) or len(sighting_reference) != 4
                or not isinstance(sighting_reference[1], str) or not sighting_reference[1]
                or type(sighting_reference[0]) is not int or sighting_reference[0] <= 0
                or (sighting_reference[2] is not None and
                    (type(sighting_reference[2]) is not int or sighting_reference[2] <= 0))):
            return False
        try:
            stamp = sighting_reference[3]
            fmt = '%Y-%m-%d %H:%M:%S.%f' if isinstance(stamp, str) and '.' in stamp else '%Y-%m-%d %H:%M:%S'
            recorded_at = datetime.strptime(stamp, fmt).timestamp()
            parsed = uuid.UUID(event_id)
            if (parsed.version != 4 or str(parsed) != event_id
                    or isinstance(occurred_at, bool) or not isinstance(occurred_at, (int, float))
                    or not math.isfinite(occurred_at) or not session.get('world_started_at')
                    or not session['world_started_at'] <= recorded_at <= occurred_at + 5
                    or not -5 <= time.time() - occurred_at <= 30):
                return False
        except (ValueError, TypeError, OverflowError, OSError, AttributeError):
            return False
        seen_sightings = session.setdefault('pvp_sighting_ids', set())
        if sighting_reference[0] in seen_sightings or sighting_reference[2] in seen_sightings:
            seen_sightings.add(sighting_reference[0])
            return False
        peer_ids, roles = evidence.get('peers'), evidence.get('roles')
        subject, host, departed = (evidence.get('subject_steam_id'), evidence.get('host_id'),
                                   evidence.get('departed_subject'))
        allowed_peers = set(peer_ids) if isinstance(peer_ids, frozenset) else set()
        if departed is not None:
            if ((mode, subject_role) not in (('Defense', 'invader'), ('Invasion', 'ally'))
                    or not isinstance(departed, dict)
                    or not isinstance(subject, str) or subject in allowed_peers
                    or not isinstance(departed.get('peers'), (set, frozenset))
                    or subject not in departed['peers'] or not allowed_peers <= set(departed['peers']) - {subject}
                    or isinstance(departed.get('at'), bool) or not isinstance(departed.get('at'), (int, float))
                    or not math.isfinite(departed['at']) or not 0 <= time.monotonic() - departed['at'] <= 15):
                return False
            allowed_peers.add(subject)
        if (not isinstance(peer_ids, frozenset) or peer_ids != frozenset(_known)
                or not isinstance(roles, dict) or not roles or not set(roles).issubset(allowed_peers)):
            return False
        if subject is not None and subject not in roles:
            return False
        if mode == 'Invasion' and host is None:
            host = _pending_host_from_snapshot_locked(session, namespace, peer_ids, roles,
                evidence.get('pending_host_witness'), subject=subject, subject_role=subject_role)
            if host is not None:
                roles = dict(roles)
                roles[host] = {'role': 'host', 'survives_subject': True}
        if host is not None:
            if mode != 'Invasion' or host not in roles or roles[host].get('role') != 'host':
                return False
            host_proof = session.get('host_evidence')
            if (not host_proof or host_proof.invalid or host_proof.departed or host_proof.expired
                    or host_proof.kind != 'peer' or host_proof.peer_id != host
                    or not _known[host] or host_proof.peer_event_id != _known[host].get('id')
                    or host_proof.seen_at is None or time.time() - host_proof.seen_at < -5):
                return False
        states = {}
        for ident in roles:
            state = session.get('participants', {}).get(ident)
            is_departed = departed is not None and ident == subject
            if (not state or (not is_departed and
                    (not _known.get(ident) or state.get('id') != _known[ident].get('id')))
                    or (is_departed and ident in _known)
                    or state.get('namespace') != namespace):
                return False
            states[ident] = state
        pending = {'session': session, 'event_id': event_id, 'occurred_at': occurred_at,
                   'subject_role': subject_role, 'subject': subject, 'roles': dict(roles),
                   'states': states, 'host': host, 'deadline': time.monotonic() + 30,
                   'local_character': sighting_reference[1]}
        seen_sightings.add(sighting_reference[0])
        # Retain even when no identified peer can receive an initial line:
        # the later Steam departure may resolve the victim and host victory.
        if subject is None:
            for old_id, old in list(_pending_pvp_correlations.items()):
                if time.monotonic() > old['deadline']:
                    _pending_pvp_correlations.pop(old_id, None)
            if len(_pending_pvp_correlations) >= 64:
                return False
            _pending_pvp_correlations[event_id] = pending
        if not _write_frozen_pvp_death(pending):
            _pending_pvp_writes[event_id] = pending
        return True


def resolve_pvp_death_correlation(match):
    """Complete the original event, never create a second death or UUID."""
    if not isinstance(match, dict) or not isinstance(match.get('receipt'), str):
        return False
    with _lock:
        pending = _pending_pvp_correlations.pop(match['receipt'], None)
        if not pending or time.monotonic() > pending['deadline']:
            return False
        session, ident = pending['session'], match.get('steam_id')
        if (session is not _pvp_session_for_mode(session.get('mode'))
                or session.get('observation_gap') or ident not in pending['states']
                or match.get('death_peers') != frozenset(pending['roles'])
                or match.get('role') not in ('invader', 'ally', 'hunter', 'cooperator')):
            return False
        if ('ally' if match['role'] == 'cooperator' else match['role']) != pending['subject_role']:
            return False
        if (pending['host'] and (not session.get('host_evidence') or session['host_evidence'].invalid)):
            return False
        pending['subject'] = ident
        if not _write_frozen_pvp_death(pending):
            _pending_pvp_writes[pending['event_id']] = pending
            return False
        _pending_pvp_writes.pop(pending['event_id'], None)
        return True


def _prepare_pvp_terminal_locked(token, evidence, *, event_type, subject_role,
                                 subject_is_reporter, subject_steam_id, reason,
                                 event_id, occurred_at):
    """Freeze a terminal event while the caller owns the history lock."""
    if not isinstance(evidence, dict) or type(subject_is_reporter) is not bool:
        return None
    session = _pvp_encounter
    if (not session or session.get('role_token') is not token) and _defense_world:
        session = _defense_world
    if (not session or session.get('role_token') is not token or session.get('observation_gap')
            or not _observation_available or session.get('mode') not in ('Defense', 'Invasion')):
        return None
    mode, namespace = session['mode'], session.get('namespace')
    peers, roles = evidence.get('peers'), evidence.get('roles')
    if (not isinstance(peers, frozenset) or peers != frozenset(_known)
            or not isinstance(roles, dict) or not roles or set(roles) != set(peers)):
        return None
    host = evidence.get('host_id')
    witness = evidence.get('pending_host_witness')
    if mode == 'Invasion' and host is None and isinstance(witness, dict):
        # A new Steam snapshot can arrive immediately before this callback,
        # while history is still validating it. Compare the incoming owner
        # and revision to the already proven session owner; matching peer IDs
        # alone are not enough because ownership may have changed.
        host = _pending_host_from_snapshot_locked(session, namespace, peers, roles, witness,
            subject=subject_steam_id, subject_role=subject_role)
        if host is not None:
            roles = dict(roles)
            roles[host] = {'role': 'host', 'survives_subject': True}
            if subject_role == 'host' and not subject_is_reporter and subject_steam_id is None:
                subject_steam_id = host
    if host is not None:
        proof = session.get('host_evidence')
        if (mode != 'Invasion' or host not in roles or roles[host].get('role') != 'host'
                or not proof or proof.invalid or proof.departed or proof.expired
                or proof.kind != 'peer' or proof.peer_id != host
                or proof.peer_event_id != _known[host].get('id')
                or proof.seen_at is None or time.time() - proof.seen_at < -5):
            return None
    if (subject_is_reporter and subject_steam_id is not None
            or subject_steam_id is not None and subject_steam_id not in roles):
        return None
    try:
        from application import character_data_scope
        owner = character_data_scope.current_character(namespace=namespace)
    except Exception:
        return None
    if not isinstance(owner, str) or not owner:
        return None
    states = {}
    for ident in roles:
        state = session.get('participants', {}).get(ident)
        if (not state or not _known.get(ident) or state.get('id') != _known[ident].get('id')
                or state.get('namespace') != namespace):
            return None
        states[ident] = state
    pending = {'session': session, 'event_id': event_id, 'event_type': event_type,
               'occurred_at': occurred_at, 'subject_role': subject_role,
               'subject': subject_steam_id, 'subject_is_reporter': subject_is_reporter,
               'reason': reason, 'roles': dict(roles), 'states': states, 'host': host,
               'deadline': time.monotonic() + 35, 'local_character': owner}
    return pending


def record_pvp_terminal_event(token, evidence, *, event_type, subject_role,
                              subject_is_reporter, subject_steam_id, reason,
                              event_id, occurred_at):
    """Record an explicitly recognized own/host death or neutral return."""
    with _lock:
        pending = _prepare_pvp_terminal_locked(token, evidence, event_type=event_type,
            subject_role=subject_role, subject_is_reporter=subject_is_reporter,
            subject_steam_id=subject_steam_id, reason=reason, event_id=event_id, occurred_at=occurred_at)
        if not pending:
            return False
        if not _write_frozen_pvp_death(pending):
            _pending_pvp_writes[event_id] = pending
            return False
        for old_id, old in list(_pvp_terminal_events.items()):
            if time.monotonic() > old['deadline']:
                _pvp_terminal_events.pop(old_id, None)
        _pvp_terminal_events[event_id] = pending
        return True


def stage_pvp_terminal_event(token, evidence, *, event_type, subject_role,
                             subject_is_reporter, subject_steam_id, reason,
                             event_id, occurred_at):
    """Freeze a return or possible exit without publishing prematurely."""
    if event_type not in ('return', 'departure') or reason is not None:
        return False
    with _lock:
        pending = _prepare_pvp_terminal_locked(token, evidence, event_type=event_type,
            subject_role=subject_role, subject_is_reporter=subject_is_reporter,
            subject_steam_id=subject_steam_id, reason=reason, event_id=event_id, occurred_at=occurred_at)
        if not pending:
            return False
        for old_id, old in list(_pvp_staged_terminal_events.items()):
            if time.monotonic() > old['deadline']:
                _pvp_staged_terminal_events.pop(old_id, None)
        _pvp_staged_terminal_events[event_id] = pending
        return True


def commit_pvp_terminal_event(event_id, *, reason=None):
    """Publish a frozen return/exit after its ambiguity window."""
    with _lock:
        pending = _pvp_staged_terminal_events.pop(event_id, None)
        if not pending or time.monotonic() > pending['deadline'] or pending['session'].get('observation_gap'):
            return False
        session = pending['session']
        same = (_pvp_encounter is session or _pvp_session_for_mode(session['mode']) is session)
        if session['mode'] == 'Defense':
            same |= _pvp_session_for_mode('Defense') is (session.get('defense_world') or session)
        if not same:
            return False
        if reason is not None:
            if pending['event_type'] != 'departure' or reason not in ('left', 'dismissed', 'disconnected', 'game_closed', 'connection_error'):
                return False
            pending['reason'] = reason
        host_proof = pending['session'].get('host_evidence')
        if pending['host'] and (not host_proof or host_proof.invalid):
            # A now-contradicted lobby owner cannot remain a host claim, but
            # a neutral Steam departure/return can still be recorded without
            # inventing a role or an explanation for the exit.
            pending['host'] = None
            pending['roles'] = {ident: {'role': 'unknown', 'survives_subject': False}
                                for ident in pending['roles']}
            if pending['subject_role'] == 'host':
                pending['subject_role'] = 'unknown'
        if not _write_frozen_pvp_death(pending):
            _pending_pvp_writes[event_id] = pending
            return False
        _pvp_terminal_events[event_id] = pending
        return True


def cancel_pvp_terminal_event(event_id):
    with _lock:
        return _pvp_staged_terminal_events.pop(event_id, None) is not None


def correct_pvp_terminal_event(event_id, *, reason):
    """Amend a recent generic return with an explicitly read error reason."""
    if reason != 'connection_error':
        return False
    with _lock:
        pending = _pvp_terminal_events.get(event_id) or _pending_pvp_writes.get(event_id)
        if (not pending or time.monotonic() > pending['deadline']
                or pending.get('event_type') != 'return' or pending.get('reason') not in (None, reason)):
            return False
        pending['reason'] = reason
        if not _write_frozen_pvp_death(pending):
            _pending_pvp_writes[event_id] = pending
            return False
        _pending_pvp_writes.pop(event_id, None)
        _pvp_terminal_events[event_id] = pending
        return True


def pending_defense_revocation(metadata, character_id, event_id):
    """Suppress a failed revocation until its exact owner can be updated."""
    with _lock:
        invasion = _pending_invasion_host_revocations.get(event_id)
        if (invasion and isinstance(metadata, dict) and isinstance(character_id, str)
                and invasion['provenance'].get('_directory_character') == character_id
                and all(metadata.get(k) == v for k, v in invasion['provenance'].items())):
            return True, False
        pending = _pending_live_revocations.get(event_id)
        provenance = pending.get('provenance') if pending else None
        if (not isinstance(metadata, dict) or not isinstance(provenance, dict)
                or not isinstance(character_id, str)
                or provenance.get('_directory_character') != character_id
                or any(metadata.get(key) != value for key, value in provenance.items())):
            return False, False
        return bool(pending['host']), bool(pending['role'])


def _persist_live_defense(session, state, *, role=False):
    """Persist current-fight evidence without inventing a combat result."""
    if (not session or session.get('mode') != 'Defense' or session.get('observation_gap')
            or session.get('live_invalid') or not isinstance(state, dict)):
        return False
    namespace = session.get('namespace')
    provenance = session.get('provenance') or {}
    item = dict(state.get('steam') or {})
    ident, event_id = item.get('id'), state.get('id')
    current = _known.get(ident)
    if (namespace is None or state.get('namespace') != namespace
            or state.get('mode') not in ('Unknown', 'Defense')
            or type(event_id) is not int or event_id <= 0 or not current or current.get('id') != event_id
            or not isinstance(provenance.get('_directory_character'), str)
            or not isinstance(provenance.get('_directory_origin'), str)
            or _directory_metadata(namespace) != provenance
            or any(item.get(key) != value for key, value in provenance.items())):
        return False
    previous = dict(item)
    if not item.get('outcome') and not item.get('tracker_outcome'):
        item.update(session_host='reporter', session_host_basis='defense_world_v1',
                    _session_host_scope=_LIVE_DEFENSE_SCOPE)
    if role:
        _apply_pvp_role_evidence(session, state, item, 'Defense')
        if item.get('peer_role') == 'invader' and item.get('peer_role_basis') == 'session_inference_v1':
            item['_peer_role_scope'] = _LIVE_DEFENSE_SCOPE
    if item == previous:
        return False
    if not update_detection(event_id, 'Joueur Steam rencontré : ' + item['name'], 'Defense', item):
        return False
    state.update(steam=item, mode='Defense')
    if current is not state:
        current.update(steam=item, mode='Defense')
    session.setdefault('live_proofs', {})[event_id] = state
    return True


def _retry_live_defense_revocations(session):
    if not session or session.get('mode') != 'Defense':
        return
    if session.get('live_invalid') or session.get('observation_gap'):
        _revoke_live_defense(session, host=True, role=True)
    elif session.get('role_uncertain'):
        _revoke_live_defense(session, role=True)
    rejected = session.get('role_rejected', ())
    if rejected:
        events = {event_id for event_id, state in session.get('live_proofs', {}).items()
                  if (state.get('steam') or {}).get('id') in rejected}
        _revoke_live_defense(session, role=True, event_ids=events)


def observe(status, peers, mode='Unknown', *, namespace=None, owner_observation=None, host_since=None):
    global _observation_available, _last_finished_owner_revision, _defense_world, _defense_ping_context, _unknown_ping_context, _defense_finalizing, _invasion_finalizing
    namespace = _namespace(namespace)
    if status not in ('active', 'game_closed', 'disabled', 'steam_unavailable'):
        # A helper restart, log loss or read error during a fight is a blind
        # period for the optional owner evidence, even though legacy history
        # keeps its existing behavior for these statuses.
        with _lock:
            # A helper interruption can hide a disconnect/reconnect. Keep
            # already observed samples, but do not append later measurements
            # to an observation whose continuity can no longer be proved.
            for session in (_arena, _pvp_encounter, _defense_ping_context, _unknown_ping_context):
                if session:
                    for sid, state in session.get('participants', {}).items():
                        if _known.get(sid) and _known[sid].get('id') == state.get('id'):
                            _enqueue_session_ping(session, state)
                            _ping_gap_observations.add(state.get('id'))
            _close_defense_ping_session()
            _unknown_ping_context = None
            _retry_pending_defense_revocations()
            _retry_pending_defense_deaths()
            _retry_pending_pvp_revocations()
            _retry_pending_pvp_writes()
            _defense_finalizing = None
            _invasion_finalizing = None
            if _defense_world:
                _defense_world['observation_gap'] = True
                _defense_world['live_invalid'] = True
                _revoke_live_defense(_defense_world, host=True, role=True)
            if _pvp_encounter and _pvp_encounter.get('mode') == 'Defense':
                _pvp_encounter['observation_gap'] = True
            for session in (_arena, _pvp_encounter):
                if session and session.get('host_evidence'):
                    if session is _arena and session.get('sealed'):
                        if status == 'starting':
                            session['host_evidence'].last_revision = None
                        continue
                    session['host_evidence'].invalidate()
                    _invalidate_invasion_death_hosts(session)
                    if status == 'starting':
                        # The former helper's opaque generation must never be
                        # consumed after a replacement helper resets to 1.
                        session['host_evidence'].last_revision = None
            if status == 'starting':
                # The helper is new and its opaque revision restarts at 1.
                _last_finished_owner_revision = None
        return 0
    current = {}
    if status == 'active':
        for peer in peers:
            if isinstance(peer, dict):
                item = _clean(peer)
                if item:
                    current[item['id']] = item
    changed = 0
    with _lock:
        _retry_pending_defense_revocations()
        _retry_pending_defense_deaths()
        _retry_pending_pvp_revocations()
        _retry_pending_pvp_writes()
        if (_defense_finalizing and (status != 'active' or current or mode in ('Arena', 'Invasion')
                                      or time.monotonic() > _defense_finalizing['deadline'])):
            _defense_finalizing = None
        if (_invasion_finalizing and (status != 'active' or mode in ('Arena', 'Defense')
                                      or time.monotonic() > _invasion_finalizing['deadline'])):
            _invasion_finalizing = None
        defense = _defense_world
        if defense and mode in ('Arena', 'Invasion'):
            _defense_world = None
            defense = None
        if defense and (namespace != defense.get('namespace')
                        or (namespace is not None and _directory_metadata(namespace) != defense.get('provenance'))):
            defense['live_invalid'] = True
            defense['role_uncertain'] = True
            defense['role_evidence'].clear()
            _revoke_live_defense(defense, host=True, role=True)
        _retry_live_defense_revocations(defense)
        candidate = _directory_metadata(namespace) if namespace is not None and current else None
        _observation_available = status == 'active'
        # Losing or disabling peer detection during an active encounter leaves
        # a blind interval: additional participants may have joined unseen.
        # Keep that uncertainty even if detection resumes before the result.
        # A reported game closure is itself a final result, not a blind period.
        if status in ('steam_unavailable', 'disabled'):
            if _arena is not None and not _arena.get('sealed'):
                _arena['ambiguous'] = True
                _arena['observation_gap'] = True
            if _pvp_encounter is not None:
                _pvp_encounter['ambiguous'] = True
                _pvp_encounter['observation_gap'] = True
            if defense:
                defense['observation_gap'] = True
                defense['live_invalid'] = True
                _revoke_live_defense(defense, host=True, role=True)
        for sid, current_item in current.items():
            state = _known.get(sid)
            if state and state.get('namespace') != namespace:
                state = None
            if state and candidate is not None and any(
                    state['steam'].get(key) != candidate[key]
                    for key in ('_directory_character', '_directory_origin')):
                # A new authorization or installation starts a new observation;
                # never attach it to an event created under a different binding.
                state = None
            previous = state['steam'] if state else None
            item = dict(current_item)
            if previous:
                for field in ('outcome', 'tracker_outcome', 'tracker_outcome_scope', 'match_date', 'match_at_utc', 'result_scope', 'peer_role', 'peer_role_basis', '_peer_role_scope', 'session_host', 'session_host_basis', 'session_host_peer_id', '_session_host_peer_event_id', '_session_host_scope', 'session_duration_seconds', '_session_duration_scope', 'average_ping_ms', '_average_ping_scope', 'participant_results', '_participant_results_scope', 'invasion_participant_results', '_invasion_participant_results_scope', 'pvp_events', '_pvp_events_scope', '_pvp_event_subject_refs', 'steam_friend', '_directory_character', '_directory_origin'):
                    if field in previous and field not in item:
                        item[field] = previous[field]
                for field in ('_pvp_event_host_refs', 'local_pvp_events', '_local_pvp_events_scope',
                              '_local_pvp_event_subject_refs', '_local_pvp_event_host_refs', '_pvp_managed',
                              '_pvp_outcome_event_id', '_average_ping_sample_count'):
                    if field in previous and field not in item:
                        item[field] = previous[field]
            if previous and not item['country_code']:
                item['country_code'] = previous.get('country_code')
            if previous and item['name'] == sid and previous['name'] != sid:
                item['name'] = previous['name']
            known_mode = mode if mode in ('Arena', 'Invasion', 'Defense') else 'Unknown'
            if state is None:
                item.update(candidate if candidate is not None else _directory_metadata(namespace))
                event_id = _record_peer(item, known_mode, namespace)
                _known[sid] = {'steam':item, 'id':event_id, 'mode':known_mode, 'namespace':namespace,
                               'first_seen_at': time.time()}
                changed += 1
            else:
                updated_mode = known_mode if state['mode'] == 'Unknown' else state['mode']
                if item != previous or updated_mode != state['mode']:
                    if state['mode'] == 'Unknown' and updated_mode in ('Defense', 'Invasion'):
                        if _has_pvp_network_candidate(state):
                            if not _mark_active_pvp_observation(state, promote_mode=updated_mode):
                                # Never promote a corrupt or unavailable
                                # network observation without its marker.
                                continue
                            for field in ('pvp_events', '_pvp_events_scope', '_pvp_event_subject_refs'):
                                if field in state['steam']:
                                    item[field] = state['steam'][field]
                    update_detection(state['id'], 'Joueur Steam rencontré : ' + item['name'], updated_mode, item)
                    state.update(steam=item, mode=updated_mode)
                    changed += 1
            if _mark_active_pvp_observation(_known.get(sid)):
                changed += 1
        if _arena is not None and not _arena.get('sealed'):
            # A reconnected network peer is a new observation; do not reuse
            # its old overlay role during this encounter.
            _arena.setdefault('departed', set()).update(set(_arena['participants']) - set(current))
            if status == 'active':
                for sid, state in _known.items():
                    state['fight_seen'] = True
                    _arena['participants'][sid] = state
                if len(_arena['participants']) > 1:
                    _arena['ambiguous'] = True
        if defense and status == 'active' and mode == 'Defense':
            for sid in current:
                state = _known[sid]
                prior = defense['participants'].get(sid)
                if prior and prior.get('id') != state.get('id'):
                    _revoke_live_defense(defense, host=True, role=True, event_ids={prior.get('id')})
                    defense['role_evidence'].pop(sid, None)
                    defense['role_rejected'].add(sid)
                state['fight_seen'] = True
                defense['participants'][sid] = state
                if _persist_live_defense(defense, state):
                    changed += 1
            if current:
                defense['had_peer'] = True
            elif defense.get('had_peer'):
                # Only a complete, active empty snapshot ends the world;
                # keep the individual combat object for a later OCR result.
                _defense_finalizing = {'world': defense, 'deadline': time.monotonic() + 35}
                _defense_world = None
        elif defense and status == 'active' and not current and defense.get('had_peer'):
            _defense_finalizing = {'world': defense, 'deadline': time.monotonic() + 35}
            _defense_world = None
        if _pvp_encounter is not None and status == 'active':
            for sid in current:
                state = _known[sid]
                state['fight_seen'] = True
                _pvp_encounter['participants'][sid] = state
            if len(_pvp_encounter['participants']) > 1:
                _pvp_encounter['ambiguous'] = True
        if status == 'active' and mode == 'Unknown' and current:
            # Keep raw measurements in memory only. An Unknown observation
            # must never be sent as a known-mode ping to an older server.
            states = {sid: _known[sid] for sid in current if sid in _known and _known[sid].get('mode') == 'Unknown'}
            if states:
                sample_item = next(iter(states.values())).get('steam') or {}
                provenance = {key: sample_item[key] for key in ('_directory_character', '_directory_origin')
                              if key in sample_item}
                context = _unknown_ping_session(namespace, provenance)
                for sid, state in list(context['participants'].items()):
                    newer = states.get(sid)
                    if not newer or newer.get('id') != state.get('id'):
                        context['ping_samples'].pop(state.get('id'), None)
                context['participants'] = states
                _sample_session_ping(context, peers, mode)
        elif status == 'active' and mode == 'Defense' and current:
            # A defense world can remain open before the first invader and
            # between individual results. Keep per-observation measurements
            # throughout that time without manufacturing a PvP result.
            sample_state = next((_known.get(sid) for sid in current if _known.get(sid)), None)
            sample_item = (sample_state or {}).get('steam') or {}
            provenance = {key: sample_item[key] for key in ('_directory_character', '_directory_origin')
                          if key in sample_item}
            context = _defense_ping_session(namespace, provenance)
            for sid, state in context['participants'].items():
                newer = _known.get(sid)
                if sid not in current or not newer or newer.get('id') != state.get('id'):
                    _enqueue_session_ping(context, state)
            context['participants'] = {sid: _known[sid] for sid in current
                                       if sid in _known and _known[sid].get('mode') == 'Defense'}
            promoted = _promote_unknown_ping_samples(context)
            _sample_session_ping(context, peers, mode)
            for state in promoted:
                _enqueue_session_ping(context, state)
            _sample_session_ping(_arena, peers, mode)
        else:
            if _defense_ping_context and (status != 'active' or mode in ('Arena', 'Invasion') or not current):
                for state in _defense_ping_context.get('participants', {}).values():
                    _enqueue_session_ping(_defense_ping_context, state)
                _defense_ping_context = None
            if status == 'active':
                for session in (_arena, _pvp_encounter):
                    promoted = (_promote_unknown_ping_samples(session)
                                if session and session.get('mode') == mode and mode in ('Arena', 'Invasion') else [])
                    _sample_session_ping(session, peers, mode)
                    for state in promoted:
                        _enqueue_session_ping(session, state)
            if status != 'active' or not current:
                _unknown_ping_context = None
        for session in (_arena, _pvp_encounter):
            if not session or not session.get('host_evidence'):
                continue
            if session is _arena and session.get('sealed'):
                # The result already fixed this duel's participants and owner.
                # Lobby teardown while captures are saved belongs after it.
                continue
            evidence = session['host_evidence']
            if (status != 'active' or session.get('observation_gap') or
                    (mode in ('Arena', 'Invasion', 'Defense') and mode != evidence.mode)):
                evidence.invalidate()
            elif owner_observation is not None or evidence.kind is not None:
                evidence.observe(status, peers, session['participants'], owner_observation,
                                 host_since=host_since)
            if evidence.invalid:
                _invalidate_invasion_death_hosts(session)
        for sid in list(_known):
            if sid not in current:
                # Save the departing observation before a later reconnect can
                # replace the same Steam ID with a different local event.
                for session in (_arena, _pvp_encounter):
                    state = session.get('participants', {}).get(sid) if session else None
                    if state and state.get('id') == _known[sid].get('id'):
                        _enqueue_session_ping(session, state)
                removed = _known.pop(sid)
                _ping_gap_observations.discard(removed.get('id'))
    return changed


def persist_avatars(status, peers, avatar_provider, on_changed=None):
    """Queue live avatars without blocking the Steam helper's reader thread."""
    if status != 'active' or not callable(avatar_provider):
        return False
    queued = False
    # The same lock protects history deletion and clears _known. Never save a
    # late avatar for a row that was just purged.
    with _lock:
        for peer in peers[:16]:
            if not isinstance(peer, dict) or peer.get('avatar_available') is not True:
                continue
            sid, revision = peer.get('id'), peer.get('avatar_revision')
            state = _known.get(sid)
            if not state or not isinstance(revision, int) or revision <= 0 or state.get('avatar_revision') == revision:
                continue
            image = avatar_provider(sid)
            if image is None:
                continue
            if _queue_avatar(sid, state['id'], revision, image, on_changed):
                state['avatar_revision'] = revision
                queued = True
    return queued


def _fight_state(sid, state, mode, namespace=None, *, preserve_first_seen=False):
    """Start a fresh observation when a connected peer was used by an earlier fight."""
    candidate = _directory_metadata(namespace) if namespace is not None else None
    changed = candidate is not None and any(state['steam'].get(key) != candidate[key]
                                            for key in ('_directory_character', '_directory_origin'))
    if state.get('fight_seen') or state['mode'] not in ('Unknown', mode) or state.get('namespace') != namespace or changed:
        item = {key:value for key,value in state['steam'].items()
                if key not in ('outcome', 'tracker_outcome', 'tracker_outcome_scope', 'match_date', 'match_at_utc', 'result_scope', 'peer_role', 'peer_role_basis', '_peer_role_scope', 'session_host', 'session_host_basis', 'session_host_peer_id', '_session_host_peer_event_id', '_session_host_scope', 'session_duration_seconds', '_session_duration_scope', 'average_ping_ms', '_average_ping_scope', 'participant_results', '_participant_results_scope', 'invasion_participant_results', '_invasion_participant_results_scope', 'pvp_events', '_pvp_events_scope', '_pvp_event_subject_refs', '_pvp_event_host_refs', 'local_pvp_events', '_local_pvp_events_scope', '_local_pvp_event_subject_refs', '_local_pvp_event_host_refs', '_pvp_managed', '_pvp_outcome_event_id')}
        item.pop('_average_ping_sample_count', None)
        # A revocation belongs to the old encounter, not to this peer forever.
        item.pop('_session_host_revoked', None)
        item.pop('game_names', None)
        item.pop('game_names_scope', None)
        item.pop('_shared_game_names', None)
        item.pop('_shared_game_names_scope', None)
        item.pop('_shared_game_names_tokens', None)
        item.update(candidate if candidate is not None else _directory_metadata(namespace))
        ident = _record_peer(item, mode, namespace)
        _ping_gap_observations.discard(state.get('id'))
        state = {'steam':item, 'id':ident, 'mode':mode, 'namespace':namespace,
                 'first_seen_at': state.get('first_seen_at', time.time()) if preserve_first_seen else time.time()}
        _known[sid] = state
    elif state.get('mode') == 'Unknown' and mode in ('Defense', 'Invasion'):
        # A fight can start before the next Steam poll. Promote this exact
        # active observation now so its empty stream and first result cannot
        # be lost if the peer disconnects before that poll.
        item = state['steam']
        promoted = (_mark_active_pvp_observation(state, promote_mode=mode)
                    if _has_pvp_network_candidate(state)
                    else update_detection(state['id'], 'Joueur Steam rencontré : ' + item['name'], mode, item))
        if promoted:
            state['mode'] = mode
    state['fight_seen'] = True
    _mark_active_pvp_observation(state)
    return state


def begin_arena(*, namespace=None):
    """Remember all peers seen during the duel, even if one disconnects early."""
    global _arena
    duration_started = time.monotonic()
    namespace = _namespace(namespace)
    with _lock:
        _close_defense_ping_session()
        _consume_session_host(_arena)
        participants = {}
        for sid, state in _known.items():
            participants[sid] = _fight_state(sid, state, 'Arena', namespace)
        _arena = {'participants':participants,
                  'ambiguous':len(participants) > 1 or not _observation_available,
                  'observation_gap':not _observation_available,
                  'namespace':namespace, 'provenance':_directory_metadata(namespace),
                  'mode':'Arena', 'host_evidence':SessionHost('Arena', _last_finished_owner_revision),
                  'sealed':False, 'duration_started':duration_started, 'ping_epoch':_current_ping_epoch()}
        for state in _promote_unknown_ping_samples(_arena):
            _enqueue_session_ping(_arena, state)


def _seal_session_duration(session):
    """Stop the in-memory clock at result recognition, before capture I/O."""
    if session and 'duration_finished' not in session:
        session['duration_finished'] = time.monotonic()


def _sample_session_ping(session, peers, mode):
    """Accumulate available peer measurements only during this active fight."""
    if not session or session.get('mode') != mode or session.get('sealed') or 'duration_finished' in session:
        return
    if session.get('ping_epoch', _current_ping_epoch()) != _current_ping_epoch():
        return
    seen = set()
    for peer in peers:
        if not isinstance(peer, dict):
            continue
        sid = str(peer.get('id', ''))
        if sid in seen:
            continue
        seen.add(sid)
        state = session.get('participants', {}).get(sid)
        current = _known.get(sid)
        value = peer.get('ping')
        provenance = session.get('provenance') or {}
        steam = (state.get('steam') or {}) if state else {}
        if (not state or not current or state.get('id') != current.get('id') or
                state.get('id') in _ping_gap_observations or
                state.get('namespace') != session.get('namespace') or
                any(steam.get(key) != expected for key, expected in provenance.items()) or
                isinstance(value, bool) or not isinstance(value, (int, float)) or
                not math.isfinite(value) or not 0 <= value <= 60000):
            continue
        samples = session.setdefault('ping_samples', {})
        total, count = samples.get(state['id'], (0, 0))
        count += 1
        samples[state['id']] = (total + value, count)
        # Publish an initial measurement and periodic refinements.  The
        # queue is nonblocking and performs no database I/O on this thread.
        if count == 1 or count % 30 == 0:
            _enqueue_session_ping(session, state)


def _apply_session_ping(session, state, item):
    item.pop('average_ping_ms', None)
    item.pop('_average_ping_scope', None)
    item.pop('_average_ping_sample_count', None)
    if session.get('ping_epoch', _current_ping_epoch()) != _current_ping_epoch():
        return
    steam = state.get('steam') or {}
    if (state.get('namespace') != session.get('namespace') or
            any(steam.get(key) != expected for key, expected in (session.get('provenance') or {}).items())):
        return
    total, count = (session.get('ping_samples') or {}).get(state.get('id'), (0, 0))
    if count:
        item.update(average_ping_ms=math.floor(total / count + 0.5),
                    _average_ping_scope='tracker_peer_samples_v1', _average_ping_sample_count=count)


def _apply_session_duration(session, item, mode, outcome):
    item.pop('session_duration_seconds', None)
    item.pop('_session_duration_scope', None)
    if not session or session.get('mode') != mode or outcome not in ('victory', 'defeat', 'draw'):
        return
    start, end = session.get('duration_started'), session.get('duration_finished')
    if (isinstance(start, bool) or isinstance(end, bool) or
            not isinstance(start, (int, float)) or not isinstance(end, (int, float)) or
            not math.isfinite(start) or not math.isfinite(end) or not 0 <= end - start <= 86400):
        return
    # The existing arena counter excludes the result notification's five-second
    # delay; invasion and defense use the full recognized interval.
    seconds = max(0, math.ceil(end - start - (5 if mode == 'Arena' else 0)))
    item.update(session_duration_seconds=seconds, _session_duration_scope='tracker_ocr_v1')


def seal_arena_participant():
    """Freeze the duel's participants at its result and return a unique Steam name."""
    with _lock:
        if not _arena:
            return ''
        _seal_session_duration(_arena)
        if not _arena.get('sealed'):
            frozen_host = {}
            if not _arena.get('ambiguous') and len(_arena['participants']) == 1:
                state = next(iter(_arena['participants'].values()))
                candidate = dict(state['steam'])
                _apply_session_host(_arena, state, candidate, 'Arena')
                frozen_host = {key: candidate[key] for key in
                               ('session_host', 'session_host_basis', 'session_host_peer_id',
                                '_session_host_peer_event_id') if key in candidate}
            _arena['sealed_host'] = frozen_host
            _arena['participants'] = {
                sid: {'steam':dict(state['steam']), 'id':state['id'], 'mode':state['mode'],
                      'namespace':state.get('namespace')}
                for sid, state in _arena['participants'].items()
            }
            _arena['sealed'] = True
        if _arena['ambiguous'] or len(_arena['participants']) != 1:
            return ''
        state = next(iter(_arena['participants'].values()))
        if state['mode'] not in ('Unknown', 'Arena'):
            return ''
        steam = state['steam']
        name, ident = steam.get('name', '').strip(), steam.get('id', '')
        return name if name and name != ident else ''


def arena_opponent_name():
    """Return the unique Steam participant when the duel was unambiguous."""
    with _lock:
        if not _arena or _arena['ambiguous'] or len(_arena['participants']) != 1:
            return ''
        return next(iter(_arena['participants'].values()))['steam']['name']


def active_overlay_observation_ids():
    """Return IDs for live participants so an unfinished encounter is hidden."""
    with _lock:
        return {state['id'] for state in _known.values()
                if isinstance(state, dict) and type(state.get('id')) is int and state['id'] > 0}


def active_arena_participant_id():
    """Return the sole still-connected candidate in the current unsealed duel.

    This is a probable network participant, not a proven game identity. An
    encounter that has ever contained multiple peers remains ambiguous.
    """
    with _lock:
        if not _arena or _arena.get('sealed') or _arena.get('ambiguous') or len(_arena['participants']) != 1:
            return ''
        ident, state = next(iter(_arena['participants'].items()))
        current = _known.get(ident)
        if ident in _arena.get('departed', ()) or not current or current['id'] != state['id'] or state['mode'] not in ('Unknown', 'Arena'):
            return ''
        return ident


def _active_session_host_locked(mode):
    session = _arena if mode == 'Arena' else _pvp_encounter if mode == 'Invasion' else None
    evidence = session.get('host_evidence') if session else None
    if (not session or session.get('mode') != mode or session.get('observation_gap')
            or not evidence or evidence.invalid or evidence.departed or evidence.expired
            or evidence.kind != 'peer'):
        return None
    peer = session.get('participants', {}).get(evidence.peer_id)
    current = _known.get(evidence.peer_id)
    if (not peer or not current or peer.get('id') != evidence.peer_event_id
            or current.get('id') != evidence.peer_event_id):
        return None
    return evidence


def active_session_host_id(mode):
    """Return only a live peer owner tied to this fight's retained evidence."""
    with _lock:
        evidence = _active_session_host_locked(mode)
        return evidence.peer_id if evidence else ''


def active_session_host_id_for_snapshot(mode, revision, seen_at):
    """Validate the precise helper snapshot before using a retained badge."""
    with _lock:
        evidence = _active_session_host_locked(mode)
        if (not evidence or type(revision) is not int or revision != evidence.revision
                or isinstance(seen_at, bool) or not isinstance(seen_at, (int, float))
                or not math.isfinite(seen_at) or seen_at != evidence.seen_at):
            return ''
        return evidence.peer_id


_OUTCOMES = frozenset(('victory', 'defeat', 'draw', 'no_result', 'opponent_left',
                       'abandon', 'connection_error', 'game_closed'))


def _apply_session_host(session, state, item, mode):
    """Attach only a current fight's consent-bound, non-ambiguous evidence."""
    # The per-event transaction may already have attached a host with a live
    # scope.  Keep it only when the current fight independently validates the
    # exact same host and observation; otherwise it must not survive a change
    # of world, owner or authorization.  Without its scope the exporter hides
    # this proof once the legacy reporter outcome becomes PvP-managed.
    previous = {key: item.get(key) for key in ('session_host', 'session_host_basis',
                'session_host_peer_id', '_session_host_peer_event_id', '_session_host_scope')}
    for key in ('session_host', 'session_host_basis', 'session_host_peer_id', '_session_host_peer_event_id', '_session_host_scope'):
        item.pop(key, None)
    if not session or session.get('mode') != mode or session.get('observation_gap'):
        return
    namespace = session.get('namespace')
    provenance = session.get('provenance') or {}
    if (namespace is None or not isinstance(provenance.get('_directory_character'), str)
            or not isinstance(provenance.get('_directory_origin'), str)
            or _directory_metadata(namespace) != provenance
            or state.get('namespace') != namespace
            or any(item.get(key) != value for key, value in provenance.items())):
        return
    if mode == 'Defense':
        # A confirmed defense is the local player's world, independent of
        # whether Steam's lobby owner could be observed.
        item.update(session_host='reporter', session_host_basis='defense_world_v1')
        if (previous['session_host'] == 'reporter'
                and previous['session_host_basis'] == 'defense_world_v1'
                and previous['session_host_peer_id'] is None
                and previous['_session_host_scope'] == _LIVE_DEFENSE_SCOPE):
            item['_session_host_scope'] = _LIVE_DEFENSE_SCOPE
        return
    if mode == 'Arena' and session.get('sealed'):
        # This proof was checked against the live peer and lobby at the exact
        # result. Still require the same fight and current consent/provenance.
        if not session.get('ambiguous') and len(session.get('participants', {})) == 1:
            item.update(session.get('sealed_host') or {})
        return
    evidence = session.get('host_evidence')
    if (mode not in ('Arena', 'Invasion') or not evidence or evidence.invalid
            or evidence.kind not in ('reporter', 'peer') or evidence.seen_at is None
            or time.time() - evidence.seen_at < -5
            or (mode == 'Arena' and time.time() - evidence.seen_at > 86400)):
        return
    if mode == 'Arena' and (session.get('ambiguous') or len(session.get('participants', {})) != 1):
        return
    if evidence.kind == 'reporter':
        if mode == 'Arena':
            item.update(session_host='reporter', session_host_basis='steam_lobby_v1')
        return
    host = session.get('participants', {}).get(evidence.peer_id)
    current = _known.get(evidence.peer_id)
    if (not host or host.get('id') != evidence.peer_event_id
            or (not evidence.departed and (not current or current.get('id') != evidence.peer_event_id))
            or (evidence.departed and current is not None)
            or host.get('namespace') != namespace or host.get('mode') not in ('Unknown', mode)
            or any((host.get('steam') or {}).get(key) != value for key, value in provenance.items())):
        return
    item.update(session_host='peer', session_host_basis='steam_lobby_v1',
                session_host_peer_id=evidence.peer_id,
                _session_host_peer_event_id=evidence.peer_event_id)
    if (mode == 'Invasion' and previous['session_host'] == 'peer'
            and previous['session_host_basis'] == 'steam_lobby_v1'
            and previous['session_host_peer_id'] == evidence.peer_id
            and previous['_session_host_peer_event_id'] == evidence.peer_event_id
            and previous['_session_host_scope'] in ('observed_during_pvp_event_v1',
                                                    'observed_during_invasion_death_v1')):
        item['_session_host_scope'] = previous['_session_host_scope']


def _record_shared_tracker_result(session, outcome, match_date, mode, *, pvp_result_event_id=None):
    """Record only the tracker's outcome for peers observed in this fight.

    Multiple peers do not establish any peer's team, role or personal result.
    Do not guess through an observation gap or overwrite an earlier result.
    """
    if not session or session.get('observation_gap'):
        return False
    # An invasion's initial no-result can later be corrected to a connection
    # error. The correction currently addresses only one Steam event.
    if mode == 'Invasion' and outcome == 'no_result':
        return False
    changed = False
    provenance = session.get('provenance') or {}
    timestamp = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    for state in session.get('participants', {}).values():
        steam = state.get('steam') or {}
        if (state.get('mode') not in ('Unknown', mode) or state.get('namespace') != session.get('namespace') or
                any(steam.get(key) != value for key, value in provenance.items()) or
                steam.get('outcome') or steam.get('tracker_outcome')):
            continue
        item = dict(steam, tracker_outcome=outcome, tracker_outcome_scope='observed_during_fight_v1',
                    match_date=match_date, match_at_utc=timestamp)
        if mode in ('Invasion', 'Defense'):
            # The modern per-player event is the only network authority for
            # new PvP results. Keep legacy counters locally, but do not expose
            # a reporter result early or count it a second time on the site.
            item['_pvp_managed'] = True
            if pvp_result_event_id:
                item['_pvp_outcome_event_id'] = pvp_result_event_id
            else:
                item.pop('_pvp_outcome_event_id', None)
        _apply_session_duration(session, item, mode, outcome)
        _apply_session_ping(session, state, item)
        _apply_pvp_role_evidence(session, state, item, mode)
        _apply_session_host(session, state, item, mode)
        if not update_detection(state.get('id'), 'Joueur Steam rencontré : ' + item['name'], mode, item):
            continue
        state.update(steam=item, mode=mode)
        current = _known.get(item['id'])
        if current and current['id'] == state['id']:
            current.update(steam=item, mode=mode)
        changed = True
    return changed


def finish_arena(outcome, match_date):
    global _arena
    if outcome not in _OUTCOMES:
        raise ValueError('Invalid arena result')
    with _lock:
        session, _arena = _arena, None
        _consume_session_host(session)
        if not session:
            return False
        for state in session.get('participants', {}).values():
            _enqueue_session_ping(session, state)
        if session['ambiguous'] or len(session['participants']) != 1:
            return _record_shared_tracker_result(session, outcome, match_date, 'Arena')
        state = next(iter(session['participants'].values()))
        if state['mode'] not in ('Unknown', 'Arena'):
            return False
        item = dict(state['steam'], outcome=outcome, match_date=match_date,
                    match_at_utc=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                    result_scope='tracker_encounter_v1')
        _apply_session_duration(session, item, 'Arena', outcome)
        _apply_session_ping(session, state, item)
        _apply_session_host(session, state, item, 'Arena')
        if not update_detection(state['id'], 'Joueur Steam rencontré : ' + item['name'], 'Arena', item):
            return False
        state.update(steam=item, mode='Arena')
        current = _known.get(item['id'])
        if current and current['id'] == state['id']:
            current.update(steam=item, mode='Arena')
        return True


def cancel_arena():
    global _arena
    with _lock:
        if _arena:
            for state in _arena.get('participants', {}).values():
                _enqueue_session_ping(_arena, state)
        _consume_session_host(_arena)
        _arena = None


def begin_pvp_encounter(mode='Unknown', *, namespace=None):
    """Remember Steam peers seen during an invasion or defense, without assigning roles."""
    global _pvp_encounter, _defense_world, _defense_finalizing, _invasion_finalizing
    duration_started = time.monotonic()
    namespace = _namespace(namespace)
    with _lock:
        _retry_pending_defense_revocations()
        _retry_pending_defense_deaths()
        _consume_session_host(_pvp_encounter)
        _defense_finalizing = None
        _invasion_finalizing = None
        if mode != 'Defense':
            _defense_world = None
            _close_defense_ping_session()
        provenance = _directory_metadata(namespace)
        ping_context = _defense_ping_session(namespace, provenance) if mode == 'Defense' else None
        if ping_context:
            # A new fight may rotate the local observation ID of a still
            # connected peer; freeze the old ID before doing so.
            for state in ping_context.get('participants', {}).values():
                _enqueue_session_ping(ping_context, state)
        world = (_defense_world if mode == 'Defense' and _defense_world
                 and _defense_world.get('namespace') == namespace else None)
        participants = {sid:_fight_state(sid, state, mode, namespace,
                        preserve_first_seen=bool(world and world['participants'].get(sid) is state))
                        for sid, state in list(_known.items())}
        _pvp_encounter = {'participants':participants,
                          'ambiguous':len(participants) > 1 or not _observation_available,
                          'observation_gap':not _observation_available or bool(world and world.get('observation_gap')),
                          'namespace':namespace, 'provenance':provenance,
                          'mode':mode, 'role_token':object(), 'role_uncertain':False,
                          'host_evidence':SessionHost(mode, _last_finished_owner_revision),
                          'role_evidence':{}, 'role_rejected':set(),
                          'duration_started':duration_started, 'world_started_at':time.time(),
                          'ping_epoch':_current_ping_epoch()}
        if mode == 'Defense':
            ping_context['participants'] = dict(participants)
            _pvp_encounter['ping_samples'] = ping_context['ping_samples']
            _pvp_encounter['ping_queued_counts'] = ping_context['ping_queued_counts']
            if world:
                # This is a new individual combat in the same world. Rebind
                # still-connected peers to their new encounter events without
                # revoking what was already true of the previous events.
                for sid, state in participants.items():
                    previous = world['participants'].get(sid)
                    if previous and previous.get('id') != state.get('id'):
                        world['role_evidence'].pop(sid, None)
                    world['participants'][sid] = state
                _pvp_encounter['defense_world'] = world
            else:
                _pvp_encounter['had_peer'] = False
                _pvp_encounter['world_started_at'] = time.time()
                _defense_world = _pvp_encounter
        for state in _promote_unknown_ping_samples(_pvp_encounter):
            _enqueue_session_ping(_pvp_encounter, state)


def seed_invasion_owner(snapshot, host_since):
    """Revalidate the current Steam snapshot when invasion OCR starts."""
    if not isinstance(snapshot, dict) or snapshot.get('status') != 'active':
        return
    with _lock:
        session = _pvp_encounter
        if (not session or session.get('mode') != 'Invasion' or session.get('observation_gap')
                or not _observation_available):
            return
        from application.steam_lobby_owner import pending_invasion_owner
        if not pending_invasion_owner(snapshot, host_since, _last_finished_owner_revision):
            return
        evidence = session.get('host_evidence')
        if evidence is not None:
            evidence.observe('active', snapshot.get('peers'), session['participants'],
                             {'observed': True, 'seen_at': snapshot.get('lobby_owner_seen_at'),
                              'is_local': False, 'revision': snapshot.get('lobby_owner_revision')},
                             host_since=host_since)


def seal_pvp_duration():
    """Freeze the clock when a victory or defeat is recognized."""
    with _lock:
        _seal_session_duration(_pvp_encounter)


def pvp_role_token():
    """Return an opaque token for the current defense, or None."""
    with _lock:
        session = _defense_world
        return session['role_token'] if session and session.get('mode') == 'Defense' else None


def defense_death_token():
    """Allow a short OCR finalization after the last peer left the world."""
    with _lock:
        if _defense_world:
            return _defense_world['role_token']
        if _defense_finalizing and time.monotonic() <= _defense_finalizing['deadline']:
            return _defense_finalizing['world']['role_token']
        return None


def invasion_death_token():
    with _lock:
        session = _pvp_encounter
        return session['role_token'] if session and session.get('mode') == 'Invasion' else None


def pvp_terminal_token(mode):
    """Return the active combat token, distinct from a continuing defense world."""
    with _lock:
        session = _pvp_encounter
        if mode == 'Defense' and (not session or session.get('mode') != 'Defense'):
            session = _defense_world
        return session['role_token'] if session and session.get('mode') == mode else None


def pvp_departure_token(mode):
    """Use the continuing defense world for departures between invasions."""
    with _lock:
        session = _pvp_session_for_mode(mode) if mode in ('Defense', 'Invasion') else None
        return session['role_token'] if session and session.get('mode') == mode else None


def record_invasion_cooperator_death(token, evidence, *, sighting, sighting_reference,
                                     event_id=None, occurred_at=None):
    """Record one participant death only with an existing role and live Steam host."""
    if token is None or not isinstance(evidence, dict) or not isinstance(sighting, dict):
        return False
    with _lock:
        _retry_pending_invasion_deaths()
        session = _pvp_encounter
        if (not session or session.get('role_token') is not token or session.get('mode') != 'Invasion'
                or session.get('observation_gap') or not _observation_available
                or append_invasion_cooperator_death is None
                or sighting.get('mode') != 'Invasion' or sighting.get('relation') != 'opponent'
                or sighting.get('role') != 'cooperator' or sighting.get('event') != 'died'):
            return False
        namespace, provenance = session.get('namespace'), session.get('provenance') or {}
        peers, victim, host = evidence.get('peers'), evidence.get('cooperator_id'), evidence.get('host_id')
        episode = evidence.get('episode')
        departed = evidence.get('departed') is True
        if (namespace is None or not isinstance(provenance.get('_directory_character'), str)
                or not isinstance(provenance.get('_directory_origin'), str)
                or _directory_metadata(namespace) != provenance
                or not isinstance(peers, (set, frozenset)) or peers != set(_known)
                or not isinstance(victim, str) or not isinstance(host, str) or victim == host
                or type(episode) is not int or episode <= 0
                or host not in peers or (not departed and victim not in peers)):
            return False
        if departed:
            previous, departed_at = evidence.get('previous_peers'), evidence.get('departed_at')
            now = time.monotonic()
            if (not isinstance(previous, (set, frozenset)) or previous != peers | {victim}
                    or isinstance(departed_at, bool) or not isinstance(departed_at, (int, float))
                    or not math.isfinite(departed_at) or not 0 <= now - departed_at <= 15
                    or victim in peers):
                return False
        if (not isinstance(sighting_reference, tuple) or len(sighting_reference) != 4
                or type(sighting_reference[0]) is not int or sighting_reference[0] <= 0
                or sighting_reference[1] != provenance['_directory_character']):
            return False
        try:
            stamp = sighting_reference[3]
            fmt = '%Y-%m-%d %H:%M:%S.%f' if isinstance(stamp, str) and '.' in stamp else '%Y-%m-%d %H:%M:%S'
            recorded_at = datetime.strptime(stamp, fmt).timestamp()
        except (ValueError, TypeError, OverflowError, OSError):
            return False
        if not session.get('world_started_at') or not session['world_started_at'] <= recorded_at <= time.time() + 5:
            return False
        state = session.get('participants', {}).get(victim)
        current = _known.get(victim)
        if (not isinstance(state, dict) or type(state.get('id')) is not int or state['id'] <= 0
                or (not departed and (not current or current.get('id') != state['id']))
                or (departed and current is not None) or state.get('namespace') != namespace
                or state.get('mode') not in ('Unknown', 'Invasion')):
            return False
        item = dict(state.get('steam') or {})
        _apply_session_host(session, state, item, 'Invasion')
        if (item.get('session_host') != 'peer' or item.get('session_host_peer_id') != host
                or item.get('id') != victim or any(item.get(k) != v for k, v in provenance.items())):
            return False
        host_event = item.get('_session_host_peer_event_id')
        death_key = (victim, state['id'], episode)
        recorded = session.setdefault('invasion_recorded_deaths', set())
        if death_key in recorded:
            return False
        try:
            parsed = uuid.uuid4() if event_id is None else uuid.UUID(event_id)
            if parsed.version != 4 or (event_id is not None and str(parsed) != event_id):
                return False
            stamp = (datetime.now(timezone.utc) if occurred_at is None
                     else datetime.fromtimestamp(occurred_at, timezone.utc))
            death_id = str(parsed)
        except (ValueError, TypeError, OverflowError, OSError, AttributeError):
            return False
        result = {'event_id': death_id, 'role': 'cooperator', 'outcome': 'defeat',
                  'basis': 'invasion_cooperator_death_v1',
                  'occurred_at': stamp.strftime('%Y-%m-%dT%H:%M:%SZ')}
        recorded.add(death_key)
        _pending_invasion_deaths[death_id] = {'namespace': namespace, 'provenance': dict(provenance),
            'record': {'event_id': state['id'], 'steam_id': victim, 'host_id': host,
                       'host_event_id': host_event, 'result': result}, 'state': state, 'session': session}
        session.setdefault('invasion_host_events', {})[state['id']] = state
        return death_id in _retry_pending_invasion_deaths()


def invalidate_pvp_role_evidence(token):
    """Disable only optional role publication after an observation error."""
    if token is None:
        return
    with _lock:
        session = _defense_world
        if session and session.get('role_token') is token:
            session['role_uncertain'] = True
            session['role_evidence'].clear()
            _revoke_live_defense(session, role=True)


def capture_pvp_invaders(token, snapshot):
    """Keep probable live roles only within this exact observed defense."""
    if token is None:
        return
    with _lock:
        session = _defense_world
        if not session or session.get('role_token') is not token or session.get('mode') != 'Defense':
            return
        _retry_live_defense_revocations(session)
        if not snapshot or snapshot.get('complete') is not True:
            session['role_uncertain'] = True
            session['role_evidence'].clear()
            _revoke_live_defense(session, role=True)
            return
        if session.get('observation_gap') or session.get('role_uncertain'):
            return
        peers = snapshot.get('peers', ())
        invaders = snapshot.get('invaders', ())
        retired = snapshot.get('retired', ())
        conflicts = snapshot.get('conflicts', ())
        if any(ident in _known for ident in peers):
            session['had_peer'] = True
        evidence = session['role_evidence']
        for ident in list(evidence):
            state = session['participants'].get(ident)
            if (ident in conflicts or not state or state.get('id') != evidence[ident]
                    or (ident in peers and ident not in invaders and ident not in retired)):
                previous_event = evidence.pop(ident, None)
                _revoke_live_defense(session, role=True, event_ids={previous_event})
                session['role_rejected'].add(ident)
        namespace = session.get('namespace')
        provenance = session.get('provenance') or {}
        if (namespace is None or not isinstance(provenance.get('_directory_character'), str)
                or not isinstance(provenance.get('_directory_origin'), str)
                or _directory_metadata(namespace) != provenance):
            session['live_invalid'] = True
            session['role_uncertain'] = True
            evidence.clear()
            _revoke_live_defense(session, host=True, role=True)
            return
        for ident in invaders:
            state = session['participants'].get(ident)
            current = _known.get(ident)
            if (ident in session['role_rejected'] or not state or not current
                    or state.get('id') != current.get('id') or state.get('namespace') != namespace
                    or state.get('mode') not in ('Unknown', 'Defense')
                    or any(state.get('steam', {}).get(key) != value for key, value in provenance.items())):
                continue
            evidence[ident] = state['id']
            _persist_live_defense(session, state, role=True)


def _apply_pvp_role_evidence(session, state, item, mode):
    """Export only a fresh association collected for this exact event."""
    session = session.get('defense_world') or session
    live_scope = item.get('_peer_role_scope') == _LIVE_DEFENSE_SCOPE
    if live_scope:
        for key in ('peer_role', 'peer_role_basis', '_peer_role_scope'):
            item.pop(key, None)
    ident = item.get('id')
    if (mode == 'Defense' and session.get('mode') == 'Defense' and not session.get('observation_gap')
            and not session.get('role_uncertain') and session.get('role_evidence', {}).get(ident) == state.get('id')
            and ident not in session.get('role_rejected', ())):
        provenance = session.get('provenance') or {}
        if (isinstance(provenance.get('_directory_character'), str)
                and isinstance(provenance.get('_directory_origin'), str)
                and _directory_metadata(session.get('namespace')) == provenance
                and all(item.get(key) == value for key, value in provenance.items())):
            item.update(peer_role='invader', peer_role_basis='session_inference_v1')
            if live_scope:
                item['_peer_role_scope'] = _LIVE_DEFENSE_SCOPE


def pvp_participant_name():
    """Return a single observed peer's name without finishing the fight."""
    with _lock:
        if not _pvp_encounter or _pvp_encounter['ambiguous'] or len(_pvp_encounter['participants']) != 1:
            return ''
        steam = next(iter(_pvp_encounter['participants'].values()))['steam']
        name, ident = steam.get('name', '').strip(), steam.get('id', '')
        return name if name and name != ident else ''


def seal_pvp_participant():
    """Finish observation and return a unique detected Steam name, if available."""
    global _pvp_encounter
    with _lock:
        session, _pvp_encounter = _pvp_encounter, None
        _consume_session_host(session)
        if not session or session['ambiguous'] or len(session['participants']) != 1:
            return ''
        steam = next(iter(session['participants'].values()))['steam']
        name, ident = steam.get('name', '').strip(), steam.get('id', '')
        return name if name and name != ident else ''


def finish_pvp_encounter(outcome, match_date, mode, *, pvp_result_event_id=None):
    """Attach the tracker's fight result only to one unambiguous observed peer.

    This says the peer was seen during the fight; it does not assert their
    role, team, or that their own result is the inverse of the tracker's.
    """
    global _pvp_encounter, _invasion_finalizing
    if outcome not in _OUTCOMES or outcome == 'draw' or mode not in ('Invasion', 'Defense'):
        raise ValueError('Invalid PvP result')
    if pvp_result_event_id is not None:
        try:
            parsed = uuid.UUID(pvp_result_event_id)
            if parsed.version != 4 or str(parsed) != pvp_result_event_id:
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise ValueError('Invalid PvP event ID') from None
    with _lock:
        _retry_pending_defense_revocations()
        _retry_pending_defense_deaths()
        session, _pvp_encounter = _pvp_encounter, None
        _consume_session_host(session)
        if not session:
            return '', None, None
        for state in session.get('participants', {}).values():
            _enqueue_session_ping(session, state)
        if mode == 'Invasion' and any(item.get('session') is session
                                      for collection in (_pending_pvp_correlations, _pvp_staged_terminal_events)
                                      for item in collection.values()):
            # Keep only a short-lived death witness, not an active encounter.
            _invasion_finalizing = {'session': session, 'deadline': time.monotonic() + 35}
        if session['ambiguous'] or len(session['participants']) != 1:
            _record_shared_tracker_result(session, outcome, match_date, mode,
                                          pvp_result_event_id=pvp_result_event_id)
            return '', None, None
        state = next(iter(session['participants'].values()))
        if state['mode'] not in ('Unknown', mode):
            return '', None, None
        item = dict(state['steam'], outcome=outcome, match_date=match_date,
                    match_at_utc=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                    result_scope='tracker_encounter_v1')
        item['_pvp_managed'] = True
        if pvp_result_event_id:
            item['_pvp_outcome_event_id'] = pvp_result_event_id
        else:
            item.pop('_pvp_outcome_event_id', None)
        _apply_session_duration(session, item, mode, outcome)
        _apply_session_ping(session, state, item)
        _apply_pvp_role_evidence(session, state, item, mode)
        _apply_session_host(session, state, item, mode)
        if not update_detection(state['id'], 'Joueur Steam rencontré : ' + item['name'], mode, item):
            return '', None, None
        state.update(steam=item, mode=mode)
        current = _known.get(item['id'])
        if current and current['id'] == state['id']:
            current.update(steam=item, mode=mode)
        name, ident = item.get('name', '').strip(), item.get('id', '')
        return (name if name and name != ident else ''), state['id'], item


def correct_pvp_no_result(event_id, steam, mode):
    """Apply a later recognized connection error to the same observation."""
    if not event_id or not isinstance(steam, dict) or steam.get('outcome') != 'no_result' or mode != 'Invasion':
        return False
    with _lock:
        item = dict(steam, outcome='connection_error')
        if not update_detection(event_id, 'Joueur Steam rencontré : ' + item['name'], mode, item):
            return False
        current = _known.get(item.get('id'))
        if current and current['id'] == event_id:
            current.update(steam=item, mode=mode)
        return True


def cancel_pvp_encounter():
    global _pvp_encounter, _defense_world, _defense_finalizing, _invasion_finalizing
    with _lock:
        _retry_pending_defense_revocations()
        _retry_pending_defense_deaths()
        _close_defense_ping_session()
        if _pvp_encounter:
            for state in _pvp_encounter.get('participants', {}).values():
                _enqueue_session_ping(_pvp_encounter, state)
        _consume_session_host(_pvp_encounter)
        _pvp_encounter = None
        _defense_world = None
        _defense_finalizing = None
        _invasion_finalizing = None

