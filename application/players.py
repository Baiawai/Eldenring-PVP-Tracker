"""Local opponent journal, derived from recorded captures."""
import sqlite3
import sys
import base64
import binascii
import secrets
import re
import time
import threading
from datetime import datetime, timedelta
import unicodedata
from collections import Counter
from contextlib import closing, contextmanager
from pathlib import Path

from flask import abort, jsonify, redirect, request, Response
from cryptography.fernet import InvalidToken
from __main__ import app
from application.init import database_capture
from application.secur import decrypt_rows
from application.player_sightings import read_sightings
from application.player_encounter_events import project_steam_events
from application.detection_history import read_steam_history
from application import steam_avatar_store, player_tags, steam_friendships, character_data_scope, capture_ownership, dominance, steam_game_names


_steam_event_index_lock = threading.Lock()
_steam_event_index = {}
_player_snapshots_lock = threading.Lock()
_player_snapshots = {}
_PLAYER_SNAPSHOT_TTL = 90


def _owner(write=False):
    scope = request.args.get('scope')
    try:
        return (character_data_scope.require_writable(scope) if write
                else character_data_scope.view_character(scope))
    except character_data_scope.ScopeUnavailable as error:
        if str(error) == 'scope_read_only':
            abort(403)
        if str(error) == 'invalid_scope':
            abort(400)
        abort(503)


@contextmanager
def _selection_write():
    """Serialize a player's edit with changes to the selected character."""
    online = sys.modules.get('application.online_leaderboard')
    guard = getattr(online, '_CHARACTER_SELECTION_LOCK', None)
    if guard is None:
        try:
            if character_data_scope.current_character() is not None:
                abort(503)
        except character_data_scope.ScopeUnavailable:
            abort(503)
    acquired = bool(guard and guard.acquire(blocking=False))
    if guard and not acquired:
        abort(409)
    try:
        yield
    finally:
        if acquired:
            guard.release()


def _check_expected_owner(owner, expected, supplied):
    # An old tab without an owner cannot safely edit a selected profile.
    if (not supplied and owner is not None) or (supplied and expected != owner):
        abort(409)


@app.route('/character-data-scope-status', methods={'GET'})
def character_data_scope_status():
    try:
        ident = character_data_scope.current_character()
    except character_data_scope.ScopeUnavailable:
        return jsonify(supported=True, selected=None), 503
    return jsonify(supported=True, selected=ident is not None, character_id=ident)


@app.route('/api/dominance', methods={'GET'})
def player_dominance():
    from application.detection_history import read_dominance_history
    owner = _owner()
    unassigned = request.args.get('scope') == 'unassigned'
    if owner is None and not unassigned:
        return jsonify(selected=False, character_id=None, dominated=None, dominant=None)
    try:
        counts = dominance.summarize(read_dominance_history(owner))
        if _owner() != owner:
            abort(409)
    except (OSError, sqlite3.Error, ValueError, InvalidToken, UnicodeError, RuntimeError):
        abort(503)
    return jsonify(selected=owner is not None, character_id=owner, **counts)


@app.route('/api/statistics/dashboard', methods={'GET'})
def statistics_dashboard():
    from application import statistics_dashboard as dashboard
    from application.detection_history import read_dominance_history
    mode = request.args.get('mode', '')
    period = request.args.get('period', '')
    if mode not in dashboard.MODES or period not in dashboard.PERIODS:
        abort(400)
    try:
        owner = character_data_scope.current_character()
        if owner is None:
            return jsonify(error='selection_required'), 409
        with closing(sqlite3.connect(Path(database_capture).resolve().as_uri() + '?mode=ro', uri=True, timeout=10)) as con:
            predicate, params = capture_ownership.clause(con, 'c', owner)
            rows = con.execute('SELECT c.id,c.victory,c.defeat,c.egality,c.time,c.date,c.mode '
                               'FROM tabel_captures c WHERE ' + predicate + ' ORDER BY c.id DESC', params).fetchall()
        result = dashboard.summarize(decrypt_rows(rows), mode, period)
        events = read_dominance_history(owner) if mode == 'Arena' else []
        result['dominance'] = dominance.summarize(events) if mode == 'Arena' else None
        opponents = dashboard.arena_opponents(events) if mode == 'Arena' else []
        result['rivals'] = dashboard.repeated_rivals(opponents)
        result['dominance_players'] = dashboard.dominance_players(opponents)
        if character_data_scope.current_character() != owner:
            return jsonify(error='selection_changed'), 409
    except (character_data_scope.ScopeUnavailable, OSError, sqlite3.Error, ValueError, TypeError,
            InvalidToken, UnicodeError, RuntimeError):
        abort(503)
    return jsonify(character_id=owner, mode=mode, period=period, **result)


