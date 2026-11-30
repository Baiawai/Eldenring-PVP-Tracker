import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from application.statistics_dashboard import summarize, rivals, arena_opponents, dominance_players
from application import dominance


class StatisticsDashboardTests(unittest.TestCase):
    def test_dominance_lists_include_single_duels_and_match_existing_counts(self):
        def event(ident, sid, outcome, date='2026-01-01', name='Joueur fictif', mode='Arena', scope='tracker_encounter_v1'):
            return {'id': ident, 'date': date, 'mode': mode,
                    'steam': {'id': sid, 'name': name, 'outcome': outcome, 'result_scope': scope}}
        first, second, tied, draw_only = ('76561198000000001', '76561198000000002',
                                          '76561198000000003', '76561198000000004')
        events = [event(1, first, 'victory'), event(2, second, 'defeat'),
                  event(3, tied, 'victory'), event(4, tied, 'defeat'), event(5, draw_only, 'draw'),
                  event(6, first, 'draw', date='2026-01-02', name='Nom actualisé'),
                  event(6, first, 'draw', date='2026-01-02', name='Nom actualisé'),
                  event(7, first, 'defeat', mode='Defense'), event(8, first, 'defeat', scope='unknown'),
                  event(9, 'not-a-steam-id', 'victory'), event(10, second, 'no_result')]
        lists = dominance_players(arena_opponents(events))
        self.assertEqual([item['steam_id'] for item in lists['dominated']], [first])
        self.assertEqual([item['steam_id'] for item in lists['dominant']], [second])
        self.assertEqual(lists['dominated'][0]['name'], 'Nom actualisé')
        self.assertEqual((lists['dominated'][0]['wins'], lists['dominated'][0]['losses'], lists['dominated'][0]['draws']), (1, 0, 1))
        self.assertEqual({key:len(value) for key, value in lists.items()}, dominance.summarize(events))

    def test_repeated_rivals_use_only_attributed_arena_steam_outcomes(self):
        sid = '76561198000000001'
        other = '76561198000000002'
        def event(ident, peer, outcome, mode='Arena', scope='tracker_encounter_v1', date='2026-01-01'):
            return {'id': ident, 'date': date, 'mode': mode,
                    'steam': {'id': peer, 'name': 'Joueur fictif', 'outcome': outcome, 'result_scope': scope}}
        events = [event(1, sid, 'victory'), event(2, sid, 'draw'),
                  event(2, sid, 'draw'), event(3, sid, 'defeat', 'Defense'),
                  event(4, sid, 'defeat', scope='unknown'), event(5, other, 'victory'),
                  event(6, 'invalid', 'victory'), event(7, sid, 'no_result')]
        self.assertEqual(rivals(events), [{'steam_id': sid, 'name': 'Joueur fictif',
            'wins': 1, 'losses': 0, 'draws': 1, 'last_date': '2026-01-01T00:00:00'}])

    def test_retained_captures_are_filtered_and_unknowns_stay_unknown(self):
        now = datetime(2026, 11, 29, 15, 0)
        rows = [
            (1, '1', '0', '0', '40', '2026-11-29 12:00:00', 'Arena'),
            (2, '0', '1', '0', '60', '2026-11-28 15:00:00', 'Arena'),
            (3, '0', '0', '1', 'bad', '2026-11-29 10:00:00', 'Arena'),
            (4, '1', '1', '0', '-3', '2026-11-29 10:00:00', 'Arena'),
            (5, '1', '?', '0', 'nan', '2026-11-29 10:00:00', 'Arena'),
            (6, '1', '0', '0', '20', '2026-11-27 10:00:00', 'Arena'),
            (7, '1', '0', '0', '20', '2026-11-29 10:00:00', 'Defense'),
            (8, '1', '0', '0', '20', 'not a date', 'Arena'),
            (9, '1', '0', '0', '20', '2026-11-30 10:00:00', 'Arena'),
        ]
        result = summarize(rows, 'Arena', '24h', now=now)
        self.assertEqual(result['sample_count'], 4)
        self.assertEqual(result['outcomes'], {'victory': 1, 'defeat': 0, 'draw': 1, 'unknown': 2})
        self.assertEqual(result['duration'], {'count': 1, 'mean_seconds': 40, 'median_seconds': 40,
                                              'min_seconds': 40, 'max_seconds': 40})
        self.assertEqual(result['timeline'][0]['date'], '2026-11-29')
        self.assertEqual(len(result['recent']), 4)
        defense = summarize(rows, 'Defense', 'all', now=now)
        self.assertEqual(defense['outcomes']['victory'], 1)
        with self.assertRaises(ValueError):
            summarize(rows, 'Other', 'all', now=now)

    def test_duration_range_respects_mode_period_and_valid_values(self):
        now = datetime(2026, 11, 29, 15, 0)
        def row(ident, value, when='2026-11-29 12:00:00', mode='Invasion'):
            return (ident, '1', '0', '0', value, when, mode)
        rows = [row(1, '23'), row(2, '81.5'), row(3, '0'), row(4, '-1'),
                row(5, 'nan'), row(6, None),
                row(7, '1', when='2026-11-21 12:00:00'),
                row(8, '900', mode='Arena')]
        filtered = summarize(rows, 'Invasion', '7d', now=now)['duration']
        self.assertEqual((filtered['count'], filtered['min_seconds'], filtered['max_seconds']), (3, 0, 81.5))
        expanded = summarize(rows, 'Invasion', '30d', now=now)['duration']
        self.assertEqual((expanded['count'], expanded['min_seconds'], expanded['max_seconds']), (4, 0, 81.5))
        empty = summarize(rows, 'Defense', 'all', now=now)['duration']
        self.assertEqual((empty['count'], empty['min_seconds'], empty['max_seconds']), (0, None, None))

    def test_period_boundaries_match_the_existing_chart(self):
        now = datetime(2026, 5, 20, 15, 30, 0)
        def row(ident, when, outcome='victory'):
            return (ident, '1' if outcome == 'victory' else '0',
                    '1' if outcome == 'defeat' else '0', '0', '20', when, 'Arena')
        rows = [
            row(1, '2026-05-20 15:30:01'),  # Future, including today.
            row(2, '2026-05-20 15:30:00'),  # Now is included.
            row(3, '2026-05-19 15:30:01'),  # Less than 24 hours ago.
            row(4, '2026-05-19 15:30:00'),  # Exactly 24 hours: excluded from 24 h.
            row(5, '2026-05-18 15:30:01'),
            row(6, '2026-05-18 15:30:00'),  # Exactly 48 hours: excluded from 48 h.
            row(7, '2026-05-14 00:00:00'),  # Start of seventh calendar day.
            row(8, '2026-05-13 23:59:59'),
            row(9, '2026-04-21 00:00:00'),  # Start of thirtieth calendar day.
            row(10, '2026-04-20 23:59:59'),
        ]
        self.assertEqual(summarize(rows, 'Arena', '24h', now=now)['sample_count'], 2)
        self.assertEqual(summarize(rows, 'Arena', '48h', now=now)['sample_count'], 4)
        self.assertEqual(summarize(rows, 'Arena', '7d', now=now)['sample_count'], 6)
        self.assertEqual(summarize(rows, 'Arena', '30d', now=now)['sample_count'], 8)
        self.assertEqual(summarize(rows, 'Arena', 'all', now=now)['sample_count'], 9)

    def test_calendar_days_work_around_midnight_and_invalid_dates_stay_excluded(self):
        now = datetime(2026, 3, 1, 0, 0, 1)
        def row(ident, value):
            return (ident, '1', '0', '0', '20', value, 'Arena')
        rows = [row(1, '2026-02-23 00:00:00'), row(2, '2026-02-22 23:59:59'),
                row(3, '2026-02-29 12:00:00'), row(4, '2026-03-01T00:00:00+00:00'),
                row(5, '2026-03-01T00:00'), row(6, '2026-03-01 0:00:00'),
                row(7, ' 2026-03-01 00:00:00'), row(8, '0099-03-01 00:00:00')]
        result = summarize(rows, 'Arena', '7d', now=now)
        self.assertEqual(result['sample_count'], 2)
        self.assertEqual([entry['date'] for entry in result['timeline']], ['2026-02-23', '2026-03-01'])

    def test_aware_now_uses_the_computer_local_timezone(self):
        aware_now = datetime(2026, 6, 5, 12, 0, 0, tzinfo=timezone(timedelta(hours=5)))
        local_now = aware_now.astimezone().replace(tzinfo=None)
        inside = (local_now - timedelta(hours=23, minutes=59)).strftime('%Y-%m-%d %H:%M:%S')
        boundary = (local_now - timedelta(hours=24)).strftime('%Y-%m-%d %H:%M:%S')
        rows = [(1, '1', '0', '0', '20', inside, 'Arena'),
                (2, '0', '1', '0', '20', boundary, 'Arena')]
        result = summarize(rows, 'Arena', '24h', now=aware_now)
        self.assertEqual(result['outcomes']['victory'], 1)
        self.assertEqual(result['outcomes']['defeat'], 0)

    def test_skipped_local_daylight_saving_time_is_not_a_capture_date(self):
        start = datetime(2026, 1, 1)
        skipped = None
        for half_hour in range(366 * 48):
            candidate = start + timedelta(minutes=30 * half_hour)
            if datetime.fromtimestamp(candidate.timestamp()) != candidate:
                skipped = candidate
                break
        if skipped is None:
            self.skipTest('The configured local timezone has no skipped half-hour in 2026')
        now = skipped + timedelta(days=1)
        valid = skipped - timedelta(hours=3)
        rows = [(1, '1', '0', '0', '20', skipped.strftime('%Y-%m-%d %H:%M:%S'), 'Arena'),
                (2, '0', '1', '0', '20', valid.strftime('%Y-%m-%d %H:%M:%S'), 'Arena')]
        result = summarize(rows, 'Arena', '7d', now=now)
        self.assertEqual(result['outcomes']['victory'], 0)
        self.assertEqual(result['outcomes']['defeat'], 1)

    def test_route_keeps_characters_separate_on_isolated_data(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix='tracker-stats-fixture-') as directory:
            env = dict(os.environ, APPDATA=directory, LOCALAPPDATA=directory, PYTHONPATH=str(root))
            result = subprocess.run([sys.executable, str(root / 'tests/support/exercise_statistics_dashboard.py')],
                                    cwd=root, env=env, capture_output=True, text=True, encoding='utf-8', timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
