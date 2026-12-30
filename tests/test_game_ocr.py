"""OCR parity and failure recovery without game data or tracker databases."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from pytesseract import pytesseract

from application import game_ocr
from application.locale_catalog import classify, messages, tracker_notifications
from application.runtime_paths import tesseract_path, RESOURCE_DIR
from tests.test_coinvader_sightings import load_sightings
from tests.test_ocr_runner import LOCALES, FONTS

CONFIG = '--psm 6 --oem 1'


class GameOcrTests(unittest.TestCase):
    def test_one_frame_can_confirm_named_ally_in_all_game_languages(self):
        sightings = load_sightings()
        gray = np.arange(60 * 80, dtype=np.uint8).reshape((60, 80))
        for language, catalog in messages().items():
            with self.subTest(language=language):
                notice = catalog['2600000'].replace('<?joinName?>', 'CodexAmi')
                events = classify(notice, language)
                verifier = game_ocr.ParticipantNotificationVerifier(clock=lambda: 1.0)
                read = Mock(return_value=notice)
                verified = verifier.confirm(events, language, gray, read, primary_text=notice)
                primary_canonical, alternate = verified
                self.assertEqual(primary_canonical, 'Doigt crochu allié CodexAmi invoqué.')
                self.assertEqual(alternate, primary_canonical)
                read.assert_called_once()
                self.assertFalse(np.array_equal(read.call_args.args[0], gray))
                # The actual tracker normally receives no alternate OCR. One
                # frame alone cannot pass its name-confirmation requirement.
                primary = '\n'.join(tracker_notifications(notice, language))
                tracking = sightings.SightingTracker()
                self.assertEqual(tracking.observe(primary, None, 'Arena', False, now=1, in_combat=False), [])
                tracking = sightings.SightingTracker()
                confirmed = tracking.observe(primary + '\n' + primary_canonical, alternate, 'Arena', False, now=1, in_combat=False)
                self.assertEqual(confirmed, [{'name': 'CodexAmi', 'role': 'ally', 'relation': 'ally',
                                               'mode': 'Defense', 'event': 'joined'}])

    def test_additional_read_never_accepts_a_different_or_missing_name(self):
        first = 'Doigt crochu allié Alice invoqué.'
        for second in ('Doigt crochu allié Alicia invoqué.', 'Invocation de l’allié…', '', None):
            with self.subTest(second=second):
                verifier = game_ocr.ParticipantNotificationVerifier(clock=lambda: 1.0)
                self.assertIsNone(verifier.confirm(classify(first, 'frafr'), 'frafr',
                                                   np.zeros((60, 80), dtype=np.uint8), Mock(return_value=second),
                                                   primary_text=first))

    def test_additional_read_ignores_other_events_and_never_uses_copied_text(self):
        notice = 'Doigt crochu allié Alice invoqué.'
        mixed = notice + '\nLe Doigt sanglant Enemy a envahi votre monde !'
        verifier = game_ocr.ParticipantNotificationVerifier(clock=lambda: 1.0)
        alternate = verifier.confirm(classify(notice, 'frafr'), 'frafr',
                                     np.zeros((60, 80), dtype=np.uint8), Mock(return_value=mixed), primary_text=notice)
        # A second simultaneous participant event is ambiguous, not evidence
        # that either notification was independently confirmed.
        self.assertIsNone(alternate)
        verifier = game_ocr.ParticipantNotificationVerifier(clock=lambda: 1.0)
        read = Mock(side_effect=RuntimeError('synthetic OCR failure'))
        with self.assertLogs('application.game_ocr', level='WARNING'):
            self.assertIsNone(verifier.confirm(classify(notice, 'frafr'), 'frafr',
                                               np.zeros((60, 80), dtype=np.uint8), read, primary_text=notice))
        read.assert_called_once()

    def test_additional_read_is_bounded_and_skips_regular_frames(self):
        now = [0.0]
        verifier = game_ocr.ParticipantNotificationVerifier(clock=lambda: now[0])
        image = np.zeros((60, 80), dtype=np.uint8)
        read = Mock(return_value='Doigt crochu allié Alice invoqué.')
        for _ in range(1000):
            self.assertIsNone(verifier.confirm([], 'frafr', image, read, primary_text=''))
        read.assert_not_called()
        alice = classify('Doigt crochu allié Alice invoqué.', 'frafr')
        bob = classify('Doigt crochu allié Bob invoqué.', 'frafr')
        verifier.confirm(alice, 'frafr', image, read, primary_text='Doigt crochu allié Alice invoqué.')
        self.assertEqual(read.call_count, 1)
        now[0] = .5
        verifier.confirm(bob, 'frafr', image, read, primary_text='Doigt crochu allié Bob invoqué.')
        verifier.confirm(alice, 'frafr', image, read, primary_text='Doigt crochu allié Alice invoqué.')
        self.assertEqual(read.call_count, 1)
        now[0] = 2
        verifier.confirm(alice, 'frafr', image, read, primary_text='Doigt crochu allié Alice invoqué.')
        self.assertEqual(read.call_count, 1)
        now[0] = 8
        verifier.confirm(alice, 'frafr', image, read, primary_text='Doigt crochu allié Alice invoqué.')
        self.assertEqual(read.call_count, 2)

    def test_failed_additional_read_can_retry_after_global_throttle(self):
        now = [0.0]
        verifier = game_ocr.ParticipantNotificationVerifier(clock=lambda: now[0])
        image = np.zeros((60, 80), dtype=np.uint8)
        notice = 'Le Doigt sanglant Enemy a envahi votre monde !'
        events = classify(notice, 'frafr')
        read = Mock(side_effect=['', notice])
        self.assertIsNone(verifier.confirm(events, 'frafr', image, read, primary_text=notice))
        now[0] = .5
        self.assertIsNone(verifier.confirm(events, 'frafr', image, read, primary_text=notice))
        self.assertEqual(read.call_count, 1)
        now[0] = 1.0
        self.assertEqual(verifier.confirm(events, 'frafr', image, read, primary_text=notice), (notice, notice))
        now[0] = 2.0
        self.assertIsNone(verifier.confirm(events, 'frafr', image, read, primary_text=notice))
        self.assertEqual(read.call_count, 2)

    def test_hunter_notifications_are_confirmed_independently_in_all_game_languages(self):
        image = np.zeros((60, 80), dtype=np.uint8)
        sightings = load_sightings()
        for language, catalog in messages().items():
            for ident in ('2600304', '2602304', '2602354'):
                if ident not in catalog:
                    continue
                with self.subTest(language=language, identifier=ident):
                    notice = catalog[ident].replace('<?joinName?>', 'CodexHunter')
                    events = classify(notice, language)
                    verifier = game_ocr.ParticipantNotificationVerifier(clock=lambda: 1.0)
                    primary, secondary = verifier.confirm(events, language, image, Mock(return_value=notice),
                                                         primary_text=notice)
                    observed = sightings.SightingTracker().observe(primary, secondary, 'Defense', True, now=1)
                    self.assertEqual(len(observed), 1)
                    self.assertEqual((observed[0]['name'], observed[0]['role'], observed[0]['relation']),
                                     ('CodexHunter', 'hunter', 'ally'))
                    self.assertEqual(observed[0]['event'], 'joined')
                    verifier = game_ocr.ParticipantNotificationVerifier(clock=lambda: 1.0)
                    altered = notice.replace('CodexHunter', 'DifferentHunter')
                    self.assertIsNone(verifier.confirm(events, language, image, Mock(return_value=altered),
                                                       primary_text=notice))

    def test_primary_catalog_recognition_survives_french_missing_whitespace(self):
        sightings = load_sightings().SightingTracker()
        primary = 'Doigtcrochuallié Alice invoqué.'
        events = classify(primary, 'frafr')
        self.assertTrue(events)
        self.assertEqual(sightings.observe(primary, None, 'Arena', False, now=1, in_combat=False), [])
        verifier = game_ocr.ParticipantNotificationVerifier(clock=lambda: 1.0)
        first, second = verifier.confirm(events, 'frafr', np.zeros((60, 80), dtype=np.uint8),
                                         Mock(return_value='Doigt crochu allié Alice invoqué.'), primary_text=primary)
        observed = sightings.observe(primary + '\n' + first, second, 'Arena', False, now=2, in_combat=False)
        self.assertEqual(len(observed), 1)
        self.assertEqual((observed[0]['name'], observed[0]['role']), ('Alice', 'ally'))

    def test_departures_are_independently_confirmed_in_all_game_languages(self):
        for language, catalog in messages().items():
            for ident in ('2630000', '2632000', '2640000', '2642000'):
                with self.subTest(language=language, identifier=ident):
                    notice = catalog[ident].replace('<?leaveName?>', 'CodexAmi')
                    events = classify(notice, language)
                    verifier = game_ocr.ParticipantNotificationVerifier(clock=lambda: 1.0)
                    primary, secondary = verifier.confirm(events, language, np.zeros((60, 80), dtype=np.uint8),
                                                         Mock(return_value=notice), primary_text=notice)
                    observed = load_sightings().SightingTracker().observe(primary, secondary, 'Defense', True, now=1)
                    self.assertEqual(len(observed), 1)
                    self.assertEqual(observed[0]['name'], 'CodexAmi')
                    self.assertEqual(observed[0]['role'], 'ally')
                    self.assertEqual(observed[0]['event'], 'left' if ident.startswith('263') else 'dismissed')

    def test_defense_invaders_are_independently_confirmed_in_all_game_languages(self):
        for language, catalog in messages().items():
            for ident in ('2600200', '2600210', '2602200', '2602210', '2602250', '2602260'):
                with self.subTest(language=language, identifier=ident):
                    notice = catalog[ident].replace('<?joinName?>', 'CodexInvader')
                    events = classify(notice, language)
                    verifier = game_ocr.ParticipantNotificationVerifier(clock=lambda: 1.0)
                    primary, secondary = verifier.confirm(events, language, np.zeros((60, 80), dtype=np.uint8),
                                                         Mock(return_value=notice), primary_text=notice)
                    observed = load_sightings().SightingTracker().observe(primary, secondary, 'Defense', True, now=1)
                    self.assertEqual(len(observed), 1)
                    self.assertEqual((observed[0]['name'], observed[0]['role'], observed[0]['event']),
                                     ('CodexInvader', 'invader', 'invaded'))

    def test_optional_ocr_timeout_discards_worker_and_never_uses_its_late_reply(self):
        worker = Mock()
        worker.recognize.side_effect = [{'text': ['first']}, TimeoutError('synthetic timeout'),
                                        {'text': ['late']}]
        session = game_ocr.GameOcrSession(worker_factory=Mock(return_value=worker))
        gray = np.zeros((20, 40), dtype=np.uint8)
        with patch.object(game_ocr.ocr_runner, 'image_to_data', return_value={'text': ['next']}) as cli:
            self.assertEqual(session.image_to_data(gray, lang='fra', config=CONFIG), {'text': ['first']})
            self.assertIsNone(session.confirmation_image_to_data(gray, lang='fra', config=CONFIG))
            self.assertTrue(session.failed)
            worker.close.assert_called_once()
            self.assertIsNone(session.worker)
            self.assertEqual(worker.recognize.call_args.kwargs['timeout'], .75)
            self.assertEqual(session.image_to_data(gray, lang='fra', config=CONFIG), {'text': ['next']})
            self.assertEqual(worker.recognize.call_count, 2)
            cli.assert_called_once()

    def test_worker_failure_retries_same_frame_with_cli_once_and_latches_fallback(self):
        worker, factory = Mock(), Mock()
        factory.return_value = worker
        worker.recognize.side_effect = OSError('worker_crashed')
        pixels = np.full((20, 40), 125, dtype=np.uint8)
        with patch.object(game_ocr.ocr_runner, 'image_to_data', return_value={'text': ['fallback']}) as cli:
            with game_ocr.GameOcrSession(factory) as session:
                self.assertEqual(session.image_to_data(pixels, lang='fra', config=CONFIG), {'text': ['fallback']})
                session.image_to_data(pixels, lang='fra', config=CONFIG)
                self.assertTrue(session.failed)
            self.assertEqual(factory.call_count, 1)
            worker.close.assert_called_once()
            self.assertEqual(cli.call_count, 2)
            self.assertIs(cli.call_args.args[0], pixels)

    def test_fresh_ocr_worker_restarts_once_after_temporary_failure(self):
        first, replacement = Mock(), Mock()
        first.recognize.side_effect = OSError('ocr_worker_failed')
        replacement.recognize.side_effect = [{'text': ['new']}, EOFError()]
        factory = Mock(side_effect=[first, replacement])
        image = np.zeros((20, 40), dtype=np.uint8)
        now = [0]
        with patch.object(game_ocr.time, 'monotonic', side_effect=lambda: now[0]), \
             patch.object(game_ocr.error_log, 'record_diagnostic'), \
             patch.object(game_ocr.ocr_runner, 'image_to_data', return_value={'text': ['cli']}), \
             game_ocr.GameOcrSession(factory) as session:
            for moment, expected in [(0, 'cli'), (9, 'cli'), (10, 'new'), (11, 'cli'), (100, 'cli')]:
                now[0] = moment
                self.assertEqual(session.image_to_data(image, lang='fra', config=CONFIG)['text'], [expected])
        self.assertEqual(factory.call_count, 2)
        first.close.assert_called_once()
        replacement.close.assert_called_once()

    def test_language_changes_release_old_model_and_close_also_on_exceptions(self):
        factory = Mock(side_effect=[Mock(), Mock()])
        with self.assertRaisesRegex(RuntimeError, 'stop'):
            with game_ocr.GameOcrSession(factory) as session:
                session.image_to_data(np.zeros((10, 20), dtype=np.uint8), lang='fra', config=CONFIG)
                old = session.worker
                session.image_to_data(np.zeros((10, 20), dtype=np.uint8), lang='eng', config=CONFIG)
                old.close.assert_called_once()
                last = session.worker
                raise RuntimeError('stop')
        last.close.assert_called_once()

    def test_emergency_override_and_other_configs_keep_existing_reader(self):
        factory = Mock(side_effect=AssertionError('must not start'))
        with game_ocr.GameOcrSession(factory) as session, \
             patch.object(game_ocr.ocr_runner, 'image_to_data', return_value={}) as cli:
            with patch.dict(os.environ, {'ELDEN_TRACKER_OCR_BACKEND': 'cli'}):
                session.image_to_data(np.zeros((10, 20), dtype=np.uint8), lang='fra', config=CONFIG)
            session.image_to_data(np.zeros((10, 20), dtype=np.uint8), lang='fra', config='--psm 7')
        self.assertEqual(cli.call_count, 2)

    @unittest.skipUnless(Path(tesseract_path()).with_name('libtesseract-5.5.dll').is_file(), 'Native OCR unavailable')
    def test_native_parity_for_all_game_languages_and_consecutive_frames(self):
        with tempfile.TemporaryDirectory(prefix='tracker-ocr-parity-') as directory, \
             patch.dict(os.environ, {'APPDATA': directory, 'LOCALAPPDATA': directory,
                                     'TESSDATA_PREFIX': str(RESOURCE_DIR / 'locales/tessdata')}), \
             patch.object(pytesseract, 'tesseract_cmd', tesseract_path()), \
             game_ocr.GameOcrSession() as session:
            for locale, model, font in LOCALES:
                with self.subTest(locale=locale):
                    for text in (messages()[locale]['arena:88050'], '', messages()[locale]['arena:88050']):
                        image = Image.new('RGB', (1100, 160), '#333333')
                        ImageDraw.Draw(image).text((20, 40), text, fill='white',
                                                   font=ImageFont.truetype(str(FONTS / font), 38))
                        gray = cv2.cvtColor(np.array(image), cv2.COLOR_RGB2GRAY)
                        expected = game_ocr.ocr_runner.image_to_data(gray, lang=model, config=CONFIG)
                        actual = session.image_to_data(gray, lang=model, config=CONFIG)
                        self.assertFalse(session.failed, 'Test must exercise native OCR, not fallback')
                        self.assertIsNotNone(session.worker)
                        self.assertEqual(actual, expected)
            self.assertEqual(list(Path(directory).rglob('*.db')), [])

    @unittest.skipUnless(Path(tesseract_path()).with_name('libtesseract-5.5.dll').is_file(), 'Native OCR unavailable')
    def test_killed_worker_falls_back_without_losing_current_image(self):
        with tempfile.TemporaryDirectory(prefix='tracker-ocr-crash-') as directory, \
             patch.dict(os.environ, {'APPDATA': directory, 'LOCALAPPDATA': directory,
                                     'TESSDATA_PREFIX': str(RESOURCE_DIR / 'locales/tessdata')}), \
             patch.object(pytesseract, 'tesseract_cmd', tesseract_path()), \
             game_ocr.GameOcrSession() as session:
            gray = np.full((50, 100), 255, dtype=np.uint8)
            expected = session.image_to_data(gray, lang='eng', config=CONFIG)
            self.assertFalse(session.failed)
            session.worker.process.terminate()
            session.worker.process.wait(timeout=3)
            self.assertEqual(session.image_to_data(gray, lang='eng', config=CONFIG), expected)
            self.assertTrue(session.failed)
            self.assertIsNone(session.worker)

    def test_stalled_worker_times_out_including_blocked_pipe(self):
        with patch.object(game_ocr.OcrWorker, '_exchange', return_value=None), \
             patch.object(game_ocr.subprocess, 'Popen') as launch:
            launch.return_value.poll.return_value = None
            worker = game_ocr.OcrWorker('fra')
            try:
                with self.assertRaisesRegex(OSError, 'timeout'):
                    worker.recognize(np.zeros((20, 40), dtype=np.uint8), timeout=.01)
            finally:
                worker.close()
            launch.return_value.terminate.assert_called_once()


if __name__ == '__main__':
    unittest.main()
