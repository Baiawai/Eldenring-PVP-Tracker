# PyInstaller onedir build: only known, non-personal application resources.
from pathlib import Path
import os
import sys
import tempfile
from PyInstaller.config import CONF
from PyInstaller.utils.hooks import collect_data_files, copy_metadata

root = Path(SPECPATH).parent
sys.path.insert(0, str(root))
from store.prepare_store_sources import prepare
from store.static_assets import store_static_entries
from store.local_data_assets import store_local_data_entries
from application.service_contract import _load_contract, validate_store_contract
validate_store_contract(*_load_contract())

# Analyze a Store-only source tree. The input tree is copied into a fresh build
# directory; no user database, runtime image or development tool is copied.
source_dir = prepare(root, tempfile.mkdtemp(prefix='tracker-store-source-', dir=CONF['workpath']),
                     scoped_observations=True,
                     diagnostic=os.environ.get('TRACKER_STORE_DIAGNOSTIC_BUILD') == '1',
                     ping_diagnostic_flight=os.environ.get('TRACKER_STORE_PING_DIAGNOSTIC_FLIGHT') == '1')
datas = store_static_entries(root)
datas += [(str(root / 'templates'), 'templates')]
datas += store_local_data_entries(root)
# The Steam reader is a prebuilt executable. Ship only the current reader,
# its runtime dependencies and their licences, not old readers or build code.
steam_peer_dir = root / 'application' / 'steam_peers'
steam_peer_files = (
    'TrackerSteamPeersV9.exe', 'TrackerPingNative.exe', 'steam_api64.dll', 'Steamworks.NET.dll',
    'Microsoft.Diagnostics.FastSerialization.dll', 'Microsoft.Diagnostics.Tracing.TraceEvent.dll',
    'OSExtensions.dll', 'System.Runtime.CompilerServices.Unsafe.dll',
    'LICENSE-SteamP2PInfo.txt', 'LICENSE-Steamworks.NET.txt', 'LICENSE-TraceEvent.txt',
)
datas += [(str(steam_peer_dir / name), 'application/steam_peers') for name in steam_peer_files]
steam_amd64_files = ('KernelTraceControl.dll', 'msdia140.dll', 'msvcp140.dll',
                     'vcruntime140_1.dll', 'vcruntime140.dll')
datas += [(str(steam_peer_dir / 'amd64' / name), 'application/steam_peers/amd64')
          for name in steam_amd64_files]
datas += [(str(root / 'application' / 'steam_logo.png'), 'application')]
datas += [(str(root / 'store' / 'store-build.marker'), 'application')]
if os.environ.get('TRACKER_STORE_PING_DIAGNOSTIC_FLIGHT') == '1':
    ping_marker = source_dir / 'application' / 'ping-flight-diagnostic.marker'
    ping_marker.write_text('private flight only\n', encoding='ascii')
    datas += [(str(ping_marker), 'application')]
datas += copy_metadata('windows-capture')
# PyWinRT projections load their generated metadata from disk at runtime.
winrt_modules = ['winrt.windows.applicationmodel', 'winrt.windows.services.store',
                 'winrt.windows.graphics.capture', 'winrt.windows.security.authorization.appcapabilityaccess',
                 'winrt.windows.foundation', 'winrt.windows.foundation.collections',
                 'winrt.windows.storage.streams']
for module in winrt_modules:
    datas += collect_data_files(module, includes=['*.pywinrt'])
# The optional local metadata adapter is kept out of the public repository.
# Include it in a Store build when present; source-only checkouts still work.
optional_private_modules = []
for private_module in ('_private_store_version', '_private_peer_badges', '_private_service_contract'):
    if (root / 'application' / (private_module + '.py')).is_file():
        optional_private_modules.append('application.' + private_module)
# Python 3.15 stable-ABI extensions may require this compatibility DLL.
python3t = Path(sys.base_prefix) / 'abi3t-compat' / 'python3t.dll'
binaries = [(str(python3t), '.')] if python3t.is_file() else []

a = Analysis([str(source_dir / 'ELDENRING_Tracker.py')], pathex=[str(source_dir)],
             binaries=binaries, datas=datas, hiddenimports=['pystray._win32', 'pythoncom', 'pywintypes', 'win32timezone', 'winrt.runtime.interop', 'windows_capture'] + winrt_modules + optional_private_modules,
             hookspath=[], hooksconfig={}, runtime_hooks=[], excludes=[], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='EldenRingTracker',
          console=os.environ.get('TRACKER_BUILD_CONSOLE') == '1', icon=str(root / 'static' / 'tracker-eye-ornament.ico'),
          version=str(root / 'file_version_info.txt'))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='EldenRingTracker')
