"""Opt-in, local-only anonymous counters for a private Store test flight."""
import json
import os
import queue
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from application.runtime_paths import RESOURCE_DIR, STORE_BUILD, database_path

MARKER = 'ping-flight-diagnostic.marker'
MAX_BYTES = 1024 * 1024
INTERVAL = 5.0
_INT_FIELDS = ('visible', 'with_endpoint', 'accepted', 'ambiguous', 'snapshots', 'with_ping')
_BOOL_FIELDS = ('endpoints_received', 'ready', 'table_current')
_STEAM_FIELDS = ('modern', 'modern_ping', 'legacy', 'legacy_endpoint', 'legacy_relay',
                 'modern_legacy', 'modern_legacy_endpoint', 'modern_legacy_relay')
_ETW_FIELDS = ('udp_send', 'udp_receive', 'matched_send', 'matched_receive', 'samples', 'unmatched_receive')


def enabled():
    return bool(STORE_BUILD and (RESOURCE_DIR / MARKER).is_file())


def _safe_counters(data):
    """Use a fixed whitelist even when a caller supplies unexpected keys."""
    if not isinstance(data, dict):
        return None
    result = {}
    for key in _INT_FIELDS:
        value = data.get(key)
        if type(value) is int and 0 <= value <= 65535:
            result[key] = value
    for key in _BOOL_FIELDS:
        if type(data.get(key)) is bool:
            result[key] = data[key]
    for group, fields in (('steam', _STEAM_FIELDS), ('etw', _ETW_FIELDS)):
        values = data.get(group)
        if isinstance(values, dict):
            safe = {key: values[key] for key in fields if type(values.get(key)) is int
                    and 0 <= values[key] <= 0xffffffffffffffff}
            if safe:
                result[group] = safe
    return result


class Recorder:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()
        self.queue = queue.Queue(maxsize=4)
        self.last = None
        self.last_time = 0.0
        self.worker = None
        self.state = 'pending'

    def status(self):
        with self.lock:
            return self.state

    def _set_status(self, state):
        with self.lock:
            self.state = state

    @staticmethod
    def _state_signature(data):
        # Cumulative ETW counters change continuously. Only significant state
        # transitions force an early sample; otherwise write every INTERVAL.
        return ({key: data.get(key) for key in (*_INT_FIELDS[:4], 'with_ping', *_BOOL_FIELDS)},
                data.get('steam'))

    def submit(self, counters, now=None):
        safe = _safe_counters(counters)
        if safe is None:
            return
        now = time.monotonic() if now is None else now
        with self.lock:
            # Record changes immediately, stable state at most once per 5s.
            # This captures a short encounter without persisting identities.
            if (self.last is not None and self._state_signature(safe) == self._state_signature(self.last)
                    and now - self.last_time < INTERVAL):
                return
            if now - self.last_time < 1 and self.last is not None:
                return
            entry = {'time_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                     'counters': safe}
            try:
                self.queue.put_nowait(entry)
            except queue.Full:
                return
            self.last, self.last_time = safe, now
            if self.worker is None:
                self.worker = threading.Thread(target=self._run, name='ping-flight-diagnostic', daemon=True)
                self.worker.start()

    def _run(self):
        while True:
            entry = self.queue.get()
            try:
                self._append(entry)
            finally:
                self.queue.task_done()

    def _append(self, entry):
        line = (json.dumps(entry, separators=(',', ':'), ensure_ascii=True) + '\n').encode('ascii')
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.is_symlink():
                self._set_status('error')
                return
            size = self.path.stat().st_size if self.path.exists() else 0
            if size + len(line) > MAX_BYTES:
                previous = self.path.with_name(self.path.name + '.1')
                if previous.is_symlink():
                    self._set_status('error')
                    return
                os.replace(self.path, previous)
            with self.path.open('ab') as stream:
                stream.write(line)
            self._set_status('ready')
        except (OSError, ValueError):
            self._set_status('error')


_recorder = None
_recorder_lock = threading.Lock()


def status():
    if not enabled():
        return 'disabled'
    with _recorder_lock:
        recorder = _recorder
    return recorder.status() if recorder is not None else 'waiting'


def record(counters):
    global _recorder
    if not enabled():
        return
    with _recorder_lock:
        if _recorder is None:
            _recorder = Recorder(database_path('database_setting.db').parent / 'ping-flight-diagnostic.jsonl')
        recorder = _recorder
    recorder.submit(counters)
