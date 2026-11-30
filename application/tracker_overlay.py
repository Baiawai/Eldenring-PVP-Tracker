"""Coordinate the optional window using read-only tracker snapshots."""
import logging
import threading
import textwrap
import win32gui

from application import overlay_settings, overlay_player_tags, peer_rankings, steam_encounter_counts, tracker_overlay_data, tracker_overlay_event, tracker_overlay_scene, tracker_overlay_window
from application.overlay_peer_roles import annotate_arena_duelist

_LOG = logging.getLogger(__name__)
_lock = threading.Lock()
_started = False
_content = ()
_options = {}
_view = None
_status = 'disabled'


def status():
    with _lock:
        return _status


def _set_state(content, state, options=None, view=None):
    global _content, _status, _options, _view
    with _lock:
        _content, _status = tuple(content), state
        if options is not None:
            _options = dict(options)
        _view = view


def _game_window():
    try:
        hwnd = win32gui.FindWindow(None, 'ELDEN RING™')
        return hwnd if hwnd and win32gui.IsWindowVisible(hwnd) and not win32gui.IsIconic(hwnd) else None
    except Exception:
        return None


def _game_is_foreground(functions, hwnd):
    try:
        return bool(hwnd and functions.get_foreground_window() == hwnd and
                    functions.get_window_text(hwnd) == 'ELDEN RING™')
    except Exception:
        return False


def _capture_is_available(functions, hwnd=None):
    # WGC can capture an unfocused game. Desktop capture cannot; the latest
    # confirmed backend and the Steam overlay must both be checked separately.
    if not (functions.run_monitor and functions.monitor_ready and not functions.monitor_error
            and functions.capture_available):
        return False
    try:
        hwnd = hwnd or _game_window()
        session = functions.capture_session
        backend = session.status.get('backend') if session is not None else None
        if (not hwnd or backend not in ('wgc', 'screen') or
                functions.steam_overlay_open or functions.capture_display.overlay_blocks(hwnd)):
            return False
        if backend == 'screen' and not _game_is_foreground(functions, hwnd):
            return False
    except Exception:
        return False
    return True


def _game_is_visible():
    """Check the game's window without requiring it to own the foreground."""
    return bool(_game_window())


def _window_content(functions):
    with _lock:
        lines = _content
        options = dict(_options)
        view = _view
    if not lines:
        return []
    hwnd = _game_window()
    game_foreground = _game_is_foreground(functions, hwnd)
    capture_active = _capture_is_available(functions, hwnd)
    visibility = options.get('visibility_mode', overlay_settings.DEFAULT_OPTIONS['visibility_mode'])
    if visibility == 'capture' and not (capture_active and game_foreground):
        return []
    if visibility == 'capture_background' and not capture_active:
        return []
    if visibility == 'game_foreground' and not game_foreground:
        return []
    if visibility == 'game_visible' and not hwnd:
        return []
    if visibility == 'tracking' and not functions.run_monitor:
        return []
    if visibility not in ('capture', 'capture_background', 'game_foreground', 'game_visible', 'tracking', 'always'):
        return []
    # The monitor's status can lag after Alt-Tab or an interruption. Report
    # the current capture state without modifying the shared tracking state.
    if (not capture_active and functions.run_monitor and functions.monitor_ready and
            not functions.monitor_error and functions.game_running is True and
            isinstance(view, dict) and view.get('status_kind') not in
            ('stopped', 'starting', 'error', 'waiting_game')):
        view = dict(view)
        labels = view.get('labels') or {}
        paused = labels.get('capture_paused', 'Capture paused')
        view['status'] = paused
        view['status_kind'] = 'capture_paused'
        if options.get('show_status', True):
            lines = (paused,) + lines[1:]
    return {'lines': lines, 'capture_active': capture_active, 'options': options, 'view': view}


def _read_content(functions):
    content = _window_content(functions)
    return content['lines'] if content else ()


def _player_count(snapshot):
    """An inactive Steam reader cannot confirm that the session is empty."""
    return len(snapshot['peers']) if snapshot.get('peer_status') == 'active' else None


