"""Exercise the release-notes-only export using synthetic Partner Center data."""
import csv
from contextlib import redirect_stdout
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from store import prepare_listing_csv as listing
from store import prepare_release_notes_csv as release_notes
from application.version import APP_VERSION


class PrepareReleaseNotesCSVTests(unittest.TestCase):
    def test_default_notes_match_current_application_version(self):
        self.assertEqual(release_notes.NOTES.name, f'notes-de-version-{APP_VERSION}.md')
        self.assertTrue(release_notes.NOTES.is_file())

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='tracker-release-notes-')
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.source = self.root / 'export.csv'
        self.output = self.root / 'review.csv'
        self.notes = self.root / 'notes.md'
        self.notes.write_text(''.join(f'## Language ({locale})\n\nNotes {locale}\n\n'
                                      for locale in listing.LOCALES), encoding='utf-8')
        self.rows = [
            ['Field', 'ID', 'Type', 'default', 'fr', 'fr-FR', 'en-US', 'id', 'es-MX'],
            ['Description', '11', 'Text', 'default', 'desc FR', 'desc FR2', 'desc EN', 'desc ID', 'desc MX'],
            ['ReleaseNotes', '12', 'Text', 'default notes', 'old FR', 'old FR2', 'old EN', 'old ID', 'old MX'],
            ['Title', '13', 'Text', 'Titre', 'Nom', '', '', '', 'Título'],
            ['DesktopScreenshot1', '14', 'Relative path', 'default.png', 'image.png', '', '', '', ''],
            ['Feature1', '15', 'Text', 'quoted, value', 'first\nsecond', '=formula', '', '', ''],
        ]
        self.write_rows(self.rows, bom=True)

    def write_rows(self, rows, *, bom=False):
        buffer = io.StringIO(newline='')
        csv.writer(buffer, lineterminator='\r\n').writerows(rows)
        self.source.write_bytes((b'\xef\xbb\xbf' if bom else b'') + buffer.getvalue().encode('utf-8'))

    def prepare(self):
        return release_notes.prepare_release_notes(self.source, self.output, notes=self.notes)

    def test_only_existing_mapped_release_note_cells_change(self):
        before = self.source.read_bytes()
        result = self.prepare()
        self.assertEqual(self.source.read_bytes(), before)
        self.assertTrue(self.output.read_bytes().startswith(b'\xef\xbb\xbf'))
        with self.output.open(encoding='utf-8-sig', newline='') as stream:
            actual = list(csv.reader(stream, strict=True))
        self.assertEqual(actual[0], self.rows[0])
        for index in (1, 3, 4, 5):
            self.assertEqual(actual[index], self.rows[index])
        self.assertEqual(actual[2][:4], self.rows[2][:4])
        self.assertEqual(actual[2][4:], ['Notes fr-FR', 'Notes fr-FR', 'Notes en-US',
                                         'Notes id-ID', 'old MX'])
        self.assertEqual(result['updated_columns'], ['fr', 'fr-FR', 'en-US', 'id'])
        self.assertIn('de-DE', result['missing_locales'])
        self.assertNotIn('fr-FR', result['missing_locales'])

    def test_does_not_overwrite_existing_or_source_file(self):
        before = self.source.read_bytes()
        with self.assertRaises(ValueError):
            release_notes.prepare_release_notes(self.source, self.source, notes=self.notes)
        self.output.write_text('keep', encoding='utf-8')
        with self.assertRaises(FileExistsError):
            self.prepare()
        self.assertEqual(self.output.read_text(encoding='utf-8'), 'keep')
        self.assertEqual(self.source.read_bytes(), before)

    def test_cli_notes_option_only_changes_release_notes(self):
        before = self.source.read_bytes()
        with patch('sys.argv', ['prepare_release_notes_csv.py', str(self.source),
                                str(self.output), '--notes', str(self.notes)]), \
                redirect_stdout(io.StringIO()):
            release_notes.main()
        self.assertEqual(self.source.read_bytes(), before)
        with self.output.open(encoding='utf-8-sig', newline='') as stream:
            actual = list(csv.reader(stream, strict=True))
        self.assertEqual(actual[0], self.rows[0])
        for index in (1, 3, 4, 5):
            self.assertEqual(actual[index], self.rows[index])
        self.assertEqual(actual[2][:4], self.rows[2][:4])
        self.assertEqual(actual[2][4:], ['Notes fr-FR', 'Notes fr-FR', 'Notes en-US',
                                         'Notes id-ID', 'old MX'])

    def test_rejects_missing_duplicate_or_ambiguous_release_notes(self):
        for rows in ([self.rows[0], self.rows[1]], self.rows + [self.rows[2]],
                     [self.rows[0], self.rows[1], self.rows[2], ['Title', '12', 'Text'] + [''] * 6]):
            with self.subTest(rows=len(rows)):
                self.write_rows(rows)
                with self.assertRaises(ValueError):
                    self.prepare()
                self.assertFalse(self.output.exists())

    def test_rejects_invalid_columns_and_no_supported_language(self):
        for header in (['Field', 'ID', 'Type', 'default', 'fr', 'FR'],
                       ['Field', 'ID', 'Type', 'default', 'es-MX']):
            rows = [header, ['ReleaseNotes', '12', 'Text', 'unchanged'] + ['old'] * (len(header) - 4)]
            with self.subTest(header=header):
                self.write_rows(rows)
                with self.assertRaises(ValueError):
                    self.prepare()
                self.assertFalse(self.output.exists())

    def test_rejects_incomplete_or_oversized_notes(self):
        for contents in ('## French (fr-FR)\n\nOnly one language\n',
                         ''.join(f'## Language ({locale})\n\n' + ('x' * 1501 if locale == 'fr-FR' else 'ok') + '\n\n'
                                 for locale in listing.LOCALES)):
            with self.subTest(size=len(contents)):
                self.notes.write_text(contents, encoding='utf-8')
                with self.assertRaises(ValueError):
                    self.prepare()
                self.assertFalse(self.output.exists())


if __name__ == '__main__':
    unittest.main()
