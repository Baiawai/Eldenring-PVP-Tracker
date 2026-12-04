"""Exercise the real Steam observer with isolated state and synthetic peers."""
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch
import os

from flask import Flask

# application.functions imports the Flask application from __main__.
app = Flask(__name__)
from application import runtime_paths

image_root = Path(os.environ['APPDATA']) / 'observer-test-images'
image_root.mkdir(parents=True, exist_ok=True)
runtime_paths.image_dir = lambda: image_root
from application import functions
from application.overlay_peer_roles import RoleTracker

host = {'id': '76561198000000001', 'name': 'Synthetic Steam owner', 'lobby_owner': True}
other = {'id': '76561198000000002', 'name': 'Synthetic Steam visitor', 'lobby_owner': False}
owner = {'observed': True, 'is_local': False, 'revision': 7, 'seen_at': 1000.0}
roles = RoleTracker()
roles.begin_invasion()
history = Mock()
history.observe.return_value = 0
history.active_session_host_id.return_value = ''
history.resolve_pvp_death_correlation.return_value = False

with ExitStack() as stack:
    for name, value in {'run_monitor': True, 'monitor_ready': True, 'monitor_error': False,
                        'fight': True, 'mode_detected': True, 'mode_select': 'Invasion',
                        'opponent_name': 'NO NAME', 'overlay_peer_roles': roles,
                        'steam_history': history, 'pvp_departure_buffer': Mock()}.items():
        stack.enter_context(patch.object(functions, name, value))
    stack.enter_context(patch.object(functions, '_capture_live_defense_roles'))
    stack.enter_context(patch.object(functions, 'lobby_host_session_started_at', return_value=999.0))
    # First OCR already contains the host name, but a multi-peer snapshot
    # without Steam owner proof cannot associate it with a particular card.
    functions._observe_steam_peers('active', [host, other], owner_observation=owner)
    assert all('game_name' not in peer for peer in roles.annotate([host, other]))
    # Once history confirms the owner, the real observer replays the already
    # captured name after set_invasion_steam_host for that exact snapshot.
    history.active_session_host_id.return_value = host['id']
    functions._observe_steam_peers('active', [host, other], owner_observation=owner)
    cards = roles.annotate([host, other])
    assert cards[0].get('role') == 'host' and cards[0].get('game_name') == 'NO NAME'
    assert 'game_name' not in cards[1]
    # Stopping the invasion must prevent reusing its name on a later world.
    roles.end_invasion()
    roles.begin_invasion()
    assert all('game_name' not in peer for peer in roles.annotate([host, other]))
    # If an ally connects first, that sole peer must not receive the host's
    # OCR name before Steam confirms which account actually owns the lobby.
    history.active_session_host_id.return_value = ''
    functions._observe_steam_peers('active', [other], owner_observation=owner)
    assert 'game_name' not in roles.annotate([other])[0]
    history.active_session_host_id.return_value = host['id']
    functions._observe_steam_peers('active', [other, host], owner_observation=owner)
    cards = roles.annotate([other, host])
    assert 'game_name' not in cards[0]
    assert cards[1].get('role') == 'host' and cards[1].get('game_name') == 'NO NAME'
    # A provisional visitor can leave before the real owner appears.  That
    # must not permanently prevent the owner from receiving its OCR name.
    roles.end_invasion()
    roles.begin_invasion()
    history.active_session_host_id.return_value = ''
    functions._observe_steam_peers('active', [other], owner_observation=owner)
    assert 'game_name' not in roles.annotate([other])[0]
    functions._observe_steam_peers('active', [], owner_observation=owner)
    history.active_session_host_id.return_value = host['id']
    functions._observe_steam_peers('active', [host], owner_observation=owner)
    assert roles.annotate([host])[0].get('game_name') == 'NO NAME'
