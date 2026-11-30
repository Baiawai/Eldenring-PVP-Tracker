"""Local, opt-in sounds for recognized PvP events."""
from contextlib import closing
from pathlib import Path
import sqlite3
import threading

KINDS = ('defense_invader', 'arena_assembled', 'invasion_started')
SOUNDS = ('bell', 'chime', 'horn')
DEFAULT_SOUND = 'bell'


def _database():
    from application.init import database_setting
    return database_setting


def load():
    result = {kind: False for kind in KINDS}
    result['sound'] = DEFAULT_SOUND
    with closing(sqlite3.connect(_database(), timeout=10)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sound_notifications'").fetchone():
            return result
        for key, value in db.execute('SELECT name, value FROM sound_notifications'):
            if key in KINDS:
                result[key] = value == '1'
            elif key == 'sound' and value in SOUNDS:
                result[key] = value
    return result


def save(name, value):
    if name in KINDS and type(value) is bool:
        encoded = '1' if value else '0'
    elif name == 'sound' and value in SOUNDS:
        encoded = value
    else:
        raise ValueError('Invalid sound notification setting')
    with closing(sqlite3.connect(_database(), timeout=10)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS sound_notifications (name TEXT PRIMARY KEY, value TEXT NOT NULL)')
        db.execute('INSERT INTO sound_notifications(name,value) VALUES (?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value', (name, encoded))


def play(sound):
    """Play a bundled sound through Windows, independently of browser tabs."""
    if sound not in SOUNDS:
        raise ValueError('Invalid notification sound')
    import winsound
    from application.runtime_paths import RESOURCE_DIR
    path = RESOURCE_DIR.parent / 'static' / ('notification-' + sound + '.wav')
    if not path.is_file():
        raise FileNotFoundError('Notification sound is unavailable')
    winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)


def notify(kind):
    if kind not in KINDS:
        return
    def worker():
        try:
            settings = load()
            if settings[kind]:
                play(settings['sound'])
        except Exception:
            # An optional sound must not interrupt capture or game detection.
            pass
    try:
        threading.Thread(target=worker, name='pvp-sound', daemon=True).start()
    except RuntimeError:
        pass
