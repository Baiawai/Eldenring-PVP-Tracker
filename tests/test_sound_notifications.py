"""Sound preferences and playback use isolated settings and no audio device."""
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from application import sound_notifications as sounds


class SoundNotificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.database = Path(self.temp.name) / 'settings.db'
        patcher = patch.object(sounds, '_database', return_value=str(self.database))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_defaults_and_independent_settings_persist(self):
        self.assertEqual(sounds.load(), {'defense_invader': False, 'arena_assembled': False,
                                        'invasion_started': False, 'sound': 'bell'})
        sounds.save('defense_invader', True)
        sounds.save('arena_assembled', True)
        sounds.save('sound', 'chime')
        self.assertEqual(sounds.load(), {'defense_invader': True, 'arena_assembled': True,
                                        'invasion_started': False, 'sound': 'chime'})
        for key, value in [('sound', 'unknown'), ('other', True), ('arena_assembled', 1), ('../x', True)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                sounds.save(key, value)

    def test_only_enabled_event_plays_the_selected_sound(self):
        sounds.save('invasion_started', True)
        sounds.save('sound', 'horn')
        played = threading.Event()
        calls = []
        def play(sound):
            calls.append(sound)
            played.set()
        with patch.object(sounds, 'play', side_effect=play):
            sounds.notify('invasion_started')
            self.assertTrue(played.wait(2))
        self.assertEqual(calls, ['horn'])
        self.assertFalse(sounds.load()['arena_assembled'])

    def test_disabled_event_does_not_play(self):
        class ImmediateThread:
            def __init__(self, *, target, **kwargs):
                self.target = target
            def start(self):
                self.target()
        with patch.object(sounds.threading, 'Thread', ImmediateThread), patch.object(sounds, 'play') as play:
            sounds.notify('defense_invader')
            play.assert_not_called()

    def test_play_uses_only_packaged_files(self):
        calls = []
        fake = SimpleNamespace(SND_FILENAME=1, SND_ASYNC=2, SND_NODEFAULT=4,
                               PlaySound=lambda path, flags: calls.append((path, flags)))
        with patch.dict(sys.modules, {'winsound': fake}):
            for sound in sounds.SOUNDS:
                sounds.play(sound)
            with self.assertRaises(ValueError):
                sounds.play('../../other')
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(Path(path).is_file() and flags == 7 for path, flags in calls))


if __name__ == '__main__':
    unittest.main()
