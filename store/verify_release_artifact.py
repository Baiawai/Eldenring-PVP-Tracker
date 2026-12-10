"""Check a built Store candidate without installing it or accessing user data."""
import argparse
import hashlib
import json
import marshal
from html.parser import HTMLParser
from pathlib import Path
import sys
import tempfile
from types import CodeType
from urllib.parse import unquote
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from application.version import APP_VERSION
from store.check_ping_flight_helpers import check as check_ping_flight_helpers
from store.static_assets import EXCLUDED_STATIC_ASSETS
from store.local_data_assets import EXCLUDED_LOCAL_DATA

NS = {'m': 'http://schemas.microsoft.com/appx/manifest/foundation/windows10',
      'desktop': 'http://schemas.microsoft.com/appx/manifest/desktop/windows10'}
REQUIRED = (
    'EldenRingTracker.exe', 'EldenRingTrackerLauncher.exe', 'AppxManifest.xml', 'tesseract/tesseract.exe',
    'tesseract/doc/LICENSE', '_internal/application/store-build.marker',
    '_internal/application/locales/ui_packs.json', '_internal/application/locales/network_messages.json',
    '_internal/application/locales/weapon_names.json',
    '_internal/application/steam_peers/TrackerSteamPeersV9.exe',
    '_internal/application/steam_peers/TrackerPingNative.exe',
    '_internal/application/steam_peers/LICENSE-SteamP2PInfo.txt',
    '_internal/application/steam_peers/LICENSE-Steamworks.NET.txt',
    '_internal/application/steam_peers/LICENSE-TraceEvent.txt',
    '_internal/application/steam_peers/steam_api64.dll',
    '_internal/application/steam_peers/Steamworks.NET.dll',
    '_internal/application/steam_peers/Microsoft.Diagnostics.FastSerialization.dll',
    '_internal/application/steam_peers/Microsoft.Diagnostics.Tracing.TraceEvent.dll',
    '_internal/application/steam_peers/OSExtensions.dll',
    '_internal/application/steam_peers/System.Runtime.CompilerServices.Unsafe.dll',
    '_internal/application/steam_peers/amd64/KernelTraceControl.dll',
    '_internal/application/steam_peers/amd64/msdia140.dll',
    '_internal/application/steam_peers/amd64/msvcp140.dll',
    '_internal/application/steam_peers/amd64/vcruntime140_1.dll',
    '_internal/application/steam_peers/amd64/vcruntime140.dll',
    '_internal/static/ui-packs.js', '_internal/static/overlay-settings.js',
    '_internal/static/overlay-country-flags.png', '_internal/templates/index.html',
)
PRIVATE_SUFFIXES = ('.db', '.sqlite', '.sqlite3', '.log', '.pfx', '.p12', '.key')
TESSERACT_TRAINING_DLLS = frozenset((
    'libcommon_training.dll', 'libpango_training.dll', 'libunicharset_training.dll',
))
RUNTIME_IMAGE_NAMES = {
    'steam.jpg', 'template_notif.jpg', 'start_.jpg', 'finish_.jpg', 'user.jpg', 'user_panel.jpg',
}
DEVELOPMENT_ONLY_FILES = frozenset((
    'leaderboard-config.json', 'local-test-isolated.marker',
    'local-test-steam-min-id.txt', 'local-test-steam-history-opt-in.json',
))
DEVELOPMENT_ENDPOINTS = (
    '127.0.0.1:8000', 'localhost:8000', 'elden-tracker-test.localhost',
    'ELDEN_TRACKER_LOCAL_TEST', 'ELDEN_TRACKER_GAME_SAVE_SOURCE',
    'leaderboard-config.json', 'local-test-isolated.marker', 'local-test-steam-history-opt-in.json',
    'local-test-steam-min-id.txt',
)
DEVELOPMENT_MODULES = frozenset((
    'application.local_test', 'application.steam_observation_sync',
    'application.tools', 'application.store_smoke',
))
STORE_OBSERVATION_MODULES = frozenset((
    'application.store_observation_policy', 'application.steam_observation_export',
    'application.steam_observation_consent', 'application.steam_observation_game_names',
    'application.steam_observation_store_scope',
))
STORE_RUNTIME_MODULES = frozenset(('application.diagnostic_hooks', 'application.support_diagnostics', 'application.native_ping_protocol',
                                   'application.native_ping_transport', 'application.native_ping_journal',
                                   'win32timezone'))
# Two Spanish game locales share one OCR model.
GAME_OCR_MODELS = ('ara', 'chi_sim', 'chi_tra', 'deu', 'eng', 'fra', 'ita',
                   'jpn', 'kor', 'pol', 'por', 'rus', 'spa', 'tha')


