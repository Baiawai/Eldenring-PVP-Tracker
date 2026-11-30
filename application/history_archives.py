"""Local, encrypted snapshots of detection history in the capture database."""
import sqlite3
from contextlib import closing
from datetime import datetime

from flask import jsonify, request
from __main__ import app
from application import detection_history, functions, steam_history, steam_avatar_store


def _schema(db):
    from application import history_archive_schema
    history_archive_schema.ensure(db)


def _history_usage(db, owner):
    count, payload = db.execute('''SELECT COUNT(*), COALESCE(SUM(
        length(message) + COALESCE(length(metadata),0) + length(recorded_at) + length(mode) + length(kind)),0)
        FROM detection_history WHERE character_id IS ?''', (owner,)).fetchone()
    # Database pages are shared between characters, so only a payload estimate
    # can honestly describe one person's scope.
    return {'events':count, 'bytes':payload, 'estimated':True}


def _scope_error(error):
    reason = str(error)
    code = (403 if reason == 'scope_read_only' else 400 if reason == 'invalid_scope'
            else 409 if reason in ('selection_changed', 'archive_id_conflict') else 503)
    return jsonify(request='error', reason=reason), code


@app.route('/history-storage', methods=['GET'])
def history_storage():
    from application import character_data_scope
    try:
        owner = character_data_scope.view_character(request.args.get('scope'))
    except character_data_scope.ScopeUnavailable as error:
        return _scope_error(error)
    with closing(detection_history._connect()) as db:
        _schema(db)
        usage = _history_usage(db, owner)
        archives = [{'id':row[0], 'created_at':row[1], 'events':row[2], 'bytes':row[3]}
                    for row in db.execute('''SELECT a.id,a.created_at,COUNT(*), COALESCE(SUM(
                        length(e.message) + COALESCE(length(e.metadata),0) + length(e.recorded_at) + length(e.mode) + length(e.kind)),0)
                        FROM history_archives a JOIN history_archive_events e ON e.archive_id=a.id
                        WHERE e.character_id IS ? GROUP BY a.id,a.created_at ORDER BY a.id DESC''', (owner,))]
    return jsonify({'request':'success', 'history':usage, 'archives':archives,
                    'monitor_running':functions.run_monitor, 'character_id':owner})


def _when_stopped(operation):
    from application import character_data_scope, online_leaderboard
    scope = request.args.get('scope')
    if scope == 'unassigned':
        raise character_data_scope.ScopeUnavailable('scope_read_only')
    if scope not in (None, '', 'current'):
        raise character_data_scope.ScopeUnavailable('invalid_scope')
    # The monitor holds this lock for its whole lifetime. Acquiring it also
    # prevents a new monitor from starting during the destructive transaction.
    # Match character selection's lock order so a different profile cannot be
    # selected during an archive or purge transaction.
    if not online_leaderboard._CHARACTER_SELECTION_LOCK.acquire(blocking=False):
        return None
    try:
        if functions.run_monitor or not functions.monitor_lock.acquire(blocking=False):
            return None
        try:
            if functions.run_monitor:
                return None
            owner = character_data_scope.require_writable(scope)
            expected = request.args.get('expected_character')
            if (owner is not None and expected is None) or (expected is not None and expected != (owner or '')):
                raise character_data_scope.ScopeUnavailable('selection_changed')
            def change():
                with closing(detection_history._connect()) as db:
                    _schema(db)
                    db.execute('BEGIN IMMEDIATE')
                    result = operation(db, owner)
                    db.commit()
                return result
            result = steam_history.clear_history_transaction(change)
            functions.invasion_search_history_id = None
            return result
        finally:
            functions.monitor_lock.release()
    finally:
        online_leaderboard._CHARACTER_SELECTION_LOCK.release()


@app.route('/history-purge', methods=['POST'])
def history_purge():
    def purge(db, owner):
        count = db.execute('SELECT COUNT(*) FROM detection_history WHERE character_id IS ?', (owner,)).fetchone()[0]
        db.execute('DELETE FROM detection_history WHERE character_id IS ?', (owner,))
        steam_avatar_store.prune(db)
        return count
    try:
        count = _when_stopped(purge)
    except ValueError as error:
        return _scope_error(error)
    if count is None:
        return jsonify({'request':'error', 'reason':'monitor_running'}), 409
    return jsonify({'request':'success', 'removed':count})


