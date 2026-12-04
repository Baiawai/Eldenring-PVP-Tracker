"""Read previous, locally proved encounters for overlay Steam cards.

Results are the tracked character's perspective. A Steam observation alone
does not establish that the observed player was the opponent.
"""
from collections import defaultdict
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import threading
import time
from cryptography.fernet import InvalidToken

from application import player_encounter_events, steam_encounter_counts


def _id(value):
    return steam_encounter_counts._valid_id(value)


def _rows(db, owner, decrypt):
    """Use a stable snapshot; active rows precede archived copies of an ID."""
    db.execute('BEGIN')
    try:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'detection_history' not in tables:
            raise ValueError('history unavailable')
        queries = ["SELECT id, recorded_at, mode, metadata, character_id FROM detection_history WHERE kind='steam_encounter' ORDER BY id DESC"]
        if 'history_archive_events' in tables:
            queries.append("SELECT original_id, recorded_at, mode, metadata, character_id FROM history_archive_events WHERE kind='steam_encounter' ORDER BY archive_id DESC, original_id DESC")
        result, seen = [], set()
        for query in queries:
            for event_id, date, mode, metadata, character_id in db.execute(query):
                if event_id in seen:
                    continue
                seen.add(event_id)
                if character_id != owner or not metadata:
                    continue
                try:
                    raw = decrypt(metadata)
                    data = json.loads(raw.decode('utf-8') if isinstance(raw, bytes) else raw)
                except (InvalidToken, ValueError, TypeError, UnicodeError):
                    continue
                if isinstance(data, dict) and _id(data.get('id')):
                    result.append({'id': event_id, 'date': date, 'mode': mode, 'steam': data})
        return result
    finally:
        db.rollback()


def _stamp(value):
    if not isinstance(value, str):
        return ''
    try:
        if value.endswith('Z'):
            return datetime.fromisoformat(value[:-1] + '+00:00').astimezone().strftime('%Y-%m-%d %H:%M:%S')
        return datetime.fromisoformat(value).strftime('%Y-%m-%d %H:%M:%S')
    except (ValueError, OverflowError, OSError):
        return ''


def _project(observations):
    """Project only a result linked to this peer; reject conflicting copies."""
    refs = {item['id']: item['steam']['id'] for item in observations}
    grouped = defaultdict(list)
    for row in observations:
        steam, mode, row_id = row['steam'], row['mode'], row['id']
        ident = steam['id']
        direct_events = []
        for field, local in (('pvp_events', False), ('local_pvp_events', True)):
            events = steam.get(field)
            if not isinstance(events, list):
                continue
            subject_refs = steam.get('_local_pvp_event_subject_refs')
            for raw in events:
                item = player_encounter_events._clean(raw)
                if item is None:
                    continue
                subject = item['subject_steam_id']
                if local and subject is not None:
                    ref = subject_refs.get(item['event_id']) if isinstance(subject_refs, dict) else None
                    if type(ref) is not int or refs.get(ref) != subject:
                        continue
                # Only the subject's own result or a confirmed opposing peer
                # when the reporter is the subject proves a direct encounter.
                direct = subject == ident
                if item['subject_is_reporter']:
                    reporter = item['reporter_role']
                    peer = item['participant_role']
                    direct = ((reporter == 'invader' and peer in ('host', 'ally', 'hunter')) or
                              (peer == 'invader' and reporter in ('host', 'ally', 'hunter')))
                outcome = item['reporter_outcome']
                stamp = _stamp(item['occurred_at'])
                if direct and outcome in ('victory', 'defeat', 'neutral') and stamp:
                    # Individual PvP events represent completed deaths or
                    # departures even while the world itself stays open.
                    direct_events.append((stamp, outcome))
                    grouped[(ident, 'pvp:' + item['event_id'])].append((stamp, row_id, outcome, False))
        # A unique arena opponent is already established by this scope. For
        # PvP, accept older individual results only when the opponent's role
        # or Steam lobby owner is independently proven.
        outcome = steam.get('outcome')
        scope = steam.get('result_scope')
        opponent = (mode == 'Arena' or
                    (mode == 'Defense' and steam.get('peer_role') == 'invader'
                     and steam.get('peer_role_basis') == 'session_inference_v1') or
                    (mode == 'Invasion' and steam.get('session_host') == 'peer'
                     and steam.get('session_host_basis') == 'steam_lobby_v1'
                     and steam.get('session_host_peer_id') == ident))
        stamp = (_stamp(steam.get('match_at_utc')) or _stamp(steam.get('match_date'))
                 or _stamp(row.get('date')))
        # Older arena encounters predate the explicit scope marker; their
        # result was already associated by the unique-opponent duel tracker.
        trusted_scope = scope == 'tracker_encounter_v1' or (mode == 'Arena' and scope is None)
        if trusted_scope and opponent and stamp and outcome in (
                'victory', 'defeat', 'draw', 'no_result', 'opponent_left', 'abandon', 'connection_error', 'game_closed'):
            result = outcome if outcome in ('victory', 'defeat') else 'neutral'
            event_id = steam.get('_pvp_outcome_event_id')
            if isinstance(event_id, str) and event_id:
                key = 'pvp:' + event_id
            elif steam.get('_pvp_managed') and (stamp, result) in direct_events:
                key = None
            else:
                key = 'row:' + str(row_id)
            if key:
                grouped[(ident, key)].append((stamp, row_id, result, True))
        # Older individual death events predate comprehensive PvP events.
        for item in player_encounter_events._legacy_results(steam, mode, ident):
            if item.get('subject_steam_id') != ident:
                continue
            stamp = _stamp(item.get('occurred_at'))
            if stamp:
                grouped[(ident, 'pvp:' + str(item.get('event_id')))].append((stamp, row_id, 'victory', False))
    by_id = defaultdict(list)
    for (ident, event_key), candidates in grouped.items():
        facts = {(date, result) for date, _, result, _ in candidates}
        if len(facts) != 1:
            continue
        date, result = next(iter(facts))
        # A completed event wins over the legacy whole-fight representation
        # of the same UUID, which is not yet a previous fight while active.
        whole_fight = all(item[3] for item in candidates)
        by_id[ident].append((date, max(item[1] for item in candidates), result, whole_fight))
    return {ident: sorted(values, reverse=True) for ident, values in by_id.items()}