def _check_development_references(value):
    """Inspect constant values without executing packaged code."""
    if isinstance(value, CodeType):
        for constant in value.co_consts:
            _check_development_references(constant)
    elif isinstance(value, (tuple, frozenset)):
        for item in value:
            _check_development_references(item)
    elif isinstance(value, (str, bytes)):
        text = value.decode('utf-8', errors='ignore') if isinstance(value, bytes) else value
        if any(item.lower() in text.lower() for item in DEVELOPMENT_ENDPOINTS):
            raise ValueError('Development endpoint or configuration reference in Store package')


def _check_packaged_modules(names, *, ping_diagnostic_flight=False):
    private_ping = 'application.ping_flight_diagnostics'
    if (private_ping in names) != bool(ping_diagnostic_flight):
        raise ValueError('Private ping diagnostic module does not match Store package mode')
    if any(name == denied or name.startswith(denied + '.')
           for denied in DEVELOPMENT_MODULES for name in names):
        raise ValueError('Development module in Store package')
    if not ({'application.store_policy'} | STORE_OBSERVATION_MODULES).issubset(names):
        raise ValueError('Missing Store-only policies')
    if not STORE_RUNTIME_MODULES.issubset(names):
        raise ValueError('Missing Store runtime modules')


def _check_template_scripts(template, names):
    """The prepared template must not reference an absent diagnostic script."""
    class ScriptReferences(HTMLParser):
        diagnostic = False

        def handle_starttag(self, tag, attrs):
            if tag == 'script':
                self.diagnostic |= any(key == 'src' and value and 'browser-diagnostics.js' in value
                                       for key, value in attrs)

    parser = ScriptReferences()
    parser.feed(template.decode('utf-8'))
    if parser.diagnostic and '_internal/static/browser-diagnostics.js' not in names:
        raise ValueError('Missing browser diagnostic script referenced by the template')


def verify_store_executable(path, *, ping_diagnostic_flight=False):
    """Read the PyInstaller archives; never run the executable being checked."""
    try:
        from PyInstaller.archive.readers import CArchiveReader
        archive = CArchiveReader(str(path))
        entry = marshal.loads(archive.extract('ELDENRING_Tracker'))
        if not isinstance(entry, CodeType):
            raise ValueError('Invalid Store entry point')
        _check_development_references(entry)
        pyz = archive.open_embedded_archive('PYZ.pyz')
        names = set(pyz.toc)
        _check_packaged_modules(names, ping_diagnostic_flight=ping_diagnostic_flight)
        for name in names:
            if name.startswith('application.'):
                module = pyz.extract(name)
                if not isinstance(module, CodeType):
                    raise ValueError('Invalid Store application module')
                _check_development_references(module)
    except ValueError:
        raise
    except Exception as error:
        raise ValueError('Unable to inspect the Store executable') from error


