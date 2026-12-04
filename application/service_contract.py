"""Resolve semantic operations using the locally supplied private contract.

Paths are not credentials. Origin, consent and authentication checks belong to
transports and remain mandatory even when this adapter is available.
"""
import re

OPERATIONS = ('remote:activity', 'remote:adopt', 'remote:adoption_prepare', 'remote:character', 'remote:character_baseline', 'remote:character_enriched', 'remote:character_enriched_consent', 'remote:character_events', 'remote:characters', 'remote:characters_initialize', 'remote:deferred_adopt', 'remote:deferred_baseline', 'remote:deferred_events', 'remote:deferred_prepare', 'remote:errors', 'remote:event_consent', 'remote:language', 'remote:legacy_baseline', 'remote:legacy_events', 'remote:metadata', 'remote:observations', 'remote:peer_badges', 'remote:peer_ranking', 'remote:presence', 'remote:profile', 'remote:ranking', 'remote:register', 'remote:rotate_token', 'remote:steam_confirm', 'remote:steam_login', 'remote:steam_recovery', 'remote:steam_status', 'remote:steam_unlink', 'remote:withdrawn_close')
# A distinct, opt-in operation prevents scoped Store observations from ever
# falling back to an older server that silently ignores consent epochs.
OPTIONAL_OPERATIONS = frozenset(('remote:observations_scoped',))
PARAMETERIZED = frozenset(('remote:character', 'remote:character_enriched', 'remote:character_enriched_consent'))


def _load_contract():
    try:
        from application._private_service_contract import CONTRACT_VERSION, ROUTES
    except ImportError as error:
        raise ValueError('service_contract_unavailable') from error
    return CONTRACT_VERSION, ROUTES


def validate_contract(version, routes):
    if (type(version) is not int or version != 1 or not isinstance(routes, dict) or
            not set(OPERATIONS).issubset(routes) or set(routes) - set(OPERATIONS) - OPTIONAL_OPERATIONS):
        raise ValueError('service_contract_invalid')
    for operation, path in routes.items():
        if not isinstance(path, str) or not path.startswith('/') or path.startswith('//'):
            raise ValueError('service_contract_invalid')
        sample = path.replace('{id}', 'fixture')
        if (not re.fullmatch(r'/[A-Za-z0-9/_-]+', sample) or '..' in sample or
                ('{id}' in path) != (operation in PARAMETERIZED) or path.count('{id}') > 1):
            raise ValueError('service_contract_invalid')
    if len(set(routes.values())) != len(routes):
        raise ValueError('service_contract_invalid')
    return routes


def validate_store_contract(version, routes):
    """Require the dedicated scoped operation for an official Store build."""
    routes = validate_contract(version, routes)
    if 'remote:observations_scoped' not in routes:
        raise ValueError('store_service_contract_outdated')
    return routes


def resolve(operation):
    """Return only a relative path; never select or widen a network origin."""
    if not isinstance(operation, str):
        raise ValueError('service_operation_invalid')
    base, separator, query = operation.partition('?')
    name, slash, identifier = base.partition('/')
    if name not in OPERATIONS and name not in OPTIONAL_OPERATIONS:
        raise ValueError('service_operation_invalid')
    if name in PARAMETERIZED:
        if not slash or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', identifier):
            raise ValueError('service_operation_invalid')
    elif slash:
        raise ValueError('service_operation_invalid')
    if separator and (name != 'remote:ranking' or not re.fullmatch(r'[A-Za-z0-9_%.~=&+\-]*', query)):
        raise ValueError('service_operation_invalid')
    routes = validate_contract(*_load_contract())
    if name not in routes:
        raise ValueError('service_operation_unavailable')
    path = routes[name].replace('{id}', identifier)
    return path + ('?' + query if separator else '')


def public_url(operation):
    return 'https://eldenringpvp.com' + resolve(operation)