@app.route('/api/statistics/last-mode', methods={'GET'})
def statistics_last_mode():
    """Use the selected character's latest confirmed fight, then a saved capture.

    Older versions did not record the latest combat mode separately. Their
    newest still-attributed result capture is a conservative local fallback;
    no timestamps or modes are fabricated or written during this read.
    """
    from application import character_stats
    from application.init import database_user
    try:
        owner = character_data_scope.current_character()
        if owner is None:
            return jsonify(error='selection_required'), 409
        uri = Path(database_user).resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True, timeout=10)) as con:
            mode = character_stats.last_played_mode(con, owner)
        source = 'combat' if mode is not None else 'capture'
        if mode is None:
            uri = Path(database_capture).resolve().as_uri() + '?mode=ro'
            with closing(sqlite3.connect(uri, uri=True, timeout=10)) as con:
                predicate, params = capture_ownership.clause(con, 'c', owner)
                rows = con.execute('SELECT c.id,c.mode FROM tabel_captures c WHERE ' + predicate +
                                   ' ORDER BY c.id DESC', params)
                for row in rows:
                    candidate = decrypt_rows([row])[0][1]
                    if candidate in character_stats.MODES:
                        mode = candidate
                        break
        if mode is None:
            mode, source = 'Arena', 'default'
        if character_data_scope.current_character() != owner:
            return jsonify(error='selection_changed'), 409
    except (character_data_scope.ScopeUnavailable, OSError, sqlite3.Error, ValueError,
            InvalidToken, UnicodeError, RuntimeError):
        abort(503)
    response = jsonify(character_id=owner, mode=mode, source=source)
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.route('/players/categories', methods={'GET', 'POST'})
def player_categories():
    if request.method == 'GET':
        owner = _owner()
        counts = player_tags.category_counts(owner)
        history = read_steam_history(character_id=owner)
        friends = sum(steam_friendships.known_relationships(history).values())
        if friends:
            counts['steam_friend'] = friends
        steam_ids = [str(event.get('steam', {}).get('id', '')) for event in history
                     if isinstance(event.get('steam'), dict)]
        watch = request.args.get('watch_tracker_members') == '1'
        matches, pending, revision, complete, available = _tracker_members(steam_ids, schedule=False, scope=owner, renew=watch)
        confirmed = sum(matches.get(ident) is True for ident in set(steam_ids))
        if confirmed:
            counts['tracker_user'] = confirmed
        return jsonify({'categories': player_tags.categories(), 'counts': counts, 'multi_category':True,
                        'tracker_user_pending': pending, 'tracker_user_revision': revision,
                        'tracker_user_complete': complete, 'tracker_user_available': available})
    payload = request.get_json(silent=True)
    with _selection_write():
        owner = _owner(write=True)
        expected = request.headers.get('X-Tracker-Character')
        _check_expected_owner(owner, expected or None, expected is not None)
        try:
            category = player_tags.create_category(payload.get('name') if isinstance(payload, dict) else None,
                                                   payload.get('color', player_tags.CUSTOM_COLOUR) if isinstance(payload, dict) else None)
        except ValueError as error:
            return jsonify(error=str(error)), 400
    return jsonify({'category': category}), 201


@app.route('/players/categories/<category_id>', methods={'DELETE'})
def delete_player_category(category_id):
    with _selection_write():
        owner = _owner(write=True)
        expected = request.headers.get('X-Tracker-Character')
        _check_expected_owner(owner, expected or None, expected is not None)
        try:
            deleted = player_tags.delete_category(category_id, owner)
        except ValueError as error:
            if str(error) == 'category_used_by_other_character':
                return jsonify(error='category_used_by_other_character'), 409
            return jsonify(error='default_category'), 403
    if not deleted:
        return jsonify(error='invalid_category'), 404
    with _player_snapshots_lock:
        _player_snapshots.clear()
    return jsonify({'request': 'success'})


@app.route('/players/preferences', methods={'POST'})
def player_preferences():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error='invalid_request'), 400
    with _selection_write():
        owner = _owner(write=True)
        _check_expected_owner(owner, payload.get('character_id'), 'character_id' in payload)
        try:
            legacy = 'categories' not in payload
            changed = player_tags.set_preference(payload.get('source'), payload.get('identity'),
                                                payload.get('category') if legacy else payload.get('categories'), payload.get('favourite'), legacy=legacy, character_id=owner)
        except ValueError as error:
            return jsonify(error=str(error)), 400
    with _player_snapshots_lock:
        key = player_tags.identity(payload['source'], payload['identity'])
        for token, cached in list(_player_snapshots.items()):
            if cached.get('character_id') != owner:
                continue
            filter_category = cached.get('category_filter', '')
            membership_changed = filter_category and ((filter_category in changed['previous_categories']) != (filter_category in changed['categories']))
            if membership_changed or (cached.get('filter') == 'favourite' and changed['favourite_changed']):
                _player_snapshots.pop(token, None)
                continue
            for player in cached['players']:
                try:
                    matches = player_tags.player_identity(player) == key
                except (KeyError, TypeError, ValueError):
                    matches = False
                if matches:
                    player['categories'] = player_tags.automatic_categories(player) + changed['categories'][:]
                    player['category'] = changed['categories'][0] if changed['categories'] else None
                    player['favourite'] = changed['favourite']
    return jsonify({'request': 'success'})


