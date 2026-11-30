"""Local, aggregate usage counters and current-process diagnostics."""
import ctypes
import math
import os
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from application.runtime_paths import database_path

FEATURES = {'statistics', 'captures', 'players', 'history', 'settings', 'leaderboard', 'information'}
DB = database_path('usage_metrics.db')
_lock = threading.RLock()
_session = None
_started = None
_character = None
_character_since = None
_cpu_sample = None
_metrics = {'ocr_count': 0, 'ocr_errors': 0, 'ocr_seconds': 0.0,
            'sync_ok': 0, 'sync_failed': 0, 'sync_seconds': 0.0, 'monitor_errors': 0}


def _connect():
    DB.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(DB), timeout=5)
    db.executescript('''CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, started TEXT NOT NULL, seconds REAL NOT NULL DEFAULT 0);
      CREATE TABLE IF NOT EXISTS days (day TEXT PRIMARY KEY);
      CREATE TABLE IF NOT EXISTS features (name TEXT PRIMARY KEY, visits INTEGER NOT NULL DEFAULT 0);
      CREATE TABLE IF NOT EXISTS character_usage (character_id TEXT PRIMARY KEY, seconds REAL NOT NULL DEFAULT 0);''')
    return db


def start():
    global _session, _started, _character_since
    with _lock:
        if _session is not None:
            return
        ident, now, tick = uuid.uuid4().hex, datetime.now(), time.monotonic()
        with closing(_connect()) as db, db:
            db.execute('INSERT INTO sessions(id,started) VALUES (?,?)', (ident, now.isoformat(timespec='seconds')))
            db.execute('INSERT OR IGNORE INTO days(day) VALUES (?)', (now.date().isoformat(),))
        _session, _started = ident, tick
        _character_since = tick if _character is not None else None
    def checkpoint_loop():
        while True:
            time.sleep(30)
            try:
                checkpoint()
            except Exception:
                # Instrumentation must never stop tracking.
                pass
    threading.Thread(target=checkpoint_loop, name='usage-checkpoint', daemon=True).start()


def checkpoint():
    global _character_since
    with _lock:
        if _session is None:
            return
        tick = time.monotonic()
        with closing(_connect()) as db, db:
            db.execute('UPDATE sessions SET seconds=? WHERE id=?', (max(0, tick - _started), _session))
            db.execute('INSERT OR IGNORE INTO days(day) VALUES (?)', (date.today().isoformat(),))
            if _character is not None and _character_since is not None:
                db.execute('INSERT INTO character_usage(character_id,seconds) VALUES (?,?) '
                           'ON CONFLICT(character_id) DO UPDATE SET seconds=seconds+excluded.seconds',
                           (_character, max(0, tick - _character_since)))
        if _character is not None and _character_since is not None:
            _character_since = tick


def set_character(character_id):
    """Count application-open time prospectively for a confirmed selection.

    On a failed checkpoint the unrecorded interval is discarded, rather than
    ever attributing the next character's interval to the previous character.
    """
    global _character, _character_since
    if character_id is not None:
        try:
            parsed = uuid.UUID(character_id)
            if parsed.version != 4 or str(parsed) != character_id:
                raise ValueError
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError('invalid_character') from exc
    with _lock:
        if _character == character_id:
            return
        try:
            checkpoint()
        finally:
            _character = character_id
            _character_since = time.monotonic() if _session is not None and character_id else None


def set_confirmed_status(status):
    """Accept only a unique, consistent current save and confirmed profile."""
    selected = status.get('selected') if isinstance(status, dict) else None
    ident = None
    try:
        if (isinstance(selected, dict) and status.get('state') == 'ready' and
                status.get('requires_selection') is False):
            selected_id = selected.get('id')
            parsed = uuid.UUID(selected_id)
            if parsed.version != 4 or str(parsed) != selected_id:
                raise ValueError
            matching = [item for item in status.get('characters', [])
                        if any(c.get('id') == selected_id for c in item.get('candidates', []))]
            if len(matching) == 1:
                candidates = matching[0].get('candidates', [])
                if (len(candidates) == 1 and candidates[0].get('id') == selected_id and
                        candidates[0].get('match') == 'consistent_unverified'):
                    ident = selected_id
    except (TypeError, AttributeError, ValueError):
        pass
    set_character(ident)


def migrate_legacy_usage(character_id):
    """Assign pre-character usage once, after the caller verifies identity.

    The caller must have established a unique exact legacy name/level match
    and a durable character association. Older sessions do not contain a
    character ID. Existing per-character totals are reconciled only when the
    sole recorded character is the same legacy character. For that case we
    use the global total, including any newer periods without a selection,
    because those intervals cannot be distinguished retrospectively.

    For a first migration the current session is excluded. If prior per-
    character usage exists, a checkpoint includes the current session so its
    already recorded part cannot be subtracted twice.
    A marker and its transferred total share one SQLite transaction, allowing
    a safe retry if a process exits between profile and metrics migrations.
    """
    try:
        parsed = uuid.UUID(character_id)
        if parsed.version != 4 or str(parsed) != character_id:
            raise ValueError
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValueError('invalid_character') from exc

    with _lock:
        # Flush both sides of an ongoing session before their totals are
        # compared. No application data outside this metrics DB is affected.
        checkpoint()
        with closing(_connect()) as db:
            return _migrate_legacy_usage_locked(db, character_id)


