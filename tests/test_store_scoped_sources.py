import tempfile
import unittest
import runpy
from pathlib import Path
from unittest.mock import patch

from application import runtime_paths
from store.prepare_store_sources import prepare


class StoreScopedSourcesTests(unittest.TestCase):
    def test_scoped_store_candidate_is_active_only_in_prepared_copy(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix='store-scoped-sources-') as directory:
            target = Path(directory) / 'candidate'
            prepare(root, target, scoped_observations=True)
            package = target / 'application'
            worker = (package / 'store_observation_policy.py').read_text(encoding='utf-8')
            self.assertIn('TRANSPORT_ENABLED = True', worker)
            self.assertIn('TRANSPORT_ENABLED = False',
                          (root / 'store' / 'store_runtime_observations_v2.py').read_text(encoding='utf-8'))
            policy = runpy.run_path(str(package / 'store_observation_policy.py'))
            with patch.object(runtime_paths, 'FROZEN', False), patch.object(runtime_paths, 'STORE_BUILD', True):
                self.assertFalse(policy['publication_available']())
                self.assertFalse(policy['start']())
            self.assertTrue((package / 'steam_observation_export.py').is_file())
            self.assertFalse((package / 'steam_observation_sync.py').exists())
            history = (package / 'steam_history.py').read_text(encoding='utf-8')
            self.assertIn('store_observation_policy.publication_available()', history)
            online = (package / 'online_leaderboard.py').read_text(encoding='utf-8')
            self.assertIn("path == 'remote:observations_scoped'", online)
            self.assertNotIn("path in ('remote:observations', 'remote:observations_scoped')", online)
            helper = online.split('def _annotate_observation_http_error(', 1)[1].split('def _call(', 1)[0]
            self.assertIn("path != 'remote:observations_scoped'", helper)
            self.assertNotIn("'remote:observations'", helper)
            for path in (package / 'store_observation_policy.py', package / 'steam_history.py',
                         package / 'online_leaderboard.py', package / 'steam_observation_export.py'):
                compile(path.read_text(encoding='utf-8'), str(path), 'exec')


if __name__ == '__main__':
    unittest.main()
