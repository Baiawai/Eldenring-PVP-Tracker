import time
from unittest import TestCase
from unittest.mock import Mock, patch

from application import wgc_border, wgc_capture
from tests import test_wgc_frames


class WgcBorderTests(TestCase):
    def test_allowed_permission_hides_border_by_default(self):
        status = wgc_border.request_borderless_access(build=26100, requester=lambda: True)
        self.assertEqual(status, 'allowed')
        self.assertIs(wgc_border.draw_border_for(status), False)

    def test_denied_permission_still_requests_borderless_on_supported_windows(self):
        status = wgc_border.request_borderless_access(build=26100, requester=lambda: False)
        self.assertEqual(status, 'denied')
        # Windows enforces the denial even when no border is requested. The
        # setting is ready if the user later grants permission during capture.
        self.assertIs(wgc_border.draw_border_for(status), False)

    def test_old_windows_never_calls_unsupported_api(self):
        request = Mock(side_effect=AssertionError('unsupported API called'))
        self.assertEqual(wgc_border.request_borderless_access(build=19045, requester=request), 'unsupported')
        self.assertIsNone(wgc_border.draw_border_for('unsupported'))
        request.assert_not_called()

    def test_request_errors_and_timeout_preserve_capture(self):
        for error in (ImportError(), OSError(), RuntimeError(), TimeoutError(), AttributeError()):
            with self.subTest(error=type(error).__name__):
                request = Mock(side_effect=error)
                status = wgc_border.request_borderless_access(build=26100, requester=request)
                self.assertEqual(status, 'unavailable')
                self.assertIsNone(wgc_border.draw_border_for(status))

    def test_official_borderless_request_uses_expected_access_kind_and_releases_apartment(self):
        import winrt.runtime
        from winrt.windows.graphics.capture import GraphicsCaptureAccessKind
        from winrt.windows.security.authorization.appcapabilityaccess import AppCapabilityAccessStatus
        async def granted():
            return AppCapabilityAccessStatus.ALLOWED
        access = Mock()
        access.request_access_async.side_effect = lambda kind: granted()
        with patch('winrt.windows.graphics.capture.GraphicsCaptureAccess', access), \
             patch.object(winrt.runtime, 'init_apartment') as initialize, \
             patch.object(winrt.runtime, 'uninit_apartment') as release:
            self.assertTrue(wgc_border._request())
        access.request_access_async.assert_called_once_with(GraphicsCaptureAccessKind.BORDERLESS)
        initialize.assert_called_once()
        release.assert_called_once()

    def test_waiting_for_windows_consent_does_not_trigger_five_second_failure(self):
        worker = test_wgc_frames.WgcFrameTests().worker()
        worker._frame = None
        worker._pending = True
        worker._requested = time.monotonic() - 10
        worker.border_status = 'pending'
        self.assertIsNone(worker.frame())
        worker._requested = time.monotonic() - wgc_border.ACCESS_TIMEOUT - 10
        with self.assertRaisesRegex(OSError, 'capture_frame_timeout'):
            worker.frame()

    def test_worker_silence_without_consent_is_still_bounded(self):
        worker = test_wgc_frames.WgcFrameTests().worker()
        worker._frame = None
        worker._pending = True
        worker._requested = time.monotonic() - 10
        worker.border_status = 'unknown'
        with self.assertRaisesRegex(OSError, 'capture_frame_timeout'):
            worker.frame()
