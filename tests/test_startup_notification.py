import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from application import startup_notification as startup


class FakeIcon:
    last = None

    def __init__(self, *args):
        FakeIcon.last = self
        self.visible = False
        self.setup = None
        self.notifications = []
        self.removed = 0
        self.stopped = 0
        self.shown = threading.Event()

    def run_detached(self, setup):
        self.setup = setup

    def notify(self, message, title):
        self.notifications.append((message, title))
        self.shown.set()

    def remove_notification(self):
        self.removed += 1

    def stop(self):
        self.stopped += 1


class StartupNotificationTests(unittest.TestCase):
    def test_close_before_ui_ready_prevents_late_notification(self):
        notice = startup.StartupNotification()
        with patch.dict('sys.modules', {'pystray': SimpleNamespace(Icon=FakeIcon)}):
            notice._run()
        icon = FakeIcon.last
        notice.close()
        icon.setup(icon)
        self.assertEqual(icon.notifications, [])
        self.assertFalse(icon.visible)
        self.assertEqual(icon.stopped, 1)

    def test_active_notice_is_removed_on_close(self):
        notice = startup.StartupNotification()
        with patch.dict('sys.modules', {'pystray': SimpleNamespace(Icon=FakeIcon)}), \
                patch.object(startup, '_startup_text', return_value='Starting'):
            notice._run()
            icon = FakeIcon.last
            worker = threading.Thread(target=icon.setup, args=(icon,), daemon=True)
            worker.start()
            try:
                self.assertTrue(icon.shown.wait(2))
                self.assertEqual(icon.notifications, [('Starting', 'Elden PVP Tracker')])
            finally:
                notice.close()
                worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual((icon.removed, icon.stopped), (1, 1))

    def test_notification_failure_is_nonfatal_and_stops_window(self):
        notice = startup.StartupNotification()
        with patch.dict('sys.modules', {'pystray': SimpleNamespace(Icon=FakeIcon)}):
            notice._run()
        icon = FakeIcon.last
        with patch.object(icon, 'notify', side_effect=OSError('not available')):
            icon.setup(icon)
        self.assertEqual(icon.stopped, 1)

    def test_skip_technical_non_windows_and_existing_server(self):
        with patch.object(startup.sys, 'platform', 'win32'), \
                patch.object(startup, '_server_listening', return_value=True), \
                patch.object(startup.threading, 'Thread') as thread:
            self.assertIsNone(startup.start_if_needed(['tracker.exe']))
            thread.assert_not_called()
        with patch.object(startup.sys, 'platform', 'win32'), \
                patch.object(startup, '_server_listening') as server:
            self.assertIsNone(startup.start_if_needed(['tracker.exe', '--distribution-smoke-test', 'result']))
            server.assert_not_called()
        with patch.object(startup.sys, 'platform', 'linux'), \
                patch.object(startup, '_server_listening') as server:
            self.assertIsNone(startup.start_if_needed(['tracker.exe']))
            server.assert_not_called()

    def test_normal_launch_starts_daemon_and_close_is_safe(self):
        with patch.object(startup.sys, 'platform', 'win32'), \
                patch.object(startup, '_server_listening', return_value=False), \
                patch.object(startup.threading, 'Thread') as thread:
            notice = startup.start_if_needed(['tracker.exe'])
            self.assertIsInstance(notice, startup.StartupNotification)
            self.assertTrue(thread.call_args.kwargs['daemon'])
            thread.return_value.start.assert_called_once()
            notice.close()
            self.assertTrue(notice._closed.is_set())

    def test_french_english_and_pack_translations(self):
        self.assertIn('démarre', startup._startup_text('fra'))
        self.assertIn('starting', startup._startup_text('eng').lower())
        self.assertTrue(startup._startup_text('deu'))
        self.assertEqual(startup._startup_text('not-a-language'),
                         'The tracker is starting. The interface will open shortly.')


if __name__ == '__main__':
    unittest.main()
