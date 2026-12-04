"""Validate release sources without exposing private paths or values."""
import argparse
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def publication_errors(files):
    errors = []
    forbidden = re.compile(rb'/api/v[0-9]+/', re.I)
    for name, content in files:
        if (Path(name).name.startswith('_private_') or
                Path(name).suffix.lower() in ('.db', '.sqlite', '.sqlite3', '.sl2', '.pfx', '.pem', '.key') or
                Path(name).name == 'leaderboard-config.json' or Path(name).name.startswith('.env')):
            errors.append(name + ': private file')
        if forbidden.search(content):
            errors.append(name + ': server route literal')
        if re.search(rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|gh[pousr]_[A-Za-z0-9]{30,}', content):
            errors.append(name + ': possible secret')
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--require-contract', action='store_true')
    args = parser.parse_args()
    if args.require_contract:
        from application.service_contract import validate_store_contract, _load_contract
        validate_store_contract(*_load_contract())
        print('Private service contract is present and valid.')
        return
    # Read the index, not the working tree: a private staged file cannot hide
    # behind an ignore rule or a subsequent local edit.
    names = subprocess.check_output(['git', 'ls-files', '-z'], cwd=ROOT).decode().split('\0')
    names = [name for name in names if name]
    batch = subprocess.check_output(['git', 'cat-file', '--batch'], cwd=ROOT,
                                    input=''.join(':' + name + '\n' for name in names).encode())
    files = []
    offset = 0
    for name in names:
        end = batch.index(b'\n', offset)
        header = batch[offset:end].split()
        if len(header) != 3 or header[1] != b'blob':
            raise SystemExit('Unable to inspect index entry: ' + name)
        size = int(header[2])
        files.append((name, batch[end + 1:end + 1 + size]))
        offset = end + 2 + size
    errors = publication_errors(files)
    if errors:
        raise SystemExit('\n'.join(errors))
    print('Public index checked: no server route literal or recognized private file/secret pattern.')


if __name__ == '__main__':
    main()
