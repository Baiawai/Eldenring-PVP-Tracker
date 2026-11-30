"""Validate the generated startup extension with Microsoft's package builder."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

from application.version import APP_VERSION

ROOT = Path(__file__).resolve().parents[1]
SDK = ROOT / 'build/windows-sdk-buildtools/bin/10.0.26100.0/x64/makeappx.exe'


class LauncherManifestTests(unittest.TestCase):
    def test_generated_manifest_declares_separate_opt_in_executable(self):
        with tempfile.TemporaryDirectory(prefix='tracker-startup-manifest-') as directory:
            package = Path(directory) / 'package'
            result = subprocess.run([sys.executable, str(ROOT / 'store/create_manifest.py'),
                '--package-dir', str(package), '--identity', 'Example.EldenTrackerLauncherTests',
                '--publisher', 'CN=Fixture', '--publisher-display', 'Fixture', '--version', APP_VERSION,
                '--icon', str(ROOT / 'static/tracker-eye-ornament.ico')], capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            root = ET.parse(package / 'AppxManifest.xml').getroot()
            uap11 = 'http://schemas.microsoft.com/appx/manifest/uap/windows10/11'
            border = root.find('.//{' + uap11 + '}Capability[@Name="graphicsCaptureWithoutBorder"]')
            self.assertIsNotNone(border)
            ns = {'d': 'http://schemas.microsoft.com/appx/manifest/desktop/windows10'}
            extension = root.find('.//d:Extension', ns)
            self.assertEqual(extension.get('Executable'), 'EldenRingTrackerLauncher.exe')
            self.assertEqual(extension.find('d:StartupTask', ns).attrib['Enabled'], 'false')
            if os.name == 'nt' and SDK.is_file():
                # Valid PE placeholders only. This schema fixture is never installed.
                for name in ('EldenRingTracker.exe', 'EldenRingTrackerLauncher.exe'):
                    shutil.copyfile(sys.executable, package / name)
                pack = subprocess.run([str(SDK), 'pack', '/d', str(package), '/p',
                    str(Path(directory) / 'fixture.msix'), '/o'], capture_output=True,
                    text=True, errors='replace', timeout=30)
                self.assertEqual(pack.returncode, 0, pack.stdout + pack.stderr)


if __name__ == '__main__':
    unittest.main()
