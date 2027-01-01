"""Safely prepare an explicit character choice from a copied save.

The service is deliberately inert until instantiated by the application.  It
never parses the game's original file.  The caller supplies the existing
tracking and leaderboard modules so selection can share their locks.
"""
from __future__ import annotations

import hashlib
import logging
import secrets
import sqlite3
import tempfile
import threading
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

from application import character_bundle_consent, character_consent, character_rich_consent, character_profiles, character_recovery, character_stats, elden_save_reader
from application import runtime_paths, steam_observation_consent
from application import elden_save_snapshot, leaderboard_characters, leaderboard_local_bootstrap
from application import usage_metrics, weapon_names


class CharacterServiceError(ValueError):
    def __init__(self, code, legacy_name=None):
        self.code = code
        self.legacy_name = legacy_name
        super().__init__(code)


# Only fixed reason names may be written: exception messages, profile names,
# request payloads and filesystem paths can contain private information.
_SELECTION_DIAGNOSTIC_REASONS = frozenset({
    'active_match', 'ambiguous_match_state', 'busy', 'tracking_running',
    'character_recovery_error', 'character_selection_changed',
    'confirmation_required', 'invalid_character_statistics',
    'invalid_statistics', 'legacy_already_associated',
    'legacy_association_required', 'legacy_name_mismatch',
    'legacy_name_missing', 'legacy_profile_unreadable', 'legacy_scores_unreadable',
    'character_statistics_exist', 'stale_snapshot', 'unavailable',
})
_SELECTION_DIAGNOSTIC_STAGES = frozenset({
    'request', 'selection_snapshot', 'selection_profile',
    'selection_legacy_preparation',
})


def _record_selection_failure(stage, error):
    """Record only a bounded, local and non-sensitive failure category."""
    if stage not in _SELECTION_DIAGNOSTIC_STAGES:
        stage = 'request'
    if isinstance(error, sqlite3.Error):
        reason = 'sqlite'
        code = getattr(error, 'sqlite_errorcode', None)
        detail = f' sqlite_code={code}' if type(code) is int and 0 <= code <= 0x7fffffff else ''
    else:
        reason = getattr(error, 'code', None)
        if reason is None and type(error) is ValueError and error.args:
            reason = error.args[0]
        reason = reason if isinstance(reason, str) and reason in _SELECTION_DIAGNOSTIC_REASONS else 'other'
        detail = ''
    message = f'{datetime.now().isoformat(timespec="seconds")} - character selection stage={stage} reason={reason}{detail}\n'
    try:
        primary = runtime_paths.data_dir()
    except (OSError, KeyError):
        primary = None
    try:
        fallback = Path(tempfile.gettempdir()) / 'Elden Ring PvP Tracker'
    except OSError:
        fallback = None
    for directory in (primary, fallback):
        if directory is None:
            continue
        try:
            directory.mkdir(parents=True, exist_ok=True)
            with (directory / 'tracker-errors.log').open('a', encoding='utf-8') as stream:
                stream.write(message)
            return True
        except (OSError, ValueError):
            continue
    return False


# A missing or unreadable startup value is deliberately different from a
# service that has never been started (for direct refresh callers).
_STARTUP_GLOBAL_UNSET = object()


def _observation_feature_available():
    if not runtime_paths.FROZEN or not runtime_paths.STORE_BUILD:
        return False
    try:
        from application import steam_observation_sync
        available = getattr(steam_observation_sync, 'publication_available', None)
        return callable(available) and available() is True
    except Exception:
        return False


def _weapon_labels(identifier):
    """An unavailable optional catalogue must not prevent local tracking."""
    try:
        return weapon_names.names(identifier)
    except (OSError, ValueError, TypeError, KeyError):
        return {}


def _ranking_database(ranking, namespace):
    try:
        return ranking._database(namespace=namespace)
    except TypeError:
        # Keep compatibility with the previous no-argument provider only for
        # the historical namespace. Local profiles must never fall back.
        if namespace is None or namespace.origin is None:
            return ranking._database()
        raise


def _global_participation(ranking, *, namespace=None):
    """Read the prior local opt-in without creating or changing settings."""
    try:
        uri = Path(_ranking_database(ranking, namespace)).resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
            table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='online_leaderboard'").fetchone()
            if not table:
                return False
            row = db.execute('SELECT enabled,delete_pending FROM online_leaderboard WHERE id=1').fetchone()
            if not row:
                return None if db.execute('SELECT 1 FROM online_leaderboard LIMIT 1').fetchone() else False
        if row[0] not in (0, 1) or row[1] not in (0, 1):
            return None
        return bool(row[0] and not row[1])
    except (AttributeError, OSError, TypeError, ValueError, sqlite3.Error):
        return None


def _leaderboard_previews(ranking, database_path, *, namespace=None):
    """Return locally accepted participation for safely associated profiles.

    The earlier tracker recorded consent at installation level. Its bound
    historical character inherits this local opt-in even while server adoption
    is pending; this is not evidence of publication or current server consent.
    Other characters require their own confirmed synchronization record.
    """
    try:
        namespace = leaderboard_characters._namespace(namespace)
        if not namespace.network_allowed:
            return False, set()
        if namespace.origin is not None:
            # Local identity and consent are stored in the shared character
            # DB. Never infer a local decision from the historical settings.
            uri = Path(database_path).resolve().as_uri() + '?mode=ro'
            with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
                db.execute('BEGIN')
                if not leaderboard_characters._exists(db, namespace, 'online_leaderboard'):
                    return False, set()
                row = db.execute('SELECT enabled,uuid,token,delete_pending,server_url FROM ' +
                                 namespace.quoted('online_leaderboard') + ' WHERE id=1').fetchone()
                if not row or row[0] not in (0, 1) or row[3] not in (0, 1):
                    return None, set()
                if not row[0]:
                    return False, set()
                if row[3] or row[4] != namespace.origin or not row[1] or not row[2]:
                    return None, set()
                state = leaderboard_characters.state(db, namespace=namespace)
                if not state or state['phase'] != 'adopted' or (state['server'], state['installation']) != (row[4], row[1]):
                    return None, set()
                confirmed = {state['legacy_character_id']}
                if leaderboard_characters._exists(db, namespace, 'leaderboard_character_baselines'):
                    confirmed.update(item[0] for item in db.execute(
                        'SELECT character_id FROM ' + namespace.quoted('leaderboard_character_baselines') + ' WHERE complete=1'))
                return True, confirmed
        settings_path = Path(_ranking_database(ranking, namespace))
        uri = settings_path.resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as settings:
            row = settings.execute('SELECT enabled,uuid,token,delete_pending,server_url '
                                   'FROM online_leaderboard WHERE id=1').fetchone()
        if not row or row[0] not in (0, 1) or row[3] not in (0, 1):
            return None, set()
        if row[0] == 0:
            return False, set()
        if row[3]:
            return None, set()
        uri = Path(database_path).resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
            db.execute('BEGIN')
            state = leaderboard_characters.state(db)
            if not state or state['phase'] not in ('pending', 'adopted'):
                return None, set()
            confirmed = set()
            # Require the same binding written atomically with the legacy
            # statistics; a pending protocol alone does not prove association.
            selection = character_profiles._selection(db)
            has_binding = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracker_character_legacy_stats'").fetchone()
            if selection and has_binding:
                binding = db.execute('SELECT character_id FROM tracker_character_legacy_stats WHERE id=1').fetchone()
                legacy_id = character_profiles._legacy_character_id(db, selection)
                if binding and binding[0] == legacy_id == state['legacy_character_id']:
                    confirmed.add(legacy_id)
            # Acknowledgements are scoped to a particular server and account;
            # only use them while both still match the current installation.
            if (row[1] and row[2] and row[4] and state['phase'] == 'adopted' and
                    (state['server'], state['installation']) == (row[4], row[1])):
                confirmed.add(state['legacy_character_id'])
                exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='leaderboard_character_baselines'").fetchone()
                if exists:
                    confirmed.update(item[0] for item in db.execute(
                        'SELECT character_id FROM leaderboard_character_baselines WHERE complete=1'))
        return (True, confirmed) if confirmed else (None, set())
    except (AttributeError, OSError, TypeError, sqlite3.Error, ValueError, character_profiles.CharacterProfileError):
        return None, set()


def _has_consent_match(characters, ident):
    """A grant requires exactly one slot with a single compatible candidate."""
    return sum(1 for char in characters if len(char.get('candidates', [])) == 1 and
               char['candidates'][0].get('id') == ident and
               char['candidates'][0].get('match') == 'consistent_unverified') == 1