@app.route('/history-archives', methods=['POST'])
def history_archive():
    def archive(db, owner):
        count, payload = db.execute('''SELECT COUNT(*), COALESCE(SUM(length(message) + COALESCE(length(metadata),0)
            + length(recorded_at) + length(mode) + length(kind)),0) FROM detection_history WHERE character_id IS ?''', (owner,)).fetchone()
        if not count:
            return 0
        cursor = db.execute('INSERT INTO history_archives(created_at,event_count,payload_bytes) VALUES(?,?,?)',
                            (datetime.now().strftime('%Y-%m-%d %H:%M:%S'), count, payload))
        db.execute('''INSERT INTO history_archive_events(archive_id,original_id,recorded_at,mode,message,kind,metadata,character_id,legacy_candidate)
            SELECT ?,id,recorded_at,mode,message,kind,metadata,character_id,legacy_candidate FROM detection_history WHERE character_id IS ?''', (cursor.lastrowid, owner))
        db.execute('DELETE FROM detection_history WHERE character_id IS ?', (owner,))
        return count
    try:
        count = _when_stopped(archive)
    except ValueError as error:
        return _scope_error(error)
    if count is None:
        return jsonify({'request':'error', 'reason':'monitor_running'}), 409
    if not count:
        return jsonify({'request':'error', 'reason':'empty'}), 409
    return jsonify({'request':'success', 'archived':count})


@app.route('/history-archives/<int:archive_id>/restore', methods=['POST'])
def history_restore(archive_id):
    def restore(db, owner):
        archive = db.execute('SELECT 1 FROM history_archive_events WHERE archive_id=? AND character_id IS ? LIMIT 1', (archive_id, owner)).fetchone()
        if not archive:
            return -1
        # Older trackers can reuse a previously archived ID. Do not report
        # such an event as already restored when the existing active row is
        # demonstrably a different event. Unknown owners and older timestamp
        # formats are deliberately not treated as evidence of a conflict.
        timestamp_format = '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9] [0-9][0-9]:[0-9][0-9]:[0-9][0-9]'
        conflict = db.execute('''SELECT 1 FROM history_archive_events archived
            JOIN detection_history active ON active.id=archived.original_id
            WHERE archived.archive_id=? AND archived.character_id IS ? AND (
                (active.character_id IS NOT NULL AND archived.character_id IS NOT NULL
                 AND active.character_id != archived.character_id)
                OR (active.recorded_at GLOB ? AND archived.recorded_at GLOB ?
                    AND active.recorded_at != archived.recorded_at)
            ) LIMIT 1''', (archive_id, owner, timestamp_format, timestamp_format)).fetchone()
        if conflict:
            from application.character_data_scope import ScopeUnavailable
            raise ScopeUnavailable('archive_id_conflict')
        before = db.total_changes
        db.execute('''INSERT OR IGNORE INTO detection_history(id,recorded_at,mode,message,kind,metadata,character_id,legacy_candidate)
            SELECT original_id,recorded_at,mode,message,kind,metadata,character_id,legacy_candidate FROM history_archive_events
            WHERE archive_id=? AND character_id IS ?''', (archive_id, owner))
        restored = db.total_changes - before
        db.execute('UPDATE detection_history_sequence SET last_id=MAX(last_id, (SELECT COALESCE(MAX(id),0) FROM detection_history)) WHERE id=1')
        return restored
    try:
        restored = _when_stopped(restore)
    except ValueError as error:
        return _scope_error(error)
    if restored is None:
        return jsonify({'request':'error', 'reason':'monitor_running'}), 409
    if restored == -1:
        return jsonify({'request':'error', 'reason':'not_found'}), 404
    return jsonify({'request':'success', 'restored':restored})


@app.route('/history-archives/<int:archive_id>/delete', methods=['POST'])
def history_delete_archive(archive_id):
    def delete(db, owner):
        if not db.execute('SELECT 1 FROM history_archive_events WHERE archive_id=? AND character_id IS ? LIMIT 1', (archive_id, owner)).fetchone():
            return False
        db.execute('DELETE FROM history_archive_events WHERE archive_id=? AND character_id IS ?', (archive_id, owner))
        db.execute('DELETE FROM history_archives WHERE id=? AND NOT EXISTS '
                   '(SELECT 1 FROM history_archive_events WHERE archive_id=?)', (archive_id, archive_id))
        steam_avatar_store.prune(db)
        return True
    try:
        deleted = _when_stopped(delete)
    except ValueError as error:
        return _scope_error(error)
    if deleted is None:
        return jsonify({'request':'error', 'reason':'monitor_running'}), 409
    if not deleted:
        return jsonify({'request':'error', 'reason':'not_found'}), 404
    return jsonify({'request':'success'})
