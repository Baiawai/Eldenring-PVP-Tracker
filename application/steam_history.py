"""Persist Steam connection observations without guessing character identity."""
import logging
import queue
import threading
from datetime import datetime, timezone
from application.detection_history import record_detection, update_detection
from application import steam_avatar_store
from application.leaderboard_namespaces import active_namespace

_lock = threading.Lock()
_known = {}
_arena = None
_pvp_encounter = None
# No participant can be established until a reliable Steam observation exists.
_observation_available = False
_avatar_queue = queue.Queue(maxsize=32)
_avatar_worker_lock = threading.Lock()
_avatar_worker_started = False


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
    global _arena, _pvp_encounter, _observation_available
    with _lock:
        result = operation()
        if result:
            _known.clear()
            _arena = None
            _pvp_encounter = None
            _observation_available = False
        return result


def character_changed():
    """Forget live peer associations after a confirmed character switch.

    Persisted events and queued avatar writes remain intact. A peer still
    connected at the next observation becomes a new encounter for the newly
    selected character, rather than modifying an earlier character's event.
    """
    global _arena, _pvp_encounter, _observation_available
    with _lock:
        _known.clear()
        _arena = None
        _pvp_encounter = None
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
    message = 'Joueur Steam rencontré : ' + item['name']
    if namespace is None:
        return record_detection(message, mode, 'steam_encounter', item)
    return record_detection(message, mode, 'steam_encounter', item, namespace=namespace)


def observe(status, peers, mode='Unknown', *, namespace=None):
    global _observation_available
    namespace = _namespace(namespace)
    if status not in ('active', 'game_closed', 'disabled', 'steam_unavailable'):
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
                for field in ('outcome', 'tracker_outcome', 'tracker_outcome_scope', 'match_date', 'match_at_utc', 'result_scope', 'steam_friend', '_directory_character', '_directory_origin'):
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
                _known[sid] = {'steam':item, 'id':event_id, 'mode':known_mode, 'namespace':namespace}
                changed += 1
            else:
                updated_mode = known_mode if state['mode'] == 'Unknown' else state['mode']
                if item != previous or updated_mode != state['mode']:
                    update_detection(state['id'], 'Joueur Steam rencontré : ' + item['name'], updated_mode, item)
                    state.update(steam=item, mode=updated_mode)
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
        if _pvp_encounter is not None and status == 'active':
            for sid in current:
                state = _known[sid]
                state['fight_seen'] = True
                _pvp_encounter['participants'][sid] = state
            if len(_pvp_encounter['participants']) > 1:
                _pvp_encounter['ambiguous'] = True
        for sid in list(_known):
            if sid not in current:
                _known.pop(sid)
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


def _fight_state(sid, state, mode, namespace=None):
    """Start a fresh observation when a connected peer was used by an earlier fight."""
    candidate = _directory_metadata(namespace) if namespace is not None else None
    changed = candidate is not None and any(state['steam'].get(key) != candidate[key]
                                            for key in ('_directory_character', '_directory_origin'))
    if state.get('fight_seen') or state['mode'] not in ('Unknown', mode) or state.get('namespace') != namespace or changed:
        item = {key:value for key,value in state['steam'].items()
                if key not in ('outcome', 'tracker_outcome', 'tracker_outcome_scope', 'match_date', 'match_at_utc', 'result_scope')}
        item.update(candidate if candidate is not None else _directory_metadata(namespace))
        ident = _record_peer(item, mode, namespace)
        state = {'steam':item, 'id':ident, 'mode':mode, 'namespace':namespace}
        _known[sid] = state
    state['fight_seen'] = True
    return state


def begin_arena(*, namespace=None):
    """Remember all peers seen during the duel, even if one disconnects early."""
    global _arena
    namespace = _namespace(namespace)
    with _lock:
        participants = {}
        for sid, state in _known.items():
            participants[sid] = _fight_state(sid, state, 'Arena', namespace)
        _arena = {'participants':participants,
                  'ambiguous':len(participants) > 1 or not _observation_available,
                  'observation_gap':not _observation_available,
                  'namespace':namespace, 'provenance':_directory_metadata(namespace),
                  'sealed':False}


def seal_arena_participant():
    """Freeze the duel's participants at its result and return a unique Steam name."""
    with _lock:
        if not _arena:
            return ''
        if not _arena.get('sealed'):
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


_OUTCOMES = frozenset(('victory', 'defeat', 'draw', 'no_result', 'opponent_left',
                       'abandon', 'connection_error', 'game_closed'))


def _record_shared_tracker_result(session, outcome, match_date, mode):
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
        if not session:
            return False
        if session['ambiguous'] or len(session['participants']) != 1:
            return _record_shared_tracker_result(session, outcome, match_date, 'Arena')
        state = next(iter(session['participants'].values()))
        if state['mode'] not in ('Unknown', 'Arena'):
            return False
        item = dict(state['steam'], outcome=outcome, match_date=match_date,
                    match_at_utc=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                    result_scope='tracker_encounter_v1')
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
        _arena = None


def begin_pvp_encounter(mode='Unknown', *, namespace=None):
    """Remember Steam peers seen during an invasion or defense, without assigning roles."""
    global _pvp_encounter
    namespace = _namespace(namespace)
    with _lock:
        participants = {sid:_fight_state(sid, state, mode, namespace) for sid, state in list(_known.items())}
        _pvp_encounter = {'participants':participants,
                          'ambiguous':len(participants) > 1 or not _observation_available,
                          'observation_gap':not _observation_available,
                          'namespace':namespace, 'provenance':_directory_metadata(namespace)}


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
        if not session or session['ambiguous'] or len(session['participants']) != 1:
            return ''
        steam = next(iter(session['participants'].values()))['steam']
        name, ident = steam.get('name', '').strip(), steam.get('id', '')
        return name if name and name != ident else ''


def finish_pvp_encounter(outcome, match_date, mode):
    """Attach the tracker's fight result only to one unambiguous observed peer.

    This says the peer was seen during the fight; it does not assert their
    role, team, or that their own result is the inverse of the tracker's.
    """
    global _pvp_encounter
    if outcome not in _OUTCOMES or outcome == 'draw' or mode not in ('Invasion', 'Defense'):
        raise ValueError('Invalid PvP result')
    with _lock:
        session, _pvp_encounter = _pvp_encounter, None
        if not session:
            return '', None, None
        if session['ambiguous'] or len(session['participants']) != 1:
            _record_shared_tracker_result(session, outcome, match_date, mode)
            return '', None, None
        state = next(iter(session['participants'].values()))
        if state['mode'] not in ('Unknown', mode):
            return '', None, None
        item = dict(state['steam'], outcome=outcome, match_date=match_date,
                    match_at_utc=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                    result_scope='tracker_encounter_v1')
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
    global _pvp_encounter
    with _lock:
        _pvp_encounter = None