class CharacterService:
    """Coordinate one tracker process; no work is started by construction."""

    def __init__(self, database_path, tracking, ranking, *, snapshot_module=elden_save_snapshot,
                 parse=elden_save_reader.parse_character_summaries, on_selection_status=None, namespace=None):
        self.database_path = Path(database_path)
        self.tracking = tracking
        self.ranking = ranking
        self.namespace = leaderboard_characters._namespace(namespace)
        self._scope = {} if self.namespace.origin is None else {'namespace': self.namespace}
        self.snapshot = snapshot_module
        self.parse = parse
        self._operation = threading.Lock()
        self._state = 'loading'
        self._refresh_diagnostic = (None, None)
        self._accounts = []
        self._summary = None
        self._copy = None
        self._digest = None
        self._token = None
        self._profile_refresh_pending = False
        # A different account can be browsed without replacing the snapshot
        # that validated the currently selected character for tracking.
        self._confirmed_snapshot = None
        self._last_attempted_account = None
        self._on_selection_status = on_selection_status
        self._startup_retry_active = False
        self._startup_retry_needed = False
        self._startup_global_participation = _STARTUP_GLOBAL_UNSET
        self._bundle_worker_lock = threading.Lock()
        self._bundle_worker_active = False

    def _notify_selection_status(self, status):
        # Optional instrumentation cannot block selection or corrupt its data.
        selected = status.get('selected') if isinstance(status, dict) else None
        if isinstance(selected, dict) and selected.get('id') and selected.get('account_id'):
            account = selected['account_id']
            if self._confirmed_snapshot and self._confirmed_snapshot[0] != selected['id']:
                self._confirmed_snapshot = None
            if status.get('state') == 'ready' and status.get('account_id') == account:
                if status.get('requires_selection') is False and self._summary is not None:
                    self._confirmed_snapshot = (selected['id'], account, self._summary)
                else:
                    self._confirmed_snapshot = None
            elif status.get('state') != 'ready' and self._last_attempted_account == account:
                self._confirmed_snapshot = None
        else:
            self._confirmed_snapshot = None
        if self._on_selection_status is not None:
            try:
                self._on_selection_status(self._tracking_status_locked())
            except Exception:
                pass
        self._schedule_bundle_reconcile(status)
        return self._public_status_locked(status)

    def _tracking_status_locked(self):
        """Recheck the confirmed profile independently of an account preview."""
        cached = self._confirmed_snapshot
        if cached is None:
            return self._status_locked()
        try:
            selected = self._selected()
        except (OSError, sqlite3.Error, ValueError, character_profiles.CharacterProfileError):
            self._confirmed_snapshot = None
            return self._status_locked()
        if not selected or (selected.get('id'), selected.get('account_id')) != cached[:2]:
            self._confirmed_snapshot = None
            return self._status_locked()
        return self._status_locked(summary_override=cached[2])

    def _public_status_locked(self, status):
        """Keep the active profile's selection requirement during a preview."""
        cached = self._confirmed_snapshot
        if not cached or (status.get('state') == 'ready' and status.get('account_id') == cached[1]):
            return status
        confirmed = self._tracking_status_locked()
        result = dict(status)
        result['preview_requires_selection'] = status.get('requires_selection', True)
        result['requires_selection'] = (confirmed.get('state') != 'ready' or
                                        confirmed.get('requires_selection') is not False)
        result['selected'] = confirmed.get('selected')
        result['legacy_association_required'] = confirmed.get('legacy_association_required', False)
        result['legacy_error'] = confirmed.get('legacy_error')
        return result

    def startup(self):
        """Schedule a startup copy without blocking the UI or tracker import."""
        # Capture the pre-existing installation preference before a user can
        # change it in this version, even when the save copy is still loading.
        if self.namespace.origin is None:
            self._startup_global_participation = _global_participation(self.ranking, namespace=self.namespace)
        self._startup_retry_active = True
        self._migrate_legacy_consent()
        thread = threading.Thread(target=self._startup_refresh, name='character-save-snapshot', daemon=True)
        try:
            thread.start()
        except Exception:
            self._startup_retry_active = False
            raise
        return thread

    def _startup_refresh(self):
        """Retry only startup association work deferred by a competing worker.

        Ranking synchronization also handles pending withdrawals, so it must
        remain free to start while the save is being copied. A temporary lock
        conflict must not permanently skip the historical association or its
        existing consent. No retry grants a new consent or changes an explicit
        refusal: the original migration and identity checks are run unchanged.
        """
        try:
            status = self.refresh()
            while self._startup_retry_needed:
                # Do not keep recopying the save while a fight or ranking
                # operation holds the same locks. This is a daemon thread and
                # neither the UI nor pending privacy operations wait for it.
                if (self.tracking.run_monitor or self.tracking.fight or
                        self.ranking._RUNNING or self.ranking._RECOVERY_GRANT):
                    threading.Event().wait(1)
                    continue
                self._startup_retry_needed = False
                with self._operation:
                    if self._state == 'ready' and self._summary is not None:
                        self._auto_associate_legacy(self._summary)
                    self._migrate_legacy_consent()
                    status = self._notify_selection_status(self._status_locked())
                if self._startup_retry_needed:
                    threading.Event().wait(1)

            # The first ranking attempt may have completed before an already
            # authorized historical character became available. Restart only
            # that failed attempt; never interpret an absent/refused consent as
            # permission. A running attempt must finish before this check.
            selected = status.get('selected') if isinstance(status, dict) else None
            if isinstance(selected, dict) and selected.get('ranking_consent') is True:
                while self.ranking._RUNNING:
                    threading.Event().wait(1)
                ranking_status = getattr(self.ranking, '_STATUS', {})
                start_sync = getattr(self.ranking, 'start_sync', None)
                if (isinstance(ranking_status, dict) and
                        ranking_status.get('state') == 'character_consent_required' and callable(start_sync)):
                    start_sync()
        finally:
            self._startup_retry_active = False

    def _defer_startup_retry(self):
        if self._startup_retry_active:
            self._startup_retry_needed = True

    def _selected(self):
        return character_profiles.selected(self.database_path)

    def _observation_current_installation(self):
        """Return a usable local installation ID, never its credential."""
        try:
            path = Path(_ranking_database(self.ranking, self.namespace)).resolve()
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
                row = db.execute('SELECT uuid,token,server_url FROM online_leaderboard WHERE id=1').fetchone()
            if (row and steam_observation_consent._uuid(row[0]) and row[1] and
                    row[2] == 'https://eldenringpvp.com'):
                return row[0]
        except (OSError, sqlite3.Error, ValueError, TypeError, AttributeError):
            pass
        return None

    def _blocked(self):
        return bool(self.tracking.run_monitor or self.tracking.fight or
                    self.tracking.monitor_lock.locked() or self.ranking._RUNNING or
                    self.ranking._RECOVERY_GRANT or character_recovery.startup_error())

    def _schedule_bundle_reconcile(self, status):
        """Resume sharing associated with an enabled ranking decision."""
        if not isinstance(status, dict):
            return
        selected = status.get('selected')
        if (status.get('state') != 'ready' or not isinstance(selected, dict) or not selected.get('ranking_bundle_pending') or
                selected.get('ranking_bundle_reconnect_required')):
            return
        with self._bundle_worker_lock:
            if self._bundle_worker_active:
                return
            self._bundle_worker_active = True

        def run():
            try:
                while not self._reconcile_bundle_once():
                    # The verified account or a prior withdrawal can become
                    # available later. This does not block tracking or deletes.
                    threading.Event().wait(5)
            finally:
                with self._bundle_worker_lock:
                    self._bundle_worker_active = False
        try:
            threading.Thread(target=run, name='character-bundle-consent', daemon=True).start()
        except Exception:
            with self._bundle_worker_lock:
                self._bundle_worker_active = False

    def _reconcile_bundle_once(self):
        """Apply the ranking choice once identity and prior withdrawals are ready."""
        changed = False
        with self._operation:
            locks = (self.ranking._CHARACTER_SELECTION_LOCK,
                     self.ranking._START_LOCK, self.ranking._LOCK)
            acquired = []
            try:
                for lock in locks:
                    if not lock.acquire(blocking=False):
                        return False
                    acquired.append(lock)
                if self.ranking._RUNNING or self.ranking._RECOVERY_GRANT or character_recovery.startup_error():
                    return False
                selected = self._selected()
                if not selected:
                    return True
                confirmed = self._confirmed_snapshot
                summary = (confirmed[2] if confirmed and
                           (selected.get('id'), selected.get('account_id')) == confirmed[:2]
                           else self._summary if self._state == 'ready' else None)
                if summary is None:
                    return False
                ident = selected['id']
                if selected.get('account_id') != str(summary.steam_id):
                    return True
                character_profiles.verify_selected_legacy(self.database_path, ident, **self._scope)
                observed = character_profiles.observe(self.database_path, summary)
                if not _has_consent_match(observed['characters'], ident):
                    return True
                uri = self.database_path.resolve().as_uri() + '?mode=rw'
                with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
                    db.execute('BEGIN IMMEDIATE')
                    try:
                        current = character_profiles.selected_on_connection(db)
                        bundle = character_bundle_consent.decision(db, ident, **self._scope)
                        if not current or current['id'] != ident or not character_consent.allowed(db, ident, **self._scope):
                            db.rollback()
                            return True
                        if self.namespace.origin is None:
                            enabled, installation, token, pending, server = self.ranking._settings(namespace=self.namespace)
                        else:
                            enabled, installation, token, pending, server = self.ranking._settings(namespace=self.namespace, connection=db)
                        root = self.ranking._base_url()
                        if bundle and (bundle['server'] != root or (installation and bundle['installation'] not in (None, installation))):
                            db.rollback()
                            return True
                        if not enabled or not installation or not token or pending or not root or server != root:
                            db.rollback()
                            return False
                        if self.namespace.origin is None:
                            event_permission = self.ranking._event_permission(namespace=self.namespace)
                        else:
                            row = db.execute('SELECT event_permission FROM ' +
                                             self.namespace.quoted('online_leaderboard') + ' WHERE id=1').fetchone()
                            event_permission = bool(row and row[0] == 1)
                        if not event_permission:
                            db.rollback()
                            return False
                        if self.namespace.origin is None and runtime_paths.FROZEN and runtime_paths.STORE_BUILD:
                            observation = steam_observation_consent.publication_decision(
                                db, self.namespace, ident, current_installation=installation)
                            if observation.get('delete_pending') or observation.get('reconnect_required'):
                                db.rollback()
                                return False
                        rich = character_rich_consent.decision(db, ident, **self._scope)
                        if rich['allowed'] and not character_rich_consent.allowed(db, ident, root, installation, **self._scope):
                            # The previous grant is attached to another
                            # installation; a retry cannot safely transfer it.
                            db.rollback()
                            return True
                        if not bundle:
                            character_bundle_consent.record(db, ident, root, installation, **self._scope)
                        else:
                            character_bundle_consent.bind_installation(db, ident, root, installation, **self._scope)
                        character_rich_consent.set_decision(db, ident, True, root, installation, **self._scope)
                        if self.namespace.origin is None and runtime_paths.FROZEN and runtime_paths.STORE_BUILD:
                            if not _observation_feature_available():
                                db.rollback()
                                return False
                            steam_observation_consent.set_publication_consent(db, self.namespace, ident, True)
                        db.commit()
                        changed = True
                    except BaseException:
                        db.rollback()
                        raise
            except (OSError, sqlite3.Error, ValueError, TypeError, AttributeError):
                return False
            finally:
                for lock in reversed(acquired):
                    lock.release()
        if changed:
            try:
                from application import steam_observation_sync
                steam_observation_sync.notify(1)
            except (ImportError, AttributeError):
                pass
            if self.namespace.origin is None:
                try:
                    self.ranking.start_sync()
                except (OSError, sqlite3.Error, ValueError, AttributeError):
                    pass
        return True

    def status(self):
        """Return only data intended for this local authenticated interface."""
        with self._operation:
            result = self._public_status_locked(self._status_locked())
        self._schedule_bundle_reconcile(result)
        return result

    def diagnostic_status(self, *, participation=False):
        """Return fixed, non-identifying status codes from the latest refresh."""
        with self._operation:
            # status() may start consent reconciliation. Keep diagnostics read-only.
            status = self._status_locked(diagnostic=True)
            state = status.get('state', 'error')
            stage, reason = self._refresh_diagnostic
            # Status itself can fail after a successful refresh. Do not attribute
            # that error to an earlier snapshot operation.
            if state != self._state:
                stage, reason = 'status', 'unavailable'
            result = {'state': state, 'stage': stage, 'reason': reason}
            if participation:
                selected = status.get('selected') or {}
                matched = bool(selected and state == 'ready' and
                               selected.get('account_id') == status.get('account_id') and
                               _has_consent_match(status['characters'], selected['id']))
                needs_selection = status.get('requires_selection') or (state == 'ready' and not matched)
                result.update(
                    selected=bool(selected) if state != 'error' else None,
                    snapshot_ready=bool(matched and not needs_selection and status.get('snapshot_token')),
                    requires_selection=needs_selection,
                    character_consent=selected.get('ranking_consent'),
                    bundle_pending=selected.get('ranking_bundle_pending'),
                    reconnect_required=selected.get('ranking_bundle_reconnect_required'),
                    tracking=status.get('tracking_active'), combat=status.get('active_combat'),
                    blocked=status.get('change_blocked'))
            return result

    def _status_locked(self, *, summary_override=None, diagnostic=False):
        try:
            selected = self._selected()
            legacy_error = None
            if selected:
                try:
                    character_profiles.verify_selected_legacy(self.database_path, selected['id'], **self._scope)
                except character_profiles.CharacterProfileError as error:
                    if error.code in ('legacy_name_mismatch', 'legacy_name_missing',
                                      'legacy_profile_unreadable', 'legacy_scores_unreadable'):
                        legacy_error = ('legacy_profile_unreadable' if error.code == 'legacy_scores_unreadable'
                                        else error.code)
                    else:
                        raise
                # Include localized labels in the response only. The stored
                # character keeps its raw ID and is independent of UI language.
                selected = dict(selected)
                selected['main_weapon_labels'] = _weapon_labels(selected.get('main_weapon'))
                selected['ranking_consent'] = None
                selected['ranking_consent_update_required'] = False
                selected['ranking_bundle_pending'] = False
                selected['ranking_bundle_reconnect_required'] = False
                selected['rich_consent'] = {'allowed': False, 'decided': False, 'delete_pending': False}
                store_observations = bool(self.namespace.origin is None and runtime_paths.FROZEN and runtime_paths.STORE_BUILD)
                observation_available = bool(store_observations and _observation_feature_available())
                selected['observation_consent'] = {'allowed': False, 'decided': False, 'delete_pending': False,
                                                   'available': observation_available, 'reconnect_required': False}
                try:
                    uri = self.database_path.resolve().as_uri() + '?mode=ro'
                    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
                        if self.namespace.network_allowed:
                            rank = character_consent.decision(db, selected['id'], **self._scope)
                            if diagnostic:
                                # The stored choice and current save readiness are
                                # separate, including after a failed refresh.
                                selected['ranking_consent'] = rank
                            bundle = character_bundle_consent.decision(db, selected['id'], **self._scope)
                            selected['ranking_consent_update_required'] = False
                            selected['rich_consent'] = character_rich_consent.decision(db, selected['id'], **self._scope)
                            if store_observations:
                                selected['observation_consent'] = dict(
                                    steam_observation_consent.publication_decision(
                                        db, self.namespace, selected['id'],
                                        current_installation=self._observation_current_installation()),
                                    available=observation_available)
                            if rank is True:
                                needs_observations = store_observations
                                selected['ranking_bundle_pending'] = (
                                    not bundle or not bundle['installation'] or not selected['rich_consent']['allowed'] or
                                    (needs_observations and (not observation_available or not selected['observation_consent']['allowed'])))
                                if self.namespace.origin is None:
                                    installation = self._observation_current_installation()
                                elif character_consent._exists(db, self.namespace.table('online_leaderboard')):
                                    row = db.execute('SELECT uuid,server_url FROM ' +
                                                     self.namespace.quoted('online_leaderboard') + ' WHERE id=1').fetchone()
                                    installation = row[0] if row and row[1] == self.namespace.origin else None
                                else:
                                    installation = None
                                if not installation:
                                    selected['ranking_bundle_pending'] = True
                                if (bundle and bundle['installation'] and installation and
                                        bundle['installation'] != installation):
                                    selected['ranking_bundle_reconnect_required'] = True
                                if installation and selected['rich_consent']['allowed'] and not character_rich_consent.allowed(
                                        db, selected['id'], bundle['server'] if bundle else self.ranking._base_url(), installation, **self._scope):
                                    # A prior grant belongs to another account or
                                    # is unreadable; never silently transfer it.
                                    selected['ranking_bundle_pending'] = True
                                    selected['ranking_bundle_reconnect_required'] = True
                except (OSError, sqlite3.Error, ValueError):
                    pass
            state = 'ready' if summary_override is not None else self._state
            summary = summary_override if summary_override is not None else self._summary
            result = {'state': state, 'characters': [], 'selected': selected,
                      'accounts': list(self._accounts), 'requires_selection': selected is None or legacy_error is not None,
                      'legacy_error': legacy_error,
                      'legacy_association_required': False,
                      'profile_refresh_pending': self._profile_refresh_pending,
                      'tracking_active': bool(self.tracking.run_monitor),
                      'active_combat': bool(self.tracking.fight), 'change_blocked': self._blocked()}
            if state != 'ready' or summary is None:
                return result
            observed = character_profiles.observe(self.database_path, summary)
            characters = observed['characters']
            compatible = any(candidate['id'] == observed['selected_id'] and candidate['match'] == 'consistent_unverified'
                             for char in characters for candidate in char['candidates'])
            result.update(characters=characters, account_id=str(summary.steam_id),
                          selected=selected, snapshot_token=self._token,
                          requires_selection=not compatible or legacy_error is not None,
                          # Existing remote scores may outlive empty local
                          # counters. Ask explicitly even on a fresh profile.
                          legacy_association_required=selected is None)
            if diagnostic:
                # No avatar, statistics or play-time previews for a support report.
                return result
            known = {item['id']: item for item in observed['known_characters']}
            try:
                avatars = character_profiles.avatar_previews(self.database_path, summary, **self._scope)
            except (OSError, sqlite3.Error, ValueError, character_profiles.CharacterProfileError):
                # A missing or unreadable optional image must not prevent the
                # user from selecting a character or reveal another profile.
                avatars = {}
            try:
                statistics = character_profiles.stats_previews(self.database_path, summary, **self._scope)
            except (OSError, sqlite3.Error, ValueError, character_profiles.CharacterProfileError):
                # A missing or unreadable optional record does not block the
                # selector or substitute aggregate scores from another profile.
                statistics = {}
            if self.namespace.origin is None:
                ranking_enabled, ranking_confirmed = _leaderboard_previews(self.ranking, self.database_path)
            else:
                ranking_enabled, ranking_confirmed = _leaderboard_previews(self.ranking, self.database_path, namespace=self.namespace)
            try:
                uri = self.database_path.resolve().as_uri() + '?mode=ro'
                with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
                    db.execute('BEGIN')
                    consent_by_id = {}
                    rich_consent_by_id = {}
                    for char in characters:
                        candidates = char.get('candidates', [])
                        if len(candidates) != 1 or candidates[0].get('match') != 'consistent_unverified':
                            continue
                        ident = candidates[0].get('id')
                        try:
                            if self.namespace.network_allowed:
                                consent_by_id[ident] = character_consent.decision(db, ident, **self._scope)
                                rich_consent_by_id[ident] = character_rich_consent.decision(db, ident, **self._scope)
                        except (TypeError, ValueError):
                            continue
            except (OSError, sqlite3.Error, ValueError):
                consent_by_id = {}
                rich_consent_by_id = {}
            for char in characters:
                char['avatar'] = avatars.get(char['slot_index'], '')
                char['stats'] = statistics.get(char['slot_index'])
                char['main_weapon_labels'] = _weapon_labels(char.get('main_weapon'))
                # Only the sole compatible association may supply per-character
                # data; a reused slot or conflicting legacy identity is not proof.
                candidates = char['candidates']
                candidate = candidates[0] if len(candidates) == 1 and candidates[0]['match'] == 'consistent_unverified' else None
                if candidate and legacy_error and candidate['id'] == observed['selected_id']:
                    candidate = None
                ident = candidate['id'] if candidate else None
                consent = consent_by_id.get(ident)
                char['ranking_consent'] = consent
                if selected and ident and selected['id'] == ident:
                    selected['ranking_consent'] = consent
                    selected['rich_consent'] = rich_consent_by_id.get(ident, {'allowed': False, 'decided': False, 'delete_pending': False})
                totals = char['stats']
                combats = sum(totals[mode]['combats'] for mode in ('Arena', 'Invasion', 'Defense')) if totals else None
                leaderboard = (False if ident and (ranking_enabled is False or consent is False) else
                               True if ident and consent is True and ranking_enabled is True and ident in ranking_confirmed else None)
                tracker_seconds = usage_metrics.character_seconds(ident) if ident else None
                char['tracker_summary'] = {'tracker_seconds': tracker_seconds, 'leaderboard': leaderboard, 'combats': combats}
                for candidate in char['candidates']:
                    candidate.update({key: known[candidate['id']][key]
                                      for key in ('name', 'level') if candidate['id'] in known})
            return result
        except (OSError, sqlite3.Error, ValueError, character_profiles.CharacterProfileError):
            return {'state': 'error', 'characters': [], 'selected': None,
                    'requires_selection': True, 'legacy_association_required': False,
                    'profile_refresh_pending': self._profile_refresh_pending,
                    'tracking_active': bool(self.tracking.run_monitor),
                    'active_combat': bool(self.tracking.fight), 'change_blocked': self._blocked()}

    def refresh(self, account_id=None):
        """Copy, validate and publish a new candidate list, or a safe error."""
        with self._operation:
            self._last_attempted_account = (account_id or
                                            (self._confirmed_snapshot[1] if self._confirmed_snapshot else None))
            self._summary = self._copy = self._digest = self._token = None
            self._accounts = []
            self._refresh_diagnostic = (None, None)
            stage = 'accounts'
            try:
                self._accounts = self.snapshot.accounts()
                if self._confirmed_snapshot and self._confirmed_snapshot[1] not in self._accounts:
                    # Enumeration has established that the confirmed save is
                    # no longer available, even if a different account loads.
                    self._confirmed_snapshot = None
                if account_id is None and len(self._accounts) > 1:
                    # A previously chosen account is safe to prefer; never pick
                    # one account arbitrarily on a new installation.
                    selected = self._selected()
                    previous = selected.get('account_id') if selected else None
                    if previous in self._accounts:
                        account_id = previous
                    else:
                        self._state = 'account_selection_required'
                        return self._notify_selection_status(self._status_locked())
                self._last_attempted_account = account_id or (self._accounts[0] if len(self._accounts) == 1 else None)
                last_error = None
                stage = 'snapshot'
                for attempt in range(3):
                    try:
                        copied = self.snapshot.snapshot(account_id)
                        last_error = None
                        break
                    except self.snapshot.SnapshotError as error:
                        last_error = error
                        if error.reason not in ('copy_unavailable', 'source_changed') or attempt == 2:
                            break
                        time.sleep(.15)
                if last_error:
                    raise last_error
                file = copied.path / 'ER0000.sl2'
                stage = 'read_save'
                if (self.snapshot._has_link_component(file) or not file.is_file() or
                        file.stat().st_size > 64 * 1024 * 1024):
                    raise elden_save_reader.SaveFormatError('Unsupported save copy')
                data = file.read_bytes()
                stage = 'parse_save'
                summary = self.parse(data)
                if str(summary.steam_id) != copied.account_id:
                    raise elden_save_reader.SaveFormatError('Save account mismatch')
                # Validation also ensures the destination database and the
                # extracted account/slot fields are safe for selection.
                # Compare the main save's bytes on subsequent actions. The
                # snapshot fingerprint includes unrelated auxiliary files,
                # whose changes do not alter the character being presented.
                stage = 'profile'
                observed = character_profiles.observe(self.database_path, summary)
                self._update_selected_if_safe(summary, observed)
                self._summary, self._copy = summary, file
                self._digest, self._token = hashlib.sha256(data).digest(), secrets.token_urlsafe(32)
                self._state = 'ready'
                self._auto_associate_legacy(summary)
                self._migrate_legacy_consent()
                try:
                    legacy_id = character_profiles.verified_legacy_character(self.database_path, summary)
                    if legacy_id:
                        usage_metrics.migrate_legacy_usage(legacy_id)
                except Exception as error:
                    # Optional accounting must never prevent the tracker from
                    # starting or expose any saved profile in the logs.
                    logging.getLogger(__name__).warning('Legacy usage migration failed: %s', type(error).__name__)
            except self.snapshot.SnapshotError as error:
                self._state = 'account_selection_required' if error.reason == 'account_selection_required' else 'no_save' if error.reason in ('no_save', 'account_unavailable') else 'copy_error'
                reasons = {'source_unavailable', 'invalid_destination', 'unsupported_entry',
                           'invalid_account', 'copy_unavailable', 'no_save',
                           'account_selection_required', 'account_unavailable',
                           'source_changed', 'copy_verification_failed'}
                self._refresh_diagnostic = (stage, error.reason if error.reason in reasons else 'other')
            except elden_save_reader.SaveFormatError:
                self._state = 'unsupported_save'
                self._refresh_diagnostic = (stage, 'unsupported_save')
            except (OSError, sqlite3.Error, ValueError, character_profiles.CharacterProfileError) as error:
                self._state = 'error'
                reason = ('database_error' if isinstance(error, sqlite3.Error) else
                          'os_error' if isinstance(error, OSError) else
                          'profile_error' if isinstance(error, character_profiles.CharacterProfileError) else 'value_error')
                self._refresh_diagnostic = (stage, reason)
            return self._notify_selection_status(self._status_locked())

    def _migrate_legacy_consent(self):
        """Preserve only the previously bound legacy profile's old opt-in."""
        if self.namespace.origin is not None:
            # Historical opt-in belongs to its original server only.
            return
        if character_recovery.startup_error():
            return
        locks = (self.ranking._CHARACTER_SELECTION_LOCK, self.tracking.monitor_lock,
                 self.ranking._START_LOCK, self.ranking._LOCK)
        acquired = []
        try:
            for lock in locks:
                if not lock.acquire(blocking=False):
                    self._defer_startup_retry()
                    return
                acquired.append(lock)
            if (self.tracking.run_monitor or self.tracking.fight or self.ranking._RUNNING or
                    self.ranking._RECOVERY_GRANT or character_recovery.startup_error()):
                if not character_recovery.startup_error():
                    self._defer_startup_retry()
                return
            captured = self._startup_global_participation
            enabled = _global_participation(self.ranking, namespace=self.namespace)
            if captured is _STARTUP_GLOBAL_UNSET:
                # Direct refresh callers keep the historical retry behavior.
                if enabled is None:
                    return
            elif captured is True:
                # A later withdrawal takes precedence; an unreadable current
                # setting can never authorize the transfer.
                if enabled is None:
                    return
                enabled = enabled is True
            else:
                # Neither an earlier refusal nor an unreadable startup value
                # may become consent. Record a fail-closed marker so a later
                # global opt-in can still be explicitly requested by the user.
                enabled = False
            uri = self.database_path.resolve().as_uri() + '?mode=rw'
            with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
                db.execute('BEGIN IMMEDIATE')
                try:
                    character_consent.migrate_legacy(db, enabled)
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise
        except (OSError, sqlite3.Error, ValueError, character_profiles.CharacterProfileError):
            # An unreadable optional preference never authorizes publication.
            return
        finally:
            for lock in reversed(acquired):
                lock.release()

    @staticmethod
    def _prepare_selected(db, ident):
        """Keep the original callback for the historical onboarding path."""
        if leaderboard_characters.state(db) is None:
            character_stats.legacy_snapshot(db, ident)
            leaderboard_characters.stage(db, ident)
        active = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracker_character_match_state'").fetchone()
        if active and db.execute('SELECT 1 FROM tracker_character_match_state WHERE active_character_id IS NOT NULL LIMIT 1').fetchone():
            raise CharacterServiceError('active_match')
        old_state = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='leaderboard_event_state'").fetchone()
        if old_state and db.execute('SELECT 1 FROM leaderboard_event_state WHERE active_match IS NOT NULL LIMIT 1').fetchone():
            raise CharacterServiceError('active_match')

    def _prepare_selected_scoped(self, db, ident):
        """Stage a selection using only this service's network namespace."""
        namespace = self.namespace
        if namespace.origin is None:
            return self._prepare_selected(db, ident)
        # The character and aggregate counters are shared, while each server
        # has a separate match state, protocol and event queue.
        character_stats._schema(db, namespace=namespace)
        active = namespace.quoted('tracker_character_match_state')
        if db.execute('SELECT 1 FROM ' + active + ' WHERE active_character_id IS NOT NULL LIMIT 1').fetchone():
            raise CharacterServiceError('active_match')
        if (leaderboard_characters._exists(db, namespace, 'leaderboard_event_state') and
                db.execute('SELECT 1 FROM ' + namespace.quoted('leaderboard_event_state') + ' WHERE active_match IS NOT NULL LIMIT 1').fetchone()):
            raise CharacterServiceError('active_match')
        leaderboard_local_bootstrap._require_no_active_match(db)
        if not namespace.network_allowed or leaderboard_characters.state(db, namespace=namespace) is None:
            # A previously selected different character must not receive the
            # historical aggregate just because it is selected now.
            binding = db.execute('SELECT character_id FROM tracker_character_legacy_stats WHERE id=1').fetchone()
            if binding is None:
                selection = character_profiles._selection(db)
                old = selection[2] if selection and selection[1] == 'associated' else None
                if old and old != ident:
                    raise CharacterServiceError('legacy_association_required')
                if db.execute('SELECT COUNT(*) FROM tracker_characters').fetchone()[0] != 1:
                    raise CharacterServiceError('legacy_association_required')
                character_stats.legacy_snapshot(db, ident, namespace=namespace)
                binding = (ident,)
            if namespace.network_allowed:
                leaderboard_characters._schema(db, namespace=namespace)
                leaderboard_local_bootstrap.stage_legacy(db, namespace, binding[0])

    def _freeze_legacy_for_local_consent(self, db, ident):
        if self.namespace.origin is None or not self.namespace.network_allowed:
            return
        state = leaderboard_characters.state(db, namespace=self.namespace)
        if state and state.get('legacy_character_id') == ident:
            leaderboard_local_bootstrap.freeze_legacy_on_consent(db, self.namespace, ident)

    def _auto_associate_legacy(self, summary):
        """Migrate one exact historical identity without guessing an association."""
        if character_recovery.startup_error():
            return
        try:
            slot = character_profiles.legacy_unique_slot(self.database_path, summary)
        except (OSError, sqlite3.Error, ValueError, character_profiles.CharacterProfileError):
            return
        if slot is None:
            return
        locks = (self.ranking._CHARACTER_SELECTION_LOCK, self.tracking.monitor_lock,
                 self.ranking._START_LOCK, self.ranking._LOCK)
        acquired = []
        try:
            for lock in locks:
                if not lock.acquire(blocking=False):
                    self._defer_startup_retry()
                    return
                acquired.append(lock)
            if (self.tracking.run_monitor or self.tracking.fight or self.ranking._RUNNING or
                    self.ranking._RECOVERY_GRANT or character_recovery.startup_error()):
                if not character_recovery.startup_error():
                    self._defer_startup_retry()
                return
            # Re-copy and compare, as for an explicit selection, so a stale
            # identity never binds historical scores to a changed slot.
            fresh = self.snapshot.snapshot(str(summary.steam_id))
            if fresh.account_id != str(summary.steam_id):
                return
            fresh_file = fresh.path / 'ER0000.sl2'
            if (self.snapshot._has_link_component(fresh_file) or not fresh_file.is_file() or
                    fresh_file.stat().st_size > 64 * 1024 * 1024):
                return
            data = fresh_file.read_bytes()
            if not secrets.compare_digest(hashlib.sha256(data).digest(), self._digest):
                return
            if self.parse(data) != summary:
                return
            character_profiles.select(self.database_path, summary, slot,
                                      associate_legacy=True, automatic_legacy=True,
                                      on_selected=self._prepare_selected_scoped, **self._scope)
        except (OSError, sqlite3.Error, ValueError, character_profiles.CharacterProfileError,
                self.snapshot.SnapshotError, elden_save_reader.SaveFormatError):
            # A blocked or incomplete migration leaves the old data intact;
            # the user can refresh or choose explicitly instead.
            return
        finally:
            for lock in reversed(acquired):
                lock.release()

    def _update_selected_if_safe(self, summary, observed):
        """Refresh matching saved details without changing character identity.

        A matching slot is only a candidate, not proof; mismatches require the
        explicit selection flow. Busy locks defer the update without blocking.
        """
        saved = self._selected()
        if not saved:
            self._profile_refresh_pending = False
            return
        current = next((char for char in observed['characters']
                        if any(candidate['id'] == saved['id'] and candidate['match'] == 'consistent_unverified'
                               for candidate in char['candidates'])), None)
        # A legacy profile may have been confirmed before this version could
        # name its class. A unique exact historical name/level match permits
        # filling only that missing class, without accepting changed known
        # classes or any other ambiguous identity.
        fill_legacy_class = False
        if current is None and saved.get('starting_class') is None:
            try:
                legacy_id = character_profiles.verified_legacy_character(self.database_path, summary)
                if legacy_id == saved['id']:
                    current = next((char for char in observed['characters']
                                    if len(char['candidates']) == 1 and
                                    char['candidates'][0]['id'] == legacy_id), None)
                    fill_legacy_class = current is not None
            except (OSError, sqlite3.Error, ValueError, character_profiles.CharacterProfileError):
                pass
        if current is None:
            self._profile_refresh_pending = False
            return
        detail = next(char for char in summary.characters if char.slot_index == current['slot_index'])
        try:
            _, needs_avatar = character_profiles.verify_selected_legacy(self.database_path, saved['id'], **self._scope)
        except (OSError, sqlite3.Error, ValueError, character_profiles.CharacterProfileError):
            # Status reports legacy mismatches; leave all previous data intact.
            self._profile_refresh_pending = False
            return
        current_payload = character_profiles._payload(summary, detail)
        if (not fill_legacy_class and saved.get('level') == detail.level and saved.get('seconds_played') == detail.seconds_played and
                saved.get('main_weapon') == detail.main_weapon and
                saved.get('name_mismatch_ack') == current_payload.get('name_mismatch_ack') and
                saved.get('avatar_name_ambiguous') == current_payload.get('avatar_name_ambiguous') and
                not needs_avatar):
            self._profile_refresh_pending = False
            return
        self._profile_refresh_pending = True
        # Do not mutate a previously confirmed profile while the match state
        # could not be reconciled. Keep the refresh explicitly pending so the
        # user can retry once recovery is possible.
        if character_recovery.startup_error():
            return
        locks = (self.ranking._CHARACTER_SELECTION_LOCK, self.tracking.monitor_lock,
                 self.ranking._START_LOCK, self.ranking._LOCK)
        acquired = []
        try:
            for lock in locks:
                if not lock.acquire(blocking=False):
                    return
                acquired.append(lock)
            if (self.tracking.run_monitor or self.tracking.fight or self.ranking._RUNNING or
                    self.ranking._RECOVERY_GRANT or character_recovery.startup_error()):
                return
            current_saved = self._selected()
            if not current_saved or current_saved['id'] != saved['id']:
                return
            if fill_legacy_class and (current_saved.get('starting_class') is not None or
                    character_profiles.verified_legacy_character(self.database_path, summary) != saved['id']):
                return
            # An incomplete transition must never be upgraded implicitly.
            uri = self.database_path.resolve().as_uri() + '?mode=ro'
            with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
                if self.namespace.network_allowed and leaderboard_characters.state(db, namespace=self.namespace) is None:
                    return
            character_profiles.select(self.database_path, summary, detail.slot_index,
                                      existing_id=saved['id'], confirm_ambiguous=fill_legacy_class,
                                      associate_legacy=False, **self._scope)
            self._profile_refresh_pending = False
        except (OSError, sqlite3.Error, ValueError, character_profiles.CharacterProfileError):
            # Keep the confirmed data unchanged and let the next refresh retry.
            return
        finally:
            for lock in reversed(acquired):
                lock.release()

    def set_consent(self, request, *, rich=False, observations=False):
        """Change the selected profile's local decision without reselecting it."""
        if not self.namespace.network_allowed:
            raise CharacterServiceError('not_configured')
        if (not isinstance(request, dict) or
                not {'character_id', 'consent', 'snapshot_token'} <= set(request) or
                set(request) - {'character_id', 'consent', 'snapshot_token', 'consent_version'} or
                type(request.get('consent')) is not bool):
            raise CharacterServiceError('invalid_request')
        version = request.get('consent_version')
        if version is not None and (rich or observations or request['consent'] is not True or
                                    version != character_bundle_consent.VERSION):
            raise CharacterServiceError('invalid_request')
        # An older client's withdrawal applies to the whole participation;
        # an independent grant cannot silently enable ranking participation.
        if not request['consent']:
            return self._revoke_bundle_consent(request['character_id'])
        if rich or observations:
            raise CharacterServiceError('sharing_managed_by_ranking')
        token = request.get('snapshot_token')
        if not isinstance(token, str) or not token.isascii() or len(token) > 128:
            raise CharacterServiceError('stale_snapshot')
        with self._operation:
            if (self._state != 'ready' or not self._token or not self._summary or
                    not secrets.compare_digest(token, self._token)):
                raise CharacterServiceError('stale_snapshot')
            locks = (self.ranking._CHARACTER_SELECTION_LOCK, self.tracking.monitor_lock,
                     self.ranking._START_LOCK, self.ranking._LOCK)
            acquired = []
            try:
                for lock in locks:
                    if not lock.acquire(blocking=False):
                        raise CharacterServiceError('busy')
                    acquired.append(lock)
                if (self.tracking.run_monitor or self.tracking.fight or self.ranking._RUNNING or
                        self.ranking._RECOVERY_GRANT or character_recovery.startup_error()):
                    raise CharacterServiceError('busy')
                selected = self._selected()
                ident = request['character_id']
                if not selected or selected.get('id') != ident:
                    raise CharacterServiceError('character_selection_changed')
                character_profiles.verify_selected_legacy(self.database_path, ident, **self._scope)
                observed = character_profiles.observe(self.database_path, self._summary)
                if not _has_consent_match(observed['characters'], ident):
                    raise CharacterServiceError('confirmation_required')
                # Consent must refer to the same validated save that the user
                # saw; never bind a decision to a slot changed meanwhile.
                copied = self.snapshot.snapshot(str(self._summary.steam_id))
                file = copied.path / 'ER0000.sl2'
                if (copied.account_id != str(self._summary.steam_id) or
                        self.snapshot._has_link_component(file) or not file.is_file() or
                        file.stat().st_size > 64 * 1024 * 1024):
                    raise CharacterServiceError('stale_snapshot')
                data = file.read_bytes()
                if not secrets.compare_digest(hashlib.sha256(data).digest(), self._digest) or self.parse(data) != self._summary:
                    raise CharacterServiceError('stale_snapshot')
                uri = self.database_path.resolve().as_uri() + '?mode=rw'
                with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
                    db.execute('BEGIN IMMEDIATE')
                    try:
                        current = character_profiles.selected_on_connection(db)
                        if not current or current['id'] != ident:
                            raise CharacterServiceError('character_selection_changed')
                        if observations:
                            if not character_consent.allowed(db, ident, **self._scope):
                                raise CharacterServiceError('character_consent_required')
                            if self.namespace.origin is None:
                                enabled, installation, token, pending, server = self.ranking._settings(namespace=self.namespace)
                            else:
                                enabled, installation, token, pending, server = self.ranking._settings(namespace=self.namespace, connection=db)
                            root = self.ranking._base_url()
                            event_permission = self.ranking._event_permission(namespace=self.namespace)
                            if (not enabled or not installation or not token or pending or not root or server != root or
                                    not event_permission or (self.namespace.origin is not None and root != self.namespace.origin)):
                                raise CharacterServiceError('observation_account_required')
                            steam_observation_consent.set_publication_consent(db, self.namespace, ident, True)
                        elif rich:
                            if self.namespace.origin is None:
                                enabled, installation, token, pending, server = self.ranking._settings(namespace=self.namespace)
                            else:
                                enabled, installation, token, pending, server = self.ranking._settings(namespace=self.namespace, connection=db)
                            root = self.ranking._base_url()
                            if self.namespace.origin is not None and root != self.namespace.origin:
                                raise CharacterServiceError('rich_server_changed')
                            if request['consent'] and (not enabled or not installation or not token or pending or not root or server != root):
                                raise CharacterServiceError('rich_account_required')
                            character_rich_consent.set_decision(db, ident, request['consent'], root, installation, **self._scope)
                        else:
                            if request['consent'] and self.namespace.origin is not None:
                                self._prepare_selected_scoped(db, ident)
                                self._freeze_legacy_for_local_consent(db, ident)
                            character_consent.set_decision(db, ident, request['consent'], **self._scope)
                        db.commit()
                        if rich and self.namespace.origin is None and isinstance(getattr(self.ranking, '_STATUS', None), dict):
                            self.ranking._STATUS['enriched_sync_state'] = 'pending'
                    except BaseException:
                        db.rollback()
                        raise
                response = {'success': True, 'status': self._status_locked()}
            except self.snapshot.SnapshotError:
                raise CharacterServiceError('stale_snapshot') from None
            except (OSError, sqlite3.Error, ValueError, character_profiles.CharacterProfileError,
                    elden_save_reader.SaveFormatError) as error:
                if isinstance(error, CharacterServiceError):
                    raise
                if (rich or observations) and str(error) in ('rich_deletion_pending', 'rich_account_required', 'rich_server_changed', 'character_consent_required', 'observation_account_required', 'observation_withdrawal_pending'):
                    raise CharacterServiceError(str(error)) from None
                raise CharacterServiceError(getattr(error, 'code', 'unavailable')) from None
            finally:
                for lock in reversed(acquired):
                    lock.release()
            if not rich and not observations:
                from application import steam_game_names
                steam_game_names.wake_sync()
            if observations:
                try:
                    from application import steam_observation_sync
                    steam_observation_sync.notify(1)
                except (ImportError, AttributeError):
                    pass
            if self.namespace.origin is None and (rich or not request['consent']):
                try:
                    self.ranking.start_sync()
                except (OSError, sqlite3.Error, ValueError, AttributeError):
                    # The saved choice and any deletion request stay durable.
                    pass
            self._schedule_bundle_reconcile(response['status'])
            return response

    def _revoke_bundle_consent(self, ident):
        """Record all withdrawals immediately, even during an active fight."""
        with self._operation:
            locks = (self.ranking._CHARACTER_SELECTION_LOCK, self.ranking._LOCK)
            acquired = []
            try:
                for lock in locks:
                    if not lock.acquire(timeout=5):
                        raise CharacterServiceError('busy')
                    acquired.append(lock)
                selected = self._selected()
                if not selected or selected.get('id') != ident:
                    raise CharacterServiceError('character_selection_changed')
                uri = self.database_path.resolve().as_uri() + '?mode=rw'
                with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
                    db.execute('BEGIN IMMEDIATE')
                    try:
                        current = character_profiles.selected_on_connection(db)
                        if not current or current['id'] != ident:
                            raise CharacterServiceError('character_selection_changed')
                        character_consent.set_decision(db, ident, False, **self._scope)
                        character_rich_consent.set_decision(db, ident, False, **self._scope)
                        if self.namespace.origin is None and runtime_paths.FROZEN and runtime_paths.STORE_BUILD:
                            steam_observation_consent.set_publication_consent(db, self.namespace, ident, False)
                        character_bundle_consent.withdraw(db, ident, **self._scope)
                        db.commit()
                    except BaseException:
                        db.rollback()
                        raise
                response = {'success': True, 'status': self._status_locked()}
            except (OSError, sqlite3.Error, ValueError, character_profiles.CharacterProfileError) as error:
                if isinstance(error, CharacterServiceError):
                    raise
                raise CharacterServiceError('unavailable') from None
            finally:
                for lock in reversed(acquired):
                    lock.release()
        try:
            from application import steam_observation_sync
            steam_observation_sync.notify(1)
        except (ImportError, AttributeError):
            pass
        try:
            from application import steam_game_names
            steam_game_names.wake_sync()
        except (ImportError, AttributeError):
            pass
        try:
            self.ranking.start_sync()
        except (OSError, sqlite3.Error, ValueError, AttributeError):
            pass
        return response

    def _revoke_observation_consent(self, ident):
        """Record withdrawal immediately even while the game is being tracked."""
        with self._operation:
            locks = (self.ranking._CHARACTER_SELECTION_LOCK, self.ranking._LOCK)
            acquired = []
            try:
                for lock in locks:
                    if not lock.acquire(timeout=5):
                        raise CharacterServiceError('busy')
                    acquired.append(lock)
                selected = self._selected()
                if not selected or selected.get('id') != ident:
                    raise CharacterServiceError('character_selection_changed')
                uri = self.database_path.resolve().as_uri() + '?mode=rw'
                with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
                    db.execute('BEGIN IMMEDIATE')
                    try:
                        current = character_profiles.selected_on_connection(db)
                        if not current or current['id'] != ident:
                            raise CharacterServiceError('character_selection_changed')
                        steam_observation_consent.set_publication_consent(db, self.namespace, ident, False)
                        character_bundle_consent.withdraw(db, ident, **self._scope)
                        db.commit()
                    except BaseException:
                        db.rollback()
                        raise
                try:
                    from application import steam_observation_sync
                    steam_observation_sync.notify(1)
                except (ImportError, AttributeError):
                    pass
                return {'success': True, 'status': self._status_locked()}
            except (OSError, sqlite3.Error, ValueError) as error:
                if isinstance(error, CharacterServiceError):
                    raise
                raise CharacterServiceError('unavailable') from None
            finally:
                for lock in reversed(acquired):
                    lock.release()

    def _revoke_rich_consent(self, ident):
        """Block future enriched uploads even during play or an unavailable save."""
        with self._operation:
            locks = (self.ranking._CHARACTER_SELECTION_LOCK, self.ranking._LOCK)
            acquired = []
            try:
                for lock in locks:
                    if not lock.acquire(timeout=5):
                        raise CharacterServiceError('busy')
                    acquired.append(lock)
                selected = self._selected()
                if not selected or selected.get('id') != ident:
                    raise CharacterServiceError('character_selection_changed')
                uri = self.database_path.resolve().as_uri() + '?mode=rw'
                with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
                    db.execute('BEGIN IMMEDIATE')
                    try:
                        current = character_profiles.selected_on_connection(db)
                        if not current or current['id'] != ident:
                            raise CharacterServiceError('character_selection_changed')
                        character_rich_consent.set_decision(db, ident, False, **self._scope)
                        character_bundle_consent.withdraw(db, ident, **self._scope)
                        db.commit()
                        if self.namespace.origin is None and isinstance(getattr(self.ranking, '_STATUS', None), dict):
                            self.ranking._STATUS['enriched_sync_state'] = 'withdrawal_pending'
                    except BaseException:
                        db.rollback()
                        raise
                response = {'success': True, 'status': self._status_locked()}
            except (OSError, sqlite3.Error, ValueError) as error:
                if isinstance(error, CharacterServiceError):
                    raise
                raise CharacterServiceError('unavailable') from None
            finally:
                for lock in reversed(acquired):
                    lock.release()
            if self.namespace.origin is None:
                try:
                    self.ranking.start_sync()
                except (OSError, sqlite3.Error, ValueError, AttributeError):
                    pass
            return response

    def select(self, request):
        """Validate a snapshot and commit selection + legacy staging together."""
        diagnostic_stage = 'request'
        if character_recovery.startup_error():
            raise CharacterServiceError('character_recovery_error')
        allowed = {'account_id', 'slot_index', 'existing_id', 'confirm_ambiguous', 'associate_legacy', 'snapshot_token', 'ranking_consent',
                   'confirm_legacy_rename', 'legacy_name_confirmation'}
        if not isinstance(request, dict) or set(request) - allowed:
            raise CharacterServiceError('invalid_request')
        if 'ranking_consent' in request and type(request['ranking_consent']) is not bool:
            raise CharacterServiceError('invalid_request')
        if not self.namespace.network_allowed and request.get('ranking_consent') is True:
            raise CharacterServiceError('not_configured')
        if ('confirm_legacy_rename' in request and type(request['confirm_legacy_rename']) is not bool or
                'legacy_name_confirmation' in request and
                (not isinstance(request['legacy_name_confirmation'], str) or len(request['legacy_name_confirmation']) > 128)):
            raise CharacterServiceError('invalid_request')
        token = request.get('snapshot_token')
        if not isinstance(token, str) or not token.isascii() or len(token) > 128:
            raise CharacterServiceError('stale_snapshot')
        with self._operation:
            if (self._state != 'ready' or not self._token or
                    not secrets.compare_digest(token, self._token) or
                    request.get('account_id') != str(self._summary.steam_id)):
                raise CharacterServiceError('stale_snapshot')
            # Selection serializes with opt-in changes first, then follows the
            # existing migration lock order; none of these locks guard network.
            if not self.ranking._CHARACTER_SELECTION_LOCK.acquire(blocking=False):
                raise CharacterServiceError('busy')
            try:
                if not self.tracking.monitor_lock.acquire(blocking=False):
                    raise CharacterServiceError('tracking_running')
                try:
                    # The worker may have failed recovery between the first
                    # gate check and acquiring the monitor lock.
                    if character_recovery.startup_error():
                        raise CharacterServiceError('character_recovery_error')
                    if self.tracking.run_monitor or self.tracking.fight:
                        raise CharacterServiceError('tracking_running')
                    if not self.ranking._START_LOCK.acquire(blocking=False):
                        raise CharacterServiceError('busy')
                    try:
                        if self.ranking._RUNNING or self.ranking._RECOVERY_GRANT:
                            raise CharacterServiceError('busy')
                        if not self.ranking._LOCK.acquire(blocking=False):
                            raise CharacterServiceError('busy')
                        try:
                            if self.ranking._RUNNING or self.ranking._RECOVERY_GRANT:
                                raise CharacterServiceError('busy')
                            previous_selection = self._selected()
                            if previous_selection is None and request.get('associate_legacy') is not True:
                                raise CharacterServiceError('legacy_association_required')

                            try:
                                diagnostic_stage = 'selection_snapshot'
                                # Re-copy the original account folder, then
                                # parse only that tracker-owned copy. A changed
                                # source can mean the user selected a reused
                                # slot after the list was displayed.
                                fresh = self.snapshot.snapshot(request.get('account_id'))
                                if fresh.account_id != request.get('account_id'):
                                    raise CharacterServiceError('stale_snapshot')
                                fresh_file = fresh.path / 'ER0000.sl2'
                                if self.snapshot._has_link_component(fresh_file) or fresh_file.stat().st_size > 64 * 1024 * 1024:
                                    raise CharacterServiceError('stale_snapshot')
                                data = fresh_file.read_bytes()
                                if not secrets.compare_digest(hashlib.sha256(data).digest(), self._digest):
                                    raise CharacterServiceError('stale_snapshot')
                                summary = self.parse(data)
                                if summary != self._summary or str(summary.steam_id) != request.get('account_id'):
                                    raise CharacterServiceError('stale_snapshot')
                            except (OSError, elden_save_reader.SaveFormatError,
                                    self.snapshot.SnapshotError, CharacterServiceError):
                                self._state = 'stale_snapshot'
                                self._summary = self._copy = self._digest = self._token = None
                                self._notify_selection_status(self._status_locked())
                                raise CharacterServiceError('stale_snapshot') from None

                            def prepare_with_consent(db, character_id):
                                nonlocal diagnostic_stage
                                diagnostic_stage = 'selection_legacy_preparation'
                                if (self.namespace.origin is None and previous_selection is None and
                                        request.get('associate_legacy') is True and
                                        request.get('existing_id') is None):
                                    # This callback runs inside the selection transaction
                                    # while tracking and synchronization are locked. Preserve
                                    # an unbound interrupted legacy marker before staging;
                                    # ambiguous or character-bound states still fail closed.
                                    from application import legacy_interrupted_match
                                    legacy_interrupted_match.park_for_first_selection(db, character_id)
                                self._prepare_selected_scoped(db, character_id)
                                if 'ranking_consent' in request and self.namespace.network_allowed:
                                    if request['ranking_consent']:
                                        self._freeze_legacy_for_local_consent(db, character_id)
                                    character_consent.set_decision(db, character_id, request['ranking_consent'], **self._scope)
                                    if not request['ranking_consent']:
                                        character_rich_consent.set_decision(db, character_id, False, **self._scope)
                                        if self.namespace.origin is None and runtime_paths.FROZEN and runtime_paths.STORE_BUILD:
                                            steam_observation_consent.set_publication_consent(db, self.namespace, character_id, False)
                                        character_bundle_consent.withdraw(db, character_id, **self._scope)

                            diagnostic_stage = 'selection_profile'
                            ident = character_profiles.select(
                                self.database_path, summary, request.get('slot_index'),
                                existing_id=request.get('existing_id'),
                                confirm_ambiguous=request.get('confirm_ambiguous', False),
                                associate_legacy=request.get('associate_legacy', False),
                                confirm_legacy_rename=request.get('confirm_legacy_rename', False),
                                legacy_name_confirmation=request.get('legacy_name_confirmation'),
                                on_selected=prepare_with_consent, **self._scope)
                            previous_id = previous_selection.get('id') if previous_selection else None
                            if ident != previous_id:
                                try:
                                    history = getattr(self.tracking, 'steam_history', None)
                                    reset = getattr(history, 'character_changed', None)
                                    if callable(reset):
                                        reset()
                                    counts = getattr(self.tracking, 'steam_encounter_counts', None)
                                    invalidate = getattr(counts, 'invalidate', None)
                                    if callable(invalidate):
                                        invalidate()
                                except Exception:
                                    logging.getLogger(__name__).exception('Unable to reset live Steam state after character selection')
                        finally:
                            self.ranking._LOCK.release()
                    finally:
                        self.ranking._START_LOCK.release()
                finally:
                    self.tracking.monitor_lock.release()
            except sqlite3.Error as error:
                recorded = _record_selection_failure(diagnostic_stage, error)
                result = CharacterServiceError('unavailable')
                result._selection_diagnosed = recorded
                raise result from None
            except (character_profiles.CharacterProfileError, ValueError) as error:
                recorded = _record_selection_failure(diagnostic_stage, error)
                if isinstance(error, CharacterServiceError):
                    error._selection_diagnosed = recorded
                    raise
                code = getattr(error, 'code', str(error))
                legacy_name = None
                if code == 'legacy_name_mismatch' and request.get('existing_id') is None:
                    try:
                        legacy_name = character_profiles.legacy_name_for_confirmation(self.database_path)
                    except (sqlite3.Error, character_profiles.CharacterProfileError):
                        pass
                result = CharacterServiceError(code, legacy_name)
                result._selection_diagnosed = recorded
                raise result from None
            except Exception as error:
                recorded = _record_selection_failure(diagnostic_stage, error)
                try:
                    error._selection_diagnosed = recorded
                except (AttributeError, TypeError):
                    pass
                raise
            finally:
                self.ranking._CHARACTER_SELECTION_LOCK.release()
            from application import steam_game_names
            steam_game_names.wake_sync()
            return {'success': True, 'character_id': ident,
                    'status': self._notify_selection_status(self._status_locked())}


