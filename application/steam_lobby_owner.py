"""Conservative presentation of the current Steam lobby-owner observation.

Steam's lobby owner is not independently verified as the Elden Ring world
host.  Keep it session-only and reconcile it with the existing OCR roles.
"""
import math
import time

_OWNER_LIFETIME_SECONDS = 120


def retain_session_host(cards, host_peer_id):
    """Avoid showing a live badge for an owner not tied to this fight."""
    for card in cards:
        if card.get('lobby_host') is True and card.get('id') != host_peer_id:
            card.pop('lobby_host', None)
    return cards


def retain_finished_invasion_host(cards, host_peer_id, *, mode, active, fight):
    """Keep a proved host badge on its still-visible card after an invasion.

    ``host_peer_id`` is presentation-only state recorded while that same
    invasion had a validated Steam owner. It must never drive event results.
    """
    if mode != 'Invasion' or not active or fight or not host_peer_id:
        return cards
    matches = [card for card in cards if card.get('id') == host_peer_id]
    if len(matches) == 1 and matches[0].get('role') in (None, 'host'):
        matches[0]['role'] = 'host'
        matches[0]['lobby_host'] = True
    return cards


def _valid_time(value):
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and 0 < value < 1000000000000 and math.isfinite(value))


def pending_invasion_owner(snapshot, floor, excluded_revision):
    """Permit a search-stage badge only after a new peer transition."""
    if not isinstance(snapshot, dict) or not _valid_time(floor):
        return False
    revision = snapshot.get('lobby_owner_revision')
    transition = snapshot.get('_first_peer_observed_at')
    seen = snapshot.get('lobby_owner_seen_at')
    return (snapshot.get('status') == 'active' and snapshot.get('lobby_owner_observed') is True
            and snapshot.get('lobby_owner_is_local') is False
            and type(revision) is int and revision > 0 and revision != excluded_revision
            and _valid_time(transition) and transition >= floor
            and _valid_time(seen) and seen >= floor)


def annotate_lobby_owner(cards, *, mode, active, fight, owner_observed=False,
                         owner_seen_at=None, session_started_at=None, now=None,
                         validated_host_peer_id=''):
    """Present a current Steam owner without replacing the arena duelist role.

    Existing OCR associations take precedence on conflict: if the Steam
    owner and an OCR host disagree, suppress both host labels rather than
    attaching either identity to the wrong character.
    """
    result = [dict(card) for card in cards if isinstance(card, dict)]
    for card in result:
        # This is presentation state, never trust it from a caller or retain it
        # when the live Steam observation is no longer available.
        card.pop('lobby_host', None)
    if not active or not fight or mode not in ('Invasion', 'Arena'):
        return result

    # Older helpers, an unreadable log and unrecognized returns carry no
    # reliable owner. Preserve the existing OCR-only behavior in that case.
    if (owner_observed is not True or not _valid_time(owner_seen_at) or
            not _valid_time(session_started_at)):
        return result

    # A helper snapshot may stop updating even though its last status was
    # active; never keep its owner evidence alive indefinitely in either mode.
    now = time.time() if now is None else now
    continuous_fight = (mode in ('Arena', 'Invasion') and isinstance(validated_host_peer_id, str)
                           and bool(validated_host_peer_id)
                           and sum(card.get('lobby_owner') is True for card in result) == 1
                           and any(card.get('lobby_owner') is True and card.get('id') == validated_host_peer_id
                                   for card in result))
    if (not _valid_time(now) or owner_seen_at > now + 5 or
            (now - owner_seen_at > _OWNER_LIFETIME_SECONDS and not continuous_fight) or
            session_started_at > now + 5):
        return result

    if mode == 'Arena':
        # Steam can report the owner during matchmaking, before the OCR start
        # message. Bound that observation by the helper's lifetime and require
        # the sole, independently associated arena duelist to be the owner.
        if len(result) != 1:
            return result
        owner = result[0]
        ident = owner.get('id')
        if (owner.get('lobby_owner') is True and owner.get('role') == 'duelist' and
                isinstance(ident, str) and len(ident) == 17 and
                ident.isascii() and ident.isdigit()):
            owner['lobby_host'] = True
        return result

    if owner_seen_at < session_started_at:
        return result

    def clear_host_labels():
        for card in result:
            if card.get('role') == 'host':
                card['role'] = None
                card.pop('game_name', None)

    owners = [card for card in result if card.get('lobby_owner') is True]
    ids = [card.get('id') for card in result]
    if (len(owners) != 1 or
            any(not isinstance(ident, str) or len(ident) != 17 or
                not ident.isascii() or not ident.isdigit() for ident in ids) or
            len(ids) != len(set(ids))):
        clear_host_labels()
        return result

    owner = owners[0]
    if (owner.get('role') not in (None, 'host') or
            any(card is not owner and card.get('role') == 'host' for card in result)):
        clear_host_labels()
        return result

    # This separate presentation flag is the only authority for the visible
    # host badge. An OCR-derived ``role == 'host'`` can remain useful to other
    # consumers, but does not by itself prove a GetLobbyOwner response.
    owner['role'] = 'host'
    owner['lobby_host'] = True
    return result
