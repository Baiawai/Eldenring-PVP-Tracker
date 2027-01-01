"""Check the shared Store summary and the full GitHub notes in every language."""
import re
import unittest
from pathlib import Path

from store.prepare_listing_csv import LOCALES, _load_drafts


ROOT = Path(__file__).resolve().parents[1]


class Release1021NotesTests(unittest.TestCase):
    version = '1.0.21.0'
    items = 3
    github_items = 3
    shared_prefix = 3

    def test_store_and_github_cover_the_same_thirty_languages(self):
        notes = _load_drafts(ROOT / f'store/notes-de-version-{self.version}.md', 1500)
        self.assertEqual(set(notes), {locale.casefold() for locale in LOCALES})
        for locale, body in notes.items():
            with self.subTest(locale=locale):
                lines = body.splitlines()
                self.assertEqual(len(lines), self.items)
                self.assertTrue(all(line.startswith('- ') for line in lines))

        github = (ROOT / f'release/github-notes-{self.version}.md').read_text(encoding='utf-8')
        title, french = github.split('<!-- release-notes-i18n:start -->', 1)[0].strip().split('\n\n', 1)
        self.assertEqual(title, f'# Elden PVP Tracker {self.version}')
        self.assertEqual(github.count('<!-- release-notes-i18n:start -->'), 1)
        self.assertEqual(github.count('<!-- release-notes-i18n:end -->'), 1)
        sections = re.findall(r'<!-- release-notes-lang:([^ ]+) -->\n(.*?)\n<!-- /release-notes-lang:\1 -->',
                              github, flags=re.DOTALL)
        self.assertEqual(len(sections), 29)
        self.assertEqual(len({code for code, _ in sections}), 29)
        code_to_locale = {locale.split('-')[0].casefold(): locale.casefold() for locale in LOCALES
                          if locale.split('-')[0].casefold() not in ('es', 'pt', 'zh')}
        code_to_locale.update({'es-es': 'es-es', 'es-mx': 'es-419', 'pt-br': 'pt-br',
                               'pt-pt': 'pt-pt', 'zh-cn': 'zh-cn', 'zh-tw': 'zh-tw'})
        self.assertEqual({code_to_locale[code] for code, _ in sections}, set(notes) - {'fr-fr'})
        code_to_locale['fr'] = 'fr-fr'
        for code, body in [('fr', french), *sections]:
            with self.subTest(code=code):
                lines = body.splitlines()
                self.assertEqual(len(lines), self.github_items)
                self.assertEqual(len(set(lines)), len(lines))
                self.assertTrue(all(line.startswith('- ') and line[2:].strip() for line in lines))
                summary = notes[code_to_locale[code]].splitlines()
                self.assertEqual(lines[:self.shared_prefix], summary[:self.shared_prefix])
                self.assertEqual(lines[-1], summary[-1])
                if self.version == '1.0.23.0':
                    self.assertEqual(summary, [lines[i] for i in (0, 1, 2, 3, 4, 12, 24, 25, 28)])
                    self.assertIn('Steam', lines[3])
                if self.version == '1.0.22.0':
                    # The Store condenses the profile, leaderboard and interface details.
                    self.assertIn('5', lines[0])
                    self.assertIn('10', lines[0])
                    self.assertIn('Steam', lines[1])
                    self.assertIn('30', lines[-1])


class Release1022NotesTests(Release1021NotesTests):
    version = '1.0.22.0'
    items = 11
    github_items = 15
    shared_prefix = 7


class Release1023NotesTests(Release1021NotesTests):
    version = '1.0.23.0'
    items = 9
    github_items = 29
    shared_prefix = 5


if __name__ == '__main__':
    unittest.main()
