"""Browser errors may report only fixed, non-personal diagnostics."""
import ast
import json
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock

from flask import Flask, request

from application import error_log


ROOT = Path(__file__).resolve().parents[1]


class BrowserDiagnosticRouteTests(unittest.TestCase):
    def setUp(self):
        tree = ast.parse((ROOT / 'application' / 'metrics_routes.py').read_text(encoding='utf-8'))
        function = next(node for node in tree.body
                        if isinstance(node, ast.FunctionDef) and node.name == 'browser_diagnostics')
        function.decorator_list = []
        namespace = {'request': request, 'error_log': error_log}
        exec(compile(ast.Module(body=[function], type_ignores=[]), '<browser-diagnostics>', 'exec'), namespace)
        app = Flask('browser-diagnostic-test')
        app.add_url_rule('/browser-diagnostics', view_func=namespace['browser_diagnostics'], methods=['POST'])
        self.client = app.test_client()

    def test_valid_error_records_only_allowlisted_location_and_type(self):
        from unittest.mock import patch
        with patch.object(error_log, 'record_diagnostic') as record:
            response = self.client.post('/browser-diagnostics', json={
                'reason': 'uncaught', 'source': 'app.js', 'line': 42, 'exception': 'TypeError'})
            self.assertEqual(response.status_code, 204)
            record.assert_called_once_with('browser', 'uncaught', category='browser',
                                           source='app.js', line=42, exception='TypeError')

    def test_rejects_untrusted_details_and_invalid_fields(self):
        from unittest.mock import patch
        bad_payloads = [
            {'reason': 'uncaught', 'message': 'private player'},
            {'reason': 'uncaught', 'stack': 'private path'},
            {'reason': 'uncaught', 'source': '../../private.js'},
            {'reason': 'uncaught', 'source': 'functions.py'},
            {'reason': 'uncaught', 'source': 'app.js', 'line': True},
            {'reason': 'uncaught', 'source': 'app.js', 'line': 100001},
            {'reason': 'uncaught', 'line': 42},
            {'reason': 'uncaught', 'exception': 'private name'},
            {'reason': 'private event'}, [], None,
        ]
        with patch.object(error_log, 'record_diagnostic') as record:
            for payload in bad_payloads:
                with self.subTest(payload=payload):
                    self.assertEqual(self.client.post('/browser-diagnostics', json=payload).status_code, 400)
            record.assert_not_called()

    def test_rejection_reports_no_exception_text(self):
        from unittest.mock import patch
        with patch.object(error_log, 'record_diagnostic') as record:
            self.assertEqual(self.client.post('/browser-diagnostics',
                                              json={'reason': 'unhandled_rejection'}).status_code, 204)
            record.assert_called_once_with('browser', 'unhandled_rejection', category='browser',
                                           source=None, line=None, exception=None)

    def test_local_script_load_failure_records_its_allowlisted_name(self):
        from unittest.mock import patch
        with patch.object(error_log, 'record_diagnostic') as record:
            self.assertEqual(self.client.post('/browser-diagnostics', json={
                'reason': 'script_load_failed', 'source': 'players.js'}).status_code, 204)
            record.assert_called_once_with('browser', 'script_load_failed', category='browser',
                                           source='players.js', line=None, exception=None)


@unittest.skipUnless(shutil.which('node'), 'Node is required for browser diagnostic checks')
class BrowserDiagnosticScriptTests(unittest.TestCase):
    def test_script_filters_private_values_and_bounds_repeated_errors(self):
        script = r'''
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const listeners = {}, sent = [];
class TestErrorEvent { constructor(values) { Object.assign(this, values); } }
const window = {location:{href:'http://127.0.0.1:5000/', origin:'http://127.0.0.1:5000'},
  addEventListener:(name, fn) => { listeners[name] = fn; },
  fetch:(url, options) => { sent.push({url, body:JSON.parse(options.body)}); return Promise.resolve(); }};
const context = {window, ErrorEvent:TestErrorEvent, URL, Map, Set, Number, Date, JSON};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), context);
const error = new TestErrorEvent({filename:'http://127.0.0.1:5000/static/app.js?secret=private',
  lineno:42, error:{name:'TypeError', message:'private player'}, message:'private player'});
listeners.error(error); listeners.error(error);
listeners.error(new TestErrorEvent({filename:'https://external.invalid/private.js', lineno:12,
  error:{name:'private player'}, message:'private player'}));
listeners.unhandledrejection({reason:'private player'});
listeners.error({target:{tagName:'SCRIPT',src:'http://127.0.0.1:5000/static/players.js?secret=private'}});
listeners.error({target:{tagName:'IMG',src:'http://127.0.0.1:5000/static/private.png'}});
assert.deepStrictEqual(sent.map(x => x.body), [
  {reason:'uncaught', source:'app.js', line:42, exception:'TypeError'},
  {reason:'uncaught'}, {reason:'unhandled_rejection'},
  {reason:'script_load_failed', source:'players.js'}]);
for (let line = 1; line <= 100; line++) listeners.error(new TestErrorEvent({
  filename:'http://127.0.0.1:5000/static/app.js', lineno:line, error:{name:'Error'}}));
assert.strictEqual(sent.length, 40);
assert(!JSON.stringify(sent).includes('private'));
'''
        result = subprocess.run([shutil.which('node'), '-e', script, str(ROOT / 'static' / 'browser-diagnostics.js')],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