@app.route('/players/steam/<steam_id>/website', methods={'GET'})
def player_steam_website(steam_id):
    """Open the configured website only after the operator chooses the link."""
    if re.fullmatch(r'[0-9]{17}', steam_id, flags=re.ASCII) is None:
        abort(404)
    from application import local_test, online_leaderboard
    try:
        origin = online_leaderboard._base_url()
        if online_leaderboard.FROZEN:
            valid = online_leaderboard.STORE_BUILD and origin == 'https://eldenringpvp.com'
        else:
            valid = bool(origin and local_test.is_loopback_origin(origin))
    except (OSError, TypeError, ValueError):
        valid = False
    if not valid:
        abort(503)
    response = redirect(origin.rstrip('/') + '/community/steam-players/' + steam_id, code=302)
    response.headers['Cache-Control'] = 'no-store'
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


@app.route('/players/steam-avatar/<steam_id>', methods={'GET'})
def player_steam_avatar(steam_id):
    # Only cached avatars linked to active Steam encounters are available.
    owner = _owner()
    expected = request.args.get('character_id')
    if expected is not None and (request.args.get('scope') != 'current' or not owner or expected != owner):
        abort(409)
    try:
        if not any(str(event.get('steam', {}).get('id', '')) == steam_id for event in read_steam_history(character_id=owner)):
            abort(404)
        data = steam_avatar_store.avatar(steam_id)
    except (OSError, sqlite3.Error):
        data = None
    if not data:
        abort(404)
    if expected is not None and _owner() != owner:
        abort(409)
    response = Response(data, mimetype='image/png')
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.route('/players/capture/<int:capture_id>', methods={'GET'})
def player_capture_image(capture_id):
    """Load one existing image on demand, without changing capture state."""
    owner = _owner()
    expected = request.args.get('character_id')
    if expected is not None and (request.args.get('scope') != 'current' or not owner or expected != owner):
        abort(409)
    with closing(sqlite3.connect(database_capture, timeout=10)) as con:
        if not capture_ownership.allowed_capture(con, capture_id, owner):
            abort(404)
        row = con.execute('SELECT id,base64 FROM tabel_captures WHERE id=?', (capture_id,)).fetchone()
    if not row or not row[1]:
        abort(404)
    try:
        image = base64.b64decode(decrypt_rows([row])[0][1], validate=True)
    except (ValueError, TypeError, UnicodeError, binascii.Error, InvalidToken):
        abort(404)
    if not image:
        abort(404)
    if expected is not None and _owner() != owner:
        abort(409)
    response = Response(image, mimetype='image/jpeg')
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.route('/players/steam-avatar/request', methods={'POST'})
def request_player_steam_avatar():
    steam_id = request.form.get('steam_id', '')
    if len(steam_id) != 17 or not steam_id.isascii() or not steam_id.isdigit():
        abort(404)
    with _selection_write():
        owner = _owner(write=True)
        expected = request.headers.get('X-Tracker-Character')
        _check_expected_owner(owner, expected or None, expected is not None)
        with _steam_event_index_lock:
            event_ids = tuple(_steam_event_index.get(owner, {}).get(steam_id, ())[:steam_avatar_store.MAX_EVENT_IDS])
        try:
            if not steam_avatar_store.active_event_matches(steam_id, event_ids):
                abort(404)
            if steam_avatar_store.avatar(steam_id):
                return jsonify({'state': 'cached'})
            # This only queues an existing helper: it cannot start Steam or the game.
            from application import peer_tracking
            enqueue = getattr(peer_tracking, 'request_historical_avatar', None)
            state = enqueue(steam_id, event_ids) if callable(enqueue) else 'unavailable'
            if state not in ('queued', 'unavailable', 'rate_limited'):
                state = 'unavailable'
            return jsonify({'state': state})
        except (OSError, sqlite3.Error):
            return jsonify({'state': 'unavailable'})


