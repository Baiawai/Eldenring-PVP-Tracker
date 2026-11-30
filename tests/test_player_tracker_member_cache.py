from pathlib import Path
from contextlib import closing
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from application import player_tracker_member_cache as cache


class PlayerTrackerMemberCacheTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'cache.db'
        self.now = 100000.0
        self.store = cache.MemberCache(lambda: self.path, lambda: self.now)

    def test_cache_keeps_no_clear_id_origin_character_or_credential(self):
        context, scope, ident = ('https://example.invalid', 'installation-a'), 'character-a', '76561198000000000'
        self.store.save(context, scope, {ident: True, '76561198000000001': False})
        values = self.store.load(context, scope)
        self.assertEqual(values[cache.MemberCache.key(ident)], (cache.TTL, True))
        raw = self.path.read_bytes()
        for value in (*context, scope, ident):
            self.assertNotIn(value.encode(), raw)
        self.now += 120
        self.assertEqual(self.store.load(context, scope)[cache.MemberCache.key(ident)][0], cache.TTL - 120)
        self.now += cache.TTL
        self.assertEqual(self.store.load(context, scope), {})

    def test_clock_rollback_and_wrong_scope_do_not_expose_results(self):
        self.store.save('origin', 'character', {'76561198000000000': True})
        self.assertEqual(self.store.load('other', 'character'), {})
        self.assertEqual(self.store.load('origin', 'other'), {})
        self.now -= 1
        self.assertEqual(self.store.load('origin', 'character'), {})

    def test_eviction_is_bounded_across_contexts_and_forget_is_scoped(self):
        with patch.object(cache, 'MAX_ENTRIES', 3):
            for index in range(5):
                self.store.save('origin', str(index), {str(index): True})
                self.now += 1
            with closing(sqlite3.connect(self.path)) as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM members').fetchone()[0], 3)
            self.assertEqual(self.store.load('origin', '0'), {})
            self.store.forget('origin', '4')
            self.assertEqual(self.store.load('origin', '4'), {})
            self.assertTrue(self.store.load('origin', '3'))

    def test_corrupt_or_unwritable_cache_does_not_break_local_players(self):
        self.path.write_bytes(b'corrupt cache')
        with self.assertLogs(cache._LOG, 'WARNING'):
            self.assertEqual(self.store.load('origin', 'character'), {})
            self.store.save('origin', 'character', {'id': True})
            self.store.forget('origin', 'character')
        self.store._database = lambda: self.path.parent / 'missing' / 'cache.db'
        with self.assertLogs(cache._LOG, 'WARNING'):
            self.assertEqual(self.store.load('origin', 'character'), {})


if __name__ == '__main__':
    unittest.main()
