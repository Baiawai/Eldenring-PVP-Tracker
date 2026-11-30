"""Aggregate retained captures for the selected character's statistics page."""
from collections import defaultdict
from datetime import datetime, timedelta
import math
import re
from statistics import mean, median


MODES = frozenset(('Arena', 'Invasion', 'Defense'))
PERIODS = {'24h': timedelta(hours=24), '48h': timedelta(hours=48),
           '7d': timedelta(days=7), '30d': timedelta(days=30), 'all': None}
_CAPTURE_DATE = re.compile(r'^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?$', re.ASCII)


def _capture_date(value):
    """Parse the same local date formats as the statistics chart in the browser."""
    if not isinstance(value, str):
        return None
    match = _CAPTURE_DATE.fullmatch(value)
    if not match:
        return None
    parts = [int(part or 0) for part in match.groups()]
    # JavaScript's Date constructor interprets years 0–99 as 1900–1999;
    # the existing chart detects the mismatch and rejects them.
    if parts[0] < 100:
        return None
    try:
        return datetime(*parts)
    except ValueError:
        return None


def summarize(rows, mode, period, *, now=None, recent_limit=12):
    """Aggregate decrypted capture rows; never infer identities or results.

    Rows contain id, victory, defeat, draw, duration, recorded date and mode.
    A row with a missing/contradictory result remains unknown. Counts describe
    retained captures with a parseable timestamp, not lifetime totals.
    """
    if mode not in MODES or period not in PERIODS:
        raise ValueError('invalid_dashboard_filter')
    now = now or datetime.now()
    if now.tzinfo is not None:
        now = now.astimezone().replace(tzinfo=None)
    # The graph uses elapsed clock hours for 24/48 h, but local calendar
    # days including today for 7/30 j. Timestamp arithmetic also preserves
    # the graph's handling of daylight-saving transitions.
    hourly_seconds = {'24h': 24 * 3600, '48h': 48 * 3600}.get(period)
    earliest_day = (now.date() - timedelta(days={'7d': 6, '30d': 29}[period])
                    if period in ('7d', '30d') else None)
    now_timestamp = now.timestamp()
    by_day = defaultdict(lambda: {'victory': 0, 'defeat': 0, 'draw': 0, 'unknown': 0})
    outcomes = {'victory': 0, 'defeat': 0, 'draw': 0, 'unknown': 0}
    durations, recent = [], []
    for ident, victory, defeat, draw, duration, recorded, capture_mode in rows:
        if capture_mode != mode:
            continue
        stamp = _capture_date(recorded)
        if stamp is None:
            continue
        try:
            stamp_timestamp = stamp.timestamp()
            # A local wall time skipped by a daylight-saving transition is
            # normalized by timestamp(); the chart rejects it instead.
            if datetime.fromtimestamp(stamp_timestamp) != stamp:
                continue
        except (OSError, OverflowError, ValueError):
            continue
        if stamp_timestamp > now_timestamp:
            continue
        if hourly_seconds is not None and now_timestamp - stamp_timestamp >= hourly_seconds:
            continue
        if earliest_day is not None and stamp.date() < earliest_day:
            continue
        raw_flags = tuple(str(value).strip() for value in (victory, defeat, draw))
        flags = tuple(value == '1' for value in raw_flags)
        result = {(True, False, False): 'victory', (False, True, False): 'defeat',
                  (False, False, True): 'draw'}.get(flags, 'unknown')
        if any(value not in ('0', '1') for value in raw_flags):
            result = 'unknown'
        if result == 'draw' and mode != 'Arena':
            result = 'unknown'
        try:
            seconds = float(duration)
            if not math.isfinite(seconds) or seconds < 0:
                seconds = None
        except (ValueError, TypeError, OverflowError):
            seconds = None
        if seconds is not None:
            durations.append(seconds)
        outcomes[result] += 1
        by_day[stamp.date().isoformat()][result] += 1
        recent.append({'id': ident, 'date': stamp.isoformat(timespec='seconds'),
                       'outcome': result, 'duration_seconds': seconds})
    recent.sort(key=lambda item: (item['date'], item['id']), reverse=True)
    return {'sample_count': sum(outcomes.values()),
            'timeline': [{'date': day, **by_day[day]} for day in sorted(by_day)],
            'outcomes': outcomes,
            'duration': {'count': len(durations),
                         'mean_seconds': round(mean(durations), 2) if durations else None,
                         'median_seconds': round(median(durations), 2) if durations else None,
                         'min_seconds': min(durations) if durations else None,
                         'max_seconds': max(durations) if durations else None},
            'recent': recent[:recent_limit]}


def arena_opponents(events):
    """Summarize arena opponents inferred from sole observed Steam peers.

    The reader has already discarded conflicting or duplicate history copies.
    Names are Steam display names, not OCR character names or proof of identity.
    """
    players, seen = {}, set()
    for event in events:
        ident = event.get('id')
        if type(ident) is not int or ident < 1 or ident in seen:
            continue
        seen.add(ident)
        steam = event.get('steam')
        if event.get('mode') != 'Arena' or not isinstance(steam, dict):
            continue
        sid = steam.get('id')
        if not isinstance(sid, str) or len(sid) != 17 or not sid.isascii() or not sid.isdigit():
            continue
        if steam.get('result_scope') not in (None, 'tracker_encounter_v1'):
            continue
        outcome = steam.get('outcome')
        if outcome not in ('victory', 'defeat', 'draw'):
            continue
        player = players.setdefault(sid, {'steam_id': sid, 'name': sid, 'wins': 0,
                                          'losses': 0, 'draws': 0, 'last_date': None})
        player[{'victory': 'wins', 'defeat': 'losses', 'draw': 'draws'}[outcome]] += 1
        name = steam.get('name')
        if player['name'] == sid and isinstance(name, str) and name.strip():
            player['name'] = name.strip()[:128]
        stamp = None
        for candidate in (steam.get('match_date'), event.get('date')):
            try:
                stamp = datetime.fromisoformat(str(candidate).strip())
                if stamp.tzinfo is not None:
                    stamp = stamp.astimezone().replace(tzinfo=None)
                stamp = stamp.isoformat(timespec='seconds')
                break
            except (ValueError, TypeError, OverflowError):
                continue
        if stamp and (not player['last_date'] or stamp > player['last_date']):
            player['last_date'] = stamp
            if isinstance(name, str) and name.strip():
                player['name'] = name.strip()[:128]
    return list(players.values())


def repeated_rivals(opponents, *, limit=5):
    """Return the most frequently met opponents from an existing summary."""
    repeated = [player for player in opponents
                if player['wins'] + player['losses'] + player['draws'] >= 2]
    repeated.sort(key=lambda player: (player['wins'] + player['losses'] + player['draws'],
                                      player['last_date'] or '', player['steam_id']), reverse=True)
    return repeated[:limit]


def rivals(events, *, limit=5):
    """Keep the existing API for repeat opponents."""
    return repeated_rivals(arena_opponents(events), limit=limit)


def dominance_players(opponents):
    """Return each unequal head-to-head record, without inventing identities.

    A win or loss is enough to establish a relationship. Draws provide context
    but cannot change the direction; records with the same wins and losses
    belong to neither list. They describe retained history, not all-time totals.
    """
    def order(player):
        return (abs(player['wins'] - player['losses']), player['wins'] + player['losses'],
                player['last_date'] or '', player['steam_id'])
    return {
        'dominated': sorted((player for player in opponents if player['wins'] > player['losses']),
                            key=order, reverse=True),
        'dominant': sorted((player for player in opponents if player['losses'] > player['wins']),
                           key=order, reverse=True),
    }
