import threading
import unittest
from itertools import chain, repeat
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image

from application import defense_death_ocr as death
from application.locale_catalog import messages


class DefenseDeathOcrTests(unittest.TestCase):
    def setUp(self):
        self.frame = Image.new('RGB', (1920, 1080), 'black')
        self.now = 0.0

    def advance(self, observer, session=1):
        result = observer.update(self.frame, session, 'frafr', 'fra')
        if observer._thread:
            observer._thread.join(timeout=3)
        self.now += .8
        return result

    def test_exact_banner_all_languages_and_unrelated_prose(self):
        for language, catalog in messages().items():
            banner = catalog['game:331305']
            with self.subTest(language=language):
                self.assertTrue(death.death_banner_matches(banner, language))
                self.assertFalse(death.death_banner_matches('prefix ' + banner + ' suffix', language))
        self.assertFalse(death.death_banner_matches('Le Doigt sanglant est mort', 'frafr'))
        self.assertTrue(death.death_banner_matches('SEL MORTO', 'itait'))
        self.assertFalse(death.death_banner_matches('prefix SEL MORTO', 'itait'))
        self.assertFalse(death.death_banner_matches('SEL MORTO', 'frafr'))

    def test_center_uses_full_frame_not_notification_region(self):
        self.assertEqual(death.central_crop(self.frame).size, (1613, 389))
        with self.assertRaises(ValueError):
            death.central_crop(Image.new('RGB', (5, 5)))

    def test_screen_fallback_uses_only_validated_off_center_game_client(self):
        frame = SimpleNamespace(backend='screen', image=self.frame)
        display = {'x': -1920, 'y': 0, 'width': 1920, 'height': 1080}
        client = {'client': [-1800, 100, -600, 900]}
        cropped = death.game_frame_for_death(frame, display, client)
        self.assertEqual(cropped.size, (1200, 800))
        self.assertIsNone(death.game_frame_for_death(frame, display, {'client': [-2000, 100, -600, 900]}))
        self.assertIsNone(death.game_frame_for_death(frame, display, None))
        self.assertIsNone(death.game_frame_for_death(frame, {'x': 0, 'y': 0, 'width': 100, 'height': 100}, client))
        frame.backend = 'wgc'
        self.assertIs(death.game_frame_for_death(frame, None, None), self.frame)

    def test_english_banner_uses_english_ocr_in_non_latin_game_locales(self):
        for language in ('jpnjp', 'korkr', 'thath', 'zhocn', 'zhotw'):
            with self.subTest(language=language):
                self.assertEqual(messages()[language]['game:331305'], 'YOU DIED')
                self.assertEqual(death.banner_language_model(language, 'nonlatin'), 'eng')
        self.assertEqual(death.banner_language_model('frafr', 'fra'), 'fra')

    def test_detects_consistent_readings_once(self):
        samples = iter(['', '', 'VOUS AVEZ PÉRI', 'VOUS AVEZ PÉRI'])
        observer = death.DefenseDeathObserver(reader=lambda *_: next(samples), clock=lambda: self.now)
        self.addCleanup(observer.close)
        self.assertEqual([self.advance(observer) for _ in range(5)], [False, False, False, False, True])
        self.assertFalse(self.advance(observer))

    def test_fast_death_and_session_changes_require_two_new_readings(self):
        observer = death.DefenseDeathObserver(reader=lambda *_: 'VOUS AVEZ PÉRI', clock=lambda: self.now)
        self.addCleanup(observer.close)
        self.assertEqual([self.advance(observer) for _ in range(3)], [False, False, True])
        self.assertEqual([self.advance(observer, session=2) for _ in range(3)], [False, False, True])

    def test_waiting_death_requires_clear_banner_before_repeat_even_across_suspend(self):
        banner = death.ConfirmedBanner('VOUS AVEZ PÉRI')
        samples = chain([banner, banner, banner, banner, '', '', banner], repeat(''))
        observer = death.DefenseDeathObserver(reader=lambda *_: next(samples), clock=lambda: self.now)
        self.addCleanup(observer.close)
        waiting = death.WAITING_DEFENSE
        self.assertFalse(self.advance(observer, waiting))  # starts first read
        self.assertTrue(self.advance(observer, waiting))   # first death
        self.assertFalse(self.advance(observer, waiting))  # still displayed
        observer.suspend()  # temporary capture loss must not duplicate it
        self.assertFalse(self.advance(observer, waiting))
        self.assertFalse(self.advance(observer, waiting))  # still displayed
        self.assertFalse(self.advance(observer, waiting))  # first clear read
        self.assertFalse(self.advance(observer, waiting))  # second clear read
        self.assertTrue(self.advance(observer, waiting))     # a new death

    def test_finished_combat_banner_is_not_replayed_as_idle_death(self):
        banner = death.ConfirmedBanner('VOUS AVEZ PÉRI')
        samples = chain([banner, banner, '', '', banner], repeat(''))
        observer = death.DefenseDeathObserver(reader=lambda *_: next(samples), clock=lambda: self.now)
        self.addCleanup(observer.close)
        self.assertFalse(self.advance(observer, 123))
        self.assertTrue(self.advance(observer, 123))  # scored combat defeat
        observer.combat_finished()
        waiting = death.WAITING_DEFENSE
        self.assertFalse(self.advance(observer, waiting))
        self.assertFalse(self.advance(observer, waiting))  # old banner still visible
        self.assertFalse(self.advance(observer, waiting))
        self.assertFalse(self.advance(observer, waiting))  # banner cleared
        self.assertTrue(self.advance(observer, waiting))   # later independent death

    def test_first_positive_starts_confirmation_without_idle_delay(self):
        calls = []
        def reader(*_):
            calls.append(True)
            return 'VOUS AVEZ PÉRI'
        observer = death.DefenseDeathObserver(reader=reader, clock=lambda: self.now)
        self.addCleanup(observer.close)
        self.assertFalse(observer.update(self.frame, 1, 'frafr', 'fra'))
        observer._thread.join(timeout=3)
        self.now = .1  # less than the normal .7 second idle interval
        self.assertFalse(observer.update(self.frame, 1, 'frafr', 'fra'))
        observer._thread.join(timeout=3)
        self.assertEqual(len(calls), 2)
        self.now = .2
        self.assertTrue(observer.update(self.frame, 1, 'frafr', 'fra'))

    def test_brief_missing_frame_preserves_only_the_same_live_session(self):
        observer = death.DefenseDeathObserver(reader=lambda *_: 'VOUS AVEZ PÉRI', clock=lambda: self.now)
        self.addCleanup(observer.close)
        self.assertFalse(observer.update(self.frame, 1, 'frafr', 'fra'))
        observer._thread.join(timeout=3)
        generation = observer._generation
        self.now = .2
        observer.missing_frame(1, 'frafr')
        self.assertEqual(observer._generation, generation)
        self.assertFalse(observer.update(self.frame, 1, 'frafr', 'fra'))
        observer._thread.join(timeout=3)
        self.now = .3
        self.assertTrue(observer.update(self.frame, 1, 'frafr', 'fra'))

        other = death.DefenseDeathObserver(reader=lambda *_: 'VOUS AVEZ PÉRI', clock=lambda: self.now)
        self.addCleanup(other.close)
        other.update(self.frame, 1, 'frafr', 'fra')
        other._thread.join(timeout=3)
        generation = other._generation
        other.missing_frame(2, 'frafr')
        self.assertGreater(other._generation, generation)
        self.assertIsNone(other._completed)
        other.update(self.frame, 2, 'frafr', 'fra')
        other._thread.join(timeout=3)
        self.now += 1.2  # notification OCR may itself take longer than the gap limit
        other.missing_frame(2, 'frafr')
        self.assertIsNotNone(other._completed)
        self.now += .76
        other.missing_frame(2, 'frafr')
        self.assertIsNone(other._completed)

    def test_returned_frame_after_long_gap_discards_previous_result(self):
        observer = death.DefenseDeathObserver(reader=lambda *_: death.ConfirmedBanner('VOUS AVEZ PÉRI'),
                                             clock=lambda: self.now)
        self.addCleanup(observer.close)
        self.assertFalse(observer.update(self.frame, 1, 'frafr', 'fra'))
        observer._thread.join(timeout=3)
        self.now = .2
        observer.missing_frame(1, 'frafr')
        self.now = 1.2
        self.assertFalse(observer.update(self.frame, 1, 'frafr', 'fra'))
        self.assertFalse(observer.confirmation_fresh(1, 'frafr'))

    def test_suspend_discards_pending_ocr_and_partial_evidence(self):
        entered, release = threading.Event(), threading.Event()
        def delayed(*_):
            entered.set()
            release.wait(2)
            return 'VOUS AVEZ PÉRI'
        observer = death.DefenseDeathObserver(reader=delayed, clock=lambda: self.now)
        self.addCleanup(observer.close)
        observer.update(self.frame, 1, 'frafr', 'fra')
        self.assertTrue(entered.wait(1))
        observer.suspend()
        release.set()
        observer._thread.join(timeout=3)
        self.assertIsNone(observer._completed)
        self.assertFalse(self.advance(observer, session=2))

    def test_error_or_stale_result_breaks_the_positive_sequence(self):
        samples = iter(['VOUS AVEZ PÉRI', RuntimeError('synthetic OCR failure'),
                        'VOUS AVEZ PÉRI', 'VOUS AVEZ PÉRI'])
        def reader(*_):
            value = next(samples)
            if isinstance(value, Exception):
                raise value
            return value
        observer = death.DefenseDeathObserver(reader=reader, clock=lambda: self.now)
        self.addCleanup(observer.close)
        with self.assertLogs('application.defense_death_ocr', level='WARNING'):
            self.assertEqual([self.advance(observer) for _ in range(5)], [False, False, False, False, True])

        other = death.DefenseDeathObserver(reader=lambda *_: 'VOUS AVEZ PÉRI', clock=lambda: self.now)
        self.addCleanup(other.close)
        self.assertFalse(self.advance(other))
        self.assertFalse(self.advance(other))
        self.now += 10
        self.assertFalse(self.advance(other))
        self.assertEqual(other._positive, 0)
        self.assertFalse(self.advance(other))

    def test_new_combat_and_expired_results_never_match(self):
        observer = death.DefenseDeathObserver(reader=lambda *_: '', clock=lambda: self.now)
        self.addCleanup(observer.close)
        self.advance(observer)
        self.now += 10
        self.assertFalse(self.advance(observer))
        self.assertEqual(observer._positive, 0)
        self.assertFalse(self.advance(observer, session=2))
        self.assertEqual(observer._positive, 0)

    def test_red_preprocessing_has_neutral_fallback(self):
        image = Image.new('RGB', (40, 20), (10, 10, 10))
        image.putpixel((10, 10), (200, 15, 15))
        with patch.object(death.ocr_runner, 'bounded_image_to_string', side_effect=['', 'VOUS AVEZ PÉRI', '']) as read:
            self.assertEqual(death.read_banner(image, 'fra', 'frafr'), 'VOUS AVEZ PÉRI')
        first = read.call_args_list[0].args[0]
        self.assertEqual(first.dtype, np.uint8)
        self.assertGreater(int(first[10, 10]), int(first[0, 0]))
        self.assertEqual(read.call_count, 2)
        self.assertTrue(all(call.kwargs['config'] == '--psm 7 --oem 1'
                            for call in read.call_args_list))

    def test_same_frame_confirmation_requires_agreement_and_distinct_preprocessing(self):
        image = Image.new('RGB', (160, 80), (20, 20, 20))
        for x in range(40, 120):
            for y in range(20, 60):
                image.putpixel((x, y), (160, 10, 10))
        with patch.object(death.ocr_runner, 'bounded_image_to_string',
                          side_effect=['VOUS AVEZ PÉRI', 'VOUS AVEZ PÉRI']) as read:
            result = death.read_banner(image, 'fra', 'frafr')
        self.assertIsInstance(result, death.ConfirmedBanner)
        self.assertFalse(np.array_equal(read.call_args_list[0].args[0], read.call_args_list[1].args[0]))
        self.assertTrue(all(call.kwargs['config'] == '--psm 7 --oem 1'
                            for call in read.call_args_list))
        for second in ('other text', RuntimeError('synthetic OCR error')):
            with self.subTest(second=second), patch.object(death.ocr_runner, 'bounded_image_to_string',
                                                           side_effect=['VOUS AVEZ PÉRI', second]):
                result = death.read_banner(image, 'fra', 'frafr')
                self.assertEqual(result, 'VOUS AVEZ PÉRI')
                self.assertNotIsInstance(result, death.ConfirmedBanner)

    def test_same_frame_confirmation_fires_once_only_for_current_session(self):
        observer = death.DefenseDeathObserver(reader=lambda *_: death.ConfirmedBanner('VOUS AVEZ PÉRI'),
                                             clock=lambda: self.now)
        self.addCleanup(observer.close)
        self.assertFalse(observer.update(self.frame, 1, 'frafr', 'fra'))
        observer._thread.join(timeout=3)
        self.now = .1
        self.assertTrue(observer.update(self.frame, 1, 'frafr', 'fra'))
        self.now = .2
        self.assertFalse(observer.update(self.frame, 1, 'frafr', 'fra'))

    def test_completed_read_can_be_polled_without_another_frame_and_expires(self):
        observer = death.DefenseDeathObserver(reader=lambda *_: death.ConfirmedBanner('VOUS AVEZ PÉRI'),
                                             clock=lambda: self.now)
        self.addCleanup(observer.close)
        self.assertFalse(observer.update(self.frame, 1, 'frafr', 'fra'))
        observer._thread.join(timeout=3)
        self.now = 1.2
        self.assertFalse(observer.poll(2, 'frafr'))
        self.assertTrue(observer.poll(1, 'frafr'))
        self.assertTrue(observer.confirmation_fresh(1, 'frafr'))
        self.assertFalse(observer.poll(1, 'frafr'))
        self.now = 4.1
        self.assertFalse(observer.confirmation_fresh(1, 'frafr'))

    def test_diagnostic_contains_only_counts_and_no_ocr_content(self):
        observer = death.DefenseDeathObserver(reader=lambda *_: death.ConfirmedBanner('VOUS AVEZ PÉRI'),
                                             clock=lambda: self.now)
        self.addCleanup(observer.close)
        observer.update(self.frame, 1, 'frafr', 'fra')
        observer._thread.join(timeout=3)
        self.now = .2
        self.assertTrue(observer.poll(1, 'frafr'))
        observer.suspend(reason='overlay')
        data = observer.diagnostic()
        self.assertEqual(data['frames'], 1)
        self.assertEqual(data['reads_positive'], 1)
        self.assertEqual(data['same_frame_confirmed'], 1)
        self.assertEqual(data['detections'], 1)
        self.assertEqual(data['overlay_suspensions'], 1)
        self.assertTrue(all(type(value) in (int, bool) for value in data.values()))

    def test_diagnostic_distinguishes_timeout_from_other_ocr_errors(self):
        failures = iter((RuntimeError('Tesseract process timeout'),
                         OSError('synthetic private details')))
        def reader(*_):
            raise next(failures)
        observer = death.DefenseDeathObserver(reader=reader, clock=lambda: self.now)
        self.addCleanup(observer.close)
        with self.assertLogs('application.defense_death_ocr', level='WARNING') as logs:
            observer.update(self.frame, 1, 'frafr', 'fra')
            observer._thread.join(timeout=3)
            self.now = 1
            observer.update(self.frame, 1, 'frafr', 'fra')
            observer._thread.join(timeout=3)
        data = observer.diagnostic()
        self.assertEqual(data['read_errors'], 2)
        self.assertEqual(data['read_timeouts'], 1)
        self.assertEqual(data['read_other_errors'], 1)
        self.assertNotIn('private details', str(data))
        self.assertNotIn('private details', str(logs.output))

    def test_busy_reader_keeps_a_brief_banner_and_preserves_result_order(self):
        started, release = threading.Event(), threading.Event()
        calls = []
        def reader(image, *_):
            value = image.getpixel((0, 0))[0]
            calls.append(value)
            if len(calls) == 1:
                started.set()
                self.assertTrue(release.wait(3))
            return death.ConfirmedBanner('VOUS AVEZ PÉRI') if value == 1 else ''
        observer = death.DefenseDeathObserver(reader=reader, clock=lambda: self.now)
        self.addCleanup(observer.close)
        empty = Image.new('RGB', (40, 40), (0, 0, 0))
        banner = Image.new('RGB', (40, 40), (1, 0, 0))
        observer.update(empty, 1, 'frafr', 'fra')
        self.assertTrue(started.wait(1))
        self.now = .1
        observer.update(banner, 1, 'frafr', 'fra')
        self.now = .2
        observer.update(empty, 1, 'frafr', 'fra')
        release.set()
        observer._thread.join(timeout=3)
        self.assertEqual(calls, [0, 1, 0])
        self.assertTrue(observer.poll(1, 'frafr'))
        self.assertFalse(observer.poll(1, 'frafr'))
        self.assertEqual(observer.diagnostic()['detections'], 1)

    def test_busy_buffer_is_bounded_and_expires_from_capture_time(self):
        started, release = threading.Event(), threading.Event()
        calls = []
        def reader(image, *_):
            calls.append(image.getpixel((0, 0))[0])
            if len(calls) == 1:
                started.set()
                self.assertTrue(release.wait(3))
            return ''
        observer = death.DefenseDeathObserver(reader=reader, clock=lambda: self.now)
        self.addCleanup(observer.close)
        observer.update(Image.new('RGB', (40, 40)), 1, 'frafr', 'fra')
        self.assertTrue(started.wait(1))
        for value in range(1, 21):
            self.now = value / 10
            observer.update(Image.new('RGB', (40, 40), (value, 0, 0)), 1, 'frafr', 'fra')
        self.assertEqual(len(observer._pending), 3)
        self.assertEqual([item[2].getpixel((0, 0))[0] for item in observer._pending], [1, 2, 20])
        self.now = 10
        release.set()
        observer._thread.join(timeout=3)
        self.assertEqual(calls, [0])
        self.assertEqual(observer.diagnostic()['buffer_expired'], 3)
        self.assertFalse(observer.poll(1, 'frafr'))

    def test_explicit_capture_time_rejects_stale_and_future_frames(self):
        calls = []
        observer = death.DefenseDeathObserver(reader=lambda *_: calls.append(True) or '', clock=lambda: self.now)
        self.addCleanup(observer.close)
        self.now = 10
        for timestamp in (5, 11, 'not a timestamp'):
            self.assertFalse(observer.update(self.frame, 1, 'frafr', 'fra', captured_at=timestamp))
        self.assertEqual(calls, [])
        self.assertEqual(observer.diagnostic()['buffer_expired'], 3)
        self.assertFalse(observer.update(self.frame, 1, 'frafr', 'fra', captured_at=9.5))
        observer._thread.join(timeout=3)
        self.assertEqual(calls, [True])
        self.assertEqual(observer._last_frame_at, 9.5)

    def test_suspension_invalidates_pending_frame_and_running_result(self):
        started, release = threading.Event(), threading.Event()
        calls = []
        def reader(image, *_):
            calls.append(image.getpixel((0, 0))[0])
            started.set()
            self.assertTrue(release.wait(3))
            return death.ConfirmedBanner('VOUS AVEZ PÉRI')
        observer = death.DefenseDeathObserver(reader=reader, clock=lambda: self.now)
        self.addCleanup(observer.close)
        observer.update(Image.new('RGB', (40, 40)), 1, 'frafr', 'fra')
        self.assertTrue(started.wait(1))
        observer.update(Image.new('RGB', (40, 40), (1, 0, 0)), 1, 'frafr', 'fra')
        observer.suspend(reason='overlay')
        release.set()
        observer._thread.join(timeout=3)
        self.assertEqual(calls, [0])
        self.assertFalse(observer._pending)
        self.assertFalse(observer.poll(1, 'frafr'))

    def test_new_session_discards_old_buffer_and_runs_new_frame(self):
        started, release = threading.Event(), threading.Event()
        calls = []
        def reader(image, *_):
            value = image.getpixel((0, 0))[0]
            calls.append(value)
            if len(calls) == 1:
                started.set()
                self.assertTrue(release.wait(3))
            return death.ConfirmedBanner('VOUS AVEZ PÉRI')
        observer = death.DefenseDeathObserver(reader=reader, clock=lambda: self.now)
        self.addCleanup(observer.close)
        observer.update(Image.new('RGB', (40, 40)), 1, 'frafr', 'fra')
        self.assertTrue(started.wait(1))
        self.now = .1
        observer.update(Image.new('RGB', (40, 40), (1, 0, 0)), 1, 'frafr', 'fra')
        self.now = .2
        observer.update(Image.new('RGB', (40, 40), (2, 0, 0)), 2, 'frafr', 'fra')
        release.set()
        observer._thread.join(timeout=3)
        self.assertEqual(calls, [0, 2])
        self.assertFalse(observer.poll(1, 'frafr'))
        self.assertTrue(observer.poll(2, 'frafr'))
        self.assertEqual(observer.diagnostic()['detections'], 1)

    def test_waiting_rearm_keeps_both_clear_reads_before_new_death(self):
        started, release = threading.Event(), threading.Event()
        calls = []
        def reader(image, *_):
            value = image.getpixel((0, 0))[0]
            calls.append(value)
            if len(calls) == 1:
                started.set()
                self.assertTrue(release.wait(3))
            return death.ConfirmedBanner('VOUS AVEZ PÉRI') if value == 1 else ''
        observer = death.DefenseDeathObserver(reader=reader, clock=lambda: self.now)
        self.addCleanup(observer.close)
        observer.combat_finished()
        waiting = death.WAITING_DEFENSE
        empty = Image.new('RGB', (40, 40))
        banner = Image.new('RGB', (40, 40), (1, 0, 0))
        observer.update(empty, waiting, 'frafr', 'fra')
        self.assertTrue(started.wait(1))
        self.now = .1
        observer.update(empty, waiting, 'frafr', 'fra')
        self.now = .2
        observer.update(banner, waiting, 'frafr', 'fra')
        release.set()
        observer._thread.join(timeout=3)
        self.assertEqual(calls, [0, 0, 1])
        self.assertTrue(observer.poll(waiting, 'frafr'))
        self.assertEqual(observer.diagnostic()['detections'], 1)

    def test_overlay_episode_counted_before_first_frame_without_repeated_counts(self):
        observer = death.DefenseDeathObserver(reader=lambda *_: '', clock=lambda: self.now)
        self.addCleanup(observer.close)
        observer.suspend(reason='overlay')
        observer.suspend(reason='overlay')
        data = observer.diagnostic()
        self.assertEqual(data['overlay_suspensions'], 1)
        self.assertEqual(data['reads_started'], 0)
        self.assertFalse(data['active'])
        observer.missing_frame(1, 'frafr')
        observer.suspend(reason='overlay')
        self.assertEqual(observer.diagnostic()['overlay_suspensions'], 2)
        observer.update(self.frame, 1, 'frafr', 'fra')
        observer._thread.join(timeout=3)
        observer.suspend(reason='overlay')
        self.assertEqual(observer.diagnostic()['overlay_suspensions'], 3)


if __name__ == '__main__':
    unittest.main()
