"""Exercise retired categories against isolated synthetic tracker data."""
import sqlite3
from contextlib import closing

from flask import Flask

app = Flask(__name__)
from application import player_tags
from application.secur import encrypt_value


def ids():
    return [category['id'] for category in player_tags.categories()]


# A fresh installation exposes automatic categories only: it cannot silently
# create the former defaults by assigning them through an old client.
assert ids() == ['steam_friend', 'tracker_user']
for retired in ('friend', 'rival'):
    try:
        player_tags.set_preference('game', 'New player', [retired], False)
    except ValueError as error:
        assert str(error) == 'invalid_category'
    else:
        raise AssertionError('retired default unexpectedly available')

# Old single-category rows and newer multi-category rows can belong to other
# characters or to unattributed data. Merely listing categories must not erase
# or move those preferences.
with closing(sqlite3.connect(player_tags.database_setting)) as db, db:
    old_id = db.execute('INSERT INTO player_preferences(identity,category,favourite,character_id) VALUES(?,?,?,?)',
                        (encrypt_value('game:old friend'), 'friend', 1, 'character-one')).lastrowid
    multi_id = db.execute('INSERT INTO player_preferences(identity,category,favourite,character_id) VALUES(?,?,?,?)',
                          (encrypt_value('game:old rival'), None, 0, 'character-two')).lastrowid
    db.execute('INSERT INTO player_preference_categories(preference_id,category) VALUES(?,?)', (multi_id, 'rival'))
    before = db.execute('SELECT id,identity,category,favourite,character_id FROM player_preferences ORDER BY id').fetchall()
    before_extra = db.execute('SELECT preference_id,category FROM player_preference_categories ORDER BY preference_id,category').fetchall()

categories = {category['id']:category for category in player_tags.categories()}
assert set(categories) == {'steam_friend', 'tracker_user', 'friend', 'rival'}
assert categories['friend']['former_default'] and not categories['friend']['builtin']
assert categories['rival']['former_default'] and not categories['rival']['builtin']
assert categories['friend']['color'] == '#69c37b' and categories['rival']['color'] == '#dc6a6a'
assert player_tags.read_preferences('character-one')['game:old friend']['categories'] == ['friend']
assert player_tags.read_preferences('character-two')['game:old rival']['categories'] == ['rival']
with closing(sqlite3.connect(player_tags.database_setting)) as db:
    assert db.execute('SELECT id,identity,category,favourite,character_id FROM player_preferences ORDER BY id').fetchall() == before
    assert db.execute('SELECT preference_id,category FROM player_preference_categories ORDER BY preference_id,category').fetchall() == before_extra

# A different character cannot delete an old category and erase someone
# else's classification. Removing one assignment preserves the other one.
try:
    player_tags.delete_category('rival', character_id='character-one')
except ValueError as error:
    assert str(error) == 'category_used_by_other_character'
else:
    raise AssertionError('another character\'s assignment was not protected')
assert player_tags.set_preference('game', 'old friend', [], True, character_id='character-one')['categories'] == []
assert 'friend' not in ids() and 'rival' in ids()
assert player_tags.read_preferences('character-one')['game:old friend']['favourite'] is True
assert player_tags.read_preferences('character-two')['game:old rival']['categories'] == ['rival']
assert player_tags.delete_category('rival', character_id='character-two')
assert ids() == ['steam_friend', 'tracker_user']
assert player_tags.read_preferences('character-one')['game:old friend']['favourite'] is True
assert player_tags.read_preferences('character-two') == {}

# Users may still create their own classifications with those names.
friend = player_tags.create_category('Ami', '#69c37b')
assert not friend['builtin'] and friend['id'] not in ('friend', 'rival')
assert player_tags.set_preference('game', 'New player', [friend['id']], False)['categories'] == [friend['id']]
assert player_tags.annotate([{'steam':{'id':'76561198000000001'}, 'steam_friend':True}])[0]['categories'] == ['steam_friend']
