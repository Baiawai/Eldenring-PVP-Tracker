"""Check startup-indicator cleanup without starting the tracker or Windows UI."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


def startup_functions():
    source = (Path(__file__).resolve().parents[1] / 'ELDENRING_Tracker.py').read_text(encoding='utf-8')
    tree = ast.parse(source)
    names = {'_close_startup_notification', 'open_initial_browser'}
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    if len(functions) != len(names):
        raise AssertionError('Startup functions not found')
    namespace = {'_startup_notification': None}
    exec(compile(ast.Module(body=functions, type_ignores=[]), '<startup-functions>', 'exec'), namespace)
    return namespace


class StartupIndicatorIntegrationTests(unittest.TestCase):
    def test_automatic_launch_does_not_open_or_wait_for_a_browser(self):
        ns = startup_functions()
        ns.update(_GAME_AUTO_LAUNCH=True, tray_navigation=Mock(), interface_mode=Mock(),
                  _startup_notification=Mock())
        notice = ns['_startup_notification']
        ns['open_initial_browser']()
        ns['tray_navigation'].wait_for_tab.assert_not_called()
        ns['interface_mode'].open_interface.assert_not_called()
        notice.close.assert_called_once_with()

    def test_closes_after_browser_launch_or_existing_tab(self):
        for existing_tab in (True, False):
            with self.subTest(existing_tab=existing_tab):
                order = []
                notice = SimpleNamespace(close=lambda: order.append('close'))
                ns = startup_functions()
                ns.update(_startup_notification=notice,
                          tray_navigation=SimpleNamespace(wait_for_tab=lambda seconds: existing_tab),
                          interface_mode=SimpleNamespace(open_interface=lambda url: order.append('open')),
                          interface_url='http://example.invalid/')
                ns['open_initial_browser']()
                self.assertEqual(order, ['close'] if existing_tab else ['open', 'close'])
                ns['_close_startup_notification']()
                self.assertEqual(order.count('close'), 1)

    def test_closes_if_browser_opening_fails(self):
        close = Mock()
        ns = startup_functions()
        ns.update(_startup_notification=SimpleNamespace(close=close),
                  tray_navigation=SimpleNamespace(wait_for_tab=lambda seconds: False),
                  interface_mode=SimpleNamespace(open_interface=Mock(side_effect=RuntimeError('unavailable'))),
                  interface_url='http://example.invalid/')
        with self.assertRaises(RuntimeError):
            ns['open_initial_browser']()
        close.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