def _build_players(character_id=None):
    global _steam_event_index
    with closing(sqlite3.connect(database_capture)) as con:
        predicate, params = capture_ownership.clause(con, 'c', character_id)
        records = con.execute(
            'SELECT id, name, victory, defeat, egality, time, date, mode '
            'FROM tabel_captures c WHERE ' + predicate + ' ORDER BY id DESC', params
        ).fetchall()

    players_by_name = {}
    unnamed = 0
    def get_player(name):
        key = name.casefold()
        return players_by_name.setdefault(key, {
            'name': name, 'total': 0, 'victories': 0, 'defeats': 0,
            'draws': 0, 'sightings': 0, 'roles': [], 'relations': [],
            'last_seen': '', 'history': [], 'capture_refs': [],
        })

    def add_unique(values, value):
        if value not in values:
            values.append(value)

    decoded_records = decrypt_rows(records)
    steam_events = read_steam_history(character_id=character_id)
    game_names_by_steam = steam_game_names.read_names(character_id)
    participant_events = project_steam_events(steam_events)
    friendships = steam_friendships.known_relationships(steam_events)
    # A recorded arena result identifies one Steam participant only when both
    # the capture and the Steam event are unique for the date and outcome.
    captures_by_result, events_by_result = {}, {}
    for row in decoded_records:
        flags = [str(value) == '1' for value in row[2:5]]
        outcome = ('victory' if flags == [True, False, False] else
                   'defeat' if flags == [False, True, False] else
                   'draw' if flags == [False, False, True] else None)
        if row[7] == 'Arena' and outcome:
            captures_by_result.setdefault((str(row[6]).strip(), outcome), []).append(row)
    for event in steam_events:
        steam = event['steam']
        if event['mode'] == 'Arena' and steam.get('match_date') and steam.get('outcome') in ('victory','defeat','draw'):
            events_by_result.setdefault((steam['match_date'], steam['outcome']), []).append(event)
    explicit_capture = {}
    for result_key, events in events_by_result.items():
        candidates_for_result = captures_by_result.get(result_key, [])
        if len(events) == 1 and len(candidates_for_result) == 1:
            explicit_capture[events[0]['id']] = candidates_for_result[0]
    record_by_id = {row[0]:row for row in decoded_records}

    def capture_ref(row, opponent=''):
        flags = [str(value) == '1' for value in row[2:5]]
        outcome = ('victory' if flags == [True, False, False] else
                   'defeat' if flags == [False, True, False] else
                   'draw' if flags == [False, False, True] else '')
        return {'id':row[0], 'date':str(row[6]).strip(), 'mode':str(row[7]),
                'outcome':outcome, 'duration':str(row[5]), 'opponent':opponent}
    index = {}
    for event in steam_events:
        value = event['steam'].get('id')
        sid = str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else ''
        if len(sid) == 17 and sid.isascii() and sid.isdigit():
            index.setdefault(sid, []).append(event['id'])
    with _steam_event_index_lock:
        _steam_event_index[character_id] = index
    arena_matches = []
    for row in decoded_records:
        if str(row[7]) != 'Arena' or str(row[1]).strip():
            continue
        flags = [str(value) == '1' for value in row[2:5]]
        outcome = ('victory' if flags == [True, False, False] else
                   'defeat' if flags == [False, True, False] else
                   'draw' if flags == [False, False, True] else None)
        try:
            end = datetime.fromisoformat(str(row[6]))
            duration = float(row[5])
        except (ValueError, TypeError):
            continue
        if outcome and 0 <= duration <= 3600:
            arena_matches.append({'id':row[0], 'end':end, 'duration':duration, 'outcome':outcome})

    # Backfill old unnamed arena captures only when the timing identifies one
    # and only one Steam encounter, and that encounter matches one capture.
    matched_capture_ids, inferred = set(), {}
    for event in steam_events:
        steam = event['steam']
        if steam.get('outcome') in ('victory', 'defeat', 'draw') and steam.get('match_date'):
            same = [m for m in arena_matches if m['end'].strftime('%Y-%m-%d %H:%M:%S') == steam['match_date'] and m['outcome'] == steam['outcome']]
            if len(same) == 1:
                matched_capture_ids.add(same[0]['id'])
    candidates = {}
    reverse = {}
    for match in arena_matches:
        if match['id'] in matched_capture_ids:
            continue
        earliest = match['end'] - timedelta(seconds=match['duration'] + 45)
        possible = []
        for event in steam_events:
            if event['steam'].get('outcome'):
                continue
            try:
                observed = datetime.fromisoformat(event['date'])
            except (ValueError, TypeError):
                continue
            if earliest <= observed <= match['end']:
                possible.append(event)
        if len(possible) == 1 and possible[0]['mode'] == 'Arena':
            candidates[match['id']] = possible[0]
            reverse.setdefault(possible[0]['id'], []).append(match)
    for match in arena_matches:
        event = candidates.get(match['id'])
        if event and len(reverse[event['id']]) == 1:
            inferred[event['id']] = match
            matched_capture_ids.add(match['id'])

    for row in decoded_records:
        name = unicodedata.normalize('NFKC', str(row[1])).strip()
        if not any(character.isalnum() for character in name):
            if row[0] not in matched_capture_ids:
                unnamed += 1
            continue
        player = get_player(name)
        add_unique(player['roles'], 'opponent')
        add_unique(player['relations'], 'opponent')
        flags = [str(value) == '1' for value in row[2:5]]
        outcome = ('victory' if flags == [True, False, False] else
                   'defeat' if flags == [False, True, False] else
                   'draw' if flags == [False, False, True] else 'unknown')
        player['total'] += 1
        if outcome == 'victory':
            player['victories'] += 1
        elif outcome == 'defeat':
            player['defeats'] += 1
        elif outcome == 'draw':
            player['draws'] += 1
        date = str(row[6]).strip()
        player['last_seen'] = max(player['last_seen'], date)
        player['history'].append({'kind': 'combat', 'date': date, 'mode': str(row[7]), 'outcome': outcome, 'capture_id':row[0]})
        player['capture_refs'].append(capture_ref(row, name))

    for sighting in read_sightings(character_id=character_id):
        name = unicodedata.normalize('NFKC', sighting['name']).strip()
        if not any(character.isalnum() for character in name):
            continue
        player = get_player(name)
        add_unique(player['roles'], sighting['role'])
        add_unique(player['relations'], sighting['relation'])
        player['sightings'] += 1
        player['last_seen'] = max(player['last_seen'], sighting['date'])
        player['history'].append({'kind': 'sighting', 'date': sighting['date'], 'mode': sighting['mode'],
                                  'role': sighting['role'], 'relation': sighting['relation'], 'event': sighting['event']})

    # Steam profiles are keyed by Steam ID and remain distinct from OCR names:
    # identical display names do not prove that they are the same person.
    steam_capture_ids = {}
    for observed in steam_events:
        steam = observed['steam']
        sid = str(steam.get('id', ''))
        if not sid:
            continue
        key = ('steam', sid)
        if key not in players_by_name:
            players_by_name[key] = {
                'name': steam.get('name') or sid, 'total': 0, 'victories': 0,
                'defeats': 0, 'draws': 0, 'sightings': 0, 'roles': ['steam'],
                'relations': [], 'last_seen': '', 'history': [], 'capture_refs': [],
                'steam_friend': friendships.get(sid),
                'steam': {'id': sid, 'name': steam.get('name') or sid,
                          'country_code': steam.get('country_code'), 'mode': observed['mode']},
            }
        player = players_by_name[key]
        if sid in game_names_by_steam:
            player['steam']['game_names'] = game_names_by_steam[sid]
        if not player['steam']['country_code'] and steam.get('country_code'):
            player['steam']['country_code'] = steam['country_code']
        player['last_seen'] = max(player['last_seen'], observed['date'])
        match = inferred.get(observed['id'])
        recorded = steam.get('outcome')
        valid = ('victory', 'defeat', 'draw', 'no_result', 'opponent_left',
                 'abandon', 'connection_error', 'game_closed')
        trusted = observed['mode'] == 'Arena' or (observed['mode'] in ('Invasion', 'Defense') and
                  steam.get('result_scope') == 'tracker_encounter_v1')
        tracker_outcome = steam.get('tracker_outcome')
        trusted_tracker = (observed['mode'] in ('Invasion', 'Defense') and
                           steam.get('tracker_outcome_scope') == 'observed_during_fight_v1')
        if trusted and recorded in valid and not (recorded == 'draw' and observed['mode'] != 'Arena'):
            outcome = recorded
        elif trusted_tracker and tracker_outcome in valid and tracker_outcome != 'draw':
            outcome = tracker_outcome
        else:
            outcome = match['outcome'] if match else None
        match_date = steam.get('match_date') or (match['end'].strftime('%Y-%m-%d %H:%M:%S') if match else observed['date'])
        if outcome in ('victory', 'defeat', 'draw') and observed['mode'] == 'Arena':
            player['total'] += 1
            player[{'victory':'victories','defeat':'defeats','draw':'draws'}[outcome]] += 1
            add_unique(player['roles'], 'opponent')
            add_unique(player['relations'], 'opponent')
        matched_row = explicit_capture.get(observed['id']) or (record_by_id.get(match['id']) if match else None)
        entry = {'kind':'steam', 'date':match_date, 'mode':observed['mode'],
                 'event':observed['event'], 'outcome':outcome,
                 'outcome_perspective': 'tracker' if observed['mode'] in ('Invasion', 'Defense') else None}
        if matched_row is not None:
            entry['capture_id'] = matched_row[0]
            seen = steam_capture_ids.setdefault(sid, set())
            if matched_row[0] not in seen:
                seen.add(matched_row[0])
                player['capture_refs'].append(capture_ref(matched_row, str(matched_row[1]).strip() or steam.get('name') or sid))
        # A legacy tracker result may explicitly name the exact modern PvP
        # event that already carries that same reporter result. Never infer
        # equivalence from dates or a nearby Steam encounter.
        linked_id = steam.get('_pvp_outcome_event_id') if steam.get('_pvp_managed') is True else None
        duplicated = bool(linked_id and outcome and any(
            item.get('event_id') == linked_id and item.get('reporter_outcome') == outcome
            for item in participant_events.get(sid, ())))
        if not duplicated:
            player['history'].append(entry)

    for sid, events in participant_events.items():
        player = players_by_name.get(('steam', sid))
        if not player:
            continue
        for event in events:
            player['history'].append(event)
            player['last_seen'] = max(player['last_seen'], event['date'])
            role, reporter = event['participant_role'], event['reporter_role']
            if role in ('host', 'invader', 'ally', 'hunter'):
                add_unique(player['roles'], role)
            if role != 'unknown' and reporter != 'unknown':
                defenders = ('host', 'ally', 'hunter')
                if role == reporter == 'invader':
                    add_unique(player['relations'], 'coinvader')
                elif (role == 'invader' and reporter in defenders) or (reporter == 'invader' and role in defenders):
                    add_unique(player['relations'], 'opponent')
                elif role in defenders and reporter in defenders:
                    add_unique(player['relations'], 'ally')

    result = list(players_by_name.values())
    for player in result:
        player['history'].sort(key=lambda match: match['date'], reverse=True)
        player['capture_refs'].sort(key=lambda capture: capture['id'], reverse=True)
    result.sort(key=lambda player: (player['last_seen'], player['name'].casefold()), reverse=True)
    return result, unnamed