def _migrate_legacy_usage_locked(db, character_id):
    """Write the migration marker and reconciliation as one transaction."""
    try:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS legacy_character_usage_migration ('
                   "id INTEGER PRIMARY KEY CHECK(id=1), character_id TEXT NOT NULL, "
                   "status TEXT NOT NULL CHECK(status IN ('migrated','existing_usage')), "
                   'seconds REAL NOT NULL)')
        if db.execute('SELECT 1 FROM legacy_character_usage_migration WHERE id=1').fetchone():
            db.commit()
            return False
        existing = db.execute('SELECT character_id,seconds FROM character_usage').fetchall()
        if (len(existing) > 1 or (existing and (existing[0][0] != character_id or
                type(existing[0][1]) not in (int, float) or
                not math.isfinite(existing[0][1]) or existing[0][1] < 0))):
            db.execute("INSERT INTO legacy_character_usage_migration VALUES(1,?,'existing_usage',0)",
                       (character_id,))
            db.commit()
            return False
        values = [row[0] for row in db.execute(
            'SELECT seconds FROM sessions WHERE (? IS NULL OR ? OR id != ?)',
            (_session, bool(existing), _session))]
        if any(type(value) not in (int, float) or not math.isfinite(value) or value < 0 for value in values):
            raise ValueError('invalid_legacy_usage')
        total = math.fsum(values)
        if not math.isfinite(total):
            raise ValueError('invalid_legacy_usage')
        previous = existing[0][1] if existing else 0
        if total < previous:
            # A damaged or incomplete global history cannot justify changing
            # a previously recorded character total.
            db.execute("INSERT INTO legacy_character_usage_migration VALUES(1,?,'existing_usage',0)",
                       (character_id,))
            db.commit()
            return False
        db.execute('INSERT INTO character_usage(character_id,seconds) VALUES(?,?) '
                   'ON CONFLICT(character_id) DO UPDATE SET seconds=excluded.seconds', (character_id, total))
        db.execute("INSERT INTO legacy_character_usage_migration VALUES(1,?,'migrated',?)", (character_id, total - previous))
        db.commit()
        return True
    except Exception:
        db.rollback()
        raise


def character_seconds(character_id):
    """Read a profile's persisted duration without creating or writing files."""
    try:
        parsed = uuid.UUID(character_id)
        if parsed.version != 4 or str(parsed) != character_id or not DB.is_file():
            return None
        uri = DB.resolve().as_uri() + '?mode=ro'
        with _lock, closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='character_usage'").fetchone():
                return None
            row = db.execute('SELECT seconds FROM character_usage WHERE character_id=?', (character_id,)).fetchone()
            elapsed = (max(0, time.monotonic() - _character_since)
                       if _session is not None and _character == character_id and _character_since is not None else None)
            if row and isinstance(row[0], (int, float)) and row[0] >= 0:
                return int(row[0] + (elapsed or 0))
            return int(elapsed) if elapsed is not None else None
    except (ValueError, TypeError, AttributeError, OSError, sqlite3.Error, OverflowError):
        return None


def finish():
    """Persist the final known interval before the application exits."""
    global _session, _character_since
    with _lock:
        try:
            checkpoint()
        finally:
            _session = None
            _character_since = None


def visit(feature):
    if feature not in FEATURES:
        return False
    with _lock, closing(_connect()) as db, db:
        db.execute('INSERT INTO features(name,visits) VALUES (?,1) ON CONFLICT(name) DO UPDATE SET visits=visits+1', (feature,))
    return True


def usage():
    checkpoint()
    with _lock, closing(_connect()) as db, db:
        count, total = db.execute('SELECT COUNT(*), COALESCE(SUM(seconds),0) FROM sessions').fetchone()
        features = dict(db.execute('SELECT name,visits FROM features'))
        recent = [{'started': started, 'seconds': seconds} for started, seconds in
                  db.execute('SELECT started, seconds FROM sessions ORDER BY started DESC LIMIT 5')]
        days = {row[0] for row in db.execute('SELECT day FROM days')}
    today = date.today()
    cursor = today if today.isoformat() in days else today - timedelta(days=1)
    streak = 0
    while cursor.isoformat() in days:
        streak += 1
        cursor -= timedelta(days=1)
    return {'sessions': count, 'total_seconds': total, 'average_seconds': total / count if count else None,
            'streak_days': streak, 'features': features, 'recent_sessions': recent}


def record_ocr(seconds, failed=False):
    with _lock:
        _metrics['ocr_count'] += 1
        _metrics['ocr_errors'] += int(failed)
        _metrics['ocr_seconds'] += max(0, seconds)


def record_sync(seconds, success):
    with _lock:
        _metrics['sync_ok' if success else 'sync_failed'] += 1
        _metrics['sync_seconds'] += max(0, seconds)


def record_monitor_error():
    with _lock:
        _metrics['monitor_errors'] += 1


def system():
    global _cpu_sample
    with _lock:
        now, cpu = time.monotonic(), time.process_time()
        cpu_percent = None
        if _cpu_sample and now > _cpu_sample[0]:
            cpu_percent = max(0, (cpu - _cpu_sample[1]) / (now - _cpu_sample[0]) * 100 / (os.cpu_count() or 1))
        _cpu_sample = (now, cpu)
        data = dict(_metrics)
    data['cpu_percent'] = cpu_percent
    data['memory_bytes'] = None
    try:
        import win32api, win32process
        data['memory_bytes'] = win32process.GetProcessMemoryInfo(win32api.GetCurrentProcess())['WorkingSetSize']
    except (ImportError, AttributeError, OSError):
        pass
    return data
