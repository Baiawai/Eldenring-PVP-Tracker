"""The upgrade simulator must refuse an unverified baseline and use fake data."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from store import simulate_store_upgrade as simulation


class StoreUpgradeSimulationTests(unittest.TestCase):
    def test_baseline_requires_the_installed_signed_store_executable(self):
        with tempfile.TemporaryDirectory(prefix='tracker-baseline-test-') as directory:
            root = Path(directory)
            expected = root / 'EldenRingTracker.exe'
            other = root / 'other.exe'
            expected.touch()
            other.touch()
            package = {'Name':'Baiawai.EldenRingPvPTracker', 'Version':'1.0.11.0',
                       'InstallLocation':str(root), 'SignatureKind':'Store', 'IsDevelopmentMode':False}
            def run(_command, **_kwargs):
                return SimpleNamespace(stdout=json.dumps(package))
            with patch.object(simulation.subprocess, 'run', side_effect=run):
                self.assertEqual(simulation.verified_store_baseline(expected), expected.resolve())
                with self.assertRaises(ValueError):
                    simulation.verified_store_baseline(other)
                for key, invalid in (('Version', '1.0.10.0'), ('SignatureKind', 'Developer'), ('IsDevelopmentMode', True)):
                    original = package[key]
                    package[key] = invalid
                    with self.subTest(key=key), self.assertRaises(ValueError):
                        simulation.verified_store_baseline(expected)
                    package[key] = original

    def test_schema_extraction_rejects_missing_duplicate_or_multiple_statements(self):
        statement = 'CREATE TABLE IF NOT EXISTS sample (id INTEGER PRIMARY KEY)'
        self.assertEqual(simulation.sql(SimpleNamespace(co_consts=(statement,)), 'sample'), statement)
        for constants in ((), (statement, statement), (statement + '; DROP TABLE sample',)):
            with self.subTest(constants=constants), self.assertRaises(ValueError):
                simulation.sql(SimpleNamespace(co_consts=constants), 'sample')

    @unittest.skipUnless(os.name == 'nt', 'Requires Windows package metadata')
    def test_available_installed_baseline_runs_without_network_or_real_data(self):
        query = ("Get-AppxPackage -Name 'Baiawai.EldenRingPvPTracker' | "
                 "Where-Object { $_.SignatureKind -eq 'Store' -and -not $_.IsDevelopmentMode "
                 "-and $_.Version.ToString() -eq '1.0.11.0' } | "
                 "ForEach-Object { Join-Path $_.InstallLocation 'EldenRingTracker.exe' }")
        result = subprocess.run(['powershell.exe', '-NoProfile', '-Command', query],
                                capture_output=True, text=True, timeout=20, check=True)
        paths = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        if len(paths) != 1:
            self.skipTest('No unique Store-signed 1.0.11.0 baseline installed')
        script = Path(__file__).resolve().parents[1] / 'store' / 'simulate_store_upgrade.py'
        result = subprocess.run([sys.executable, str(script), '--baseline-exe', paths[0]],
                                capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=45)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('OK : migration répétée sans doublon', result.stdout)
        self.assertIn('ancienne rencontre Steam lisible par le module d’export', result.stdout)
        self.assertIn('Les anciennes rencontres ne sont pas publiées sans nouvel accord et nouvelle observation.', result.stdout)
        self.assertIn('données protégées par DPAPI et serveur réel non testés', result.stdout)


if __name__ == '__main__':
    unittest.main()
