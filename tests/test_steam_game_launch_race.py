"""Regression for a cross-process restore-journal race.

The writer is currently disabled in production. Enable this test only when
that gate is opened: it must then prove that independent processes cannot
remove one another's restore journal while a Steam update is in flight.
All files and identities below are fictional temporary fixtures.
"""
from contextlib import closing
import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from application import steam_launch_options


def _isolated_service(name):
    source = Path(__file__).resolve().parents[1] / 'application' / 'steam_game_launch.py'
    spec = importlib.util.spec_from_file_location(name, source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(steam_launch_options.writes_available(),
                     'Steam configuration writing remains disabled pending interprocess exclusion')
class SteamGameLaunchRaceTests(unittest.TestCase):
    def test_concurrent_disable_cannot_delete_inflight_enable_recovery(self):
        with tempfile.TemporaryDirectory(prefix='steam-journal-race-') as folder:
            root = Path(folder).resolve()
            config = root / 'localconfig.vdf'
            settings = root / 'settings.db'
            config.write_bytes(b'"UserLocalConfigStore" { "Software" { "Valve" { "Steam" '
                               b'{ "apps" { "1245620" { } } } } } }')
            with closing(sqlite3.connect(settings)) as db:
                db.execute('CREATE TABLE base(value TEXT)')
                db.commit()

            first, second = _isolated_service('race_first'), _isolated_service('race_second')
            for service in (first, second):
                service._capable = lambda: True
                service._steam_running = lambda: False
                service._context = lambda **kwargs: (root, '42', config)
                service._database = lambda: settings
                service._protect = lambda raw: b'fixture:' + raw
                service._unprotect = lambda raw: raw.removeprefix(b'fixture:')
                service._wrapper_prefix = lambda: [r'C:\Tracker\pythonw.exe', r'C:\Tracker\main.py', '--steam-wrapper']

            verified = threading.Event()
            release = threading.Event()
            second_done = threading.Event()
            errors = []
            calls = []

            def fake_write(path, expected, replacement, *, steam_running, recovery_proof):
                self.assertFalse(steam_running())
                self.assertEqual(path.read_bytes(), expected)
                self.assertTrue(recovery_proof(path, expected, replacement))
                calls.append(1)
                if len(calls) == 1:
                    verified.set()
                    if not release.wait(10):
                        raise TimeoutError('fixture stalled')
                path.write_bytes(replacement)

            def run(service, value, done=None):
                try:
                    service.set_enabled(value)
                except Exception as exc:
                    errors.append(exc)
                finally:
                    if done:
                        done.set()

            with patch.object(steam_launch_options, 'replace_config', side_effect=fake_write):
                one = threading.Thread(target=run, args=(first, True))
                two = threading.Thread(target=run, args=(second, False, second_done))
                one.start()
                try:
                    self.assertTrue(verified.wait(10), 'enable did not reach its journal check')
                    two.start()
                    # Without a cross-process mutex, disable can delete the
                    # journal before the pending enable commits. With a mutex,
                    # it waits until the first operation finishes.
                    second_done.wait(1)
                finally:
                    release.set()
                    one.join(10)
                    if two.ident is not None:
                        two.join(10)
                self.assertFalse(one.is_alive())
                self.assertFalse(two.is_alive())
                self.assertFalse(errors, f'fixture operation failed: {errors!r}')

            with closing(sqlite3.connect(settings)) as db:
                rows = db.execute('SELECT COUNT(*) FROM steam_game_launch_journal').fetchone()[0]
            self.assertFalse(b'--steam-wrapper' in config.read_bytes() and rows == 0,
                             'Steam wrapper was installed without its restore journal')


if __name__ == '__main__':
    unittest.main()
