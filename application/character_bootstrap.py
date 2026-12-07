"""Prepare character-specific tracking before background workers start."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

from application import character_recovery
from application.leaderboard_namespaces import LeaderboardNamespace, active_namespace, registered_namespaces


def _validate_active_states(db, namespaces):
    """Reject orphaned or duplicated match identities before changing totals."""
    seen_matches = set()
    active_count = 0
    local_only_count = 0
    for namespace in namespaces:
        def table_exists(name):
            return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                                   (namespace.table(name),)).fetchone())
        character_rows = (db.execute('SELECT mode,active_character_id FROM ' +
                          namespace.quoted('tracker_character_match_state') +
                          ' WHERE active_character_id IS NOT NULL').fetchall()
                          if table_exists('tracker_character_match_state') else [])
        event_rows = (db.execute('SELECT mode,active_match FROM ' +
                      namespace.quoted('leaderboard_event_state') +
                      ' WHERE active_match IS NOT NULL').fetchall()
                      if table_exists('leaderboard_event_state') else [])
        if len(character_rows) > 1 or len(event_rows) > 1:
            raise ValueError('character_event_conflict')
        if event_rows and (not character_rows or event_rows[0][0] != character_rows[0][0]):
            raise ValueError('character_event_conflict')
        if character_rows:
            active_count += 1
            if not event_rows:
                local_only_count += 1
            else:
                match = event_rows[0][1]
                if not isinstance(match, str) or not match or match in seen_matches:
                    raise ValueError('character_event_conflict')
                seen_matches.add(match)
    # An unattributed local-only match has no durable match ID. When another
    # scope is also active, their distinction cannot be established safely.
    if local_only_count and active_count > 1:
        raise ValueError('character_event_conflict')


def _refuse_active_states(db, namespaces):
    """Refuse to close a fight whose owning context is not available."""
    for namespace in namespaces:
        for table, column in (('tracker_character_match_state', 'active_character_id'),
                              ('leaderboard_event_state', 'active_match')):
            exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                                (namespace.table(table),)).fetchone()
            if exists and db.execute('SELECT 1 FROM ' + namespace.quoted(table) +
                                     ' WHERE ' + column + ' IS NOT NULL LIMIT 1').fetchone():
                raise ValueError('foreign_active_match_origin')


def recover_before_workers(tracking, ranking, database_path, settings_path, reload_profile, *, recover_all_origins=False,
                           reject_historical_active=False):
    """Resolve an interrupted match once, or keep tracking and sync blocked.

    All locks are acquired before opening the database, in the same order as
    character selection. The transaction contains aggregate and per-character
    counters plus the outbox; an inconsistent state is never guessed at.
    """
    character_recovery.begin_startup()
    success = False
    try:
        if type(recover_all_origins) is not bool or type(reject_historical_active) is not bool:
            raise ValueError('invalid_recovery_scope')
        with ranking._CHARACTER_SELECTION_LOCK, tracking.monitor_lock, ranking._START_LOCK, ranking._LOCK:
            if tracking.run_monitor or tracking.fight or ranking._RUNNING:
                raise ValueError('character_recovery_busy')
            uri = Path(database_path).resolve().as_uri() + '?mode=rw'
            with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
                db.execute('BEGIN IMMEDIATE')
                try:
                    if reject_historical_active:
                        _refuse_active_states(db, (LeaderboardNamespace.production(),))
                    if getattr(sys, 'frozen', False):
                        # A Store process never writes development-origin state.
                        _refuse_active_states(db, registered_namespaces(db)[1:])
                        recovered = character_recovery.recover_interrupted(db, settings_path)
                    elif recover_all_origins:
                        namespaces = registered_namespaces(db)
                        _validate_active_states(db, namespaces)
                        recovered = sum(character_recovery.recover_interrupted(db, settings_path, namespace=namespace)
                                        for namespace in namespaces)
                    else:
                        # Existing startup callers remain historical until the
                        # complete origin isolation is ready to be activated.
                        recovered = character_recovery.recover_interrupted(db, settings_path)
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise
            if recovered:
                tracking.user = reload_profile()[0]
        success = True
        return True
    except Exception as error:
        from application.diagnostic_hooks import report_recovery_exception
        report_recovery_exception(error)
        return False
    finally:
        character_recovery.finish_startup(success=success)


def recover_after_monitor(tracking, ranking, database_path, settings_path, reload_profile, *, namespace=None):
    """Close a stopped worker's unfinished match while monitor_lock is held.

    The caller must not release monitor_lock until this returns. The worker is
    already stopped, so the active database record is no longer being updated.
    """
    character_recovery.begin_startup()
    success = False
    try:
        if namespace is None:
            current = active_namespace()
            # Preserve the historical callback contract in production.
            namespace = current if current.origin is not None else None
        with ranking._START_LOCK, ranking._LOCK:
            if tracking.run_monitor or not tracking.monitor_lock.locked():
                raise ValueError('character_recovery_busy')
            uri = Path(database_path).resolve().as_uri() + '?mode=rw'
            with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
                db.execute('BEGIN IMMEDIATE')
                try:
                    if namespace is None:
                        recovered = character_recovery.recover_interrupted(db, settings_path)
                    else:
                        if (not isinstance(namespace, LeaderboardNamespace)
                                or (getattr(sys, 'frozen', False) and namespace.origin is not None)
                                or namespace not in registered_namespaces(db)):
                            raise ValueError('unknown_active_match_origin')
                        recovered = character_recovery.recover_interrupted(db, settings_path, namespace=namespace)
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise
            if recovered:
                tracking.user = reload_profile()[0]
            tracking.fight = False
        success = True
        return True
    except Exception as error:
        from application.diagnostic_hooks import report_recovery_exception
        report_recovery_exception(error)
        return False
    finally:
        character_recovery.finish_startup(success=success)
