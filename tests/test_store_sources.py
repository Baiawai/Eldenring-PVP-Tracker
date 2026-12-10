"""Store build sources exclude the development-only network and tools."""
import ast
import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from application import runtime_paths
from application.leaderboard_namespaces import LeaderboardNamespace
from store.prepare_store_sources import prepare


ROOT = Path(__file__).resolve().parents[1]


class StoreSourceTests(unittest.TestCase):
    def test_store_entry_binds_production_namespace_before_data_initialization(self):
        with tempfile.TemporaryDirectory(prefix='store-source-test-') as tmp:
            staged = prepare(ROOT, Path(tmp) / 'source', diagnostic=True)
            entry = (staged / 'ELDENRING_Tracker.py').read_text(encoding='utf-8')
            prefix = entry[:entry.index('# Give visual feedback')]
            namespace = {'__name__': '__main__'}
            with patch.object(sys, 'argv', ['tracker.exe', '--distribution-smoke-test', 'result.json']), \
                 patch('application.leaderboard_namespaces.activate') as activate, \
                 patch('application.diagnostic_hooks.install') as install:
                exec(compile(prefix, '<store-entry-prefix>', 'exec'), namespace)
            self.assertEqual(namespace['_LEADERBOARD_NAMESPACE'], LeaderboardNamespace.production())
            self.assertIsNone(namespace['_LEADERBOARD_STARTUP_STATUS'])
            activate.assert_called_once_with(LeaderboardNamespace.production())
            install.assert_called_once_with()

    def test_prepared_entry_initializes_main_process_diagnostic_hooks(self):
        # Exercise the transformed startup prefix rather than merely parsing
        # it: a deleted definition still compiles but prevents Store startup.
        for diagnostic in (False, True):
            with self.subTest(diagnostic=diagnostic), tempfile.TemporaryDirectory(prefix='store-source-test-') as tmp:
                staged = prepare(ROOT, Path(tmp) / 'source', diagnostic=diagnostic)
                self.assertTrue((staged / 'application' / 'diagnostic_hooks.py').is_file())
                entry = (staged / 'ELDENRING_Tracker.py').read_text(encoding='utf-8')
                prefix = entry[:entry.index('# Give visual feedback')]
                code = compile(prefix + '\nif _diagnostic_hooks is not None:\n    hooks_available = True\n',
                               '<store-entry-prefix>', 'exec')
                for failure in (False, True):
                    with self.subTest(hook_failure=failure), \
                         patch.object(sys, 'argv', ['tracker.exe']), \
                         patch('application.game_launcher.acquire_tracker_instance', return_value=True), \
                         patch('application.leaderboard_namespaces.activate'), \
                         patch('application.diagnostic_hooks.install', side_effect=RuntimeError() if failure else None) as install:
                        namespace = {'__name__': '__main__'}
                        exec(code, namespace)
                        install.assert_called_once_with()
                        self.assertEqual(namespace.get('hooks_available', False), not failure)
                        self.assertEqual(namespace['_diagnostic_hooks'] is None, failure)
                with patch.object(sys, 'argv', ['tracker.exe']), \
                     patch('application.diagnostic_hooks.install') as install:
                    namespace = {'__name__': 'isolated_import'}
                    exec(code, namespace)
                    self.assertIsNone(namespace['_diagnostic_hooks'])
                    install.assert_not_called()

    def test_staged_sources_remove_development_endpoints_and_preserve_ui(self):
        with tempfile.TemporaryDirectory(prefix='store-source-test-') as tmp:
            staged = prepare(ROOT, Path(tmp) / 'source')
            modules = staged / 'application'
            self.assertFalse((modules / 'local_test.py').exists())
            self.assertFalse((modules / 'steam_observation_sync.py').exists())
            self.assertFalse((modules / 'steam_observation_export.py').exists())
            self.assertFalse((modules / 'tools').exists())
            self.assertFalse((modules / 'steam_game_launch.py').exists())
            self.assertFalse((modules / 'steam_launch_wrapper.py').exists())
            self.assertFalse((modules / 'store_smoke.py').exists())
            self.assertTrue((modules / 'support_diagnostics.py').is_file())
            banned = ('127.0.0.1:8000', 'localhost:8000', 'elden-tracker-test.localhost',
                      'ELDEN_TRACKER_LOCAL_TEST', 'leaderboard-config.json', 'local-test-isolated.marker',
                      'local-test-steam-history-opt-in.json', 'local-test-steam-min-id.txt')
            for path in staged.rglob('*.py'):
                content = path.read_text(encoding='utf-8')
                ast.parse(content, filename=str(path))
                for phrase in banned:
                    self.assertNotIn(phrase, content, (path.name, phrase))
            entry = (staged / 'ELDENRING_Tracker.py').read_text(encoding='utf-8')
            self.assertIn('from application import support_diagnostics', entry)
            self.assertIn('http://localhost:5000/', entry)
            self.assertIn('http://elden-tracker.localhost:5000/', entry)
            self.assertNotIn('from unittest.mock import patch', entry)
            self.assertNotIn('store_smoke', entry)

    def test_private_ping_logger_exists_only_in_explicit_flight_sources(self):
        for flight in (False, True):
            with self.subTest(flight=flight), tempfile.TemporaryDirectory(prefix='store-source-test-') as tmp:
                staged = prepare(ROOT, Path(tmp) / 'source', scoped_observations=True,
                                 ping_diagnostic_flight=flight)
                modules = staged / 'application'
                self.assertEqual((modules / 'ping_flight_diagnostics.py').is_file(), flight)
                peer = (modules / 'peer_tracking.py').read_text(encoding='utf-8')
                tree = ast.parse(peer)
                imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                            and node.module == 'application' for alias in node.names}
                self.assertEqual('ping_flight_diagnostics' in imported, flight)
                self.assertIn('_PING_FLIGHT_ENABLED = ' +
                              ('ping_flight_diagnostics.enabled()' if flight else 'False'), peer)
                compile(peer, '<store-peer-tracking>', 'exec')

    def test_invalid_ping_flight_flag_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix='store-source-test-') as tmp:
            with self.assertRaisesRegex(ValueError, 'invalid Store source preparation'):
                prepare(ROOT, Path(tmp) / 'source', ping_diagnostic_flight='yes')

    def test_release_rejects_smoke_argument_before_startup_and_data_access(self):
        with tempfile.TemporaryDirectory(prefix='store-source-test-') as tmp:
            staged = prepare(ROOT, Path(tmp) / 'source', scoped_observations=True)
            entry = (staged / 'ELDENRING_Tracker.py').read_text(encoding='utf-8')
            # The entire entry is compiled, but the early exit occurs before
            # namespace activation, worker dispatch, database access or ports.
            with patch.object(sys, 'argv', ['tracker.exe', '--distribution-smoke-test', 'result.json']), \
                 patch('application.leaderboard_namespaces.activate') as activate:
                with self.assertRaisesRegex(SystemExit, 'not available'):
                    exec(compile(entry, '<store-release>', 'exec'), {'__name__': '__main__'})
            activate.assert_not_called()

    def test_diagnostic_source_keeps_isolated_smoke_checks_only_when_requested(self):
        with tempfile.TemporaryDirectory(prefix='store-source-test-') as tmp:
            staged = prepare(ROOT, Path(tmp) / 'source', scoped_observations=True, diagnostic=True)
            entry = (staged / 'ELDENRING_Tracker.py').read_text(encoding='utf-8')
            self.assertTrue((staged / 'application' / 'store_smoke.py').is_file())
            self.assertIn("sys.argv[1] == '--distribution-smoke-test'", entry)
            self.assertIn('store_smoke.ping_automatic_request', entry)
            self.assertNotIn('Distribution diagnostics are not available in this build.', entry)

    def test_invalid_diagnostic_flag_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix='store-source-test-') as tmp:
            with self.assertRaisesRegex(ValueError, 'invalid Store source preparation'):
                prepare(ROOT, Path(tmp) / 'source', diagnostic='yes')

    def test_refuses_nonempty_destination_without_modifying_it(self):
        with tempfile.TemporaryDirectory(prefix='store-source-test-') as tmp:
            marker = Path(tmp) / 'existing.txt'
            marker.write_text('preserve', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'must be empty'):
                prepare(ROOT, tmp)
            self.assertEqual(marker.read_text(encoding='utf-8'), 'preserve')

    def test_staged_policies_never_authorize_a_development_origin(self):
        with tempfile.TemporaryDirectory(prefix='store-source-test-') as tmp:
            staged = prepare(ROOT, Path(tmp) / 'source')
            namespace = {}
            exec((staged / 'application' / 'store_policy.py').read_text(encoding='utf-8'), namespace)
            self.assertFalse(namespace['enabled']())
            self.assertFalse(namespace['is_loopback_origin']('http://localhost:8000'))
            self.assertIsNone(namespace['development_origin']('missing', 'missing'))
            for frozen, store, blocked in ((False, False, True), (True, False, True), (True, True, False)):
                with self.subTest(frozen=frozen, store=store), \
                     patch.object(runtime_paths, 'FROZEN', frozen), patch.object(runtime_paths, 'STORE_BUILD', store):
                    self.assertEqual(namespace['public_transport_blocked'](), blocked)
            observations = {}
            exec((staged / 'application' / 'store_observation_policy.py').read_text(encoding='utf-8'), observations)
            self.assertFalse(observations['capture_character']())
            self.assertFalse(observations['start']())

    def test_staged_leaderboard_selects_public_origin_without_reading_configuration(self):
        with tempfile.TemporaryDirectory(prefix='store-source-test-') as tmp:
            staged = prepare(ROOT, Path(tmp) / 'source')
            module = ast.parse((staged / 'application' / 'online_leaderboard.py').read_text(encoding='utf-8'))
            functions = {node.name: node for node in module.body if isinstance(node, ast.FunctionDef)}
            self.assertNotIn('_development_config_path', functions)
            base_url = ast.fix_missing_locations(ast.Module(body=[functions['_base_url']], type_ignores=[]))
            namespace = {'_DEFAULT_BASE_URL': 'https://eldenringpvp.com',
                         'data_dir': lambda: self.fail('Store origin read the data directory')}
            exec(compile(base_url, '<staged-leaderboard>', 'exec'), namespace)
            for frozen, store, expected in ((False, False, None), (True, False, None),
                                            (True, True, 'https://eldenringpvp.com')):
                with self.subTest(frozen=frozen, store=store):
                    namespace.update(FROZEN=frozen, STORE_BUILD=store)
                    self.assertEqual(namespace['_base_url'](), expected)

    def test_only_local_observation_conflict_branch_is_removed_from_transport(self):
        with tempfile.TemporaryDirectory(prefix='store-source-test-') as tmp:
            staged = prepare(ROOT, Path(tmp) / 'source')
            original = ast.parse((ROOT / 'application' / 'online_leaderboard.py').read_text(encoding='utf-8'))
            prepared_text = (staged / 'application' / 'online_leaderboard.py').read_text(encoding='utf-8')
            prepared = ast.parse(prepared_text)
            self.assertNotIn('application.steam_observation_export', prepared_text)
            self.assertNotIn('remote:observations', prepared_text)
            original_call = copy.deepcopy(next(node for node in original.body if isinstance(node, ast.FunctionDef) and node.name == '_call'))
            prepared_call = next(node for node in prepared.body if isinstance(node, ast.FunctionDef) and node.name == '_call')
            removed = []
            for node in ast.walk(original_call):
                if isinstance(node, ast.Try):
                    for child in list(node.body):
                        if isinstance(child, ast.If) and 'steam_observation_conflict' in ast.unparse(child.test):
                            node.body.remove(child)
                            removed.append(child)
            self.assertEqual(len(removed), 1)
            self.assertEqual(ast.dump(original_call), ast.dump(prepared_call))

    def test_refuses_changed_local_observation_conflict_branch(self):
        original_read = Path.read_text
        def changed_read(path, *args, **kwargs):
            content = original_read(path, *args, **kwargs)
            if path == ROOT / 'application' / 'online_leaderboard.py':
                content = content.replace("ids = details.get('event_ids')", "ids = details.get('changed')")
            return content
        with tempfile.TemporaryDirectory(prefix='store-source-test-') as tmp, patch.object(Path, 'read_text', changed_read):
            with self.assertRaisesRegex(ValueError, 'development observation conflict handling'):
                prepare(ROOT, Path(tmp) / 'source')

    def test_staged_startup_is_production_when_frozen_and_offline_otherwise(self):
        with tempfile.TemporaryDirectory(prefix='store-source-test-') as tmp:
            staged = prepare(ROOT, Path(tmp) / 'source')
            text = (staged / 'application' / 'leaderboard_startup.py').read_text(encoding='utf-8')
            self.assertNotIn('leaderboard-config.json', text)
            module = ast.parse(text)
            function = next(node for node in module.body if isinstance(node, ast.FunctionDef) and node.name == 'namespace_for_runtime')
            namespace = {'LeaderboardNamespace': LeaderboardNamespace}
            exec(compile(ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[])), '<store-startup>', 'exec'), namespace)
            choose = namespace['namespace_for_runtime']
            # Opaque objects ensure neither path nor test configuration is read.
            self.assertEqual(choose(object(), object(), frozen=True), LeaderboardNamespace.production())
            self.assertEqual(choose(object(), object(), frozen=False), LeaderboardNamespace.offline())
            self.assertFalse(choose(object(), object(), frozen=False, isolated=True).network_allowed)
            for frozen, isolated in ((1, False), (False, 1), (None, False)):
                with self.subTest(frozen=frozen, isolated=isolated), self.assertRaisesRegex(ValueError, 'invalid_runtime_context'):
                    choose(object(), object(), frozen=frozen, isolated=isolated)

    def test_refuses_changed_startup_namespace_policy(self):
        original_read = Path.read_text
        def changed_read(path, *args, **kwargs):
            content = original_read(path, *args, **kwargs)
            if path == ROOT / 'application' / 'leaderboard_startup.py':
                content = content.replace('if frozen:', 'if frozen is True:')
            return content
        with tempfile.TemporaryDirectory(prefix='store-source-test-') as tmp, patch.object(Path, 'read_text', changed_read):
            with self.assertRaisesRegex(ValueError, 'Store startup namespace policy'):
                prepare(ROOT, Path(tmp) / 'source')


if __name__ == '__main__':
    unittest.main()
