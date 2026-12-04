"""Pair V2 observation and game-name permissions without starting transport.

Both protocols use the same capture-time epochs and explicit per-character
publication decision. The caller supplies the fixed-origin V2 transport and
the observation-consent worker's durable attempt/revocation queue.
"""
from application import steam_observation_consent


def transmit(command, send):
    """Require both acknowledgements, preserving retry and revocation safety."""
    if not isinstance(command, dict) or set(command) != {'observation_consent'}:
        raise ValueError('invalid_observation_consent')
    payload = command['observation_consent']
    if not isinstance(payload, dict) or payload.get('action') not in (
            'grant_global', 'revoke_global', 'grant_character', 'revoke_character'):
        raise ValueError('invalid_observation_consent')
    character = payload['action'].endswith('_character')
    required = {'action', 'global_epoch'} | ({'character_id', 'character_epoch'} if character else set())
    if (set(payload) != required or not steam_observation_consent._uuid(payload.get('global_epoch')) or
            (character and (not steam_observation_consent._uuid(payload.get('character_id')) or
                            not steam_observation_consent._uuid(payload.get('character_epoch'))))):
        raise ValueError('invalid_observation_consent')
    # Delete or lock observations first on withdrawal. If the second request
    # fails, the caller retains its durable queue and repeats both safely.
    response = send({'observation_consent': dict(payload)})
    if (not isinstance(response, dict) or response.get('observation_consent_supported') is not True or
            response.get('observation_consent') != payload):
        raise ValueError('invalid_observation_consent_acknowledgement')
    names = send({'game_name_consent': dict(payload)})
    if (not isinstance(names, dict) or names.get('game_names_supported') is not True or
            names.get('game_name_consent') != payload):
        raise ValueError('invalid_game_name_consent_acknowledgement')
    return response