def _summarize_players(players):
    """Prepare charts before either the directory or a profile is paged."""
    modes = Counter()
    totals = dict(victories=0, defeats=0, draws=0)
    for player in players:
        for key in totals:
            totals[key] += player.get(key, 0)
        activity = Counter()
        recent = []
        # Histories are newest first. Sightings and other participants' results
        # contribute to activity, but never displace a duel in the form chart.
        for event in player.get('history', ()):
            mode = event.get('mode')
            if mode not in ('Arena', 'Invasion', 'Defense', 'Ally', 'Hunter'):
                mode = 'Unknown'
            activity[mode] += 1
            if len(recent) >= 10:
                continue
            kind, outcome = event.get('kind'), event.get('outcome')
            if kind != 'combat' and not (kind == 'steam' and mode == 'Arena'):
                continue
            if outcome in ('victory', 'defeat') or (mode == 'Arena' and outcome == 'draw'):
                recent.append(dict(mode=mode, date=event['date'], outcome=outcome))
        # These are the annotated copies owned by this snapshot.
        player['activity_modes'] = dict(activity)
        player['recent_results'] = recent
        modes.update(activity)
    return dict(count=len(players), **totals, activity_modes=dict(modes))


def _with_avatars(players):
    steam_ids = [player['steam']['id'] for player in players if player.get('steam')]
    try:
        cached_avatars = steam_avatar_store.available(steam_ids)
    except (OSError, sqlite3.Error):
        cached_avatars = set()
    # Keep full histories in the server snapshot; send at most 20 initially.
    # Avoid mutating cached snapshots while requests may overlap.
    result = []
    for player in players:
        history = player.get('history') or []
        item = {**player, 'history': history[:20], 'history_total': len(history),
                'history_has_more': bool(player.get('steam') and len(history) > 20)}
        if player.get('steam'):
            item['steam'] = {**player['steam'], 'avatar_available': player['steam']['id'] in cached_avatars}
        result.append(item)
    return result


