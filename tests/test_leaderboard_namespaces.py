"""Contracts for origin-specific SQL names; no real data or network involved."""
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch

from application import local_test
from application.leaderboard_namespaces import LeaderboardNamespace, NETWORK_TABLES


class LeaderboardNamespaceTests(unittest.TestCase):
    def test_existing_production_names_are_unchanged(self):
        namespace = LeaderboardNamespace.production()
        self.assertIsNone(namespace.origin)
        self.assertEqual(namespace.prefix, '')
        self.assertTrue(NETWORK_TABLES)
        for name in NETWORK_TABLES:
            with self.subTest(table=name):
                self.assertEqual(namespace.table(name), name)
                self.assertEqual(namespace.quoted(name), '"' + name + '"')

    def test_whitelist_covers_linked_identity_consent_and_all_event_state(self):
        expected = {
            'online_leaderboard', 'online_leaderboard_archived_identities',
            'leaderboard_event_outbox', 'leaderboard_event_state',
            'leaderboard_character_events', 'leaderboard_character_matches',
            'leaderboard_character_protocol', 'leaderboard_character_legacy_events',
            'leaderboard_character_baselines', 'leaderboard_character_baseline_events',
            'leaderboard_character_deferred_state', 'leaderboard_baseline_state',
            'leaderboard_baseline_events', 'leaderboard_character_consent',
            'leaderboard_character_consent_migration', 'leaderboard_character_withdrawn_events',
            'leaderboard_character_submitted_matches', 'character_rich_consent',
            'character_rich_upload_state',
        }
        self.assertTrue(expected.issubset(NETWORK_TABLES), expected.difference(NETWORK_TABLES))

    def test_distinct_origins_get_stable_distinct_identifiers(self):
        origins = ['http://localhost:8000', 'http://127.0.0.1:8000',
                   'http://localhost:8001', 'http://localhost:8000/path']
        spaces = [LeaderboardNamespace.development(value) for value in origins]
        self.assertEqual([space.origin for space in spaces], origins)
        self.assertEqual(len({space.prefix for space in spaces}), len(origins))
        self.assertTrue(all(space.prefix for space in spaces))
        for space, origin in zip(spaces, origins):
            self.assertEqual(space.prefix, LeaderboardNamespace.development(origin).prefix)
            for name in NETWORK_TABLES:
                with self.subTest(origin=origin, table=name):
                    identifier = space.table(name)
                    self.assertRegex(identifier, r'\A[A-Za-z_][A-Za-z0-9_]*\Z')
                    self.assertEqual(space.quoted(name), '"' + identifier + '"')
                    self.assertNotEqual(identifier, name)

    def test_namespace_remains_identical_across_interpreter_restarts(self):
        expression = ('from application.leaderboard_namespaces import LeaderboardNamespace; '
                      "print(LeaderboardNamespace.development('http://127.0.0.1:8000').prefix)")
        values = []
        for seed in ('1', '42'):
            env = os.environ.copy()
            env['PYTHONHASHSEED'] = seed
            result = subprocess.run([sys.executable, '-c', expression],
                                    cwd=Path(__file__).resolve().parents[1], env=env,
                                    capture_output=True, text=True, check=True, timeout=10)
            values.append(result.stdout.strip())
        self.assertEqual(values[0], values[1])
        self.assertTrue(values[0])

    def test_rejects_remote_ambiguous_and_unsafe_origins(self):
        invalid = [None, '', 'https://eldenringpvp.com', 'http://example.com:8000',
                   'https://localhost:8000', 'http://user:secret@localhost:8000',
                   'http://localhost:8000/?x=1', 'http://localhost:8000/#x',
                   'http://localhost:not-a-port', 'http://localhost:8000/\n',
                   'http://localhost:8000/\x00', 'http://localhost:8000/\t']
        for origin in invalid:
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                LeaderboardNamespace.development(origin)

    def test_isolated_mode_requires_explicit_port_and_no_base_path(self):
        self.assertEqual(LeaderboardNamespace.development('http://127.0.0.1:8000', isolated=True).origin,
                         'http://127.0.0.1:8000')
        for origin in ('http://127.0.0.1', 'http://127.0.0.1:8000/path'):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                LeaderboardNamespace.development(origin, isolated=True)

    def test_active_isolated_mode_cannot_be_weakened_by_the_caller(self):
        with patch.dict(os.environ, {'ELDEN_TRACKER_LOCAL_TEST': '1'}), \
                patch.object(local_test.sys, 'frozen', False, create=True):
            with self.assertRaises(ValueError):
                LeaderboardNamespace.development('http://localhost:8000/path', isolated=False)

    def test_only_whitelisted_logical_tables_can_be_used(self):
        for namespace in (LeaderboardNamespace.production(),
                          LeaderboardNamespace.development('http://127.0.0.1:8000')):
            for name in (None, '', 'tracker_character_stats', 'database_user',
                         'leaderboard_event_outbox; DROP TABLE tracker_characters',
                         '"leaderboard_event_outbox"', 'LEADERBOARD_EVENT_OUTBOX'):
                with self.subTest(name=name, origin=namespace.origin):
                    with self.assertRaises(ValueError):
                        namespace.table(name)
                    with self.assertRaises(ValueError):
                        namespace.quoted(name)

    def test_separate_sql_tables_retain_separate_rows_in_the_same_database(self):
        spaces = [LeaderboardNamespace.production(),
                  LeaderboardNamespace.development('http://127.0.0.1:8000'),
                  LeaderboardNamespace.development('http://localhost:8000')]
        with sqlite3.connect(':memory:') as db:
            for index, space in enumerate(spaces):
                table = space.quoted('leaderboard_event_outbox')
                db.execute('CREATE TABLE ' + table + ' (event TEXT NOT NULL)')
                db.execute('INSERT INTO ' + table + ' VALUES (?)', ('origin-' + str(index),))
            for index, space in enumerate(spaces):
                self.assertEqual(db.execute('SELECT event FROM ' + space.quoted('leaderboard_event_outbox')).fetchall(),
                                 [('origin-' + str(index),)])

    def test_namespace_cannot_be_retargeted_after_creation(self):
        namespace = LeaderboardNamespace.development('http://127.0.0.1:8000')
        for field, value in (('origin', 'https://eldenringpvp.com'), ('prefix', 'other_')):
            with self.subTest(field=field), self.assertRaises((AttributeError, TypeError)):
                setattr(namespace, field, value)

    def test_offline_namespace_is_non_routable_and_cannot_be_constructed_as_a_server(self):
        offline = LeaderboardNamespace.offline()
        self.assertFalse(offline.network_allowed)
        self.assertNotEqual(offline.prefix, LeaderboardNamespace.production().prefix)
        self.assertNotEqual(offline.prefix, LeaderboardNamespace.development('http://127.0.0.1:8000').prefix)
        with self.assertRaises(ValueError):
            LeaderboardNamespace.development('offline:development')
        code = '''
import sys
from application.leaderboard_namespaces import LeaderboardNamespace as N, activate
offline = N.offline()
if sys.argv[1] == 'frozen':
    sys.frozen = True
    try:
        activate(offline)
    except ValueError as error:
        assert str(error) == 'local_namespace_forbidden_in_frozen_build'
    else:
        raise AssertionError('compiled build accepted offline namespace')
else:
    assert activate(offline) == offline
'''
        for mode in ('dev', 'frozen'):
            with self.subTest(mode=mode):
                result = subprocess.run([sys.executable, '-c', code, mode], cwd=Path(__file__).resolve().parents[1],
                                        capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_active_context_is_fixed_once_and_cannot_be_retargeted(self):
        code = '''
from application.leaderboard_namespaces import LeaderboardNamespace as N, activate, active_namespace
assert active_namespace() == N.production()
local = N.development('http://127.0.0.1:8000')
assert activate(local) == local
assert activate(local) == local
try:
    activate(N.development('http://localhost:8000'))
except ValueError as error:
    assert str(error) == 'leaderboard_namespace_already_active'
else:
    raise AssertionError('an active namespace was silently changed')
assert active_namespace() == local
'''
        result = subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).resolve().parents[1],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_compiled_build_rejects_local_activation_but_keeps_production(self):
        code = '''
import sys
from application.leaderboard_namespaces import LeaderboardNamespace as N, activate, active_namespace
local = N.development('http://127.0.0.1:8000')
sys.frozen = True
try:
    activate(local)
except ValueError as error:
    assert str(error) == 'local_namespace_forbidden_in_frozen_build'
else:
    raise AssertionError('compiled build accepted a local namespace')
assert active_namespace() == N.production()
assert activate(N.production()) == N.production()
'''
        result = subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).resolve().parents[1],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_invalid_activation_does_not_lock_the_context(self):
        code = '''
from application.leaderboard_namespaces import LeaderboardNamespace as N, activate, active_namespace
try:
    activate('http://127.0.0.1:8000')
except ValueError as error:
    assert str(error) == 'invalid_leaderboard_namespace'
else:
    raise AssertionError('invalid activation was accepted')
assert active_namespace() == N.production()
assert activate(N.development('http://127.0.0.1:8000')).origin == 'http://127.0.0.1:8000'
'''
        result = subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).resolve().parents[1],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_activation_rechecks_isolated_policy_even_after_construction(self):
        code = '''
import os
from application.leaderboard_namespaces import LeaderboardNamespace as N, activate, active_namespace
local = N.development('http://127.0.0.1:8000/base')
os.environ['ELDEN_TRACKER_LOCAL_TEST'] = '1'
try:
    activate(local)
except ValueError:
    pass
else:
    raise AssertionError('an invalid isolated origin was activated')
assert active_namespace() == N.production()
'''
        env = os.environ.copy()
        env.pop('ELDEN_TRACKER_LOCAL_TEST', None)
        result = subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).resolve().parents[1],
                                env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
