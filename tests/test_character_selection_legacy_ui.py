"""Keep the explicit legacy association visible in the character picker."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
CHROME = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'


class CharacterSelectionLegacyUiTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec('playwright') and CHROME.is_file(),
                         'Playwright and Google Chrome are required')
    def test_explicit_association_is_visible_and_rename_requires_confirmation(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / 'tests/support/check_character_legacy_rename_ui.py')],
            cwd=ROOT, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=90)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