def _format(snapshot, event, options=None):
    options = options or {}
    labels = snapshot['labels']
    lines = []
    if options.get('show_status', True):
        lines.append(snapshot['status_text'])
    if options.get('show_mode', True):
        lines.append(labels['mode'] + ' : ' + snapshot['mode_text'])
    if options.get('show_player_count', False):
        count = _player_count(snapshot)
        lines.append(labels['player_count'] + ' : ' + (str(count) if count is not None else '—'))
    if options.get('show_peers', True):
        if snapshot['peers']:
            for peer in snapshot['peers']:
                ping = str(peer['ping']) + ' ms' if peer['ping'] is not None else '—'
                lines.append((peer['name'] or '—') + ' · ' + ping)
        else:
            lines.append(snapshot['peer_status_text'])
    if options.get('show_event', True):
        event = event or labels['no_event']
        for paragraph in event.splitlines():
            lines.extend(textwrap.wrap(paragraph, width=42) or [''])
    return lines


def _worker(functions):
    window = None
    was_enabled = False
    while True:
        try:
            active = overlay_settings.enabled()
            if not active:
                _set_state((), 'disabled')
                if window is not None:
                    window.stop()
                    window = None
                was_enabled = False
            else:
                if not was_enabled:
                    was_enabled = True
                    try:
                        window = tracker_overlay_window.OverlayWindow(lambda: _window_content(functions))
                        window.start()
                    except Exception:
                        window = None
                        _LOG.exception('Unable to start tracker overlay window')
                error = window.error if window is not None else 'window_error'
                if error:
                    _set_state((), error)
                else:
                    options = overlay_settings.options()
                    need_peers = options['show_peers'] or options.get('show_player_count', False)
                    peer_snapshot = functions.peer_tracking.passive_snapshot() if need_peers else None
                    snapshot = tracker_overlay_data.build_snapshot(
                        language=functions.langue_select,
                        running=functions.run_monitor, ready=functions.monitor_ready,
                        error=functions.monitor_error, game_running=functions.game_running,
                        game_detected=functions.game_detected, fight=functions.fight,
                        mode=functions.mode_select if functions.mode_detected else '',
                        peers=peer_snapshot)
                    event_snapshot = tracker_overlay_event.snapshot(functions.langue_select)
                    event = event_snapshot['text']
                    cards = tracker_overlay_scene.cards(peer_snapshot or {}, options,
                        getattr(functions.peer_tracking, 'avatar_png', None),
                        language=functions.langue_select)
                    cards = functions.overlay_peer_roles.annotate(cards)
                    arena_peer = ''
                    if (len(cards) == 1 and functions.run_monitor and functions.monitor_ready and
                            not functions.monitor_error and functions.fight and functions.mode_detected and
                            functions.mode_select == 'Arena'):
                        history = getattr(functions, 'steam_history', None)
                        if history is not None:
                            try:
                                arena_peer = history.active_arena_participant_id()
                            except Exception:
                                _LOG.exception('Unable to identify the arena peer')
                    cards = annotate_arena_duelist(cards, mode=functions.mode_select,
                        mode_detected=functions.mode_detected, running=functions.run_monitor,
                        ready=functions.monitor_ready, error=functions.monitor_error,
                        fight=functions.fight, participant_id=arena_peer)
                    try:
                        overlay_player_tags.annotate(cards, options, functions.langue_select)
                    except Exception:
                        _LOG.exception('Unable to read player categories for the overlay')
                    counts = steam_encounter_counts.snapshot(
                        [card['id'] for card in cards],
                        enabled=bool(options.get('show_player_stats')))
                    for card in cards:
                        card['encounters'] = counts.get(card['id'])
                    try:
                        matches = peer_rankings.tracker_members(
                            [card['id'] for card in cards],
                            enabled=options.get('show_tracker_user', True) is True)
                        for card in cards:
                            if matches.get(card['id']) is True:
                                card['tracker_member'] = True
                    except Exception:
                        _LOG.exception('Unable to read confirmed tracker participants')
                    view = {'status': snapshot['status_text'], 'status_kind': snapshot['status'], 'mode': snapshot['mode_text'],
                            'mode_id': functions.mode_select if functions.mode_detected else '',
                            'peer_status': snapshot['peer_status_text'], 'labels': snapshot['labels'],
                            'cards': cards, 'player_count': _player_count(snapshot), 'event': event,
                            'event_kind': event_snapshot['kind'], 'event_opponent': event_snapshot.get('opponent', '')}
                    _set_state(_format(snapshot, event, options), 'running', options, view)
        except Exception:
            _set_state((), 'window_error')
            _LOG.exception('Unable to update tracker overlay')
        threading.Event().wait(1)


def start(functions):
    """Start one coordinator after the tracker has actually launched."""
    global _started
    with _lock:
        if _started:
            return False
        _started = True
    try:
        threading.Thread(target=_worker, args=(functions,), name='tracker-overlay-control', daemon=True).start()
    except Exception:
        with _lock:
            _started = False
        raise
    return True
