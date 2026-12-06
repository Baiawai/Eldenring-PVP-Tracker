"""Prepare release notes in a separate Partner Center CSV export.

Only existing, explicitly mapped language cells in the ReleaseNotes row are
changed. This script never contacts Partner Center or changes the source file.
"""
import argparse
import csv
import io
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from store.prepare_listing_csv import CANONICAL_TO_DRAFT, LOCALES, _csv_bytes, _load_drafts
from application.version import APP_VERSION

NOTES = ROOT / 'store' / f'notes-de-version-{APP_VERSION}.md'


def prepare_release_notes(source, destination, *, notes=NOTES):
    """Write a new export while preserving all unrelated cells and columns."""
    source, destination = Path(source), Path(destination)
    if source.resolve() == destination.resolve():
        raise ValueError('The destination must differ from the input export')
    if destination.exists() or destination.is_symlink():
        raise FileExistsError('The destination already exists')
    drafts = _load_drafts(notes, 1500)
    raw = source.read_bytes()
    bom = raw.startswith(b'\xef\xbb\xbf')
    try:
        rows = list(csv.reader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True))
    except (UnicodeError, csv.Error) as exc:
        raise ValueError('Invalid UTF-8 CSV export') from exc
    if not rows or len(rows[0]) < 4:
        raise ValueError('The CSV header is incomplete')
    header = rows[0]
    fixed = [cell.strip().casefold() for cell in header[:4]]
    if fixed[:2] != ['field', 'id'] or fixed[2] not in ('type', 'type (type)') or fixed[3] != 'default':
        raise ValueError('Expected Field, ID, Type, default as the first columns')
    languages = [cell.strip().casefold() for cell in header[4:]]
    if (any(not cell for cell in languages) or len(languages) != len(set(languages)) or
            any(cell in ('field', 'type', 'default') for cell in languages)):
        raise ValueError('The CSV has empty or duplicate language columns')
    if any(len(row) != len(header) for row in rows[1:]):
        raise ValueError('The CSV has incomplete or irregular rows')
    matches = [row for row in rows[1:] if row[0].strip().casefold() == 'releasenotes']
    if len(matches) != 1:
        raise ValueError('The export must contain exactly one ReleaseNotes row')
    target = matches[0]
    identity = target[1].strip()
    if (not identity.isascii() or not identity.isdigit() or
            target[2].strip().casefold() not in ('text', 'texte') or
            any(row is not target and row[1].strip() == identity for row in rows[1:])):
        raise ValueError('The ReleaseNotes row has an invalid or ambiguous ID or Type')

    aliases = {}
    for code, draft in CANONICAL_TO_DRAFT.items():
        for alias in (code.casefold(), draft.casefold()):
            previous = aliases.setdefault(alias, draft.casefold())
            if previous != draft.casefold():
                raise ValueError('Ambiguous language mapping: ' + alias)
    updated = []
    covered = set()
    for index, code in enumerate(languages, start=4):
        if code in aliases:
            draft = aliases[code]
            target[index] = drafts[draft]
            covered.add(draft)
            updated.append(header[index])
    if not updated:
        raise ValueError('The export has no supported existing language column')
    output = _csv_bytes(rows, bom)
    with destination.open('xb') as stream:
        stream.write(output)
    return {'updated_columns': updated,
            'missing_locales': [locale for locale in LOCALES if locale.casefold() not in covered]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', help='Original UTF-8 Partner Center export')
    parser.add_argument('destination', help='New CSV to review; must not exist')
    parser.add_argument('--notes', type=Path, default=NOTES,
                        help='Localized notes file; defaults to the current application version')
    args = parser.parse_args()
    result = prepare_release_notes(args.source, args.destination, notes=args.notes)
    print('Updated existing language columns: ' + ', '.join(result['updated_columns']))
    print('Languages absent from the export: ' + (', '.join(result['missing_locales']) or 'none'))
    print('Descriptions, other rows, default values and unrecognized variants were preserved.')


if __name__ == '__main__':
    main()
