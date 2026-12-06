"""Exercise Store installation orchestration without Windows or user data."""
import asyncio
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from flask import Flask, request

from application import store_update


def package(family=store_update.STORE_FAMILY, signature=3):
    return SimpleNamespace(signature_kind=signature, id=SimpleNamespace(family_name=family))


class Operation:
    def __init__(self, result):
        self.result = result
        self.progress = None

    def __await__(self):
        async def execute():
            self.progress(self, SimpleNamespace(package_update_state=1, package_download_progress=.4,
                                                total_download_progress=.5))
            self.progress(self, SimpleNamespace(package_update_state=2, package_download_progress=.9))
            return SimpleNamespace(overall_state=self.result)
        return execute().__await__()


class Context:
    def __init__(self, updates, result=3):
        self.updates = updates
        self.result = result
        self.submitted = None

    async def get_app_and_optional_store_package_updates_async(self):
        return self.updates

    def request_download_and_install_store_package_updates_async(self, updates):
        self.submitted = updates
        return Operation(self.result)


class StoreInstallTests(unittest.TestCase):
    def setUp(self):
        marker = patch('application.store_update_confirmation.mark_requested')
        clear = patch('application.store_update_confirmation.clear_request')
        self.marker = marker.start()
        self.clear_marker = clear.start()
        self.addCleanup(marker.stop)
        self.addCleanup(clear.stop)
        self.original_required = store_update._REQUIRED
        self.original_status = store_update.get_install_status()
        store_update._REQUIRED = True
        store_update._set_install_status('idle')

    def tearDown(self):
        store_update._REQUIRED = self.original_required
        store_update._set_install_status(**self.original_status)

    def test_only_store_signed_main_package_is_installed(self):
        own = SimpleNamespace(package=package())
        unrelated = SimpleNamespace(package=package(family='Other_family'))
        ctx = Context([unrelated, own, object()])
        store_update._set_install_status('checking')
        self.assertEqual(asyncio.run(store_update._install_updates(ctx, package())), 'completed')
        self.marker.assert_called_once_with()
        self.assertEqual(ctx.submitted, [own])
        self.assertEqual(store_update.get_install_status(), {'state': 'installing', 'progress': None})
        for pkg in (package(signature=2), package(family='Other_family')):
            self.assertEqual(store_update._matching_package_updates(pkg, [own]), [])

    def test_empty_list_is_unavailable_and_outcomes_are_distinguished(self):
        ctx = Context([])
        self.assertEqual(asyncio.run(store_update._install_updates(ctx, package())), 'unavailable')
        self.marker.assert_not_called()
        self.assertIsNone(ctx.submitted)
        for value, expected in ((3, 'completed'), (4, 'canceled'), (5, 'error'), (6, 'error'), (7, 'error'), (8, 'error')):
            with self.subTest(value=value):
                ctx = Context([SimpleNamespace(package=package())], value)
                self.assertEqual(asyncio.run(store_update._install_updates(ctx, package())), expected)

    def test_progress_is_bounded_and_late_callbacks_cannot_reopen_completion(self):
        store_update._set_install_status('checking')
        store_update._install_progress(SimpleNamespace(package_update_state=1, total_download_progress=1.5))
        self.assertEqual(store_update.get_install_status(), {'state': 'downloading', 'progress': 100})
        store_update._install_progress(SimpleNamespace(package_update_state=2, package_download_progress=float('nan')))
        self.assertEqual(store_update.get_install_status(), {'state': 'installing', 'progress': None})
        store_update._set_install_status('completed', 100)
        store_update._install_progress(SimpleNamespace(package_update_state=1, package_download_progress=.1))
        self.assertEqual(store_update.get_install_status(), {'state': 'completed', 'progress': 100})

    def test_waiting_is_visible_before_store_request_reports_progress(self):
        class WaitingContext(Context):
            def request_download_and_install_store_package_updates_async(self, updates):
                self.status_at_request = store_update.get_install_status()
                self.active_at_request = store_update.install_active()
                return super().request_download_and_install_store_package_updates_async(updates)

        ctx = WaitingContext([SimpleNamespace(package=package())])
        store_update._set_install_status('checking')
        self.assertEqual(asyncio.run(store_update._install_updates(ctx, package())), 'completed')
        self.assertEqual(ctx.status_at_request, {'state': 'waiting', 'progress': None})
        self.assertTrue(ctx.active_at_request)

    def test_checking_starts_before_store_lookup(self):
        class CheckingContext(Context):
            async def get_app_and_optional_store_package_updates_async(self):
                self.status_at_lookup = store_update.get_install_status()
                self.active_at_lookup = store_update.install_active()
                return await super().get_app_and_optional_store_package_updates_async()

        ctx = CheckingContext([SimpleNamespace(package=package())])
        store_update._set_install_status('preparing')
        self.assertEqual(asyncio.run(store_update._install_updates(ctx, package())), 'completed')
        self.assertEqual(ctx.status_at_lookup, {'state': 'checking', 'progress': None})
        self.assertTrue(ctx.active_at_lookup)

    def test_pending_never_regresses_progress_or_reopens_terminal_state(self):
        pending = SimpleNamespace(package_update_state=0)
        for state, progress, expected in (
            ('checking', None, ('waiting', None)),
            ('waiting', None, ('waiting', None)),
            ('downloading', 30, ('downloading', 30)),
            ('installing', 90, ('installing', 90)),
            ('completed', 100, ('completed', 100)),
            ('canceled', None, ('canceled', None)),
            ('unavailable', None, ('unavailable', None)),
            ('error', None, ('error', None)),
        ):
            with self.subTest(state=state):
                store_update._set_install_status(state, progress)
                store_update._install_progress(pending, multiple=True)
                self.assertEqual(store_update.get_install_status(),
                                 {'state': expected[0], 'progress': expected[1]})

    def test_waiting_prevents_concurrent_start(self):
        store_update._set_install_status('waiting')
        with patch.object(store_update, 'FROZEN', True), patch.object(store_update, '_run_store_install') as run:
            self.assertTrue(store_update.install_active())
            self.assertFalse(store_update.start_install())
            run.assert_not_called()

    def test_multiple_packages_use_total_download_and_indeterminate_deployment(self):
        store_update._set_install_status('checking')
        status = SimpleNamespace(package_update_state=1, package_download_progress=.7,
                                 total_download_progress=.3)
        store_update._install_progress(status, multiple=True)
        self.assertEqual(store_update.get_install_status(), {'state': 'downloading', 'progress': 30})
        status.package_update_state = 2
        store_update._install_progress(status, multiple=True)
        self.assertEqual(store_update.get_install_status(), {'state': 'installing', 'progress': None})

    def test_single_package_uses_download_total_not_combined_percentage(self):
        store_update._set_install_status('waiting')
        status = SimpleNamespace(package_update_state=1, package_download_progress=.4,
                                 total_download_progress=.5)
        store_update._install_progress(status)
        self.assertEqual(store_update.get_install_status(), {'state': 'downloading', 'progress': 50})
        status.package_update_state = 2
        status.package_download_progress = .9
        store_update._install_progress(status)
        self.assertEqual(store_update.get_install_status(), {'state': 'installing', 'progress': None})

    def test_concurrent_clicks_start_one_worker_and_retry_after_failure(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        def install():
            entered.set()
            release.wait(3)
            return 'canceled'
        with patch.object(store_update, 'FROZEN', True), patch.object(store_update, '_run_store_install', side_effect=install):
            self.assertTrue(store_update.start_install())
            try:
                self.assertTrue(entered.wait(2))
                self.assertFalse(store_update.start_install())
                self.assertEqual(store_update.get_install_status()['state'], 'preparing')
                self.assertTrue(store_update.install_active())
            finally:
                release.set()
            # Wait for the worker's final status without accessing user data.
            for _ in range(100):
                if store_update.get_install_status()['state'] == 'canceled':
                    finished.set()
                    break
                finished.wait(.01)
            self.assertTrue(finished.is_set())
            self.clear_marker.assert_called_once_with()
            with patch.object(store_update, '_run_store_install', return_value='completed'):
                self.assertTrue(store_update.start_install())
                for _ in range(100):
                    if store_update.get_install_status()['state'] == 'completed':
                        break
                    threading.Event().wait(.01)
                self.assertEqual(store_update.get_install_status(), {'state': 'completed', 'progress': 100})
                self.assertFalse(store_update.start_install())
                self.clear_marker.assert_called_once_with()

    def test_dev_and_non_required_runs_do_not_start(self):
        with patch.object(store_update, 'FROZEN', False), patch.object(store_update, '_run_store_install') as run:
            self.assertFalse(store_update.start_install())
            run.assert_not_called()
        store_update._REQUIRED = False
        with patch.object(store_update, 'FROZEN', True), patch.object(store_update, '_run_store_install') as run:
            self.assertFalse(store_update.start_install())
            run.assert_not_called()

    def test_exception_is_reported_without_unlocking_required_update(self):
        with patch.object(store_update, 'FROZEN', True), \
             patch.object(store_update, '_run_store_install', side_effect=OSError('private')), \
             patch.object(store_update, '_record_check_failure'):
            self.assertTrue(store_update.start_install())
            for _ in range(100):
                if store_update.get_install_status()['state'] == 'error':
                    break
                threading.Event().wait(.01)
            self.assertEqual(store_update.get_install_status()['state'], 'error')
            self.assertTrue(store_update.is_required())
            self.clear_marker.assert_called_once_with()

    def test_lookup_exception_reports_error_after_checking(self):
        class FailingContext(Context):
            async def get_app_and_optional_store_package_updates_async(self):
                self.status_at_lookup = store_update.get_install_status()
                raise OSError('Store lookup failed')

        ctx = FailingContext([])
        def install():
            return asyncio.run(store_update._install_updates(ctx, package()))

        with patch.object(store_update, 'FROZEN', True), \
             patch.object(store_update, '_run_store_install', side_effect=install), \
             patch.object(store_update, '_record_check_failure'):
            self.assertTrue(store_update.start_install())
            for _ in range(100):
                if store_update.get_install_status()['state'] == 'error':
                    break
                threading.Event().wait(.01)
            self.assertEqual(ctx.status_at_lookup, {'state': 'checking', 'progress': None})
            self.assertEqual(store_update.get_install_status(), {'state': 'error', 'progress': None})
            self.assertTrue(store_update.is_required())
            self.clear_marker.assert_called_once_with()

    def test_gate_only_allows_install_specific_methods(self):
        app = Flask(__name__)
        with app.test_request_context('/store-update-install', method='POST'):
            self.assertIsNone(store_update.gate_response(request, lambda: 'fra', lambda: {}))
        with app.test_request_context('/store-update-install-status', method='GET'):
            self.assertIsNone(store_update.gate_response(request, lambda: 'fra', lambda: {}))
        with app.test_request_context('/store-update-install', method='GET'):
            self.assertEqual(store_update.gate_response(request, lambda: 'fra', lambda: {})[1], 423)


if __name__ == '__main__':
    unittest.main()
