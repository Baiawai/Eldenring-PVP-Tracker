"""Exercise Store candidate verification using only synthetic ZIP archives."""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import xml.etree.ElementTree as ET
import zipfile

from store import verify_release_artifact as verifier


class ReleaseArtifactTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='tracker-artifact-test-')
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.package = self.root / 'synthetic.msix'
        self.version = '1.2.3.0'
        self.identity = 'Example.Tracker'
        self.publisher = 'CN=Example Publisher'
        self.catalog = {
            'eng': {'html_lang': 'en', 'modern': {'mode': 'Mode'}},
            'deu': {'html_lang': 'de', 'modern': {'mode': 'Modus'}},
        }
        self.locales = self.root / 'application' / 'locales'
        self.locales.mkdir(parents=True)
        (self.locales / 'ui_packs.json').write_text(
            json.dumps(self.catalog), encoding='utf-8')
        self.game_catalog = {'frafr': {'2610304': 'Test'}, 'engus': {'2610304': 'Test'}}
        (self.locales / 'network_messages.json').write_text(
            json.dumps(self.game_catalog), encoding='utf-8')
        self.weapon_catalog = {'revision': 'synthetic', 'languages': {'eng': {'1000000': 'Example weapon'}}}
        (self.locales / 'weapon_names.json').write_text(json.dumps(self.weapon_catalog), encoding='utf-8')
        self.models = self.locales / 'tessdata'
        self.models.mkdir()
        for model in verifier.GAME_OCR_MODELS:
            (self.models / (model + '.traineddata')).write_bytes(('synthetic ' + model).encode('ascii'))
        self.helper = self.root / 'application' / 'steam_peers' / 'TrackerSteamPeersV9.exe'
        self.helper.parent.mkdir(parents=True)
        self.helper.write_bytes(b'synthetic Steam helper binary')
        self.native_helper = self.helper.parent / 'TrackerPingNative.exe'
        self.native_helper.write_bytes(b'synthetic native ping binary')
        root = patch.object(verifier, 'ROOT', self.root)
        version = patch.object(verifier, 'APP_VERSION', self.version)
        root.start()
        version.start()
        self.addCleanup(root.stop)
        self.addCleanup(version.stop)
        executable = patch.object(verifier, 'verify_store_executable')
        self.inspect_executable = executable.start()
        self.addCleanup(executable.stop)
        self.files = {name: b'synthetic fixture' for name in verifier.REQUIRED}
        self.files['AppxManifest.xml'] = self.manifest()
        catalog = json.dumps(self.catalog, ensure_ascii=False).encode('utf-8')
        self.files['_internal/application/locales/ui_packs.json'] = catalog
        self.files['_internal/application/locales/network_messages.json'] = json.dumps(self.game_catalog).encode('utf-8')
        self.files['_internal/application/locales/weapon_names.json'] = (self.locales / 'weapon_names.json').read_bytes()
        self.files['_internal/static/ui-packs.js'] = b'window.ELDEN_UI_PACKS = ' + catalog + b';\n'
        self.files['_internal/application/steam_peers/TrackerSteamPeersV9.exe'] = self.helper.read_bytes()
        self.files['_internal/application/steam_peers/TrackerPingNative.exe'] = self.native_helper.read_bytes()
        for model in verifier.GAME_OCR_MODELS:
            self.files['_internal/application/locales/tessdata/' + model + '.traineddata'] = (
                self.models / (model + '.traineddata')).read_bytes()

    def manifest(self, *, version=None, name=None, publisher=None, languages=('fr', 'en', 'de')):
        namespace = verifier.NS['m']
        root = ET.Element('{' + namespace + '}Package')
        ET.SubElement(root, '{' + namespace + '}Identity', {
            'Name': name if name is not None else self.identity,
            'Publisher': publisher if publisher is not None else self.publisher,
            'Version': version if version is not None else self.version,
        })
        resources = ET.SubElement(root, '{' + namespace + '}Resources')
        for language in languages:
            ET.SubElement(resources, '{' + namespace + '}Resource', {'Language': language})
        applications = ET.SubElement(root, '{' + namespace + '}Applications')
        app = ET.SubElement(applications, '{' + namespace + '}Application', {'Id': 'Tracker'})
        extensions = ET.SubElement(app, '{' + namespace + '}Extensions')
        desktop = verifier.NS['desktop']
        extension = ET.SubElement(extensions, '{' + desktop + '}Extension', {
            'Category': 'windows.startupTask', 'Executable': 'EldenRingTrackerLauncher.exe',
            'EntryPoint': 'Windows.FullTrustApplication'})
        ET.SubElement(extension, '{' + desktop + '}StartupTask', {
            'TaskId': 'EldenRingTrackerGameLauncher', 'Enabled': 'false'})
        return ET.tostring(root, encoding='utf-8', xml_declaration=True)

    def test_rejects_startup_task_enabled_by_default_or_missing(self):
        for manifest in (self.manifest().replace(b'Enabled="false"', b'Enabled="true"'),
                         self.manifest().replace(b'windows.startupTask', b'windows.other')):
            self.write_package({'AppxManifest.xml': manifest})
            with self.assertRaisesRegex(ValueError, 'StartupTask'):
                verifier.verify(self.package, self.identity, self.publisher)

    def write_package(self, updates=None, remove=()):
        files = dict(self.files)
        files.update(updates or {})
        for name in remove:
            files.pop(name, None)
        with zipfile.ZipFile(self.package, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for name, content in files.items():
                archive.writestr(name, content)

    def test_valid_candidate_reports_version_identity_languages_and_digest(self):
        self.write_package()
        result = verifier.verify(self.package, self.identity, self.publisher)
        self.assertEqual(result, {
            'version': self.version, 'identity': self.identity, 'publisher': self.publisher,
            'languages': 3, 'sha256': hashlib.sha256(self.package.read_bytes()).hexdigest(),
        })

    def test_ping_diagnostic_flight_requires_explicit_mode_and_matching_helpers(self):
        from store.check_ping_flight_helpers import STEAM_MARKER, NATIVE_MARKER
        self.helper.write_bytes(b'flight-steam' + STEAM_MARKER)
        self.native_helper.write_bytes(b'flight-native' + NATIVE_MARKER)
        updates = {'_internal/application/ping-flight-diagnostic.marker': b'private flight only\n',
                   '_internal/application/steam_peers/TrackerSteamPeersV9.exe': self.helper.read_bytes(),
                   '_internal/application/steam_peers/TrackerPingNative.exe': self.native_helper.read_bytes()}
        self.write_package(updates)
        with self.assertRaisesRegex(ValueError, 'diagnostic flight marker'):
            verifier.verify(self.package)
        result = verifier.verify(self.package, self.identity, self.publisher, ping_diagnostic_flight=True)
        self.assertEqual(result['version'], self.version)
        self.native_helper.write_bytes(b'non-instrumented-native')
        updates['_internal/application/steam_peers/TrackerPingNative.exe'] = self.native_helper.read_bytes()
        self.write_package(updates)
        with self.assertRaisesRegex(ValueError, 'build modes'):
            verifier.verify(self.package, ping_diagnostic_flight=True)

    def test_rejects_only_explicit_tesseract_training_dlls(self):
        for path in ('tesseract/libcommon_training.dll',
                     'Tesseract/LIBPANGO_TRAINING.DLL',
                     'tesseract/nested/libunicharset%5Ftraining.dll'):
            with self.subTest(path=path):
                self.write_package({path: b'synthetic training library'})
                with self.assertRaisesRegex(ValueError, 'Tesseract training library'):
                    verifier.verify(self.package)
        # Other libraries and the license tree remain permitted.
        self.write_package({'tesseract/libicutest78.dll': b'synthetic ICU library',
                            'tesseract/libcommon_training_extra.dll': b'synthetic other library',
                            'tesseract/licenses/pcre2/LICENCE.md': b'synthetic license'})
        verifier.verify(self.package)

    @unittest.skipUnless(os.name == 'nt', 'the Store build script requires Windows PowerShell')
    def test_build_copies_runtime_dlls_but_excludes_training_dlls(self):
        powershell = shutil.which('powershell.exe')
        if not powershell:
            self.skipTest('Windows PowerShell is unavailable')
        source = self.root / 'tesseract-source'
        destination = self.root / 'tesseract-destination'
        source.mkdir()
        destination.mkdir()
        names = ('LIBCOMMON_TRAINING.DLL', 'libpango_training.dll', 'libunicharset_training.dll',
                 'libtesseract-5.5.dll', 'libicutest78.dll', 'libcommon_training_extra.dll')
        for name in names:
            (source / name).write_bytes(('synthetic ' + name).encode())
        script = self.root / 'exercise-copy.ps1'
        script.write_text(r'''
param([string]$BuildScript, [string]$Source, [string]$Destination)
$ErrorActionPreference = 'Stop'
$tokens = $null; $errors = $null
$tree = [System.Management.Automation.Language.Parser]::ParseFile($BuildScript, [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw 'Unable to parse the Store build script' }
$functions = @($tree.FindAll({ param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
    $node.Name -eq 'Copy-TesseractRuntimeDlls'
}, $true))
if ($functions.Count -ne 1) { throw 'Expected one Tesseract copy function' }
. ([scriptblock]::Create($functions[0].Extent.Text))
Copy-TesseractRuntimeDlls -Source $Source -Destination $Destination
''', encoding='utf-8')
        build_script = Path(__file__).resolve().parents[1] / 'store' / 'build.ps1'
        subprocess.run([powershell, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                        '-File', str(script), str(build_script), str(source), str(destination)],
                       check=True, capture_output=True, timeout=30)
        self.assertEqual({p.name for p in source.iterdir()}, set(names))
        self.assertEqual({p.name for p in destination.iterdir()},
                         {name for name in names if name.casefold() not in verifier.TESSERACT_TRAINING_DLLS})

    def test_rejects_artwork_excluded_from_the_store_package(self):
        self.write_package({'_internal/static/HOME-LOGO-EYE.PNG': b'unused artwork'})
        with self.assertRaisesRegex(ValueError, 'Unused development static asset'):
            verifier.verify(self.package, self.identity, self.publisher)

    def test_rejects_development_only_locale_and_geoip_files(self):
        for path in ('_internal/application/locales/FAQ.JSON',
                     '_internal/application/locales/weapon_names.source-sha256.json',
                     '_internal/application/geoip/requirements.txt'):
            with self.subTest(path=path):
                self.write_package({path: b'development file'})
                with self.assertRaisesRegex(ValueError, 'Development-only locale or GeoIP data'):
                    verifier.verify(self.package, self.identity, self.publisher)

    def test_rejects_incorrect_version_and_incorrect_or_missing_identity(self):
        cases = [
            (self.manifest(version='1.2.2.0'), self.identity, self.publisher, 'version'),
            (self.manifest(name='Example.Other'), self.identity, self.publisher, 'identity'),
            (self.manifest(publisher='CN=Other'), self.identity, self.publisher, 'publisher'),
            (self.manifest(name=''), self.identity, self.publisher, 'identity'),
        ]
        for manifest, name, publisher, message in cases:
            with self.subTest(message=message, manifest=manifest):
                self.write_package({'AppxManifest.xml': manifest})
                with self.assertRaisesRegex(ValueError, message):
                    verifier.verify(self.package, name, publisher)

    def test_rejects_private_data_and_generated_tracker_images(self):
        for path in ('_internal/application/database_capture.db', 'nested/User.SQLITE3',
                     'logs/tracker.log', 'keys/certificate.PFX', 'nested/runtime_images/user.png',
                     '_internal/application/user.jpg', '_internal/application/simple_notif_2.jpg',
                     '_internal/application/leaderboard-config.json',
                     '_internal/application/tools/development_launcher.py',
                     '_internal/application/local-test-steam-min-id.txt'):
            with self.subTest(path=path):
                self.write_package({path: b'synthetic private data'})
                with self.assertRaisesRegex(ValueError, 'Unexpected local-data files'):
                    verifier.verify(self.package)

    def test_rejects_old_steam_readers_and_reader_build_sources(self):
        for path in ('_internal/application/steam_peers/TrackerSteamPeers.exe',
                     '_internal/application/steam_peers/TrackerSteamPeersV8.exe',
                     '_internal/application/steam_peers/TrackerSteamPeers.cs',
                     '_internal/application/steam_peers/native_ping/collector.c',
                     '_internal/application/steam_peers/native_ping/protocol.h',
                     '_internal/application/steam_peers/TrackerPingNative.pdb',
                     '_internal/application/steam_peers/build-helper.ps1'):
            with self.subTest(path=path):
                self.write_package({path: b'synthetic development file'})
                with self.assertRaisesRegex(ValueError, 'Unexpected local-data files'):
                    verifier.verify(self.package)

    def test_rejects_development_endpoint_in_packaged_resources_and_python_constants(self):
        self.write_package({'_internal/static/synthetic.js': b'const api="http://127.0.0.1:8000";'})
        with self.assertRaisesRegex(ValueError, 'Development endpoint'):
            verifier.verify(self.package)
        code = compile('def f():\n    return "http://localhost:8000"\n', '<synthetic>', 'exec')
        with self.assertRaisesRegex(ValueError, 'Development endpoint'):
            verifier._check_development_references(code)
        with self.assertRaisesRegex(ValueError, 'Development endpoint'):
            verifier._check_development_references(compile('file = "leaderboard-config.json"', '<synthetic>', 'exec'))
        verifier._check_development_references(compile('url = "http://localhost:5000"', '<synthetic>', 'exec'))

    def test_scoped_store_observation_modules_are_required_but_development_transport_is_forbidden(self):
        modules = {'application.store_policy'} | verifier.STORE_OBSERVATION_MODULES | verifier.STORE_RUNTIME_MODULES
        verifier._check_packaged_modules(modules)
        with self.assertRaisesRegex(ValueError, 'Missing Store-only policies'):
            verifier._check_packaged_modules(modules - {'application.steam_observation_store_scope'})
        with self.assertRaisesRegex(ValueError, 'Missing Store runtime modules'):
            verifier._check_packaged_modules(modules - {'application.diagnostic_hooks'})
        with self.assertRaisesRegex(ValueError, 'Missing Store runtime modules'):
            verifier._check_packaged_modules(modules - {'application.support_diagnostics'})
        with self.assertRaisesRegex(ValueError, 'Missing Store runtime modules'):
            verifier._check_packaged_modules(modules - {'application.native_ping_transport'})
        with self.assertRaisesRegex(ValueError, 'Missing Store runtime modules'):
            verifier._check_packaged_modules(modules - {'application.native_ping_journal'})
        with self.assertRaisesRegex(ValueError, 'Missing Store runtime modules'):
            verifier._check_packaged_modules(modules - {'win32timezone'})
        with self.assertRaisesRegex(ValueError, 'Development module'):
            verifier._check_packaged_modules(modules | {'application.steam_observation_sync'})
        with self.assertRaisesRegex(ValueError, 'Development module'):
            verifier._check_packaged_modules(modules | {'application.store_smoke'})

    def test_private_ping_logger_module_is_forbidden_in_public_executable(self):
        modules = {'application.store_policy'} | verifier.STORE_OBSERVATION_MODULES | verifier.STORE_RUNTIME_MODULES
        diagnostic = 'application.ping_flight_diagnostics'
        verifier._check_packaged_modules(modules)
        with self.assertRaisesRegex(ValueError, 'Private ping diagnostic module'):
            verifier._check_packaged_modules(modules | {diagnostic})
        with self.assertRaisesRegex(ValueError, 'Private ping diagnostic module'):
            verifier._check_packaged_modules(modules, ping_diagnostic_flight=True)
        verifier._check_packaged_modules(modules | {diagnostic}, ping_diagnostic_flight=True)

    def test_public_package_rejects_unpacked_private_ping_logger(self):
        self.write_package({'_internal/application/ping_flight_diagnostics.py': b'private'})
        with self.assertRaisesRegex(ValueError, 'Private ping diagnostic module'):
            verifier.verify(self.package)

    def test_browser_diagnostic_script_is_required_when_loaded_by_template(self):
        template = b'''<head><script src="{{ url_for('static', filename='browser-diagnostics.js') }}"></script></head>'''
        script = '_internal/static/browser-diagnostics.js'
        self.write_package({'_internal/templates/index.html': template})
        with self.assertRaisesRegex(ValueError, 'Missing browser diagnostic script'):
            verifier.verify(self.package)
        self.write_package({'_internal/templates/index.html': template, script: b'/* synthetic */'})
        verifier.verify(self.package)
        # A comment alone is not a script reference.
        self.write_package({'_internal/templates/index.html': b'<!-- browser-diagnostics.js -->'})
        verifier.verify(self.package)

    def test_rejects_missing_required_files(self):
        for path in verifier.REQUIRED:
            with self.subTest(path=path):
                self.write_package(remove=(path,))
                with self.assertRaisesRegex(ValueError, 'Missing required package files'):
                    verifier.verify(self.package)

    def test_rejects_missing_or_extra_manifest_languages(self):
        for languages in (('fr', 'en'), ('fr', 'en', 'de', 'it')):
            with self.subTest(languages=languages):
                self.write_package({'AppxManifest.xml': self.manifest(languages=languages)})
                with self.assertRaisesRegex(ValueError, 'Manifest language resources'):
                    verifier.verify(self.package)

    def test_rejects_stale_and_unsynchronized_interface_catalogs(self):
        backend = '_internal/application/locales/ui_packs.json'
        frontend = '_internal/static/ui-packs.js'
        cases = [
            {backend: b'{}'},
            {frontend: b'window.ELDEN_UI_PACKS = {};'},
            {frontend: b'not a valid catalog'},
        ]
        for updates in cases:
            with self.subTest(updates=updates):
                self.write_package(updates)
                with self.assertRaisesRegex(ValueError, 'language catalogs'):
                    verifier.verify(self.package)

    def test_rejects_unexpected_steam_helper_binary(self):
        self.write_package({'_internal/application/steam_peers/TrackerSteamPeersV9.exe': b'other helper'})
        with self.assertRaisesRegex(ValueError, 'Steam helper differs'):
            verifier.verify(self.package)

    def test_rejects_unexpected_native_ping_helper_binary(self):
        self.write_package({'_internal/application/steam_peers/TrackerPingNative.exe': b'other helper'})
        with self.assertRaisesRegex(ValueError, 'native ping helper differs'):
            verifier.verify(self.package)

    def test_rejects_changed_game_message_catalog(self):
        self.write_package({'_internal/application/locales/network_messages.json': b'{}'})
        with self.assertRaisesRegex(ValueError, 'game-message catalog'):
            verifier.verify(self.package)

    def test_rejects_missing_or_changed_weapon_catalog(self):
        path = '_internal/application/locales/weapon_names.json'
        self.write_package({path: b'{}'})
        with self.assertRaisesRegex(ValueError, 'weapon-name catalog'):
            verifier.verify(self.package)
        self.write_package(remove=(path,))
        with self.assertRaisesRegex(ValueError, 'Missing required package files'):
            verifier.verify(self.package)

    def test_rejects_each_missing_or_modified_ocr_model(self):
        for model in verifier.GAME_OCR_MODELS:
            path = '_internal/application/locales/tessdata/' + model + '.traineddata'
            for is_missing in (True, False):
                with self.subTest(model=model, missing=is_missing):
                    self.write_package(remove=(path,) if is_missing else (),
                                       updates={} if is_missing else {path: b'wrong model'})
                    with self.assertRaisesRegex(ValueError, 'OCR model is missing or differs'):
                        verifier.verify(self.package)


if __name__ == '__main__':
    unittest.main()
