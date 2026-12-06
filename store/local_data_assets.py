"""Select locale and GeoIP data needed by the packaged tracker."""
from pathlib import Path


# These files generate or install project data; the resulting runtime catalogs
# and all provenance, license and OCR files remain in the Store package.
EXCLUDED_LOCAL_DATA = frozenset((
    'locales/faq.json',
    'locales/weapon_names.source-sha256.json',
    'geoip/requirements.txt',
))


def store_local_data_entries(root):
    """Return PyInstaller source/destination pairs without touching sources."""
    application = Path(root) / 'application'
    excluded = {name.casefold() for name in EXCLUDED_LOCAL_DATA}
    entries = []
    for group in ('locales', 'geoip'):
        for path in sorted((application / group).iterdir()):
            if path.is_file() and (group + '/' + path.name).casefold() in excluded:
                continue
            if path.is_file():
                entries.append((str(path), 'application/' + group))
            elif path.is_dir():
                entries.append((str(path), 'application/' + group + '/' + path.name))
    return entries