def _search_key(value):
    value = unicodedata.normalize('NFKD', value)
    return ''.join(c for c in value if not unicodedata.combining(c)).lower()


def _tracker_members(steam_ids, *, schedule, scope, renew=False):
    """Reuse stored public memberships; optionally queue missing or expired IDs."""
    if scope is None:
        # Unattributed records do not belong to the currently selected
        # character. Never transmit their identities or borrow another view's
        # cached membership when their owner is unknown.
        return {}, False, _tracker_revision(), False, False
    try:
        from application import player_tracker_members
        # A very fast background response can arrive between snapshot() and
        # pending(). Retry until the membership and its status describe the
        # same revision, so a finished lookup never appears as an empty list.
        for attempt in range(3):
            revision = player_tracker_members.revision()
            members = player_tracker_members.snapshot(steam_ids, scope=scope, schedule=schedule and attempt == 0)
            pending = player_tracker_members.pending(steam_ids, scope=scope, renew=renew)
            complete = player_tracker_members.complete(steam_ids, scope=scope)
            available = player_tracker_members.available(steam_ids, scope=scope)
            if revision == player_tracker_members.revision():
                return members, pending, revision, complete, available
        # If answers keep arriving, never claim that a partial count is final.
        return members, pending or available, revision, False, available
    except Exception:
        # An unavailable optional lookup must never break local player history.
        return {}, False, 0, False, False