def verify(path, expected_identity=None, expected_publisher=None, *, ping_diagnostic_flight=False):
    with zipfile.ZipFile(path) as package:
        names = set(package.namelist())
        marker = '_internal/application/ping-flight-diagnostic.marker'
        if not ping_diagnostic_flight and '_internal/application/ping_flight_diagnostics.py' in names:
            raise ValueError('Private ping diagnostic module in public package')
        if (marker in names) != bool(ping_diagnostic_flight):
            raise ValueError('Ping diagnostic flight marker does not match the requested verification mode')
        missing = sorted(set(REQUIRED) - names)
        if missing:
            raise ValueError('Missing required package files: ' + ', '.join(missing))
        _check_template_scripts(package.read('_internal/templates/index.html'), names)
        excluded_static = {'_internal/static/' + name.casefold() for name in EXCLUDED_STATIC_ASSETS}
        if any(name.casefold() in excluded_static for name in names):
            raise ValueError('Unused development static asset in Store package')
        excluded_local_data = {'_internal/application/' + name.casefold() for name in EXCLUDED_LOCAL_DATA}
        if any(name.casefold() in excluded_local_data for name in names):
            raise ValueError('Development-only locale or GeoIP data in Store package')
        for name in names:
            entry_path = unquote(name).replace('\\', '/').casefold()
            if entry_path.startswith('tesseract/') and entry_path.rsplit('/', 1)[-1] in TESSERACT_TRAINING_DLLS:
                raise ValueError('Tesseract training library in Store package: ' + name)
        private = []
        for name in names:
            lower = name.lower()
            filename = lower.rsplit('/', 1)[-1]
            steam_development_file = (lower.startswith('_internal/application/steam_peers/') and
                                      (lower.endswith(('.c', '.h', '.cs', '.ps1', '.pdb', '.obj')) or
                                       (filename.endswith('.exe') and filename not in
                                        ('trackersteampeersv9.exe', 'trackerpingnative.exe'))))
            if (filename in DEVELOPMENT_ONLY_FILES or '/application/tools/' in lower or
                    steam_development_file or
                    lower.endswith(PRIVATE_SUFFIXES) or '/runtime_images/' in lower or
                    (lower.startswith('_internal/application/') and
                     (filename in RUNTIME_IMAGE_NAMES or filename.startswith(('simple_', 'simple_notif_')) and filename.endswith('.jpg')))):
                private.append(name)
        if private:
            raise ValueError('Unexpected local-data files in package: ' + ', '.join(sorted(private)))
        if package.testzip() is not None:
            raise ValueError('Package contains a corrupted ZIP entry')
        # Python code is compressed inside the executable, so scanning the ZIP
        # filenames or its raw executable bytes alone cannot verify the policy.
        with tempfile.TemporaryDirectory(prefix='tracker-store-inspect-') as directory:
            executable = Path(directory) / 'tracker.exe'
            with package.open('EldenRingTracker.exe') as source, executable.open('wb') as target:
                while chunk := source.read(1024 * 1024):
                    target.write(chunk)
            verify_store_executable(executable, ping_diagnostic_flight=ping_diagnostic_flight)
        for name in names:
            lower = name.lower()
            if lower.startswith(('_internal/static/', '_internal/templates/', '_internal/application/locales/')) and lower.endswith(('.json', '.js', '.html', '.css', '.txt')):
                _check_development_references(package.read(name))
        root = ET.fromstring(package.read('AppxManifest.xml'))
        startup = root.find('.//desktop:Extension[@Category="windows.startupTask"]', NS)
        task = startup.find('desktop:StartupTask', NS) if startup is not None else None
        if (startup is None or startup.get('Executable') != 'EldenRingTrackerLauncher.exe' or
                startup.get('EntryPoint') != 'Windows.FullTrustApplication' or task is None or
                task.get('TaskId') != 'EldenRingTrackerGameLauncher' or task.get('Enabled') != 'false'):
            raise ValueError('Missing or invalid opt-in game launcher StartupTask')
        identity = root.find('m:Identity', NS)
        if identity is None or identity.get('Version') != APP_VERSION:
            raise ValueError('Manifest version does not match application/version.py')
        if expected_identity and identity.get('Name') != expected_identity:
            raise ValueError('Manifest package identity does not match the expected identity')
        if expected_publisher and identity.get('Publisher') != expected_publisher:
            raise ValueError('Manifest publisher does not match the expected publisher')
        packed = json.loads(package.read('_internal/application/locales/ui_packs.json'))
        source = json.loads((ROOT / 'application/locales/ui_packs.json').read_text(encoding='utf-8'))
        js = package.read('_internal/static/ui-packs.js').decode('utf-8').strip()
        prefix = 'window.ELDEN_UI_PACKS = '
        if packed != source or not js.startswith(prefix) or not js.endswith(';') or json.loads(js[len(prefix):-1]) != source:
            raise ValueError('Package language catalogs are missing, stale or out of sync')
        expected_languages = {'fr', *(pack['html_lang'] for pack in source.values())}
        declared = {element.get('Language') for element in root.findall('m:Resources/m:Resource', NS)}
        if declared != expected_languages:
            raise ValueError('Manifest language resources do not match the interface languages')
        catalog = '_internal/application/locales/network_messages.json'
        source_catalog = ROOT / 'application/locales/network_messages.json'
        if json.loads(package.read(catalog)) != json.loads(source_catalog.read_text(encoding='utf-8')):
            raise ValueError('Package game-message catalog differs from the checked source')
        weapon_catalog = '_internal/application/locales/weapon_names.json'
        if package.read(weapon_catalog) != (ROOT / 'application/locales/weapon_names.json').read_bytes():
            raise ValueError('Package weapon-name catalog differs from the checked source')
        for model in GAME_OCR_MODELS:
            relative = 'application/locales/tessdata/' + model + '.traineddata'
            name = '_internal/' + relative
            if name not in names or hashlib.sha256(package.read(name)).digest() != hashlib.sha256((ROOT / relative).read_bytes()).digest():
                raise ValueError('Package OCR model is missing or differs from source: ' + model)
        helper = '_internal/application/steam_peers/TrackerSteamPeersV9.exe'
        if package.read(helper) != (ROOT / 'application/steam_peers/TrackerSteamPeersV9.exe').read_bytes():
            raise ValueError('Package Steam helper differs from the checked source artifact')
        native_helper = '_internal/application/steam_peers/TrackerPingNative.exe'
        if package.read(native_helper) != (ROOT / 'application/steam_peers/TrackerPingNative.exe').read_bytes():
            raise ValueError('Package native ping helper differs from the checked source artifact')
        check_ping_flight_helpers(package.read(helper), package.read(native_helper), ping_diagnostic_flight)
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return {'version': APP_VERSION, 'languages': len(expected_languages),
            'identity': identity.get('Name'), 'publisher': identity.get('Publisher'),
            'sha256': digest.hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path)
    parser.add_argument('--identity')
    parser.add_argument('--publisher')
    parser.add_argument('--ping-diagnostic-flight', action='store_true')
    args = parser.parse_args()
    try:
        result = verify(args.package, args.identity, args.publisher, ping_diagnostic_flight=args.ping_diagnostic_flight)
    except (OSError, ValueError, ET.ParseError, zipfile.BadZipFile) as exc:
        parser.exit(1, 'Release verification failed: ' + str(exc) + '\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
