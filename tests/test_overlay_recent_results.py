import json
import sqlite3
import unittest
import uuid

from application import overlay_recent_results as recent
from application.pvp_event_rules import project_event


ALICE = '76561198000000001'
BOB = '76561198000000002'


def arena(row_id, ident, outcome='victory', **extra):
    steam = {'id': ident, 'outcome': outcome, 'result_scope': 'tracker_encounter_v1',
             'match_date': '2026-01-01 10:00:%02d' % row_id}
    steam.update(extra)
    return {'id': row_id, 'mode': 'Arena', 'steam': steam}


class OverlayRecentResultsTest(unittest.TestCase):
    def test_ten_results_are_per_player_sorted_and_neutral_is_not_a_win(self):
        observations = [arena(i, ALICE, 'defeat' if i == 11 else 'draw' if i == 10 else 'victory')
                        for i in range(1, 12)]
        observations.append(arena(12, BOB))
        values = recent._project(observations)
        cache = recent.RecentResults(reader=lambda path, owner: {}, clock=lambda: 0)
        cache.owner, cache.values, cache.next_refresh = 'a', values, 10
        self.assertEqual(cache.snapshot([ALICE], 'a')[ALICE],
                         ['defeat', 'neutral'] + ['victory'] * 8)
        self.assertEqual([entry[2] for entry in values[BOB]], ['victory'])

    def test_only_unique_scoped_encounters_are_used(self):
        observations = [arena(1, ALICE, result_scope='observed_during_fight_v1'),
                        arena(2, ALICE, outcome=None),
                        dict(arena(3, ALICE), mode='Defense'),
                        dict(arena(4, ALICE, peer_role='invader', peer_role_basis='session_inference_v1'), mode='Defense')]
        self.assertEqual([entry[1] for entry in recent._project(observations)[ALICE]], [4])

    def test_legacy_arena_results_without_scope_remain_available(self):
        legacy = arena(1, ALICE, 'defeat')
        legacy['steam'].pop('result_scope')
        self.assertEqual([entry[2] for entry in recent._project([legacy])[ALICE]], ['defeat'])

    def test_legacy_arena_result_uses_observation_date_when_match_date_unavailable(self):
        legacy = arena(1, ALICE, 'defeat')
        legacy['date'] = '2026-01-02 12:34:56'
        legacy['steam'].pop('result_scope')
        legacy['steam'].pop('match_date')
        self.assertEqual(recent._project([legacy])[ALICE][0][:3],
                         ('2026-01-02 12:34:56', 1, 'defeat'))
        legacy['steam']['match_date'] = 'invalid'
        self.assertEqual(recent._project([legacy])[ALICE][0][0], '2026-01-02 12:34:56')

    def test_modern_result_is_attributed_to_the_subject_not_bystanders(self):
        event_id = str(uuid.uuid4())
        projected = project_event(event_id=event_id, event_type='death', occurred_at=1767261600,
            reporter={'role': 'host', 'since': 1767261500},
            peers=[{'steam_id': ALICE, 'role': 'invader', 'since': 1767261500},
                   {'steam_id': BOB, 'role': 'ally', 'since': 1767261500}],
            subject_role='invader', subject_steam_id=ALICE)
        rows = [{'id': i, 'mode': 'Defense', 'steam': {'id': ident, 'pvp_events': [projected[ident]]}}
                for i, ident in enumerate((ALICE, BOB), 1)]
        result = recent._project(rows)
        self.assertEqual([entry[2] for entry in result[ALICE]], ['victory'])
        self.assertNotIn(BOB, result)

    def test_archive_copies_deduplicate_and_character_isolation(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.executescript('''
            CREATE TABLE detection_history (id INTEGER, recorded_at TEXT, mode TEXT, metadata BLOB, character_id TEXT, kind TEXT);
            CREATE TABLE history_archive_events (archive_id INTEGER, original_id INTEGER, recorded_at TEXT, mode TEXT, metadata BLOB, character_id TEXT, kind TEXT);
        ''')
        metadata = json.dumps(arena(1, ALICE)['steam']).encode()
        db.execute("INSERT INTO detection_history VALUES (1,'2026-01-01','Arena',?,'a','steam_encounter')", (metadata,))
        db.execute("INSERT INTO history_archive_events VALUES (1,1,'2026-01-01','Arena',?,'a','steam_encounter')", (metadata,))
        db.execute("INSERT INTO detection_history VALUES (2,'2026-01-01','Arena',?,'b','steam_encounter')", (metadata,))
        db.commit()
        self.assertEqual([row['id'] for row in recent._rows(db, 'a', lambda value: value)], [1])
        self.assertEqual([row['id'] for row in recent._rows(db, 'b', lambda value: value)], [2])

    def test_snapshot_filters_live_observation_and_resets_on_character_change(self):
        cache = recent.RecentResults(reader=lambda path, owner: {}, clock=lambda: 0)
        cache.owner, cache.values, cache.next_refresh = 'a', {ALICE: [
            ('2026', 9, 'victory', True), ('2025', 9, 'neutral', False), ('2024', 8, 'defeat', True)]}, 10
        self.assertEqual(cache.snapshot([ALICE], 'a', excluded={9})[ALICE], ['neutral', 'defeat'])
        self.assertEqual(cache.snapshot([ALICE], 'b')[ALICE], [])
        self.assertEqual(cache.snapshot([ALICE], 'a', enabled=False), {})


if __name__ == '__main__':
    unittest.main()
