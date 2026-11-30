"""Exercise Windows restart registration without registering this process."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from application import store_restart


class StoreRestartTests(unittest.TestCase):
    def test_registration_only_requests_update_restarts(self):
        register = Mock(return_value=0)
        unregister = Mock(return_value=0)
        dll = SimpleNamespace(RegisterApplicationRestart=register,
                              UnregisterApplicationRestart=unregister)
        with patch.object(store_restart.ctypes, 'WinDLL', return_value=dll):
            self.assertTrue(store_restart.register())
            store_restart.unregister()
        register.assert_called_once_with(None, 1 | 2 | 8)
        unregister.assert_called_once_with()

    def test_registration_failure_does_not_abort_update(self):
        dll = SimpleNamespace(RegisterApplicationRestart=Mock(return_value=-1))
        with patch.object(store_restart.ctypes, 'WinDLL', return_value=dll):
            self.assertFalse(store_restart.register())
        with patch.object(store_restart.ctypes, 'WinDLL', side_effect=OSError):
            self.assertFalse(store_restart.register())

    def test_update_shutdown_accepts_query_and_flushes_on_another_thread_once(self):
        active = [False]
        shutdown = Mock()
        previous = Mock(return_value=17)
        icon = SimpleNamespace(_message_handlers={store_restart._WM_QUERYENDSESSION: previous})
        threads = []

        def create_thread(*, target, name, daemon):
            thread = Mock()
            thread.target = target
            threads.append(thread)
            return thread

        with patch.object(store_restart.threading, 'Thread', side_effect=create_thread):
            self.assertTrue(store_restart.install_shutdown_handlers(icon, lambda: active[0], shutdown))
            handlers = icon._message_handlers
            self.assertEqual(handlers[store_restart._WM_QUERYENDSESSION](0, 0), 17)
            handlers[store_restart._WM_ENDSESSION](1, 0)
            self.assertEqual(threads, [])
            active[0] = True
            self.assertEqual(handlers[store_restart._WM_QUERYENDSESSION](0, 0), 1)
            handlers[store_restart._WM_ENDSESSION](0, 0)  # canceled session end
            self.assertEqual(threads, [])
            handlers[store_restart._WM_ENDSESSION](1, 0)
            handlers[store_restart._WM_CLOSE](0, 0)
            self.assertEqual(len(threads), 1)
            threads[0].start.assert_called_once_with()
            shutdown.assert_not_called()  # never execute in the window procedure
            threads[0].target()
            shutdown.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
