"""Generate an offline catalog from the pinned, already-downloaded XML files.

Usage:
    python -m application.tools.generate_weapon_catalog <source-dir> <new-output.json>

The source is either the root of the pinned upstream checkout (which contains
``Xml_msg``) or the extracted ``Xml_msg`` directory itself. Inputs are only
the 45 weapon-name XML files whose SHA-256 hashes are recorded with the project.
The tool does not access the network, game installation or player data, and
will never overwrite an existing output file.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import xml.etree.ElementTree as ET


REVISION = '4c9b6171e1820af9d3a75a740fd8a9ebe1e806ff'
ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / 'application' / 'locales' / 'weapon_names.source-sha256.json'
LANGUAGES = {
    'fra':'fraFR', 'eng':'engUS', 'deu':'deuDE', 'ita':'itaIT', 'spaes':'spaES',
    'spaar':'spaAR', 'por':'porBR', 'pol':'polPL', 'rus':'rusRU', 'jap':'jpnJP',
    'kor':'korKR', 'chi':'zhoCN', 'zht':'zhoTW', 'tha':'thaTH', 'ara':'araAE',
}
FILES = ('WeaponName', 'WeaponName_dlc01', 'WeaponName_dlc02')


def _valid_entry(ident, value):
    text = value.casefold()
    return ident != '1000' and '[error]' not in text and '%null%' not in text and 'dummy' not in text


def build(source_dir):
    """Build the exact pinned catalog in memory without writing player data."""
    source = Path(source_dir)
    if (source / 'Xml_msg').is_dir():
        source = source / 'Xml_msg'
    hashes = json.loads(MANIFEST.read_text(encoding='utf-8'))
    catalog = {language:{} for language in LANGUAGES}
    expected = set()
    for language, folder in sorted(LANGUAGES.items()):
        for name in FILES:
            relative = f'{folder.lower()}/item_dlc02-msgbnd-dcx/GR/data/INTERROOT_win64/msg/{folder}/{name}.fmg.xml'
            expected.add(relative)
            path = source / relative
            if path.stat().st_size > 5_000_000:
                raise ValueError('Source XML exceeds the size limit: ' + relative)
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != hashes.get(relative):
                raise ValueError('Source XML does not match pinned revision: ' + relative)
            root = ET.fromstring(raw)
            for node in root.findall('./entries/text'):
                value = (node.text or '').strip()
                if not value or value in ('%null%', '[ERROR]') or not node.get('id', '').isdigit():
                    continue
                ident = int(node.get('id'))
                if 0 <= ident < 100_000_000 and len(value) <= 250:
                    catalog[language][str(ident)] = value
    if set(hashes) != expected:
        raise ValueError('The source manifest does not match the expected XML files')
    allowed = {ident for ident, name in catalog['eng'].items() if _valid_entry(ident, name)}
    for language, names in catalog.items():
        catalog[language] = {ident:name for ident, name in names.items()
                             if ident in allowed and _valid_entry(ident, name)}
    return {'revision':REVISION, 'languages':catalog}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_dir', help='pinned upstream checkout or Xml_msg directory')
    parser.add_argument('output', help='new JSON path; existing files are never overwritten')
    args = parser.parse_args()
    output = Path(args.output)
    if output.suffix.lower() != '.json':
        parser.error('output must be a new .json file')
    result = build(args.source_dir)
    with output.open('x', encoding='utf-8', newline='') as stream:
        json.dump(result, stream, ensure_ascii=False, separators=(',', ':'))


if __name__ == '__main__':
    main()
