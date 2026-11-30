"""Exercise only the local Flask route with a fake Steam integration."""
import os
import sys
import types
import webbrowser
from pathlib import Path
from unittest.mock import Mock

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root))
from application import runtime_paths, error_reports
images = Path(os.environ['APPDATA']) / 'isolated-images'
images.mkdir(parents=True, exist_ok=True)
runtime_paths.image_dir = lambda: images
error_reports.report = lambda *args, **kwargs: None
error_reports.start = lambda: None
webbrowser.open_new = lambda *args, **kwargs: True

# Importing the application and invoking routes must never consult Steam.
import application
fake = types.ModuleType('application.steam_game_launch')
class LaunchSettingError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason
fake.LaunchSettingError = LaunchSettingError
fake.get_status = Mock(return_value=False)
fake.set_enabled = Mock(side_effect=lambda value: value)
sys.modules['application.steam_game_launch'] = fake
application.steam_game_launch = fake

from application import game_launcher
game_launcher.get_status = Mock(return_value={'enabled': False, 'running': False,
                                               'startup_state': 'disabled', 'reason': None})
game_launcher.set_enabled = Mock(side_effect=lambda enabled: {
    'enabled': enabled, 'running': enabled,
    'startup_state': 'enabled' if enabled else 'disabled', 'reason': None})

module = types.ModuleType('isolated_tracker_test')
module.__file__ = str(root / 'ELDENRING_Tracker.py')
module.__dict__['__name__'] = 'isolated_tracker_test'
sys.modules['__main__'] = module
exec(compile(Path(module.__file__).read_bytes(), module.__file__, 'exec'), module.__dict__)

# No client session means neither read nor write reaches the integration.
client = module.app.test_client()
assert client.get('/game-launcher').status_code == 403
assert client.post('/game-launcher', json={'enabled': True}).status_code == 403
game_launcher.get_status.assert_not_called()
game_launcher.set_enabled.assert_not_called()
assert client.get('/steam-game-launch').status_code == 403
assert client.post('/steam-game-launch', json={'enabled':True}).status_code == 403
fake.get_status.assert_not_called()
fake.set_enabled.assert_not_called()
assert client.get('/', headers={'Accept-Language':'fr'}).status_code == 200

response = client.get('/game-launcher')
assert response.status_code == 200 and response.json['enabled'] is False
assert response.headers['Cache-Control'] == 'no-store'
assert client.post('/game-launcher', json={'enabled': True}).json['enabled'] is True
for payload in ({'enabled': 'true'}, {'enabled': 1}, {'enabled': True, 'extra': 1}, None):
    assert client.post('/game-launcher', json=payload).status_code == 400
game_launcher.set_enabled.reset_mock()
assert client.post('/game-launcher', json={'enabled': True}, headers={'Origin': 'https://example.invalid'}).status_code == 403
game_launcher.set_enabled.assert_not_called()
game_launcher.set_enabled.side_effect = game_launcher.LauncherError('disabled_by_user')
assert client.post('/game-launcher', json={'enabled': True}).json['reason'] == 'disabled_by_user'
game_launcher.set_enabled.side_effect = OSError('private local path')
response = client.post('/game-launcher', json={'enabled': True})
assert response.status_code == 503 and response.json['reason'] == 'unavailable'
assert b'private' not in response.data

response = client.get('/steam-game-launch')
assert response.status_code == 200 and response.get_json()['enabled'] is False
fake.get_status.assert_called_once_with()
for enabled in (True, False):
    response = client.post('/steam-game-launch', json={'enabled':enabled})
    assert response.status_code == 200 and response.get_json()['enabled'] is enabled
    fake.set_enabled.assert_called_with(enabled)

# Only an exact JSON object containing a boolean is accepted.
fake.set_enabled.reset_mock()
for invalid in ({}, {'enabled':'true'}, {'enabled':1}, {'enabled':None},
                {'enabled':True,'extra':1}, [], None):
    response = client.post('/steam-game-launch', json=invalid)
    assert response.status_code in (400, 415), (invalid, response.status_code)
assert client.post('/steam-game-launch', data='not-json', content_type='application/json').status_code == 400
assert client.post('/steam-game-launch', data={'enabled':'true'}).status_code in (400, 415)
fake.set_enabled.assert_not_called()

# DNS rebinding, cross-site POST and referrer mismatches cannot trigger a write.
for headers in (
    {'Origin':'https://attacker.example'},
    {'Origin':'http://localhost:8000'},
    {'Referer':'https://attacker.example/'},
    {'Sec-Fetch-Site':'cross-site'},
    {'Host':'attacker.example:5000'},
):
    assert client.post('/steam-game-launch', json={'enabled':True}, headers=headers).status_code == 403
fake.set_enabled.assert_not_called()

for reason, status in (('steam_open',409), ('incompatible',409), ('unavailable',503), ('not_ready',404)):
    fake.set_enabled.side_effect = LaunchSettingError(reason)
    response = client.post('/steam-game-launch', json={'enabled':True})
    assert response.status_code == status, (reason, response.status_code)
    assert response.get_json().get('reason') == reason

# Unexpected backend details must not be reflected to the web client.
fake.set_enabled.side_effect = LaunchSettingError('private-backend-detail')
response = client.post('/steam-game-launch', json={'enabled':True})
assert response.status_code == 503 and response.get_json().get('reason') == 'unavailable'
assert b'private-backend-detail' not in response.data

fake.get_status.side_effect = LaunchSettingError('unavailable')
response = client.get('/steam-game-launch')
assert response.status_code == 503 and response.get_json().get('reason') == 'unavailable'

fake.get_status.side_effect = LaunchSettingError('not_ready')
response = client.get('/steam-game-launch')
assert response.status_code == 404 and response.get_json().get('reason') == 'not_ready'

# The packaged Store build has no verified launcher and must not expose the
# experimental development switch or touch its backend.
from application import functions
previous_store_build = functions.STORE_BUILD
functions.STORE_BUILD = True
fake.get_status.reset_mock()
fake.set_enabled.reset_mock()
try:
    assert client.get('/steam-game-launch').status_code == 404
    assert client.post('/steam-game-launch', json={'enabled': True}).status_code == 404
    fake.get_status.assert_not_called()
    fake.set_enabled.assert_not_called()
finally:
    functions.STORE_BUILD = previous_store_build
print('Isolated Steam launch route checks passed')
