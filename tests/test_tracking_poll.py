import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

class TrackingPollingTests(unittest.TestCase):
    def test_poll_does_not_overlap_when_server_is_slow(self):
        node = shutil.which('node')
        if not node:
            self.skipTest('Node is not installed')
        source = (ROOT / 'static/app.js').read_text(encoding='utf-8')
        code = source[source.index('function intervall(){'):source.index('\nvar status_capture', source.index('function intervall(){'))]
        script = '''
let trackingPollInFlight = false, previewStatusVersion = 0, gameWindowStatusVersion = 0, trackingEventsCursor = 0, calls = [];
let monitorStatusGeneration = 0, statusChecks = 0;
const refreshMonitorStatus = () => { statusChecks++; };
const $ = {ajax: options => calls.push(options)};
''' + code + '''
intervall(); intervall();
if (calls.length !== 1) throw Error('overlapping interval requests');
if (calls[0].url !== '/interval' || calls[0].headers['X-Tracker-Events-After'] !== '0') throw Error('unexpected tracking request');
if (!(calls[0].timeout > 0)) throw Error('a stalled request can block the next poll');
calls[0].error({status:503});
if (statusChecks !== 1 || trackingEventsCursor !== 0) throw Error('a failed poll lost an event');
calls[0].complete(); intervall();
if (calls.length !== 2) throw Error('poll did not resume');
// A manual action supersedes the request in flight. Its result must be
// discarded before it can touch the UI or advance the next event cursor.
monitorStatusGeneration++;
calls[1].success({monitor_running:false, events_cursor:8});
calls[1].complete(); intervall();
if (calls.length !== 3 || calls[2].headers['X-Tracker-Events-After'] !== '0') throw Error('stale response changed the cursor');
monitorStatusGeneration++;
calls[2].error({status:503});
calls[2].complete();
if (statusChecks !== 1 || trackingPollInFlight) throw Error('stale failure reset the monitor');
'''
        result = subprocess.run([node, '-'], input=script, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