def register_routes(app, service):
    """Attach routes only when the complete protocol is ready for activation."""
    from flask import jsonify, request

    @app.route('/characters/status', methods=['GET'])
    def character_status():
        response = jsonify(service.status())
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.route('/characters/refresh', methods=['POST'])
    def character_refresh():
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or set(data) - {'account_id'}:
            return jsonify(error='invalid_request'), 400
        response = jsonify(service.refresh(data.get('account_id')))
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.route('/characters/select', methods=['POST'])
    def character_select():
        try:
            response = jsonify(service.select(request.get_json(silent=True)))
            response.headers['Cache-Control'] = 'no-store'
            return response
        except CharacterServiceError as error:
            if not getattr(error, '_selection_diagnosed', False):
                _record_selection_failure('request', error)
            payload = {'error': error.code}
            if error.legacy_name is not None:
                payload['legacy_name'] = error.legacy_name
            response = jsonify(payload)
            response.headers['Cache-Control'] = 'no-store'
            return response, 409
        except Exception as error:
            if not getattr(error, '_selection_diagnosed', False):
                _record_selection_failure('request', error)
            raise

    @app.route('/characters/consent', methods=['POST'])
    def character_consent_update():
        try:
            response = jsonify(service.set_consent(request.get_json(silent=True)))
            response.headers['Cache-Control'] = 'no-store'
            return response
        except CharacterServiceError as error:
            return jsonify(error=error.code), 409

    @app.route('/characters/rich-consent', methods=['POST'])
    def character_rich_consent_update():
        try:
            response = jsonify(service.set_consent(request.get_json(silent=True), rich=True))
            response.headers['Cache-Control'] = 'no-store'
            return response
        except CharacterServiceError as error:
            return jsonify(error=error.code), 409

    @app.route('/characters/observation-consent', methods=['POST'])
    def character_observation_consent_update():
        try:
            response = jsonify(service.set_consent(request.get_json(silent=True), observations=True))
            response.headers['Cache-Control'] = 'no-store'
            return response
        except CharacterServiceError as error:
            return jsonify(error=error.code), 409
