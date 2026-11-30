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
from application.locale_catalog import messages
from application.runtime_paths import tesseract_path, RESOURCE_DIR
from tests.test_ocr_runner import LOCALES, FONTS

CONFIG = '--psm 6 --oem 1'


class GameOcrTests(unittest.TestCase):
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
