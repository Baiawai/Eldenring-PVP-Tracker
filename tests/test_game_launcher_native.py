"""Compile the same companion source with an isolated test entry point."""
import os
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import time
from unittest.mock import patch

from application import game_launcher

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == 'nt', 'Windows native companion')
class NativeLauncherTests(unittest.TestCase):
    def test_actual_companion_start_singleton_health_and_disable(self):
        compiler = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
        with tempfile.TemporaryDirectory(prefix='tracker-companion-process-') as directory:
            root = Path(directory) / 'project'
            output = root / 'build/game-launcher'
            output.mkdir(parents=True)
            # A private fake project with no interpreter: even if a real game
            # is opened during the test, it cannot launch the user's tracker.
            (root / 'ELDENRING_Tracker.py').write_text('# isolated fixture')
            executable = output / 'EldenRingTrackerLauncher.exe'
            build = subprocess.run([str(compiler), '/nologo', '/target:winexe', '/platform:x64',
                '/reference:System.Web.Extensions.dll', '/out:' + str(executable),
                str(ROOT / 'application/game_launch_native/TrackerGameLauncher.cs')],
                capture_output=True, text=True, timeout=30)
            self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
            scope = 'dev-' + hashlib.sha256(str(root).lower().encode('utf-8')).hexdigest()[:16]
            local = Path(directory) / 'local'
            state = local / 'Elden Ring PvP Tracker/GameLauncher' / scope
            game_launcher._save(state, True)
            env = os.environ.copy()
            env.update(LOCALAPPDATA=str(local), APPDATA=str(local))
            child = subprocess.Popen([str(executable)], env=env)
            try:
                for _ in range(60):
                    if (state / 'status.json').exists():
                        break
                    self.assertIsNone(child.poll())
                    time.sleep(.1)
                self.assertTrue(game_launcher._running(scope))
                self.assertIn('updatedUtc', json.loads((state / 'status.json').read_text()))
                duplicate = subprocess.run([str(executable)], env=env, timeout=5)
                self.assertEqual(duplicate.returncode, 0)
                self.assertIsNone(child.poll())
                # The real Windows event stops the process without termination.
                game_launcher._stop(scope)
                self.assertEqual(child.wait(timeout=5), 0)
                self.assertFalse(game_launcher._running(scope))
                with patch.dict(os.environ, env):
                    game_launcher._start((None, scope, state, executable))
                self.assertTrue(game_launcher._running(scope))
                game_launcher._stop(scope)
                game_launcher._save(state, False)
                disabled = subprocess.run([str(executable)], env=env, timeout=5)
                self.assertEqual(disabled.returncode, 0)
                self.assertFalse(game_launcher._running(scope))
            finally:
                game_launcher._signal(scope, 'Stop')
                if child.poll() is None:
                    child.terminate()
                    child.wait(timeout=5)

    def test_policy_and_real_process_detection(self):
        compiler = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
        with tempfile.TemporaryDirectory(prefix='tracker-native-launcher-') as directory:
            executable = Path(directory) / 'eldenring.exe'
            build = subprocess.run([str(compiler), '/nologo', '/target:exe', '/platform:x64',
                '/reference:System.Web.Extensions.dll', '/main:EldenTracker.LauncherTests',
                '/out:' + str(executable), str(ROOT / 'application/game_launch_native/TrackerGameLauncher.cs'),
                str(ROOT / 'tests/support/LauncherTests.cs')], capture_output=True, text=True, timeout=30)
            self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
            test = subprocess.run([str(executable)], capture_output=True, text=True, timeout=40)
            self.assertEqual(test.returncode, 0, test.stdout + test.stderr)


if __name__ == '__main__':
    unittest.main()