def _tracker_revision():
    try:
        from application import player_tracker_members
        return player_tracker_members.revision()
    except Exception:
        return 0


def _with_tracker_members(players, *, schedule, scope):
    steam_ids = [str(player['steam'].get('id', '')) for player in players
                 if isinstance(player.get('steam'), dict)]
    members, pending, revision, complete, available = _tracker_members(steam_ids, schedule=schedule, scope=scope)
    result = []
    for player in players:
        steam = player.get('steam')
        updated = dict(player)
        updated.pop('tracker_member', None)
        if isinstance(steam, dict) and members.get(str(steam.get('id', ''))) is True:
            updated['tracker_member'] = True
        result.append(updated)
    return result, pending, revision, complete, available


def _player_country(player):
    code = (player.get('steam') or {}).get('country_code')
    return code if isinstance(code, str) and len(code) == 2 and code.isascii() and code.isalpha() and code.isupper() else ''


@app.route('/players', methods={'GET'})
def players():
    owner = _owner()
    # Keep the original response for older cached clients.
    if request.args.get('limit') != '30':
        result, unnamed = _build_players(owner)
        result, pending, revision, complete, available = _with_tracker_members(result, schedule=True, scope=owner)
        result = player_tags.annotate(result, owner)
        summary = _summarize_players(result)
        return jsonify({'request': 'success', 'players': _with_avatars(result), 'summary': summary,
                        'unnamed_captures': unnamed, 'tracker_user_pending': pending,
                        'tracker_user_revision': revision, 'tracker_user_complete': complete,
                        'tracker_user_available': available})
    try:
        offset = int(request.args.get('offset', '0'))
        if offset < 0:
            raise ValueError
    except ValueError:
        return jsonify(error='invalid_request'), 400
    token = request.args.get('snapshot', '')
    if token:
        now = time.monotonic()
        with _player_snapshots_lock:
            snapshot = _player_snapshots.get(token)
            if snapshot and snapshot.get('character_id') == owner and now - snapshot['created'] <= _PLAYER_SNAPSHOT_TTL:
                current_members, _, _, _, _ = _tracker_members(snapshot.get('tracker_user_ids', []), schedule=False, scope=owner)
                changed = (_tracker_revision() != snapshot.get('tracker_user_revision') or
                           {ident for ident, value in current_members.items() if value is True} != snapshot.get('tracker_user_members', set()))
            else:
                changed = False
            if snapshot and not changed and snapshot.get('character_id') == owner and now - snapshot['created'] <= _PLAYER_SNAPSHOT_TTL:
                snapshot['created'] = now
            else:
                _player_snapshots.pop(token, None)
                snapshot = None
        if snapshot is None:
            return jsonify(error='snapshot_expired'), 409
    else:
        result, unnamed = _build_players(owner)
        result, pending, revision, complete, available = _with_tracker_members(result, schedule=True, scope=owner)
        result = player_tags.annotate(result, owner)
        query = _search_key(request.args.get('q', '').strip())
        active_filter = request.args.get('filter', 'all')
        sort = request.args.get('sort', 'recent')
        category = request.args.get('category', '')
        country = request.args.get('country', '')
        if country and _player_country({'steam': {'country_code': country}}) != country:
            return jsonify(error='invalid_request'), 400
        target_id = request.args.get('target_id', '')
        target_source = request.args.get('target_source', '')
        target_name = _search_key(request.args.get('target_name', ''))
        if active_filter not in ('all', 'opponent', 'ally', 'hunter', 'victory', 'defeat', 'favourite') or sort not in ('recent', 'matches', 'name') or (category and category not in {c['id'] for c in player_tags.categories()}):
            return jsonify(error='invalid_request'), 400
        filtered = [p for p in result if (query in _search_key(p['name']) or any(query in _search_key(name) for name in (p.get('steam') or {}).get('game_names', [])) or (target_id and str((p.get('steam') or {}).get('id', '')) == target_id)) and
                    (active_filter == 'all' or
                     active_filter in ('opponent', 'ally') and active_filter in p['relations'] or
                     active_filter == 'hunter' and 'hunter' in p['roles'] or
                     active_filter == 'victory' and p['victories'] > 0 or
                     active_filter == 'defeat' and p['defeats'] > 0 or
                     active_filter == 'favourite' and p['favourite']) and
                    (not category or category in p['categories']) and
                    (not country or _player_country(p) == country)]
        if sort == 'name':
            filtered.sort(key=lambda p: (_search_key(p['name']), p['name']))
        else:
            filtered.sort(key=lambda p: (_search_key(p['name']), p['name']))
            filtered.sort(key=lambda p: p['last_seen'], reverse=True)
            if sort == 'matches':
                filtered.sort(key=lambda p: p['total'], reverse=True)
        exact = [p for p in filtered if (str(p.get('steam', {}).get('id', '')) == target_id if target_id else
                 bool(target_name) and _search_key(p['name']) == target_name and
                 (target_source != 'steam' or bool(p.get('steam'))) and (target_source != 'game' or not p.get('steam')))]
        if len(exact) == 1:
            filtered.remove(exact[0])
            filtered.insert(0, exact[0])
        snapshot = {'created': time.monotonic(), 'character_id': owner, 'players': filtered, 'unnamed': unnamed, 'filter':active_filter, 'category_filter':category,
                    'summary': _summarize_players(filtered),
                    'countries': sorted({_player_country(p) for p in result} - {''}),
                    'tracker_user_pending':pending, 'tracker_user_revision':revision,
                    'tracker_user_complete':complete, 'tracker_user_available':available,
                    'tracker_user_ids':[str(player['steam'].get('id', '')) for player in result if isinstance(player.get('steam'), dict)],
                    'tracker_user_members':{str(player['steam'].get('id', '')) for player in result if isinstance(player.get('steam'), dict) and player.get('tracker_member') is True},
                    'count': len(result), 'victories': sum(p['victories'] for p in result),
                    'defeats': sum(p['defeats'] for p in result),
                    'has_summoning': any(any(h.get('event') == 'summoning' for h in p['history']) for p in result),
                    'has_steam': any(bool(p.get('steam')) for p in result),
                    'exact_match': len(exact) == 1}
        token = secrets.token_urlsafe(18)
        with _player_snapshots_lock:
            now = time.monotonic()
            for old in [key for key, value in _player_snapshots.items() if now - value['created'] > _PLAYER_SNAPSHOT_TTL]:
                _player_snapshots.pop(old, None)
            while len(_player_snapshots) >= 3:
                _player_snapshots.pop(min(_player_snapshots, key=lambda key: _player_snapshots[key]['created']))
            _player_snapshots[token] = snapshot
    items = snapshot['players'][offset:offset + 30]
    return jsonify({'request': 'success', 'players': _with_avatars(items), 'unnamed_captures': snapshot['unnamed'],
                    'summary': snapshot['summary'],
                    'snapshot': token, 'next_offset': offset + len(items), 'has_more': offset + len(items) < len(snapshot['players']),
                    'filtered_count': len(snapshot['players']), 'count': snapshot['count'], 'victories': snapshot['victories'],
                    'defeats': snapshot['defeats'], 'has_summoning': snapshot['has_summoning'],
                    'has_steam': snapshot['has_steam'], 'exact_match': snapshot['exact_match'],
                    'countries': snapshot['countries'],
                    'tracker_user_pending':snapshot['tracker_user_pending'],
                    'tracker_user_revision':snapshot['tracker_user_revision'],
                    'tracker_user_complete':snapshot['tracker_user_complete'],
                    'tracker_user_available':snapshot['tracker_user_available']})


