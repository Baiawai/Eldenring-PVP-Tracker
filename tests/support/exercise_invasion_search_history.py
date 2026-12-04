"""Follow synthetic search OCR through the real event queue and SQLite history."""
import os
from pathlib import Path
import sqlite3
import sys
import types
import webbrowser
from unittest.mock import patch

import numpy as np


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from application import runtime_paths

# APPDATA is isolated by the parent test; development images must also be
# redirected explicitly because their default location is the source tree.
images = Path(os.environ['APPDATA']) / 'test-runtime-images'
images.mkdir(parents=True, exist_ok=True)
runtime_paths.image_dir = lambda: images
image = images / 'frame.jpg'
image.write_bytes(b'synthetic')
webbrowser.open_new = lambda *args, **kwargs: True
module = types.ModuleType('__main__')
module.__file__ = str(ROOT / 'ELDENRING_Tracker.py')
module.__dict__['__name__'] = 'isolated_invasion_search_history_test'
sys.modules['__main__'] = module
exec(compile(Path(module.__file__).read_bytes(), module.__file__, 'exec'), module.__dict__)

from application import functions as f, init
from application.secur import decrypt_value

grey = np.zeros((12, 12), dtype=np.uint8)
near = "Vous tentez d'envahir un autre monde… (Étendue : proches uniquement)"
wide = "Vous tentez d'envahir un autre monde… (Étendue : proches/distants)"
f.game_locale, f.langue_select = 'frafr', 'fra'
f.mode_select, f.mode_detected, f.fight = 'Arena', False, False
f.invasion_phase = f.invasion_search_extent = f.invasion_search_history_id = None
f.invasion_search_visibility.reset()
f.tracking_events.clear()


def rows():
    with sqlite3.connect(init.database_capture, uri=True) as db:
        return [(ident, mode, decrypt_value(message).decode('utf-8'))
                for ident, mode, message in db.execute(
                    'SELECT id, mode, message FROM detection_history ORDER BY id')]


with patch.object(f.time, 'monotonic') as clock, \
     patch.object(f.tracker_overlay_event, 'publish_html'):
    def read_at(now, text):
        clock.return_value = now
        f.process_game_text(text, str(image), grey)

    read_at(0, near)
    initial = rows()
    assert len(initial) == 1, initial
    ident = initial[0][0]
    assert initial[0][1:] == ('Invasion', "Vous tentez d'envahir un autre monde · Étendue : proches uniquement")
    assert f.invasion_search_history_id == ident
    for now in (1, 3, 6):
        read_at(now, '')
    assert f.invasion_phase == 'search_absent'
    read_at(7, near)
    assert f.invasion_phase == 'search'
    assert rows() == initial
    assert f.invasion_search_history_id == ident
    assert [text.split('-->')[0] + '-->' for _, text in f.tracking_events] == ['<!--search-start-->']

    # A later changed extent updates that exact event, even after another
    # sustained OCR gap, rather than inserting a second history row.
    for now in (8, 10, 13):
        read_at(now, '')
    read_at(14, wide)
    updated = rows()
    assert updated == [(ident, 'Invasion', "Vous tentez d'envahir un autre monde · Étendue : proches et distants")], updated
    assert f.invasion_search_history_id == ident
    assert [text.split('-->')[0] + '-->' for _, text in f.tracking_events] == [
        '<!--search-start-->', '<!--search-update-->']
