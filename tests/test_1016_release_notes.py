"""Validate the localized release notes prepared for version 1.0.16.0."""
import re
import unittest
from pathlib import Path

from store.prepare_listing_csv import LOCALES, _load_drafts


ROOT = Path(__file__).resolve().parents[1]


class Release1016NotesTests(unittest.TestCase):
    def test_store_and_github_cover_the_same_thirty_languages(self):
        notes = _load_drafts(ROOT / 'store/notes-de-version-1.0.16.0.md', 1500)
        self.assertEqual(set(notes), {locale.casefold() for locale in LOCALES})
        for locale, body in notes.items():
            with self.subTest(locale=locale):
                lines = body.splitlines()
                self.assertEqual(len(lines), 4)
                self.assertTrue(all(line.startswith('- ') for line in lines))

        github = (ROOT / 'release/github-notes-1.0.16.0.md').read_text(encoding='utf-8')
        self.assertTrue(github.startswith('# Elden PVP Tracker 1.0.16.0\n\n' + notes['fr-fr'] + '\n'))
        sections = re.findall(r'<!-- release-notes-lang:([^ ]+) -->\n(.*?)\n<!-- /release-notes-lang:\1 -->',
                              github, flags=re.DOTALL)
        self.assertEqual(len(sections), 29)
        code_to_locale = {locale.split('-')[0].casefold(): locale.casefold() for locale in LOCALES
                          if locale.split('-')[0].casefold() not in ('es', 'pt', 'zh')}
        code_to_locale.update({'es-es': 'es-es', 'es-mx': 'es-419', 'pt-br': 'pt-br',
                               'pt-pt': 'pt-pt', 'zh-cn': 'zh-cn', 'zh-tw': 'zh-tw'})
        self.assertEqual(len({code for code, _ in sections}), 29)
        self.assertEqual({code_to_locale[code] for code, _ in sections}, set(notes) - {'fr-fr'})
        for code, body in sections:
            with self.subTest(code=code):
                self.assertEqual(body, notes[code_to_locale[code]])


if __name__ == '__main__':
    unittest.main()