@app.route('/players/steam/<steam_id>/history', methods={'GET'})
def steam_player_history(steam_id):
    """Page one player's activities from the same character-scoped snapshot."""
    if not (len(steam_id) == 17 and steam_id.isascii() and steam_id.isdigit()):
        return jsonify(error='invalid_request'), 400
    owner = _owner()
    try:
        offset = int(request.args.get('offset', '0'))
        if offset < 0:
            raise ValueError
    except ValueError:
        return jsonify(error='invalid_request'), 400
    token = request.args.get('snapshot', '')
    now = time.monotonic()
    with _player_snapshots_lock:
        snapshot = _player_snapshots.get(token)
        if not snapshot or snapshot.get('character_id') != owner or now - snapshot['created'] > _PLAYER_SNAPSHOT_TTL:
            return jsonify(error='snapshot_expired'), 409
        player = next((value for value in snapshot['players']
                       if str((value.get('steam') or {}).get('id', '')) == steam_id), None)
        if player is None:
            return jsonify(error='not_found'), 404
        snapshot['created'] = now
        history = player.get('history') or []
        page = history[offset:offset + 20]
        has_more = offset + len(page) < len(history)
    if _owner() != owner:
        return jsonify(error='scope_changed'), 409
    return jsonify(request='success', history=page, next_offset=offset + len(page), has_more=has_more)
