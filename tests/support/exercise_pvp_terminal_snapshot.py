"""Exercise terminal staging with real role/history logic and synthetic peers."""
import copy
from datetime import datetime
import json
import sqlite3
import tempfile
import threading
import types
import uuid
from contextlib import closing
import time
from unittest.mock import patch
from flask import Flask

app = Flask(__name__)
from application import character_data_scope, pvp_departure_events, pvp_terminal_events, steam_history
from application.overlay_peer_roles import RoleTracker


first = {'id': '76561198000000001', 'name': 'Synthetic first'}
second = {'id': '76561198000000002', 'name': 'Synthetic second'}
saved = {}
calls = []


def write(scope, records, *, subject_ref=None, host_ref=None):
    assert scope == {'_local_character': 'synthetic-character'}
    calls.append(copy.deepcopy(records))
    updated = {}
    for record in records:
        key = (record['event_id'], record['result']['event_id'])
        saved[key] = copy.deepcopy(record['result'])
        updated[record['event_id']] = {'id': record['steam_id'], 'name': 'Synthetic'}
    return updated


def setup():
    saved.clear()
    calls.clear()
    steam_history.character_changed()
    states = {}
    for index, peer in enumerate((first, second), 1):
        states[peer['id']] = {'id': index, 'steam': dict(peer), 'mode': 'Invasion',
                              'namespace': None, 'first_seen_at': time.time() - 10}
    steam_history._known.update(states)
    steam_history._observation_available = True
    steam_history._pvp_encounter = {'mode': 'Invasion', 'role_token': object(),
        'observation_gap': False, 'namespace': None, 'provenance': {}, 'participants': states,
        'host_evidence': None, 'world_started_at': time.time() - 10}
    roles = RoleTracker()
    roles.begin_invasion()
    roles.update_peers('active', [first, second])
    return roles