class _Reader:
    def __init__(self):
        self.lock = threading.Lock()
        self.db = self.identity = self.version = self.owner = self.values = None

    def __call__(self, path, owner):
        path = Path(path).resolve()
        with self.lock:
            try:
                stat = path.stat()
                identity = (str(path), stat.st_dev, stat.st_ino)
                if self.db is None or identity != self.identity:
                    if self.db:
                        self.db.close()
                    self.db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2, check_same_thread=False)
                    self.identity, self.version, self.values = identity, None, None
                version = self.db.execute('PRAGMA data_version').fetchone()[0]
                if self.values is None or version != self.version or owner != self.owner:
                    self.values = _project(_rows(self.db, owner, steam_encounter_counts._decrypt))
                    self.owner, self.version = owner, version
                return self.values
            except Exception:
                if self.db:
                    self.db.close()
                self.db = self.identity = self.version = self.owner = self.values = None
                raise


class RecentResults:
    def __init__(self, reader=None, clock=time.monotonic):
        self.reader, self.clock = reader or _Reader(), clock
        self.lock = threading.Lock()
        self.owner = self.values = None
        self.generation, self.next_refresh, self.running = 0, 0, False

    def snapshot(self, ids, owner, *, excluded=(), enabled=True):
        if not enabled or not isinstance(owner, str) or not owner:
            return {}
        ids = list(dict.fromkeys(value for value in ids if _id(value)))
        if not ids:
            return {}
        with self.lock:
            if owner != self.owner:
                self.owner, self.values, self.next_refresh = owner, None, 0
                self.generation += 1
            if not self.running and self.clock() >= self.next_refresh:
                self.running = True
                threading.Thread(target=self._refresh, args=(owner, self.generation), daemon=True,
                                 name='overlay-recent-results').start()
            values = self.values or {}
            excluded = set(excluded)
            return {ident: [outcome for _, row_id, outcome, whole_fight in values.get(ident, ())
                            if not whole_fight or row_id not in excluded][:10] for ident in ids}

    def _refresh(self, owner, generation):
        try:
            values = self.reader(steam_encounter_counts._database(), owner)
        except Exception:
            values = None
        with self.lock:
            self.running = False
            if generation == self.generation:
                self.values, self.next_refresh = values, self.clock() + 5


_cache = RecentResults()


def snapshot(ids, owner, *, excluded=(), enabled=True):
    return _cache.snapshot(ids, owner, excluded=excluded, enabled=enabled)
