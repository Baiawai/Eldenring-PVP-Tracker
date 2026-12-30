"""Prepare a private Store-only source tree inside an isolated build directory.

Only Python source files are copied; tracker data and generated images are not.
The caller supplies a new, empty destination under its own build workspace.
"""
from pathlib import Path


def _replace_once(source, old, new, label):
    if source.count(old) != 1:
        raise ValueError('Store source layout changed: ' + label)
    return source.replace(old, new, 1)


def prepare(root, destination, *, scoped_observations=False, diagnostic=False, ping_diagnostic_flight=False):
    if (type(scoped_observations) is not bool or type(diagnostic) is not bool or
            type(ping_diagnostic_flight) is not bool):
        raise ValueError('invalid Store source preparation')
    root, destination = Path(root).resolve(), Path(destination).resolve()
    if destination.exists() and any(destination.iterdir()):
        raise ValueError('Store source destination must be empty')
    destination.mkdir(parents=True, exist_ok=True)
    package = destination / 'application'
    package.mkdir()
    (package / '__init__.py').write_text('', encoding='utf-8')
    omitted = {'local_test.py', 'steam_observation_sync.py', 'steam_observation_export.py',
               'steam_game_launch.py', 'steam_launch_command.py', 'steam_launch_options.py',
               'steam_launch_txf.py', 'steam_launch_wrapper.py'}
    if not diagnostic:
        omitted.add('store_smoke.py')
    if not ping_diagnostic_flight:
        omitted.add('ping_flight_diagnostics.py')
    if scoped_observations:
        omitted.remove('steam_observation_export.py')
    for path in (root / 'application').glob('*.py'):
        if path.name in omitted:
            continue
        text = path.read_text(encoding='utf-8')
        if path.name == 'peer_tracking.py' and not ping_diagnostic_flight:
            # Public builds omit the private-flight logger entirely.
            text = _replace_once(text,
                'from application import native_ping_journal, native_ping_protocol, native_ping_transport, ping_flight_diagnostics',
                'from application import native_ping_journal, native_ping_protocol, native_ping_transport',
                'private ping diagnostic import')
            text = _replace_once(text, '_PING_FLIGHT_ENABLED = ping_flight_diagnostics.enabled()',
                                 '_PING_FLIGHT_ENABLED = False', 'private ping diagnostic flag')
        if path.name == 'functions.py':
            # The abandoned Steam writer is development-only. Keep its former
            # route inert for cached clients without pulling it into PyInstaller.
            start = text.index("@app.route('/steam-game-launch',")
            end = text.index("@app.route('/tracking-notifications',", start)
            text = text[:start] + '''@app.route('/steam-game-launch', methods={'GET', 'POST'})
def steam_game_launch_setting():
    return jsonify(request='error', reason='unavailable'), 404


''' + text[end:]
        text = text.replace('from application import local_test', 'from application import store_policy as local_test')
        text = text.replace(', local_test', ', store_policy as local_test')
        text = text.replace('from application import steam_observation_sync',
                            'from application import store_observation_policy as steam_observation_sync')
        if scoped_observations and path.name in ('steam_history.py', 'steam_game_names.py'):
            text = text.replace("sys.modules.get('application.steam_observation_sync')",
                                "sys.modules.get('application.store_observation_policy')")
        if scoped_observations and path.name == 'steam_history.py':
            original = """def _namespace(namespace):
    namespace = active_namespace() if namespace is None else namespace
    return None if namespace.origin is None else namespace
"""
            replacement = """def _namespace(namespace):
    namespace = active_namespace() if namespace is None else namespace
    if namespace.origin is None:
        from application import store_observation_policy
        return namespace if store_observation_policy.publication_available() else None
    return namespace
"""
            text = _replace_once(text, original, replacement, 'scoped Store observation namespace')
        if path.name == 'local_security.py':
            original = """    if local_test.enabled() and host != 'elden-tracker-test.localhost:5000':
        return False
    if local_test.enabled():
        allowed_hosts = ('elden-tracker-test.localhost:5000',)
    else:
        allowed_hosts = _ALLOWED_HOSTS
"""
            text = _replace_once(text, original, '    allowed_hosts = _ALLOWED_HOSTS\n', 'local request policy')
        if path.name == 'elden_save_snapshot.py':
            original = """    if local_test.enabled() and os.environ.get('ELDEN_TRACKER_GAME_SAVE_SOURCE'):
        root = Path(os.environ['ELDEN_TRACKER_GAME_SAVE_SOURCE'])
        if not root.is_absolute():
            raise SnapshotError('source_unavailable')
        return root
"""
            text = _replace_once(text, original, '', 'save source policy')
        if path.name == 'leaderboard_startup.py':
            original = """def namespace_for_runtime(project, data_directory, *, frozen, isolated=False):
    if type(frozen) is not bool or type(isolated) is not bool:
        raise ValueError('invalid_runtime_context')
    if frozen:
        return LeaderboardNamespace.production()
    origin = local_test.development_origin(Path(project) / 'leaderboard-config.json',
                                           Path(data_directory), isolated=isolated)
    if not origin:
        return LeaderboardNamespace.offline()
    try:
        return LeaderboardNamespace.development(origin, isolated=isolated)
    except ValueError:
        return LeaderboardNamespace.offline()
"""
            replacement = """def namespace_for_runtime(project, data_directory, *, frozen, isolated=False):
    if type(frozen) is not bool or type(isolated) is not bool:
        raise ValueError('invalid_runtime_context')
    return LeaderboardNamespace.production() if frozen else LeaderboardNamespace.offline()
"""
            text = _replace_once(text, original, replacement, 'Store startup namespace policy')
        if path.name == 'online_leaderboard.py':
            original = """def _development_config_path():
    return Path(__file__).resolve().parent.parent / 'leaderboard-config.json'


def _base_url():
    # Store packages always use the public service, regardless of a previous
    # development configuration left in the user's data directory.
    if FROZEN:
        # A frozen executable is not necessarily a Store package.
        return _DEFAULT_BASE_URL if STORE_BUILD else None
    try:
        root = data_dir()
    except (OSError, KeyError, TypeError, ValueError):
        return None
    return local_test.development_origin(_development_config_path(), root, isolated=local_test.enabled())
"""
            replacement = """def _base_url():
    # The Store build never reads an origin from local configuration.
    return _DEFAULT_BASE_URL if FROZEN and STORE_BUILD else None
"""
            text = _replace_once(text, original, replacement, 'Store leaderboard origin policy')
            original = """                if method == 'POST' and path in ('remote:observations', 'remote:observations_scoped') and remote_error == 'steam_observation_conflict':
                    ids = details.get('event_ids')
                    if (isinstance(ids, list) and 0 < len(ids) <= 100 and
                            all(type(ident) is int and 0 < ident <= 9223372036854775807 for ident in ids) and
                            len(set(ids)) == len(ids)):
                        from application.steam_observation_export import ObservationConflict
                        raise ObservationConflict(ids) from error
"""
            replacement = (original.replace("path in ('remote:observations', 'remote:observations_scoped')",
                                            "path == 'remote:observations_scoped'") if scoped_observations else '')
            text = _replace_once(text, original, replacement, 'development observation conflict handling')
            original = "path not in ('remote:observations', 'remote:observations_scoped')"
            if scoped_observations:
                text = _replace_once(text, original, "path != 'remote:observations_scoped'",
                                     'development observation diagnostic handling')
            else:
                start = text.index('def _annotate_observation_http_error(')
                end = text.index('def _call(', start)
                text = (text[:start] + 'def _annotate_observation_http_error(method, path, details, error):\n'
                        '    return\n\n\n' + text[end:])
        (package / path.name).write_text(text, encoding='utf-8', newline='\n')
    observation_source = 'store_runtime_observations_v2.py' if scoped_observations else 'store_runtime_observations.py'
    for source, target in (('store_runtime_policy.py', 'store_policy.py'),
                           (observation_source, 'store_observation_policy.py')):
        content = (root / 'store' / source).read_text(encoding='utf-8')
        if scoped_observations and target == 'store_observation_policy.py':
            # Only the isolated Store source tree enables this policy. The
            # development copy remains inert and still requires Store runtime,
            # explicit consent, the fixed origin and the dedicated V2 route.
            content = _replace_once(content, 'TRANSPORT_ENABLED = False',
                                    'TRANSPORT_ENABLED = True', 'Store scoped observation activation')
        (package / target).write_text(content, encoding='utf-8', newline='\n')

    entry = (root / 'ELDENRING_Tracker.py').read_text(encoding='utf-8')
    if not diagnostic:
        # Reject the diagnostic-only argument before any worker, singleton or
        # data initialization. Old diagnostic tools must not launch the app.
        entry = _replace_once(entry, 'import atexit\nimport sys\nimport os\n', '''import atexit
import sys
import os

if __name__ == '__main__' and '--distribution-smoke-test' in sys.argv:
    raise SystemExit('Distribution diagnostics are not available in this build.')
''', 'diagnostic argument guard')
        begin = entry.index('# Packaging smoke test:')
        end = entry.index('# Vérifier si le port 5000 est déjà utilisé', begin)
        entry = entry[:begin] + entry[end:]
    start = entry.index("_LOCAL_TEST = os.environ.get('ELDEN_TRACKER_LOCAL_TEST')")
    end = entry.index('# Give visual feedback', start)
    # Keep the main-process diagnostic hook from the source entry. The Store
    # replacement removes development-only startup checks in this region, but
    # later startup code still uses _diagnostic_hooks. Copy the original block
    # rather than maintaining a second implementation that can drift.
    hook_start = entry.index('# Install only in the main tracker process.', start, end)
    hook_end = entry.index('# Reserve the process before any database initialization', hook_start, end)
    diagnostic_hooks = entry[hook_start:hook_end]
    if '_diagnostic_hooks = None' not in diagnostic_hooks or '_diagnostic_hooks.install()' not in diagnostic_hooks:
        raise ValueError('Store source layout changed: diagnostic hooks')
    entry = entry[:start] + '''_LOCAL_TEST = False

''' + diagnostic_hooks + '''

if __name__ == '__main__' and '--distribution-smoke-test' not in sys.argv:
    from application.game_launcher import acquire_tracker_instance, automatic_launch_allowed
    if _GAME_AUTO_LAUNCH and not automatic_launch_allowed():
        raise SystemExit(0)
    if not acquire_tracker_instance(_GAME_AUTO_LAUNCH):
        raise SystemExit(0)

# Bind the Store identity before imports initialize any leaderboard tables.
_LEADERBOARD_STARTUP_STATUS = None
_LEADERBOARD_NAMESPACE = None
if __name__ == '__main__':
    from application.leaderboard_namespaces import LeaderboardNamespace, activate
    _LEADERBOARD_NAMESPACE = LeaderboardNamespace.production()
    activate(_LEADERBOARD_NAMESPACE)

''' + entry[end:]
    entry = entry.replace('from application import steam_observation_sync',
                          'from application import store_observation_policy as steam_observation_sync')
    entry = _replace_once(entry,
        "'http://elden-tracker-test.localhost:5000/' if _LOCAL_TEST else 'http://localhost:5000/'",
        "'http://localhost:5000/'", 'initial interface origin')
    entry = _replace_once(entry,
        "'http://elden-tracker-test.localhost:5000/' if _LOCAL_TEST else 'http://elden-tracker.localhost:5000/'",
        "'http://elden-tracker.localhost:5000/'", 'fallback interface origin')
    # Exercise routing without embedding a development configuration or server.
    original = """        # A Store package must ignore legacy development configuration and
        # never attach credentials to another origin. The fixture is isolated.
        with tempfile.TemporaryDirectory(prefix='tracker-store-routing-') as directory:
            (Path(directory) / 'leaderboard-config.json').write_text(
                json.dumps({'environment': 'development', 'urls': {'development': 'http://127.0.0.1:8000'}}),
                encoding='utf-8')
            with patch.object(online_leaderboard, 'data_dir', return_value=Path(directory)):
                result['production_ignores_local_config'] = online_leaderboard._base_url() == 'https://eldenringpvp.com'
                with patch.object(online_leaderboard, 'build_opener') as opener:
                    try:
                        online_leaderboard._call('GET', 'remote:ranking', root='http://127.0.0.1:8000')
                    except RuntimeError as error:
                        result['other_origin_blocked'] = str(error) == 'server_not_allowed' and not opener.called
                    else:
                        result['other_origin_blocked'] = False
"""
    replacement = """        # Store routing must not consult the data directory or send to another origin.
        with patch.object(online_leaderboard, 'data_dir', side_effect=AssertionError('Unexpected data access')):
            result['production_ignores_local_config'] = online_leaderboard._base_url() == 'https://eldenringpvp.com'
            with patch.object(online_leaderboard, 'build_opener') as opener:
                try:
                    online_leaderboard._call('GET', 'remote:ranking', root='https://invalid.example')
                except RuntimeError as error:
                    result['other_origin_blocked'] = str(error) == 'server_not_allowed' and not opener.called
                else:
                    result['other_origin_blocked'] = False
"""
    if diagnostic:
        entry = _replace_once(entry, original, replacement, 'Store routing smoke test')
    (destination / 'ELDENRING_Tracker.py').write_text(entry, encoding='utf-8', newline='\n')
    return destination