with patch.object(character_data_scope, 'current_character', return_value='synthetic-character'), \
     patch.object(steam_history, 'append_pvp_events', side_effect=write):
    # Interleave a terminal OCR event between a new Steam snapshot and the
    # history observer validating it. Both references and the owner revision
    # must agree; the role -> history lock order remains unchanged.
    def pending_host_case(*, revision=7, owner_id=None, observed=True, proof_state=None,
                          stale=False, conflict=False, intermediate=False, seen_offset=0,
                          local=False, foreign=False, missing_proof=False):
        roles = setup()
        now = time.time()
        first_owner = dict(first, lobby_owner=True)
        observation = {'observed': True, 'is_local': False, 'revision': 7, 'seen_at': now}
        token = roles.update_peers('active', [first_owner, second], owner_observation=observation)
        roles.set_invasion_steam_host(first['id'], token)
        if intermediate:
            with roles._lock:
                roles._bindings[second['id']] = (roles._peers[second['id']], 'cooperator',
                                                 'synthetic second', 'Synthetic second')
                roles._invasion_inferred_roles.add(second['id'])
        proof = types.SimpleNamespace(invalid=False, departed=False, expired=False, kind='peer',
                                      peer_id=first['id'], peer_event_id=1,
                                      revision=7, last_revision=7, seen_at=now)
        if proof_state:
            setattr(proof, proof_state, True)
        if stale:
            proof.seen_at = now - 121
        steam_history._pvp_encounter['host_evidence'] = None if missing_proof else proof
        if foreign:
            steam_history._known[first['id']]['namespace'] = object()
        incoming = [dict(first, lobby_owner=(owner_id in (None, first['id'], 'both'))),
                    dict(second, lobby_owner=(owner_id in (second['id'], 'both')))]
        roles.update_peers('active', incoming, owner_observation={
            'observed': observed, 'is_local': local, 'revision': revision, 'seen_at': now + seen_offset})
        if conflict:
            with roles._lock:
                roles._bindings[first['id']] = (roles._peers[first['id']], 'ally', 'other', 'Other')
        results = []
        def guarded_write(*args, **kwargs):
            assert roles._lock.locked() and steam_history._lock.locked(), 'role -> history lock order changed'
            return write(*args, **kwargs)
        def capture():
            if not intermediate:
                return pvp_terminal_events.record_terminal('Invasion', 'victory', steam_history, roles)
            sighting = {'name': 'Synthetic second', 'role': 'cooperator', 'event': 'died',
                        'mode': 'Invasion', 'relation': 'opponent'}
            reference = (1, 'synthetic-character', None, datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f'))
            return roles.with_pvp_death_snapshot(sighting, lambda snapshot: steam_history.record_pvp_death(
                steam_history._pvp_encounter['role_token'], snapshot, sighting=sighting,
                sighting_reference=reference, event_id=str(uuid.uuid4()), occurred_at=time.time()))
        with patch.object(steam_history, 'append_pvp_events', side_effect=guarded_write):
            thread = threading.Thread(target=lambda: results.append(capture()), daemon=True)
            thread.start()
            thread.join(timeout=3)
        assert not thread.is_alive(), 'terminal snapshot deadlocked'
        if foreign:
            assert results == [None] and not calls
            return {}
        assert results and results[0] and len(calls) == 1
        return {record['steam_id']: record['result'] for record in calls[0]}

    projected = pending_host_case()
    assert projected[first['id']]['subject_steam_id'] == first['id']
    assert projected[first['id']]['participant_role'] == 'host'
    assert projected[first['id']]['outcome'] == 'defeat'
    # A continuously observed owner can remain valid for a long invasion
    # even when Steam has not repeated GetLobbyOwner for over two minutes.
    projected = pending_host_case(stale=True)
    assert projected[first['id']]['subject_steam_id'] == first['id']
    assert projected[first['id']]['participant_role'] == 'host'
    for changed in ({'revision': 8}, {'revision': None}, {'owner_id': second['id']},
                    {'owner_id': 'both'}, {'observed': False}, {'local': True},
                    {'seen_offset': -1}, {'seen_offset': 10},
                    {'proof_state': 'invalid'}, {'proof_state': 'departed'}, {'proof_state': 'expired'},
                    {'missing_proof': True}, {'conflict': True}):
        projected = pending_host_case(**changed)
        assert all(event['subject_steam_id'] is None and event['participant_role'] != 'host'
                   for event in projected.values()), changed
    pending_host_case(foreign=True)
    projected = pending_host_case(intermediate=True)
    assert projected[first['id']]['participant_role'] == 'host'
    assert projected[first['id']]['outcome'] == 'neutral'
    assert projected[second['id']]['participant_role'] == 'unknown'
    assert all(event['subject_steam_id'] is None for event in projected.values())
    projected = pending_host_case(intermediate=True, stale=True)
    assert projected[first['id']]['participant_role'] == 'host'
    for changed in ({'revision': 8}, {'owner_id': second['id']}, {'missing_proof': True}, {'conflict': True}):
        projected = pending_host_case(intermediate=True, **changed)
        assert all(event['participant_role'] != 'host' for event in projected.values()), changed

    roles = setup()
    now = time.time()
    owner = {'observed': True, 'is_local': False, 'revision': 7, 'seen_at': now}
    token = roles.update_peers('active', [dict(first, lobby_owner=True), second], owner_observation=owner)
    roles.set_invasion_steam_host(first['id'], token)
    steam_history._pvp_encounter['host_evidence'] = types.SimpleNamespace(
        invalid=False, departed=False, expired=False, kind='peer', peer_id=first['id'],
        peer_event_id=1, revision=7, last_revision=7, seen_at=now)
    roles.update_peers('active', [second], owner_observation=owner)
    steam_history._known.pop(first['id'])
    assert pvp_terminal_events.record_terminal('Invasion', 'victory', steam_history, roles)
    assert len(calls) == 1 and all(record['result']['subject_steam_id'] is None
                                   and record['result']['participant_role'] != 'host'
                                   for record in calls[0])

    roles = setup()
    receipt = pvp_terminal_events.stage_return(steam_history, roles)
    assert receipt and not calls  # The first OCR reading is not published yet.
    roles.update_peers('active', [first])
    steam_history._known.pop(second['id'])  # A peer left before the result delay elapsed.
    assert pvp_terminal_events.commit_return(steam_history, receipt)
    assert len(calls) == 1 and len(calls[0]) == 2
    assert all(record['result']['event_id'] == receipt and record['result']['outcome'] == 'neutral'
               for record in calls[0])
    assert pvp_terminal_events.correct_return(steam_history, receipt, 'connection_error')
    assert len(saved) == 2 and all(value['event_id'] == receipt and value['reason'] == 'connection_error'
                                   for value in saved.values())

    roles = setup()
    receipt = pvp_terminal_events.stage_return(steam_history, roles)
    assert receipt and pvp_terminal_events.cancel_return(steam_history, receipt)
    assert not pvp_terminal_events.commit_return(steam_history, receipt) and not calls

    roles = setup()
    clock = [0.0]
    departures = pvp_departure_events.DepartureBuffer(clock=lambda: clock[0])
    # Freeze before the old peer is retired by either subsystem.
    departures.observe_before_update(steam_history, roles, 'Invasion', 'active', [first], enabled=True)
    assert not calls
    roles.update_peers('active', [first])
    steam_history._known.pop(second['id'])
    clock[0] = 21.0
    departures.observe_before_update(steam_history, roles, 'Invasion', 'active', [first], enabled=True)
    assert len(calls) == 1 and len(calls[0]) == 2
    assert all(record['result']['event_type'] == 'departure'
               and record['result']['reason'] is None
               and record['result']['outcome'] in ('neutral', None) for record in calls[0])

    roles = setup()
    clock[0] = 0.0
    departures = pvp_departure_events.DepartureBuffer(clock=lambda: clock[0])
    departures.observe_before_update(steam_history, roles, 'Invasion', 'active', [first], enabled=True)
    roles.update_peers('active', [first])
    steam_history._known.pop(second['id'])
    clock[0] = 10.0
    marker = departures.begin_death()
    departures.finish_death(steam_history, marker, second['id'])
    clock[0] = 21.0
    departures.observe_before_update(steam_history, roles, 'Invasion', 'active', [first], enabled=True)
    assert not calls  # Reverse order: the death supersedes the pending departure.

    roles = setup()
    roles.update_peers('active', [first])
    steam_history._known.pop(second['id'])
    clock[0] = 0.0
    departures = pvp_departure_events.DepartureBuffer(clock=lambda: clock[0])
    departures.observe_before_update(steam_history, roles, 'Invasion', 'active', [], enabled=True)
    roles.update_peers('active', [])
    steam_history._known.pop(first['id'])
    clock[0] = 21.0
    departures.observe_before_update(steam_history, roles, 'Invasion', 'active', [], enabled=True)
    assert len(calls) == 1 and len(calls[0]) == 1
    assert calls[0][0]['result']['subject_steam_id'] == first['id']

    roles = setup()
    clock[0] = 0.0
    departures = pvp_departure_events.DepartureBuffer(clock=lambda: clock[0])
    departures.observe_before_update(steam_history, roles, 'Invasion', 'active', [first], enabled=True)
    roles.update_peers('active', [first])
    steam_history._known.pop(second['id'])
    steam_history.begin_pvp_encounter('Invasion')
    clock[0] = 21.0
    departures.observe_before_update(steam_history, roles, 'Invasion', 'active', [first], enabled=True)
    assert not calls  # A new world cannot publish an exit frozen in the old one.

    roles = setup()
    receipt = pvp_terminal_events.stage_return(steam_history, roles)
    steam_history._pvp_encounter['observation_gap'] = True
    assert not pvp_terminal_events.commit_return(steam_history, receipt) and not calls

# Exercise the exact same final-peer path through the real local transaction.
from application import detection_history
with tempfile.TemporaryDirectory(prefix='pvp-last-peer-db-') as folder:
    db_path = folder + '/history.sqlite'
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute('CREATE TABLE detection_history (id INTEGER PRIMARY KEY, kind TEXT, mode TEXT, metadata BLOB, character_id TEXT, message BLOB)')
        db.execute('INSERT INTO detection_history VALUES (?, ?, ?, ?, ?, ?)',
                   (1, 'steam_encounter', 'Invasion', json.dumps(first).encode(), 'synthetic-character', b''))
    with patch.object(character_data_scope, 'current_character', return_value='synthetic-character'), \
         patch.object(detection_history, '_connect', side_effect=lambda: sqlite3.connect(db_path)), \
         patch.object(detection_history, 'encrypt_value', side_effect=lambda value: value.encode('utf-8')), \
         patch.object(detection_history, 'decrypt_value', side_effect=lambda value: value), \
         patch.object(steam_history, 'append_pvp_events', side_effect=detection_history.append_pvp_events):
        roles = setup()
        roles.update_peers('active', [first])
        steam_history._known.pop(second['id'])
        now = [0.0]
        departures = pvp_departure_events.DepartureBuffer(clock=lambda: now[0])
        departures.observe_before_update(steam_history, roles, 'Invasion', 'active', [], enabled=True)
        roles.update_peers('active', [])
        steam_history._known.pop(first['id'])
        steam_history._pvp_encounter['ambiguous'] = True
        with patch.object(steam_history, '_record_shared_tracker_result'):
            steam_history.finish_pvp_encounter('no_result', '2026-01-01 00:00:00', 'Invasion')
        assert steam_history._pvp_encounter is None
        assert steam_history.pvp_departure_token('Invasion') is not None
        now[0] = 21.0
        departures.observe_before_update(steam_history, roles, 'Invasion', 'active', [],
                                          enabled=True, allow_stage=False)
        with closing(sqlite3.connect(db_path)) as db:
            data = json.loads(db.execute('SELECT metadata FROM detection_history WHERE id=1').fetchone()[0])
        assert len(data['local_pvp_events']) == 1
        assert data['local_pvp_events'][0]['subject_steam_id'] == first['id']
        assert data['local_pvp_events'][0]['event_type'] == 'departure'

print('Real role/history snapshot, SQLite final-peer departure, return and cancellation OK.')
