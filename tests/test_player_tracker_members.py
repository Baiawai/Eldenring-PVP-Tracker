import unittest
import tempfile
from pathlib import Path
import types
from unittest.mock import patch

from application import player_tracker_members as members
from application.player_tracker_member_cache import MemberCache


class DeferredThread:
    tasks = []

    def __init__(self, target, **kwargs):
        self.target = target

    def start(self):
        self.tasks.append(self.target)

    @classmethod
    def run(cls):
        cls.tasks.pop(0)()


class PlayerTrackerMembersTests(unittest.TestCase):
    def setUp(self):
        DeferredThread.tasks.clear()
        self.now = 100.0
        self.allowed = True
        self.origin = 'https://example.invalid'
        self.character = '123e4567-e89b-42d3-a456-426614174000'
        self.selected = self.character
        self.watching = True
        self.watched_ids = []
        self.calls = []
        self.ids = [str(76561198000000000 + index) for index in range(35)]

        def request(ids, origin):
            self.calls.append((ids, origin, self.now))
            return {'mode': 'All', 'entries': [{'steam_id': ident} for ident in ids if int(ident[-1]) % 2 == 0]}

        def wait(seconds):
            self.now += seconds
            if self.watching:
                self.lookup.pending(self.watched_ids, scope=self.character, renew=True)

        self.lookup = members.TrackerMemberLookup(request, lambda: self.allowed,
                                                  lambda: self.origin, lambda: self.now, wait,
                                                  selected_character=lambda: self.selected)
        self.patch = patch.object(members.threading, 'Thread', DeferredThread)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def _snapshot(self, steam_ids, **kwargs):
        if kwargs.get('schedule', True):
            self.watched_ids = steam_ids
        kwargs.setdefault('scope', self.character)
        return self.lookup.snapshot(steam_ids, **kwargs)

    def _pending(self, steam_ids, **kwargs):
        kwargs.setdefault('scope', self.character)
        return self.lookup.pending(steam_ids, **kwargs)

    def _available(self, steam_ids, **kwargs):
        kwargs.setdefault('scope', self.character)
        return self.lookup.available(steam_ids, **kwargs)

    def _complete(self, steam_ids, **kwargs):
        kwargs.setdefault('scope', self.character)
        return self.lookup.complete(steam_ids, **kwargs)

    def test_all_ids_are_checked_in_bounded_batches_without_blocking(self):
        self.assertEqual(self._snapshot(self.ids, schedule=False), {})
        self.assertFalse(self._pending(self.ids))
        self.assertFalse(self._available(self.ids))
        self.assertFalse(self._complete(self.ids))
        self.assertTrue(self._available([]))
        self.assertTrue(self._complete([]))
        self.assertFalse(self._complete(None))
        self.assertEqual(DeferredThread.tasks, [])
        self.assertEqual(self._snapshot(self.ids), {})
        self.assertTrue(self._pending(self.ids))
        self.assertEqual(self.calls, [])
        DeferredThread.run()
        self.assertEqual([len(call[0]) for call in self.calls], [16, 16, 3])
        self.assertGreaterEqual(self.calls[1][2] - self.calls[0][2], members._INTERVAL)
        self.assertGreaterEqual(self.calls[2][2] - self.calls[1][2], members._INTERVAL)
        self.assertFalse(self._pending(self.ids))
        self.assertTrue(self._available(self.ids))
        self.assertTrue(self._complete(self.ids))
        self.assertEqual(self.lookup.revision(), 3)
        expected = {ident: True for ident in self.ids if int(ident[-1]) % 2 == 0}
        self.assertEqual(self._snapshot(self.ids, schedule=False), expected)
        self.assertEqual(self._snapshot(self.ids), expected)
        self.assertEqual(DeferredThread.tasks, [])

    def test_large_history_finishes_without_expiring_early_or_rescanning(self):
        ids = [str(76561198000000000 + index) for index in range(1025)]
        self.assertEqual(self._snapshot(ids), {})
        DeferredThread.run()
        self.assertEqual(len(self.calls), 65)
        self.assertFalse(self._pending(ids))
        self.assertGreater(self.now - 100.0, 600)
        matches = self._snapshot(ids, schedule=False)
        self.assertEqual(len(matches), sum(int(ident[-1]) % 2 == 0 for ident in ids))
        version = self.lookup.revision()
        for _ in range(3):
            self.assertEqual(self._snapshot(ids), matches)
            self.assertFalse(self._pending(ids))
        self.assertEqual(len(self.calls), 65)
        self.assertEqual(self.lookup.revision(), version)
        self.assertEqual(DeferredThread.tasks, [])

    def test_partial_scan_reports_only_confirmed_results_until_all_batches_finish(self):
        def request(ids, origin):
            if self.calls:
                self.assertTrue(self._available(self.ids))
                self.assertFalse(self._complete(self.ids))
                self.assertTrue(self._pending(self.ids))
                checked = [ident for call in self.calls for ident in call[0]]
                self.assertEqual(self._snapshot(self.ids, schedule=False),
                                 {ident: True for ident in checked if int(ident[-1]) % 2 == 0})
            self.calls.append((ids, origin, self.now))
            return {'mode': 'All', 'entries': [{'steam_id': ident} for ident in ids if int(ident[-1]) % 2 == 0]}
        self.lookup._request = request
        self._snapshot(self.ids)
        DeferredThread.run()
        self.assertTrue(self._available(self.ids))
        self.assertTrue(self._complete(self.ids))

    def test_growing_history_does_not_extend_age_of_existing_answers(self):
        self._snapshot(self.ids[:1])
        DeferredThread.run()
        self.assertEqual(self.lookup._cache[self.ids[0]][0], self.now + members._MIN_TTL)
        ids = [str(76561198000000000 + index) for index in range(1025)]
        self._snapshot(ids)
        self.assertEqual(self.lookup._cache[self.ids[0]][0], self.now + members._MIN_TTL)
        DeferredThread.run()
        self.assertTrue(self._complete(ids))
        version = self.lookup.revision()
        self._snapshot(ids)
        self.assertEqual(self.lookup.revision(), version)
        self.assertEqual(DeferredThread.tasks, [])

    def test_unrelated_expired_answer_does_not_invalidate_a_view(self):
        self._snapshot(self.ids[:1])
        DeferredThread.run()
        self.now += 300
        self._snapshot(self.ids[1:2])
        DeferredThread.run()
        version = self.lookup.revision()
        self.now += members._MIN_TTL - 299
        self._snapshot(self.ids[1:2], schedule=False)
        self.assertEqual(self.lookup.revision(), version)
        self.assertTrue(self._complete(self.ids[1:2]))
        self.assertFalse(self._complete(self.ids[:1]))
        self.assertGreater(self.lookup.revision(), version)

    def test_expired_answers_become_unknown_and_are_refreshed_only_on_request(self):
        self._snapshot(self.ids[:2])
        DeferredThread.run()
        before = self.lookup.revision()
        self.now += members._MIN_TTL + 1
        self.assertEqual(self._snapshot(self.ids[:2], schedule=False), {})
        self.assertGreater(self.lookup.revision(), before)
        self.assertFalse(self._pending(self.ids[:2]))
        self._snapshot(self.ids[:2])
        self.assertTrue(self._pending(self.ids[:2]))
        DeferredThread.run()
        self.assertEqual(len(self.calls), 2)

    def test_disabled_or_withdrawn_consent_clears_results_and_never_schedules(self):
        self._snapshot(self.ids[:2])
        DeferredThread.run()
        self.assertTrue(self._snapshot(self.ids[:2], schedule=False))
        self.assertEqual(self._snapshot(self.ids[:2], enabled=False), {})
        self.assertFalse(self._pending(self.ids[:2], enabled=False))
        self.assertFalse(self._available(self.ids[:2], enabled=False))
        self.assertFalse(self._complete(self.ids[:2], enabled=False))
        self.allowed = False
        self.assertEqual(self._snapshot(self.ids[:2]), {})
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(DeferredThread.tasks, [])

    def test_withdrawal_during_network_discards_response(self):
        def withdraw(ids, origin):
            self.allowed = False
            return {'mode': 'All', 'entries': [{'steam_id': ids[0]}]}
        self.lookup._request = withdraw
        self._snapshot(self.ids[:1])
        DeferredThread.run()
        self.allowed = True
        self.assertEqual(self._snapshot(self.ids[:1], schedule=False), {})
        self.assertFalse(self._pending(self.ids[:1]))

    def test_unassigned_or_other_character_never_schedules_a_lookup(self):
        self.assertEqual(self.lookup.snapshot(self.ids, scope=None), {})
        self.assertFalse(self.lookup.pending(self.ids, scope=None, renew=True))
        self.assertFalse(self.lookup.complete(self.ids, scope=None))
        self.assertEqual(self.lookup.snapshot(self.ids, scope='other-character'), {})
        self.assertEqual(DeferredThread.tasks, [])
        self.assertEqual(self.calls, [])

    def test_character_change_during_network_discards_response_and_remaining_batches(self):
        def change_character(ids, origin):
            self.calls.append((ids, origin, self.now))
            self.selected = '223e4567-e89b-42d3-a456-426614174000'
            return {'mode': 'All', 'entries': [{'steam_id': ids[0]}]}
        self.lookup._request = change_character
        self._snapshot(self.ids)
        DeferredThread.run()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self._snapshot(self.ids, schedule=False), {})
        self.assertFalse(self._pending(self.ids))
        self.character = self.selected
        self.assertEqual(self._snapshot(self.ids, schedule=False), {})
        self.assertFalse(self._complete(self.ids))

    def test_scan_finishes_with_page_closed_and_reopening_does_not_rescan(self):
        ids = [str(76561198000000000 + index) for index in range(129)]
        self.watching = False
        self._snapshot(ids)
        DeferredThread.run()
        self.assertEqual(len(self.calls), 9)
        self.assertFalse(self._pending(ids, renew=True))
        self.assertTrue(self._complete(ids))
        self.watching = True
        self._snapshot(ids)
        self.assertEqual(DeferredThread.tasks, [])
        self.assertEqual(len(self.calls), 9)
        self.assertTrue(self._complete(ids))

    def test_polling_is_read_only_and_work_does_not_need_a_page_lease(self):
        self.assertFalse(self._pending(self.ids, renew=True))
        self.assertEqual(DeferredThread.tasks, [])
        self._snapshot(self.ids)
        self.now += 60
        self.assertTrue(self._pending(self.ids, renew=True))
        self.now += 60
        self.assertTrue(self._pending(self.ids))
        DeferredThread.run()
        self.assertEqual(len(self.calls), 3)
        self.assertTrue(self._complete(self.ids))

    def test_origin_change_discards_cached_and_inflight_results(self):
        def switch(ids, origin):
            self.origin = 'https://other.invalid'
            return {'mode': 'All', 'entries': [{'steam_id': ids[0]}]}
        self.lookup._request = switch
        self._snapshot(self.ids[:1])
        DeferredThread.run()
        self.assertEqual(self._snapshot(self.ids[:1], schedule=False), {})
        self.assertFalse(self._pending(self.ids[:1]))

    def test_temporary_failure_keeps_ids_unknown_until_successful_retry(self):
        calls = []
        def flaky(ids, origin):
            calls.append(self.now)
            if len(calls) == 1:
                raise OSError('unavailable')
            return {'mode': 'All', 'entries': [{'steam_id': ids[0]}]}
        self.lookup._request = flaky
        self._snapshot(self.ids[:1])
        self.assertTrue(self._pending(self.ids[:1]))
        DeferredThread.run()
        self.assertEqual(len(calls), 1)
        self.assertFalse(self._pending(self.ids[:1]))
        self.assertEqual(self._snapshot(self.ids[:1], schedule=False), {})
        self.assertFalse(self._available(self.ids[:1]))
        self.assertFalse(self._complete(self.ids[:1]))
        self._snapshot(self.ids[:1])
        self.assertEqual(DeferredThread.tasks, [])
        self.now += members._ERROR_BACKOFF
        self._snapshot(self.ids[:1])
        DeferredThread.run()
        self.assertGreaterEqual(calls[1] - calls[0], members._ERROR_BACKOFF)
        self.assertEqual(self._snapshot(self.ids[:1], schedule=False), {self.ids[0]: True})
        self.assertFalse(self._pending(self.ids[:1]))
        self.assertTrue(self._available(self.ids[:1]))
        self.assertTrue(self._complete(self.ids[:1]))

    def test_truncated_input_is_never_reported_complete(self):
        with patch.object(members, '_MAX_TRACKED', 3):
            self._snapshot(self.ids[:5])
            DeferredThread.run()
            self.assertTrue(self._available(self.ids[:5]))
            self.assertFalse(self._complete(self.ids[:5]))
            self.assertTrue(self._complete(self.ids[:3]))

    def test_invalid_or_unrequested_server_id_is_not_accepted(self):
        for payload in ({'mode': 'Arena', 'entries': []}, {'mode': 'All', 'entries': [{'steam_id': self.ids[3]}]},
                        {'mode': 'All', 'entries': [{'steam_id': self.ids[0]}, {'steam_id': self.ids[0]}]}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                members._parse(payload, self.ids[:1])
        self.assertEqual(self._snapshot(['bad', self.ids[0], self.ids[0]]), {})
        DeferredThread.run()
        self.assertEqual(self.calls[0][0], (self.ids[0],))

    def test_malformed_response_stops_without_fabricating_negative_membership(self):
        self.lookup._request = lambda ids, origin: {'mode': 'All', 'entries': [{'steam_id': 'invalid'}]}
        self._snapshot(self.ids[:2])
        DeferredThread.run()
        self.assertEqual(self._snapshot(self.ids[:2], schedule=False), {})
        self.assertFalse(self._pending(self.ids[:2]))
        self.assertFalse(self._available(self.ids[:2]))
        self.assertFalse(self._complete(self.ids[:2]))


    def _persistent_lookup(self, path, identity='installation-a'):
        store = MemberCache(lambda: path, clock=lambda: self.now)
        self.lookup = members.TrackerMemberLookup(
            self.lookup._request, lambda: self.allowed, lambda: self.origin,
            lambda: self.now, lambda seconds: setattr(self, 'now', self.now + seconds),
            selected_character=lambda: self.selected, store=store, identity=lambda: identity)

    def test_restart_restores_matches_and_checked_absences_without_network(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'members.db'
            self._persistent_lookup(path)
            self._snapshot(self.ids)
            DeferredThread.run()
            expected = self._snapshot(self.ids, schedule=False)
            self.now += 30 * 60
            self._persistent_lookup(path)
            self.assertEqual(self._snapshot(self.ids), expected)
            self.assertTrue(self._complete(self.ids))
            self.assertTrue(self._available(self.ids))
            self.assertFalse(self._pending(self.ids))
            self.assertEqual(len(self.calls), 3)
            self.assertEqual(DeferredThread.tasks, [])
            self._snapshot(self.ids + ['76561198000000100'])
            DeferredThread.run()
            self.assertEqual(self.calls[-1][0], ('76561198000000100',))

    def test_restart_after_failure_resumes_only_unanswered_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'members.db'
            request = self.lookup._request
            def fail_second(ids, origin):
                if self.calls:
                    raise OSError('offline')
                return request(ids, origin)
            self.lookup._request = fail_second
            self._persistent_lookup(path)
            self._snapshot(self.ids)
            DeferredThread.run()
            self.assertFalse(self._complete(self.ids))
            self.lookup._request = request
            self._persistent_lookup(path)
            self._snapshot(self.ids)
            DeferredThread.run()
            self.assertEqual([ident for call in self.calls for ident in call[0]], self.ids)
            self.assertTrue(self._complete(self.ids))

    def test_persisted_results_expire_and_failures_do_not_renew_them(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'members.db'
            self._persistent_lookup(path)
            self._snapshot(self.ids[:2])
            DeferredThread.run()
            self.now += members._MIN_TTL + 1
            self._persistent_lookup(path)
            self.assertEqual(self._snapshot(self.ids[:2], schedule=False), {})
            self.assertFalse(self._complete(self.ids[:2]))
            self.lookup._request = lambda *args: (_ for _ in ()).throw(OSError('offline'))
            self._snapshot(self.ids[:2])
            DeferredThread.run()
            self._persistent_lookup(path)
            self.assertFalse(self._complete(self.ids[:2]))

    def test_persistent_cache_isolated_by_server_character_and_installation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'members.db'
            self._persistent_lookup(path)
            self._snapshot(self.ids[:2])
            DeferredThread.run()
            original = self.origin, self.character
            cases = (('https://other.invalid', self.character, 'installation-a'),
                     (self.origin, '223e4567-e89b-42d3-a456-426614174000', 'installation-a'),
                     (self.origin, self.character, 'installation-b'))
            for origin, character, identity in cases:
                self.origin, self.character, self.selected = origin, character, character
                self._persistent_lookup(path, identity)
                self.assertEqual(self._snapshot(self.ids[:2], schedule=False), {})
                self.assertFalse(self._complete(self.ids[:2]))
            self.origin, self.character = original
            self.selected = self.character
            self._persistent_lookup(path)
            self.assertTrue(self._complete(self.ids[:2]))
            self.allowed = False
            self.assertEqual(self._snapshot(self.ids[:2]), {})
            self.allowed = True
            self._persistent_lookup(path)
            self.assertFalse(self._complete(self.ids[:2]))

    def test_background_tick_uses_selected_history_and_respects_consent(self):
        history = types.ModuleType('application.detection_history')
        def read_history(*, character_id):
            self.assertEqual(character_id, self.selected)
            return [{'steam': {'id': self.ids[0]}}]
        history.read_steam_history = read_history
        with patch.dict('sys.modules', {'application.detection_history': history}), \
                patch.object(members, '_LOOKUP', self.lookup), \
                patch.object(members, '_selected_character', lambda: self.selected), \
                patch.object(members, '_permitted', lambda: self.allowed):
            members._background_tick()
            DeferredThread.run()
            self.assertEqual(self.calls[0][0], (self.ids[0],))
            members._background_tick()
            self.assertEqual(DeferredThread.tasks, [])
            self.allowed = False
            history.read_steam_history = lambda **kwargs: self.fail('history read without permission')
            members._background_tick()
            self.assertEqual(DeferredThread.tasks, [])
            self.assertFalse(self.lookup._cache)


if __name__ == '__main__':
    unittest.main()
