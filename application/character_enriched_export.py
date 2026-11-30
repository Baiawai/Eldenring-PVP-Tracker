"""Prepare and transfer explicitly consented game data, without starting a worker.

The caller serializes consent changes and requests with the leaderboard lock.
Tokens are created and persisted by the consent manager *before* granting them
remotely; a pending deletion must retain its token until withdrawal succeeds.
Destinations follow the existing Store/development network separation.
"""
from __future__ import annotations

import re
import sqlite3
import uuid
from application import character_profiles, local_test
from application.elden_save_reader import _CLASS_KEYS
from application.runtime_paths import FROZEN, STORE_BUILD
from application.version import APP_VERSION


_TOKEN = re.compile(r'\A[0-9a-f]{64}\Z')
_VERSION = re.compile(r'\A[0-9]+(?:\.[0-9]+){1,3}\Z')


def _character_id(value):
    try:
        parsed = uuid.UUID(value)
        if parsed.version != 4 or str(parsed) != value:
            raise ValueError
    except (TypeError, AttributeError, ValueError) as exc:
        raise ValueError('invalid_character') from exc
    return value


def _token(value):
    if not isinstance(value, str) or not _TOKEN.fullmatch(value):
        raise ValueError('invalid_enriched_consent_token')
    return value


def _configured_origin():
    from application.online_leaderboard import _base_url
    return _base_url()


def _allowed_origin(root):
    configured = _configured_origin()
    if not configured or root != configured:
        return False
    if FROZEN:
        return STORE_BUILD and root == local_test.DEFAULT_URL
    return local_test.is_loopback_origin(root)


def _check(root, character_id, consent_token, permitted):
    ident = _character_id(character_id)
    _token(consent_token)
    if not _allowed_origin(root) or not callable(permitted) or permitted() is not True:
        raise ValueError('enriched_sharing_not_permitted')
    return ident


def _optional_int(value, minimum, maximum):
    if value is None:
        return None
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError('invalid_enriched_profile')
    return value


def snapshot(db, character_id, *, permitted, decode=None, tracker_version=APP_VERSION):
    """Read one explicitly permitted local profile and return only allowed fields.

    The values describe the last verified local save snapshot. Missing or
    uncertain information stays null; no Steam identifier or raw save leaves
    this function. The caller is responsible for a coherent read transaction.
    """
    ident = _character_id(character_id)
    if not isinstance(db, sqlite3.Connection) or not callable(permitted) or permitted() is not True:
        raise ValueError('enriched_sharing_not_permitted')
    if not isinstance(tracker_version, str) or len(tracker_version) > 32 or not _VERSION.fullmatch(tracker_version):
        raise ValueError('invalid_tracker_version')
    row = db.execute('SELECT payload FROM tracker_characters WHERE id=?', (ident,)).fetchone()
    if not row:
        raise ValueError('unknown_character')
    profile = (decode or character_profiles._decode)(row[0])
    if not isinstance(profile, dict):
        raise ValueError('invalid_enriched_profile')
    starting_class = profile.get('starting_class')
    if starting_class is not None and (not isinstance(starting_class, str) or starting_class not in _CLASS_KEYS):
        raise ValueError('invalid_enriched_profile')
    result = {
        'schema_version': 1,
        'starting_class': starting_class,
        'main_weapon': _optional_int(profile.get('main_weapon'), 1, 0x0fffffff),
        'seconds_played': _optional_int(profile.get('seconds_played'), 0, 0xffffffff),
        'level': _optional_int(profile.get('level'), 1, 713),
        'tracker_version': tracker_version,
        'build_type': 'store' if STORE_BUILD else ('other' if FROZEN else 'development'),
    }
    if permitted() is not True:
        raise ValueError('enriched_sharing_not_permitted')
    return result


def _request(method, root, character_id, consent_token, payload, *, installation_token, send, permitted):
    ident = _check(root, character_id, consent_token, permitted)
    if not callable(send):
        raise ValueError('invalid_transport')
    path = 'remote:character_enriched/' + ident
    if method == 'POST':
        path = 'remote:character_enriched_consent/' + ident
    # The check is intentionally adjacent to sending; callers additionally hold
    # the shared lock across this call and consent changes.
    _check(root, ident, consent_token, permitted)
    response = send(method, path, payload, installation_token, root=root)
    if not isinstance(response, dict) or response.get('ok') is not True:
        raise ValueError('invalid_enriched_acknowledgement')
    return True


def grant(root, character_id, consent_token, *, installation_token, send, permitted):
    """Register a token persisted before this call; retries are idempotent."""
    payload = {'consent_version': 'game-data-1', 'consent_token': _token(consent_token)}
    return _request('POST', root, character_id, consent_token, payload,
                    installation_token=installation_token, send=send, permitted=permitted)


def upload(root, character_id, consent_token, db, *, revision, installation_token, send, permitted, decode=None):
    """Transfer the approved profile after checking consent immediately before send."""
    _check(root, character_id, consent_token, permitted)
    payload = snapshot(db, character_id, permitted=permitted, decode=decode)
    payload['revision'] = revision
    return upload_snapshot(root, character_id, consent_token, payload,
                           installation_token=installation_token, send=send, permitted=permitted)


def upload_snapshot(root, character_id, consent_token, payload, *, installation_token, send, permitted):
    """Send an already-read snapshot without holding a database read lock."""
    expected = {'schema_version', 'revision', 'starting_class', 'main_weapon', 'seconds_played', 'level', 'tracker_version', 'build_type'}
    if not isinstance(payload, dict) or set(payload) != expected:
        raise ValueError('invalid_enriched_profile')
    if type(payload['schema_version']) is not int or payload['schema_version'] != 1:
        raise ValueError('invalid_enriched_profile')
    _optional_int(payload['revision'], 1, 2147483647)
    _optional_int(payload['level'], 1, 713)
    _optional_int(payload['seconds_played'], 0, 0xffffffff)
    _optional_int(payload['main_weapon'], 1, 0x0fffffff)
    if (payload['revision'] is None or
            (payload['starting_class'] is not None and payload['starting_class'] not in _CLASS_KEYS) or
            not isinstance(payload['tracker_version'], str) or len(payload['tracker_version']) > 32 or
            not _VERSION.fullmatch(payload['tracker_version']) or
            payload['build_type'] not in ('development', 'store', 'other')):
        raise ValueError('invalid_enriched_profile')
    payload = dict(payload)
    payload['consent_token'] = consent_token
    return _request('PUT', root, character_id, consent_token, payload,
                    installation_token=installation_token, send=send, permitted=permitted)


def withdraw(root, character_id, consent_token, *, installation_token, send, pending):
    """Revoke even after opt-out; keep the local token until True is returned."""
    return _request('DELETE', root, character_id, consent_token, {'consent_token': _token(consent_token)},
                    installation_token=installation_token, send=send, permitted=pending)
