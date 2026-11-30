"""Verify public-profile links without contacting a website or real tracker data."""
from unittest.mock import patch
from flask import Flask

app = Flask(__name__)
from application import players, online_leaderboard

client = app.test_client()
path = '/players/steam/76561198000000001/website'


def request(origin, frozen=False, store=False):
    with patch.object(online_leaderboard, '_base_url', return_value=origin), \
         patch.object(online_leaderboard, 'FROZEN', frozen), \
         patch.object(online_leaderboard, 'STORE_BUILD', store):
        return client.get(path, follow_redirects=False)


for origin in ('http://127.0.0.1:8000', 'http://localhost:8000'):
    response = request(origin)
    assert response.status_code == 302
    assert response.headers['Location'] == origin + '/community/steam-players/76561198000000001'
    assert response.headers['Cache-Control'] == 'no-store'
    assert response.headers['Referrer-Policy'] == 'no-referrer'

response = request('https://eldenringpvp.com', frozen=True, store=True)
assert response.status_code == 302
assert response.headers['Location'] == 'https://eldenringpvp.com/community/steam-players/76561198000000001'
for origin, frozen, store in [(None, False, False), ('https://evil.example', False, False),
                              ('http://127.0.0.1.evil.example:8000', False, False),
                              ('http://evil.example@127.0.0.1:8000', False, False),
                              ('https://evil.example', True, True),
                              ('https://eldenringpvp.com', True, False)]:
    assert request(origin, frozen, store).status_code == 503
for invalid in ('abc', '7656119800000000', '76561198000000001x', '0000000000000000a'):
    assert client.get('/players/steam/' + invalid + '/website').status_code == 404
print('Player website redirect: configured local/Store origins and invalid destinations OK.')
