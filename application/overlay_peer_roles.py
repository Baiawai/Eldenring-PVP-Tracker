"""Associate live OCR observations with unambiguous Steam participants.

The game may show a character name instead of a Steam name. Associations are
probable, session-only observations, never proof of identity. No history is
consulted and the Steam name is never replaced with the character name.
"""
import threading
import time
import unicodedata
import sys

from application.defense_arrivals import DefenseArrivals
from application.pvp_death_correlation import DeathCorrelation


_INVADER_CANDIDATE_SECONDS = 60.0
_DEFENSE_DEATH_WITNESS_SECONDS = 15.0


def _authorization_epoch():
    history = sys.modules.get('application.steam_history')
    getter = getattr(history, '_current_ping_epoch', None)
    online = sys.modules.get('application.online_leaderboard')
    guard = getattr(online, '_CHARACTER_SELECTION_LOCK', None)
    network = getattr(online, '_LOCK', None)
    if not callable(getter) or not guard or not network or not guard.acquire(blocking=False):
        return None
    try:
        if not network.acquire(blocking=False):
            return None
        try:
            return getter()
        finally:
            network.release()
    finally:
        guard.release()


def _name_key(value):
    if not isinstance(value, str):
        return ''
    return ' '.join(unicodedata.normalize('NFKC', value).split()).casefold()


def _steam_name_key(ident, value):
    """Treat the helper's numeric SteamID placeholder as an unresolved name."""
    name = _name_key(value)
    return '' if isinstance(ident, str) and name == ident else name


def annotate_arena_duelist(cards, *, mode, mode_detected, running, ready, error, fight, participant_id):
    """Display the current or recently finished duel's confirmed Steam peer."""
    if not mode_detected or mode != 'Arena':
        return cards
    if running and ready and not error and not fight:
        # A previous arena selection can remain active while the player is
        # back in the world and summons an ally. Keep that newly confirmed
        # ally without reviving any other role from the previous activity.
        result = []
        for card in cards:
            if not isinstance(card, dict):
                continue
            copied = dict(card)
            if copied.get('id') == participant_id and participant_id:
                copied['role'] = 'duelist'
                copied.pop('game_name', None)
            elif copied.get('role') != 'ally':
                copied['role'] = None
                copied.pop('game_name', None)
            result.append(copied)
        return result
    result = [dict(card, role=None) for card in cards if isinstance(card, dict)]
    for card in result:
        # A previous world's character name is not evidence about the arena
        # opponent, even when the same Steam peer is still connected.
        card.pop('game_name', None)
    if running and ready and not error and fight and len(result) == 1 and participant_id:
        if result[0].get('id') == participant_id:
            result[0]['role'] = 'duelist'
    return result


class RoleTracker:
    """Keep probable roles only while their matching Steam peer is present."""

    _ARRIVALS = frozenset(('joined', 'invaded'))
    _DEPARTURES = frozenset(('left', 'dismissed', 'died', 'completed'))
    _ROLES = frozenset(('ally', 'cooperator', 'hunter', 'invader'))

    def __init__(self, pending_seconds=10, clock=time.monotonic):
        self._lock = threading.Lock()
        self._clock = clock
        self._pending_seconds = pending_seconds
        self._clear_locked()

    def _clear_locked(self):
        self._active = False
        self._status = None
        self._peers = {}
        self._bindings = {}
        self._name_capture_epochs = {}
        self._binding_name_epochs = {}
        # Presentation only: a departed game character may remain connected
        # to Steam briefly. These records are never used as role evidence.
        self._display_retired = {}
        # A previously verified invasion host may remain visible in Steam for
        # a short time after the encounter ends. This is presentation only;
        # it is never used for host, role or result evidence.
        self._display_invasion_host = None
        self._display_invasion_host_invalidated = False
        self._display_invasion_host_frozen = False
        self._pending = {}
        self._conflicts = set()
        self._conflicted_ids = set()
        self._single_peer = None
        self._peer_count = 0
        self._retired_peers = set()
        self._retired_bindings = {}
        self._disconnected_invaders = {}
        self._defense_invaders = set()
        self._defense_hunters = set()
        self._hunter_candidates = set()
        self._arrivals = DefenseArrivals(self._pending_seconds, _INVADER_CANDIDATE_SECONDS)
        self._invasion_arrivals = DefenseArrivals(self._pending_seconds, _INVADER_CANDIDATE_SECONDS)
        self._invasion_candidates = {}
        self._invasion_active = False
        self._invasion_steam_host = None
        self._invasion_host_verified = False
        self._invasion_snapshot_token = None
        self._invasion_snapshot_owner = None
        self._invasion_inferred_roles = set()
        self._disconnected_cooperators = {}
        self._cooperator_episodes = {}
        self._cooperator_episode_sequence = 0
        self._death_matcher = DeathCorrelation(clock=self._clock)
        self._death_world_token = object()
        self._death_matches = []
        self._death_ended_invasion = False
        self._reset_invader_inference()
        self._host_seen = False
        self._host_peer_id = None
        self._host_was_bound = False
        self._host_verified_peer_id = None

    def _reset_invader_inference(self):
        self._arrivals.clear()
        self._defense_allies = set()
        self._invader_candidates = {}
        self._ally_candidates = {}
        self._invader_arrival = None
        self._invader_ambiguous_until = 0

    def clear(self):
        with self._lock:
            self._clear_locked()

    def hunter_notice_context(self):
        """Opaque identity for one world, including the end of an invasion."""
        with self._lock:
            return self._death_world_token, self._death_ended_invasion

    def defense_invader_snapshot(self):
        """Return only live, probable defense roles without exposing game names."""
        with self._lock:
            return self._defense_invader_snapshot_locked()

    def with_defense_invader_snapshot(self, callback):
        """Keep role transitions stable while the current session records them.

        The callback must not re-enter this tracker; it may acquire the Steam
        history lock, in the same role-then-history order as observation.
        """
        with self._lock:
            return callback(self._defense_invader_snapshot_locked())

    def with_live_game_names(self, callback):
        """Pass only live OCR bindings to history, never presentation fallbacks."""
        with self._lock:
            if not self._active or not self._complete_peers():
                return callback({})
            names = {}
            for ident, binding in self._bindings.items():
                if (ident in self._peers and ident not in self._retired_peers
                        and ident not in self._conflicted_ids and binding[2]
                        and binding[2] not in self._conflicts and binding[3]
                        and self._peers[ident] == binding[0]
                        and sum(1 for other, value in self._bindings.items()
                                if other in self._peers and value[2] == binding[2]) == 1):
                    names[ident] = (binding[3], self._binding_name_epochs.get(ident))
            return callback(names)

    def with_defense_death_snapshot(self, sighting, callback):
        """Capture a death and present allies under the role-to-history lock order.

        The callback must not re-enter this tracker; it may acquire the Steam
        history lock and must revalidate the defense token, peer set and event
        provenance before storing anything. Game names never enter the result.
        """
        with self._lock:
            return callback(self._defense_death_snapshot_locked(sighting))

    def with_pvp_death_snapshot(self, sighting, callback):
        """Freeze proved live roles before a confirmed death retires a binding.

        ``callback`` may acquire Steam history's lock but must not re-enter
        this tracker. Game names never leave this process-local snapshot.
        """
        if not isinstance(sighting, dict) or sighting.get('event') != 'died':
            return False
        key, role, mode = _name_key(sighting.get('name')), sighting.get('role'), sighting.get('mode')
        if not key or role not in ('invader', 'ally', 'hunter', 'cooperator') or mode not in ('Defense', 'Invasion'):
            return False
        with self._lock:
            if not self._active or not self._complete_peers() or key in self._conflicts:
                return False
            same_name = [(ident, binding) for ident, binding in self._bindings.items()
                         if ident in self._peers and len(binding) >= 3 and binding[2] == key]
            if len(same_name) > 1:
                return False
            if same_name and any(other != same_name[0][0] and steam_name == key
                                 for other, steam_name in self._peers.items()):
                return False
            host = self._invasion_steam_host if mode == 'Invasion' and self._invasion_anchor() else None
            # The reporter is the host in Defense. In Invasion an unverified
            # remote host is left unknown instead of guessing its identity.
            roles, matches = {}, []
            for ident in self._peers:
                binding = self._bindings.get(ident)
                if ident in self._retired_peers or ident in self._conflicted_ids:
                    # Keep an inert carrier for this Steam observation; a
                    # retired or ambiguous player receives no personal score.
                    roles[ident] = {'role': 'unknown', 'survives_subject': False}
                elif host == ident:
                    roles[ident] = {'role': 'host', 'survives_subject': True}
                elif mode == 'Invasion' and host is None and ident in self._invasion_inferred_roles:
                    roles[ident] = {'role': 'unknown', 'survives_subject': False}
                elif binding and binding[1] in self._ROLES:
                    normalized = 'ally' if binding[1] == 'cooperator' else binding[1]
                    roles[ident] = {'role': normalized, 'survives_subject': bool(binding[2] and binding[2] != key)}
                    if binding[1] == role and binding[2] == key:
                        matches.append(ident)
                else:
                    roles[ident] = {'role': 'unknown', 'survives_subject': False}
            if len(matches) > 1:
                return False
            subject = matches[0] if matches else None
            departed = None
            if subject is None and mode == 'Defense' and role == 'invader':
                # Preserve the existing strict witness for Steam disconnect
                # just before OCR; it contains only a previously linked ID.
                prior = self._defense_death_snapshot_locked(sighting)
                if prior and prior.get('departed') is True:
                    subject = prior.get('invader_id')
                    if subject and subject not in self._peers:
                        roles[subject] = {'role': 'invader', 'survives_subject': False}
                        for ident, ally_role in prior.get('allies', ()):
                            if ident in self._peers and ally_role in ('ally', 'hunter'):
                                roles[ident] = {'role': ally_role, 'survives_subject': True}
                        departed = {'at': prior.get('departed_at'), 'peers': prior.get('previous_peers')}
            elif subject is None and mode == 'Invasion' and role == 'cooperator' and host:
                witnesses = [(ident, witness) for ident, witness in self._disconnected_cooperators.items()
                             if witness['key'] == key]
                if len(witnesses) == 1:
                    ident, witness = witnesses[0]
                    if (witness['host'] == host and 0 <= self._clock() - witness['at'] <= _DEFENSE_DEATH_WITNESS_SECONDS
                            and frozenset(self._peers) == witness['peers'] - {ident}
                            and ident not in self._peers
                            and not any(item[2] == key for item in self._bindings.values())
                            and not any(item[1] == key for item in self._retired_bindings.values())):
                        subject = ident
                        roles[ident] = {'role': 'ally', 'survives_subject': False}
                        departed = {'at': witness['at'], 'peers': witness['peers']}
            evidence = {'peers': frozenset(self._peers), 'roles': roles,
                        'host_id': host, 'subject_steam_id': subject,
                        'departed_subject': departed}
            if mode == 'Invasion' and host is None:
                witness = self._pending_invasion_host_witness_locked()
                if witness:
                    evidence['pending_host_witness'] = witness
            return callback(evidence)

    def with_pvp_departure_snapshot(self, sighting, callback):
        """Freeze an explicitly named departure before its binding retires."""
        if not isinstance(sighting, dict) or sighting.get('event') not in ('left', 'dismissed', 'completed'):
            return False
        # Snapshotting only compares the already confirmed role and name;
        # no death, score or persisted event is created by this conversion.
        return self.with_pvp_death_snapshot(dict(sighting, event='died'), callback)

    def with_pvp_terminal_snapshot(self, mode, callback, *, freeze_host_for_display=False):
        """Freeze current non-retired roles before an ending event or return.

        When requested, the presentation-only host is sealed under the same
        lock as the event snapshot. The callback may acquire history's lock,
        but must not re-enter this tracker.
        """
        if mode not in ('Defense', 'Invasion'):
            return False
        with self._lock:
            if mode == 'Invasion' and freeze_host_for_display:
                self._freeze_finished_invasion_host_locked()
            if not self._active or not self._complete_peers():
                return False
            host = self._invasion_steam_host if mode == 'Invasion' and self._invasion_anchor() else None
            roles = {}
            for ident in self._peers:
                binding = self._bindings.get(ident)
                if ident in self._retired_peers or ident in self._conflicted_ids:
                    roles[ident] = {'role': 'unknown', 'survives_subject': False}
                elif host == ident:
                    roles[ident] = {'role': 'host', 'survives_subject': True}
                elif mode == 'Invasion' and host is None and ident in self._invasion_inferred_roles:
                    roles[ident] = {'role': 'unknown', 'survives_subject': False}
                elif binding and binding[1] in self._ROLES:
                    roles[ident] = {'role': 'ally' if binding[1] == 'cooperator' else binding[1],
                                    'survives_subject': True}
                else:
                    roles[ident] = {'role': 'unknown', 'survives_subject': False}
            evidence = {'peers': frozenset(self._peers), 'roles': roles, 'host_id': host}
            if mode == 'Invasion' and host is None:
                witness = self._pending_invasion_host_witness_locked()
                if witness:
                    evidence['pending_host_witness'] = witness
            return callback(evidence)

    def _pending_invasion_host_witness_locked(self):
        """Expose the same incoming Steam snapshot while history validates it.

        This is not host proof by itself. The history callback must compare
        its owner and revision against the session's already retained proof.
        """
        witness = self._invasion_snapshot_owner
        ident = self._invasion_steam_host
        binding = self._bindings.get(ident)
        if (not self._invasion_active or not self._active or self._invasion_host_verified
                or not self._complete_peers() or not isinstance(witness, dict)
                or witness.get('peer_id') != ident or ident not in self._peers
                or (binding and binding[1] != 'host')
                or (self._host_peer_id and self._host_peer_id != ident)
                or ident in self._conflicted_ids or ident in self._retired_peers):
            return None
        return dict(witness)

    def with_invasion_cooperator_death_snapshot(self, sighting, callback):
        """Keep the existing probable binding stable until history validates it."""
        with self._lock:
            evidence = None
            if (self._invasion_anchor() and isinstance(sighting, dict)
                    and sighting.get('mode') == 'Invasion'
                    and sighting.get('relation') == 'opponent'
                    and sighting.get('role') == 'cooperator'
                    and sighting.get('event') == 'died'):
                key = _name_key(sighting.get('name'))
                matches = [(ident, binding) for ident, binding in self._bindings.items()
                           if ident in self._peers and len(binding) >= 3
                           and binding[1] == 'cooperator' and binding[2] == key]
                if key and key not in self._conflicts and len(matches) == 1:
                    ident = matches[0][0]
                    if (ident != self._invasion_steam_host and ident not in self._conflicted_ids
                            and ident not in self._retired_peers
                            and not any(other != ident and other in self._peers and item[2] == key
                                        for other, item in self._bindings.items())
                            and not any(other != ident and other in self._peers and item[1] == key
                                        for other, item in self._retired_bindings.items())):
                        evidence = {'peers': frozenset(self._peers), 'cooperator_id': ident,
                                    'host_id': self._invasion_steam_host, 'departed': False,
                                    'episode': self._cooperator_episodes.get(ident)}
                if key and not matches and key not in self._conflicts:
                    witnesses = [(ident, witness) for ident, witness in self._disconnected_cooperators.items()
                                 if witness['key'] == key]
                    if len(witnesses) == 1:
                        ident, witness = witnesses[0]
                        now = self._clock()
                        if (witness['host'] == self._invasion_steam_host
                                and 0 <= now - witness['at'] <= _DEFENSE_DEATH_WITNESS_SECONDS
                                and frozenset(self._peers) == witness['peers'] - {ident}
                                and ident not in self._peers
                                and not any(item[2] == key for item in self._bindings.values())
                                and not any(item[1] == key for item in self._retired_bindings.values())):
                            evidence = {'peers': frozenset(self._peers), 'cooperator_id': ident,
                                        'host_id': witness['host'], 'departed': True,
                                        'departed_at': witness['at'], 'previous_peers': witness['peers'],
                                        'episode': witness['episode']}
            return callback(evidence)

    def _defense_death_snapshot_locked(self, sighting):
        if (not self._active or not self._complete_peers() or not isinstance(sighting, dict)
                or sighting.get('event') != 'died' or sighting.get('role') != 'invader'
                or sighting.get('mode') not in ('Defense', 'Unknown')
                or sighting.get('relation') not in ('opponent', 'unknown')):
            return None
        key = _name_key(sighting.get('name'))
        if not key:
            return None
        if key in self._conflicts:
            return self._unidentified_defense_death_locked(sighting, key)
        self._expire(self._clock())
        # Match only an existing game-to-Steam binding, never a Steam display
        # name by itself. A duplicate game name or conflicted ID is ambiguous.
        matches = [(ident, binding) for ident, binding in self._bindings.items()
                   if ident in self._peers and len(binding) >= 3 and binding[2] == key]
        if not matches:
            departed = self._disconnected_death_snapshot_locked(key)
            return departed if departed is not None else self._unidentified_defense_death_locked(sighting, key)
        if len(matches) != 1 or any(witness['key'] == key for witness in self._disconnected_invaders.values()):
            return self._unidentified_defense_death_locked(sighting, key)
        invader, binding = matches[0]
        if (binding[1] != 'invader' or invader not in self._defense_invaders
                or invader in self._retired_peers or invader in self._conflicted_ids):
            return self._unidentified_defense_death_locked(sighting, key)
        if any(ident != invader and ident in self._peers and retired == ('invader', key)
               for ident, retired in self._retired_bindings.items()):
            # A departed namesake still visible to Steam could be the player
            # named by a delayed or repeated OCR notification.
            return self._unidentified_defense_death_locked(sighting, key)
        allies = [(ident, role) for ident, role, _key, _steam in self._defense_allies_snapshot_locked()]
        return {'peers': frozenset(self._peers), 'invader_id': invader,
                'allies': tuple(allies), 'departed': False}

    def _unidentified_defense_death_locked(self, sighting, key):
        """Keep allies' evidence without claiming an unidentified target."""
        if sighting.get('mode') != 'Defense' or sighting.get('relation') != 'opponent':
            return None
        # A conflicting namesake cannot safely be counted as an ally of the
        # player named in this death notification.
        allies = tuple((ident, role) for ident, role, ally_key, steam_name
                       in self._defense_allies_snapshot_locked()
                       if ally_key != key and steam_name != key)
        if not allies:
            return None
        return {'peers': frozenset(self._peers), 'invader_id': None,
                'allies': allies, 'departed': False, 'unidentified': True}

    def _defense_allies_snapshot_locked(self):
        """Return only unambiguous currently bound allies; called under lock."""
        allies = []
        for ident in sorted(self._defense_allies | self._defense_hunters):
            bound = self._bindings.get(ident)
            if (ident not in self._peers or ident in self._retired_peers
                    or ident in self._conflicted_ids or not bound or bound[1] not in ('ally', 'hunter')):
                continue
            if (bound[1] == 'ally' and ident not in self._defense_allies
                    or bound[1] == 'hunter' and ident not in self._defense_hunters):
                continue
            ally_key = bound[2]
            if (not ally_key or ally_key in self._conflicts
                    or any(other != ident and other in self._peers and len(item) >= 3 and item[2] == ally_key
                           for other, item in self._bindings.items())
                    or any(other != ident and other in self._peers and item[1] == ally_key
                           for other, item in self._retired_bindings.items())):
                continue
            allies.append((ident, bound[1], ally_key, self._peers[ident]))
        return tuple(allies)

    def _disconnected_death_snapshot_locked(self, key):
        witnesses = [(ident, witness) for ident, witness in self._disconnected_invaders.items()
                     if witness['key'] == key]
        if len(witnesses) != 1:
            return None
        invader, witness = witnesses[0]
        now = self._clock()
        current = frozenset(self._peers)
        if (invader in current or now < witness['at'] or now - witness['at'] > _DEFENSE_DEATH_WITNESS_SECONDS
                or not current.issubset(witness['peers'] - {invader})
                or invader in self._conflicted_ids
                or any(name == key for name in self._peers.values())
                or any(item[2] == key for item in self._bindings.values())
                or any(item[1] == key for item in self._retired_bindings.values())):
            return None
        allies = []
        for ident, role, ally_key, steam_name in witness['allies']:
            if (ident not in current or self._peers[ident] != steam_name or ident in self._conflicted_ids
                    or ally_key in self._conflicts):
                continue
            bound = self._bindings.get(ident)
            still_bound = bool(bound and bound[1] == role and bound[2] == ally_key
                               and ident not in self._retired_peers)
            # Hunters are automatically retired when the last invader leaves;
            # they may nevertheless still be present at the OCR snapshot.
            retired_hunter = (role == 'hunter' and self._retired_bindings.get(ident) == (role, ally_key))
            if not (still_bound or retired_hunter):
                continue
            if (any(other != ident and other in current and item[2] == ally_key
                    for other, item in self._bindings.items())
                    or any(other != ident and other in current and item[1] == ally_key
                           for other, item in self._retired_bindings.items())):
                continue
            allies.append((ident, role))
        return {'peers': current, 'invader_id': invader, 'allies': tuple(allies),
                'departed': True, 'departed_at': witness['at'], 'previous_peers': witness['peers']}

    def _defense_invader_snapshot_locked(self):
        if not self._active:
            return None
        active = {ident for ident in self._defense_invaders
                  if ident in self._peers and ident in self._bindings
                  and self._bindings[ident][1] == 'invader'}
        retired = {ident for ident, item in self._retired_bindings.items()
                   if ident in self._peers and item[0] == 'invader'}
        return {'complete': self._complete_peers(), 'peers': frozenset(self._peers), 'invaders': frozenset(active),
                'retired': frozenset(retired), 'conflicts': frozenset(self._conflicted_ids)}

    def _expire(self, now):
        self._disconnected_cooperators = {
            ident: witness for ident, witness in self._disconnected_cooperators.items()
            if witness['at'] <= now <= witness['at'] + _DEFENSE_DEATH_WITNESS_SECONDS
        }
        self._disconnected_invaders = {
            ident: witness for ident, witness in self._disconnected_invaders.items()
            if witness['at'] <= now <= witness['at'] + _DEFENSE_DEATH_WITNESS_SECONDS
        }
        self._arrivals.expire(now)
        self._invasion_arrivals.expire(now)
        self._invasion_candidates = {ident: until for ident, until in self._invasion_candidates.items()
                                     if now <= until and ident in self._peers}
        self._pending = {key: item for key, item in self._pending.items() if now <= item[1]}
        self._invader_candidates = {ident: item for ident, item in self._invader_candidates.items()
                                    if now <= item[0]}
        self._ally_candidates = {ident: item for ident, item in self._ally_candidates.items()
                                 if now <= item[0]}
        if self._invader_arrival and now > self._invader_arrival[2]:
            self._invader_arrival = None

    def _bind(self, ident, key, role, game_name):
        if ident in self._conflicted_ids or key in self._conflicts:
            return False
        previous = self._bindings.get(ident)
        if previous and (previous[1] != role or (previous[2] and key and previous[2] != key)):
            self._bindings.pop(ident, None)
            self._display_retired.pop(ident, None)
            self._conflicted_ids.add(ident)
            if key:
                self._conflicts.add(key)
            return False
        if previous and not key:
            key, game_name = previous[2], previous[3]
        if self._invasion_active and role == 'cooperator' and not previous:
            self._cooperator_episode_sequence += 1
            self._cooperator_episodes[ident] = self._cooperator_episode_sequence
        self._bindings[ident] = (self._peers[ident], role, key, game_name)
        self._binding_name_epochs[ident] = self._name_capture_epochs.get(key)
        self._display_retired.pop(ident, None)
        # A participant already identified as any role cannot later be
        # recycled as a new arrival merely because that role disappeared.
        self._hunter_candidates.discard(ident)
        self._invader_candidates.pop(ident, None)
        self._ally_candidates.pop(ident, None)
        return True

    def _match(self, key, role, game_name=None, *, allow_unique=False):
        matches = [ident for ident, name in self._peers.items() if name == key]
        if len(matches) > 1 or key in self._conflicts:
            return False
        ident = matches[0] if matches else (self._single_peer if allow_unique else None)
        return ident if ident and ident not in self._retired_peers and self._bind(ident, key, role, game_name or key) else None

    def _retire(self, bindings, *, preserve_display=False):
        """Keep a confirmed departure unavailable until Steam disconnects it."""
        for ident, item in bindings:
            self._retired_peers.add(ident)
            self._retired_bindings[ident] = (item[1], item[2])
            if preserve_display and item[1] in self._ROLES and ident in self._peers:
                self._display_retired[ident] = (item, ident in self._invasion_inferred_roles)

    def _prune_defense(self):
        """Retain arrival evidence only while its identified anchors remain."""
        self._defense_allies.intersection_update(
            ident for ident, binding in self._bindings.items() if binding[1] == 'ally')
        self._defense_invaders.intersection_update(
            ident for ident, binding in self._bindings.items() if binding[1] == 'invader')
        self._defense_hunters.intersection_update(
            ident for ident, binding in self._bindings.items() if binding[1] == 'hunter')
        anchors = self._defense_allies | self._defense_invaders | self._defense_hunters
        self._invader_candidates = {ident: item for ident, item in self._invader_candidates.items()
                                    if ident in self._peers and ident not in self._bindings
                                    and item[1].issubset(anchors)}
        self._ally_candidates = {ident: item for ident, item in self._ally_candidates.items()
                                 if ident in self._peers and ident not in self._bindings
                                 and item[1].issubset(anchors) and self._defense_invaders}
        if self._invader_arrival and (not self._invader_arrival[3].issubset(set(self._bindings) | self._retired_peers)
                                     or not self._invader_arrival[4].issubset(anchors)):
            self._invader_arrival = None
        self._hunter_candidates.intersection_update(self._peers)
        if not self._defense_invaders:
            self._arrivals.discard_role('hunter')
            self._retire(((ident, self._bindings[ident]) for ident in self._defense_hunters
                          if ident in self._bindings), preserve_display=True)
            for ident in self._defense_hunters:
                self._bindings.pop(ident, None)
            self._defense_hunters.clear()
            self._hunter_candidates.clear()

    def _complete_peers(self):
        return (self._peer_count == len(self._peers) <= 16
                and len(set(self._peers.values())) == len(self._peers))

    def _arrival_bindings(self):
        return {ident: (item[1], item[2]) for ident, item in self._bindings.items()}

    def _invasion_anchor(self):
        ident = self._invasion_steam_host
        binding = self._bindings.get(ident)
        return bool(self._invasion_active and self._active and self._complete_peers()
                    and self._invasion_host_verified and ident in self._peers
                    and (not binding or binding[1] == 'host')
                    and (not self._host_peer_id or self._host_peer_id == ident)
                    and ident not in self._conflicted_ids and ident not in self._retired_peers)

    def _invasion_known(self):
        return set(self._bindings) | self._retired_peers | {self._invasion_steam_host}

    def _invalidate_invasion_inference(self, *, preserve_display=False):
        self._invasion_arrivals.clear()
        self._invasion_candidates.clear()
        if self._invasion_active and not preserve_display:
            self._display_retired = {ident: saved for ident, saved in self._display_retired.items()
                                     if not saved[1]}
        self._retire(((ident, self._bindings[ident]) for ident in self._invasion_inferred_roles
                      if ident in self._bindings), preserve_display=preserve_display)
        for ident in self._invasion_inferred_roles:
            self._bindings.pop(ident, None)
        self._invasion_inferred_roles.clear()

    def set_invasion_steam_host(self, ident, snapshot_token):
        """Use only the session owner's already validated live Steam evidence.

        Called after Steam history has processed the same snapshot, without
        holding its lock. Every snapshot temporarily removes verification.
        """
        with self._lock:
            if snapshot_token is None or snapshot_token is not self._invasion_snapshot_token:
                return
            owner_snapshot = self._invasion_snapshot_owner
            self._invasion_snapshot_owner = None
            previous = self._invasion_steam_host
            valid = (self._invasion_active and isinstance(ident, str) and ident in self._peers
                     and self._complete_peers())
            if (valid and self._host_peer_id and self._host_peer_id != ident
                    and self._host_verified_peer_id is None):
                # The sole first peer was only a provisional host.  A later
                # validated owner may be another player who joined afterwards.
                candidate = self._bindings.get(self._host_peer_id)
                if candidate and candidate[1] == 'host':
                    self._bindings.pop(self._host_peer_id, None)
                    self._display_retired.pop(self._host_peer_id, None)
                self._host_peer_id = None
                self._host_was_bound = False
            elif valid and self._host_peer_id is None and self._host_verified_peer_id is None:
                # A provisional peer may already have left or been recognized
                # as another role before the Steam owner became available.
                self._host_was_bound = False
            if not valid or (previous and previous != ident):
                self._disconnected_cooperators.clear()
                self._invalidate_invasion_inference()
                self._invasion_arrivals.update(self._peers, self._complete_peers(), self._clock())
            self._invasion_steam_host = ident if valid else None
            self._invasion_host_verified = bool(valid)
            if valid:
                revision = (owner_snapshot.get('revision') if isinstance(owner_snapshot, dict)
                            and owner_snapshot.get('peer_id') == ident else None)
                if (not self._display_invasion_host_invalidated and not self._display_invasion_host_frozen
                        and self._host_verified_peer_id in (None, ident) and self._invasion_anchor()):
                    self._display_invasion_host = (ident, self._peers[ident], revision)
                if self._host_verified_peer_id is None:
                    self._host_verified_peer_id = ident
                self._resolve_invasion_arrivals(self._clock())

    def _stage_invasion_arrival(self, sighting, now, *, confirmed=False):
        if not self._invasion_anchor() or not isinstance(sighting, dict):
            return
        role, event, relation = (sighting.get(field) for field in ('role', 'event', 'relation'))
        if sighting.get('mode') != 'Invasion' or (role, event, relation) not in (
                ('hunter', 'joined', 'opponent'), ('cooperator', 'joined', 'opponent'),
                ('invader', 'invaded', 'coinvader')):
            return
        name = sighting.get('name')
        key = _name_key(name)
        if not key or key in self._conflicts:
            return
        unassigned = set(self._peers) - self._invasion_known()
        # A pre-existing unknown peer is not evidence for a new arrival.
        if len(unassigned) > 1 or not unassigned.issubset(self._invasion_candidates):
            return
        bindings = self._arrival_bindings()
        bindings.setdefault(self._invasion_steam_host, ('host', ''))
        self._invasion_arrivals.stage((role, key), name, bindings,
                                     self._retired_peers | self._conflicted_ids, now,
                                     confirmed=confirmed)

    def _resolve_invasion_arrivals(self, now):
        if not self._invasion_anchor():
            self._invasion_arrivals.clear()
            self._invasion_candidates.clear()
            return
        bindings = self._arrival_bindings()
        bindings.setdefault(self._invasion_steam_host, ('host', ''))
        for ident, (role, key), name in self._invasion_arrivals.resolve(
                bindings, self._retired_peers | self._conflicted_ids, now):
            # Other pending arrivals participate in ambiguity checks. Never
            # recycle the host or an old peer as a newly arrived opponent.
            if (role not in ('hunter', 'cooperator') or ident not in self._invasion_candidates
                    or now > self._invasion_candidates[ident]
                    or any(pending_key != key for pending_key in self._pending)):
                continue
            if self._bind(ident, key, role, name):
                self._invasion_arrivals.consume((role, key))
                self._invasion_candidates.pop(ident, None)
                self._invasion_inferred_roles.add(ident)
                self._pending.pop(key, None)

    def stage_arrivals(self, sightings):
        """Remember the Steam candidates at first reading, before OCR confirms.

        This never assigns a role. Confirmation still goes through observe().
        """
        with self._lock:
            if not self._active and self._status != 'starting':
                return
            now = self._clock()
            for sighting in sightings:
                if isinstance(sighting, dict) and sighting.get('mode') == 'Invasion':
                    self._stage_invasion_arrival(sighting, now)
                    continue
                if not isinstance(sighting, dict) or sighting.get('mode') != 'Defense':
                    continue
                role, event, relation = (sighting.get(field) for field in ('role', 'event', 'relation'))
                if (role, event, relation) not in (('ally', 'joined', 'ally'), ('invader', 'invaded', 'opponent'),
                                                   ('hunter', 'joined', 'ally')):
                    continue
                if role == 'hunter' and (not self._defense_invaders or not self._complete_peers()
                        or not set(self._peers).issubset(set(self._bindings) | self._retired_peers)):
                    # Preserve only a genuinely new arrival before Steam has
                    # reported it, never an older unidentified participant.
                    continue
                name = sighting.get('name')
                key = _name_key(name)
                if key and key not in self._conflicts:
                    self._arrivals.stage((role, key), name, self._arrival_bindings(),
                                         self._retired_peers | self._conflicted_ids, now)

    def _resolve_arrivals(self, now):
        for ident, (role, key), name in self._arrivals.resolve(
                self._arrival_bindings(), self._retired_peers | self._conflicted_ids, now):
            if role == 'hunter' and not self._defense_invaders:
                continue
            if self._bind(ident, key, role, name):
                {'ally': self._defense_allies, 'invader': self._defense_invaders,
                 'hunter': self._defense_hunters}[role].add(ident)
                self._arrivals.consume((role, key))
                self._pending.pop(key, None)
                if self._invader_arrival and self._invader_arrival[0] == key:
                    self._invader_arrival = None
        self._prune_defense()

    def _queue_pending(self, key, role, name, defense_invader, defense_ally, now, *, coinvader=False):
        pending = self._pending.get(key)
        if pending and pending[0] != role:
            self._pending.pop(key, None)
            self._conflicts.add(key)
            self._arrivals.discard(key)
        else:
            self._pending[key] = (role, now + self._pending_seconds, name, defense_invader, defense_ally, coinvader)

    def _resolve_coinvader_pending(self):
        """Never let a co-invader observation claim an unidentified host."""
        host_id = self._host_peer_id
        host = self._bindings.get(host_id)
        if not host or host[1] != 'host' or host_id not in self._peers:
            return
        for name, (role, _, game_name, _, _, coinvader) in list(self._pending.items()):
            if not coinvader:
                continue
            # A matching Steam name is not proof that the host is the
            # separately announced co-invader. Keep the host association.
            if self._peers[host_id] == name:
                self._pending.pop(name, None)
                continue
            if self._match(name, role, game_name) or name in self._conflicts:
                self._pending.pop(name, None)

    def _infer_defense_invader(self, key, game_name, now):
        if not self._complete_peers() or now < self._invader_ambiguous_until:
            return False
        unassigned = set(self._peers) - set(self._bindings) - self._retired_peers
        if len(unassigned) != 1:
            return False
        ident = next(iter(unassigned))
        candidate = self._invader_candidates.get(ident)
        anchors = self._defense_allies | self._defense_invaders | self._defense_hunters
        if (not candidate or now > candidate[0] or not candidate[1].issubset(anchors)
                or not self._bind(ident, key, 'invader', game_name)):
            return False
        self._defense_invaders.add(ident)
        self._invader_arrival = None
        return True

    def _update_invader_candidates(self, previous, previous_complete, previous_retired, now):
        """Match one fresh arrival after known allies, in either reader order."""
        unassigned = set(self._peers) - set(self._bindings) - self._retired_peers
        if not previous_complete or not self._complete_peers() or len(unassigned) > 1:
            self._invader_candidates.clear()
            self._ally_candidates.clear()
            self._invader_arrival = None
            return
        arrived = set(self._peers) - set(previous)
        if arrived:
            known = self._defense_allies | self._defense_invaders | self._defense_hunters
            anchors = frozenset(known.intersection(previous))
            known_previous = set(anchors) | (previous_retired & set(previous))
            if len(arrived) == 1 and arrived == unassigned and anchors and known_previous == set(previous):
                ident = next(iter(arrived))
                # Steam can establish a connection well before the game's
                # arrival notification becomes visible and is confirmed.
                self._invader_candidates[ident] = (now + _INVADER_CANDIDATE_SECONDS, anchors)
                if self._defense_invaders.intersection(anchors):
                    self._ally_candidates[ident] = (now + _INVADER_CANDIDATE_SECONDS, anchors)
            else:
                self._invader_candidates.clear()
                self._ally_candidates.clear()
                self._invader_arrival = None
                return
        if self._invader_arrival and arrived:
            key, game_name, _, baseline, _ = self._invader_arrival
            if set(self._peers) == baseline | arrived:
                self._infer_defense_invader(key, game_name, now)
            self._invader_arrival = None

    def begin_invasion(self):
        """Start a new world without forgetting the current Steam snapshot."""
        with self._lock:
            self._death_matcher.reset()
            self._death_world_token = object()
            self._death_matches.clear()
            self._death_ended_invasion = False
            self._display_retired.clear()
            self._display_invasion_host = None
            self._display_invasion_host_invalidated = False
            self._display_invasion_host_frozen = False
            self._disconnected_cooperators.clear()
            self._cooperator_episodes.clear()
            self._disconnected_invaders.clear()
            self._bindings.clear()
            self._name_capture_epochs.clear()
            self._binding_name_epochs.clear()
            self._pending.clear()
            self._conflicts.clear()
            self._conflicted_ids.clear()
            self._retired_peers.clear()
            self._retired_bindings.clear()
            self._defense_invaders.clear()
            self._defense_hunters.clear()
            self._hunter_candidates.clear()
            self._reset_invader_inference()
            self._host_seen = False
            self._host_peer_id = None
            self._host_was_bound = False
            self._host_verified_peer_id = None
            self._invasion_arrivals.clear()
            self._invasion_arrivals.update(self._peers, self._complete_peers(), self._clock())
            self._invasion_candidates.clear()
            self._invasion_active = True
            self._invasion_steam_host = None
            self._invasion_host_verified = False
            self._invasion_snapshot_token = None
            self._invasion_snapshot_owner = None
            self._invasion_inferred_roles.clear()

    def end_invasion(self):
        """Forget the finished world and refuse later host reassignment."""
        with self._lock:
            if not self._display_invasion_host_frozen:
                # Cancellation or an unconfirmed transition does not create
                # a finished-encounter label from a prior live observation.
                self._display_invasion_host = None
            self._display_invasion_host_frozen = True
            self._death_ended_invasion = True
            for ident, item in self._bindings.items():
                retained_host = (item[1] == 'host' and self._display_invasion_host is not None
                                 and ident == self._display_invasion_host[0])
                if (item[1] in self._ROLES or retained_host) and ident in self._peers:
                    self._display_retired[ident] = (item, ident in self._invasion_inferred_roles)
            self._disconnected_invaders.clear()
            self._bindings.clear()
            self._name_capture_epochs.clear()
            self._binding_name_epochs.clear()
            self._pending.clear()
            self._conflicts.clear()
            self._conflicted_ids.clear()
            self._retired_peers.clear()
            self._retired_bindings.clear()
            self._defense_invaders.clear()
            self._defense_hunters.clear()
            self._hunter_candidates.clear()
            self._reset_invader_inference()
            self._host_seen = True
            self._host_peer_id = None
            self._invasion_arrivals.clear()
            self._invasion_candidates.clear()
            self._invasion_active = False
            self._disconnected_cooperators.clear()
            self._invasion_steam_host = None
            self._invasion_host_verified = False
            self._invasion_snapshot_token = None
            self._invasion_snapshot_owner = None
            self._invasion_inferred_roles.clear()

    def end_defense(self, name=''):
        """Remove the defeated invader without forgetting other participants."""
        key = _name_key(name)
        with self._lock:
            self._disconnected_invaders = {ident: witness for ident, witness in self._disconnected_invaders.items()
                                           if key and witness['key'] != key}
            self._arrivals.discard()
            self._invader_candidates.clear()
            self._ally_candidates.clear()
            self._retire(((ident, item) for ident, item in self._bindings.items()
                          if item[1] == 'invader' and (not key or item[2] == key)), preserve_display=True)
            self._bindings = {ident: item for ident, item in self._bindings.items()
                              if item[1] != 'invader' or (key and item[2] != key)}
            self._pending = {pending_name: item for pending_name, item in self._pending.items()
                             if item[0] != 'invader' or (key and pending_name != key)}
            if self._invader_arrival and (not key or self._invader_arrival[0] == key):
                self._invader_arrival = None
            self._prune_defense()

    def begin_defense_display(self):
        """Discard old presentation labels on entry into a defense world."""
        with self._lock:
            self._display_retired.clear()
            self._display_invasion_host = None
            self._death_matcher.reset()
            self._death_world_token = object()
            self._death_matches.clear()
            self._death_ended_invasion = False

    def begin_arena(self):
        """Start a separate arena activity, preserving only Steam observations."""
        with self._lock:
            self._death_matcher.reset()
            self._death_world_token = object()
            self._death_matches.clear()
            self._death_ended_invasion = False
            self._display_retired.clear()
            self._display_invasion_host = None
            self._disconnected_invaders.clear()
            self._bindings.clear()
            self._name_capture_epochs.clear()
            self._binding_name_epochs.clear()
            self._pending.clear()
            self._conflicts.clear()
            self._conflicted_ids.clear()
            self._retired_peers.clear()
            self._retired_bindings.clear()
            self._defense_invaders.clear()
            self._defense_hunters.clear()
            self._hunter_candidates.clear()
            self._reset_invader_inference()
            self._host_seen = True
            self._host_peer_id = None
            self._invasion_arrivals.clear()
            self._invasion_candidates.clear()
            self._invasion_active = False
            self._disconnected_cooperators.clear()
            self._invasion_steam_host = None
            self._invasion_host_verified = False
            self._invasion_snapshot_token = None
            self._invasion_snapshot_owner = None
            self._invasion_inferred_roles.clear()

    def remember_arena_duelist_verified(self, callback):
        """Read arena evidence while the associated role snapshot is stable.

        The callback may acquire Steam history's lock, in role-to-history
        order, but must not re-enter this tracker.
        """
        with self._lock:
            ident = callback()
            if self._active and ident in self._peers and self._complete_peers() and len(self._peers) == 1:
                self._display_retired[ident] = ((self._peers[ident], 'duelist', '', None), False)
            else:
                self._display_retired = {peer_id: value for peer_id, value in self._display_retired.items()
                                         if value[0][1] != 'duelist'}

    def display_arena_duelist_id(self):
        """Return a still-connected remembered arena duelist, never host proof."""
        with self._lock:
            if not self._active or not self._complete_peers() or len(self._peers) != 1:
                return ''
            ident = next(iter(self._peers))
            saved = self._display_retired.get(ident)
            return ident if saved and saved[0][1] == 'duelist' and saved[0][0] == self._peers[ident] else ''

    def display_finished_invasion_host_id(self):
        """Return a retained host only for its still-visible Steam card."""
        with self._lock:
            retained = self._display_invasion_host
            if (not self._active or self._invasion_active or not self._death_ended_invasion
                    or not retained or self._peer_count != len(self._peers) or self._peer_count > 16
                    or self._peers.get(retained[0]) != retained[1]):
                return ''
            return retained[0]

    def freeze_finished_invasion_host(self):
        """Freeze only the display label when an invasion ending is observed."""
        with self._lock:
            self._freeze_finished_invasion_host_locked()

    def _freeze_finished_invasion_host_locked(self):
        if self._invasion_active:
            self._display_invasion_host_frozen = True

    def observe_host(self, name, *, observed=False):
        """Associate the recognized host name with a proven peer in this world."""
        if not isinstance(name, str):
            return
        game_name = ' '.join(unicodedata.normalize('NFKC', name).split())
        key = _name_key(game_name)
        with self._lock:
            if observed and key and key not in self._name_capture_epochs:
                self._name_capture_epochs[key] = _authorization_epoch()
            if not self._active:
                return
            if not self._host_seen:
                if not self._peer_count:
                    return
                self._host_seen = True
                self._host_peer_id = self._single_peer
            # The first snapshot can already contain several players.  The
            # independently verified Steam lobby owner then resolves the
            # ambiguity, but only before a prior host binding was lost.
            if (not self._host_peer_id and not self._host_was_bound
                    and self._invasion_anchor()):
                self._host_peer_id = self._invasion_steam_host
            ident = self._host_peer_id
            if ident and ident in self._peers:
                verified = (self._invasion_anchor() and self._invasion_steam_host == ident
                            and self._host_verified_peer_id == ident)
                # A single Steam peer is not proof of the OCR host's identity.
                # Keep the name out of its binding until Steam validates it.
                if self._bind(ident, key if verified else '', 'host', game_name if verified else ''):
                    self._host_was_bound = True
                    self._resolve_coinvader_pending()

    def update_peers(self, status, peers, *, owner_observation=None):
        """Consume each complete Steam snapshot, including disconnects."""
        with self._lock:
            if status == 'starting':
                # Startup can lag behind OCR. Retain only new, short-lived
                # observations until the first active snapshot arrives.
                if self._status != 'starting':
                    host_seen = self._host_seen
                    self._clear_locked()
                    self._host_seen = host_seen
                self._status = 'starting'
                self._expire(self._clock())
                return
            if status != 'active' or not isinstance(peers, list):
                host_seen = self._host_seen
                self._clear_locked()
                self._host_seen = host_seen
                return
            self._active = True
            self._status = 'active'
            now = self._clock()
            self._expire(now)
            previous_peers = self._peers
            previous_complete = self._complete_peers()
            previous_retired = frozenset(self._retired_peers)
            invasion_anchor_before = self._invasion_anchor()
            invasion_known_before = self._invasion_known()
            self._invasion_host_verified = False
            snapshot_token = object()
            self._invasion_snapshot_token = snapshot_token
            self._invasion_snapshot_owner = None
            if (isinstance(owner_observation, dict) and owner_observation.get('observed') is True
                    and owner_observation.get('is_local') is False
                    and owner_observation.get('departed_revision') is None
                    and owner_observation.get('expired_revision') is None):
                owners = [peer.get('id') for peer in peers if isinstance(peer, dict)
                          and peer.get('lobby_owner') is True]
                if len(owners) == 1:
                    self._invasion_snapshot_owner = {'peer_id': owners[0],
                        'revision': owner_observation.get('revision'),
                        'seen_at': owner_observation.get('seen_at')}
            current = {}
            for peer in peers[:16]:
                if not isinstance(peer, dict):
                    continue
                ident = peer.get('id')
                name = _steam_name_key(ident, peer.get('name'))
                if isinstance(ident, str) and len(ident) == 17 and ident.isascii() and ident.isdigit():
                    current[ident] = name
            current_complete = (len(peers) == len(current) <= 16
                                and len(set(current.values())) == len(current))
            current_ids_complete = len(peers) == len(current) <= 16
            retained_host = self._display_invasion_host
            if retained_host:
                ident, steam_name, revision = retained_host
                owners = [peer.get('id') for peer in peers if isinstance(peer, dict)
                          and peer.get('lobby_owner') is True]
                observed = isinstance(owner_observation, dict) and owner_observation.get('observed') is True
                incoming_revision = owner_observation.get('revision') if observed else None
                contradictory = (not self._display_invasion_host_frozen and
                                 (len(owners) > 1 or (owners and owners[0] != ident)
                                  or (observed and not owners)
                                  or (observed and owner_observation.get('is_local') is True)
                                  or (observed and type(revision) is int and type(incoming_revision) is int
                                      and revision != incoming_revision)))
                if (not current_ids_complete or ident not in current
                        or (steam_name and current[ident] != steam_name) or contradictory):
                    self._display_invasion_host = None
                    self._display_invasion_host_invalidated = True
                elif not steam_name and current[ident]:
                    self._display_invasion_host = (ident, current[ident], revision)
            # Freeze pre-retirement bindings: death processing can retire a
            # role before its Steam connection actually disappears.
            evidence = self._death_peer_snapshot_locked(current)
            if self._death_ended_invasion and self._death_matcher.pending and self._death_matcher.current is not None:
                # Ending the active fight clears ordinary role bindings. Keep
                # only this death's bounded witness, not live role evidence.
                evidence = {ident: {'role': self._death_matcher.current[ident][0],
                                    'game_name': self._death_matcher.current[ident][1]}
                            if ident in self._death_matcher.current else {'role': None}
                            for ident in current}
            if any(old and current.get(ident) not in (None, old)
                   for ident, old in previous_peers.items() if ident in current):
                self._death_matcher.reset()
            resolved = self._death_matcher.snapshot(self._death_world_token, status, evidence,
                                                    complete=current_complete, now=now)
            if resolved is not None:
                self._death_matches.append(resolved)
            arrivals = set(current) - set(previous_peers)
            lost_cooperators = set(previous_peers) - set(current)
            names_changed = any(old and current.get(ident) != old
                                for ident, old in previous_peers.items() if ident in current)
            if (not self._invasion_active or not invasion_anchor_before or not previous_complete
                    or not current_complete or arrivals or names_changed
                    or self._invasion_steam_host not in current):
                self._disconnected_cooperators.clear()
            elif lost_cooperators:
                self._disconnected_cooperators.clear()
                if len(lost_cooperators) == 1:
                    ident = next(iter(lost_cooperators))
                    binding = self._bindings.get(ident)
                    if (binding and binding[1] == 'cooperator' and binding[2]
                            and binding[2] not in self._conflicts
                            and ident not in self._conflicted_ids and ident not in self._retired_peers
                            and sum(item[2] == binding[2] for item in self._bindings.values()) == 1):
                        self._disconnected_cooperators[ident] = {
                            'key': binding[2], 'at': now, 'peers': frozenset(previous_peers),
                            'host': self._invasion_steam_host, 'episode': self._cooperator_episodes.get(ident)}
            else:
                self._disconnected_cooperators = {
                    ident: witness for ident, witness in self._disconnected_cooperators.items()
                    if frozenset(current) == witness['peers'] - {ident}}
            if not previous_complete or not current_complete or arrivals:
                # A gap, a newly observed peer or a reconnection makes the
                # identity and the time of a later death ambiguous.
                self._disconnected_invaders.clear()
            else:
                for ident, witness in list(self._disconnected_invaders.items()):
                    if ident in current or not set(current).issubset(witness['peers'] - {ident}):
                        self._disconnected_invaders.pop(ident, None)
                allies_before = self._defense_allies_snapshot_locked()
                for ident in self._defense_invaders.intersection(set(previous_peers) - set(current)):
                    bound = self._bindings.get(ident)
                    if (not bound or bound[1] != 'invader' or not bound[2] or bound[2] in self._conflicts
                            or ident in self._conflicted_ids or ident in self._retired_peers):
                        continue
                    key = bound[2]
                    if (sum(item[2] == key for item in self._bindings.values()) != 1
                            or any(other != ident and other in previous_peers and item == ('invader', key)
                                   for other, item in self._retired_bindings.items())):
                        continue
                    self._disconnected_invaders[ident] = {'key': key, 'at': now,
                        'peers': frozenset(previous_peers), 'allies': allies_before}
            # Count the complete raw snapshot, not only the usable entries:
            # an unknown second participant must never make one peer unique.
            self._single_peer = next(iter(current)) if len(peers) == 1 and len(current) == 1 else None
            self._peer_count = len(peers)
            # A transition to an empty peer set ends the previous encounter.
            if previous_peers and not current:
                self._pending.clear()
            self._peers = current
            # A confirmed departure can precede the Steam disconnect. Keep its
            # ID quarantined until absent, even if a different peer arrives.
            if self._peer_count == len(current) and self._peer_count <= 16:
                self._retired_peers.intersection_update(current)
                self._retired_bindings = {ident: item for ident, item in self._retired_bindings.items()
                                          if ident in self._retired_peers}
            if self._host_peer_id and self._host_peer_id not in current:
                self._host_peer_id = None
            self._conflicted_ids.intersection_update(current)
            self._conflicts.intersection_update(current.values())
            counts = {name: list(current.values()).count(name) for name in current.values()}
            # Steam can initially expose only the numeric ID, then supply the
            # account name without a disconnect. Keep the visual role in that
            # one direction, as for live bindings below; a genuine name change
            # or an ambiguous/incomplete snapshot still invalidates it.
            if current_complete:
                self._display_retired = {
                    ident: ((current[ident], *saved[0][1:]), saved[1])
                    if ident in current and not saved[0][0] and current[ident] else saved
                    for ident, saved in self._display_retired.items()
                }
            self._display_retired = ({ident: saved for ident, saved in self._display_retired.items()
                                      if ident in current and current[ident] == saved[0][0]
                                      and counts.get(saved[0][0]) == 1
                                      and (saved[0][1] != 'duelist' or len(current) == 1)}
                                     if current_complete else {})
            # Steam may initially supply a valid ID before its display name.
            # Completing that missing name is not a change of identity.
            self._bindings = {ident: ((current[ident], *item[1:]) if ident in current and not item[0] else item)
                              for ident, item in self._bindings.items()}
            self._bindings = {ident: item for ident, item in self._bindings.items()
                              if current.get(ident) == item[0] and counts[item[0]] == 1
                              and item[0] not in self._conflicts}
            self._prune_defense()
            self._arrivals.update(current, self._complete_peers(), now)
            self._update_invader_candidates(previous_peers, previous_complete, previous_retired, now)
            # Only a participant first seen after the invader was identified
            # can be inferred as a hunter from arrival order. Unknown or
            # duplicate Steam entries make the entire snapshot ambiguous.
            if self._defense_invaders and len(peers) == len(current) and len(peers) <= 16:
                self._hunter_candidates.update(set(current) - set(previous_peers) - set(self._bindings))
            if self._host_peer_id and self._host_peer_id not in self._bindings:
                # Do not silently restore a host after a name change or an
                # ambiguous Steam snapshot invalidated its original binding.
                self._host_peer_id = None
            if self._invasion_active:
                lost = set(previous_peers) - set(current)
                renamed = any(old and current.get(ident) != old
                              for ident, old in previous_peers.items() if ident in current)
                reliable = (invasion_anchor_before and previous_complete and self._complete_peers()
                            and not lost and not renamed and self._invasion_steam_host in current
                            and (not self._host_peer_id or self._host_peer_id == self._invasion_steam_host))
                if not reliable:
                    # The old role evidence must no longer drive inference,
                    # but an unrelated clean departure need not erase a
                    # still-present participant's historical card colour.
                    clean_departure = (bool(lost) and not arrivals and not renamed and invasion_anchor_before
                                       and previous_complete and self._complete_peers()
                                       and self._invasion_steam_host in current
                                       and (not self._host_peer_id or self._host_peer_id == self._invasion_steam_host))
                    self._invalidate_invasion_inference(preserve_display=clean_departure)
                elif arrivals:
                    # Only one new connection after all existing peers were
                    # accounted for may be considered. A second connection
                    # or previously unidentified peer makes it ambiguous.
                    if (len(arrivals) == 1 and set(previous_peers).issubset(invasion_known_before)
                            and not self._invasion_candidates):
                        self._invasion_candidates[next(iter(arrivals))] = now + _INVADER_CANDIDATE_SECONDS
                    else:
                        self._invasion_arrivals.clear()
                        self._invasion_candidates.clear()
                self._invasion_arrivals.update(current, self._complete_peers(), now)
            for name in [name for name, count in counts.items() if count > 1]:
                self._pending.pop(name, None)
            for name, (role, _, game_name, defense_invader, defense_ally, coinvader) in list(self._pending.items()):
                if coinvader:
                    continue
                if (self._invasion_active and role in ('hunter', 'cooperator')
                        and self._invasion_steam_host in current
                        and current[self._invasion_steam_host] == name):
                    # A namesake must never take ownership of the Steam host.
                    self._pending.pop(name, None)
                    continue
                ident = self._match(name, role, game_name)
                if ident and defense_invader:
                    self._defense_invaders.add(ident)
                if ident and defense_ally:
                    self._defense_allies.add(ident)
                if ident or name in self._conflicts:
                    self._pending.pop(name, None)
            self._resolve_coinvader_pending()
            self._resolve_arrivals(now)
            return snapshot_token

    def _death_peer_snapshot_locked(self, peers):
        evidence = {}
        for ident in peers:
            binding = self._bindings.get(ident)
            if ident in self._retired_peers or ident in self._conflicted_ids:
                evidence[ident] = {'role': 'host'}  # excluded from all victim candidates
            elif self._invasion_steam_host == ident:
                evidence[ident] = {'role': 'host'}
            elif binding:
                evidence[ident] = {'role': binding[1], 'game_name': binding[2]}
            else:
                evidence[ident] = {'role': None}
        return evidence

    def stage_unidentified_death(self, sighting, receipt, *, expected_peers=None):
        """Retain an OCR-confirmed, currently unlinked death for 20 seconds.

        The receipt is opaque and must not contain data intended for export.
        No role is attributed until a unique compatible Steam exit is seen.
        """
        if not isinstance(sighting, dict) or sighting.get('event') != 'died':
            return False
        role = sighting.get('role')
        if role not in ('invader', 'ally', 'hunter', 'cooperator'):
            return False
        with self._lock:
            if not self._active or not self._complete_peers():
                return False
            if expected_peers is not None and frozenset(self._peers) != expected_peers:
                return False
            mode = sighting.get('mode')
            if mode not in ('Invasion', 'Defense'):
                return False
            if mode == 'Invasion' and not self._invasion_anchor():
                return False
            key = _name_key(sighting.get('name'))
            if not key or key in self._conflicts:
                return False
            if any(binding[1] == role and binding[2] == key for binding in self._bindings.values()):
                return False
            now = self._clock()
            if (self._death_matcher.world is not self._death_world_token
                    or self._death_matcher.last_at is None
                    or not 0 <= now - self._death_matcher.last_at <= self._death_matcher.max_snapshot_gap):
                return False
            evidence = self._death_peer_snapshot_locked(self._peers)
            resolved = self._death_matcher.snapshot(self._death_world_token, 'active', evidence,
                                                    complete=True, now=now)
            if resolved:
                self._death_matches.append(resolved)
            return self._death_matcher.death(self._death_world_token, receipt=receipt,
                                             role=role, game_name=sighting.get('name'), now=now)

    def take_death_correlations(self):
        """Drain validated receipts; caller must still check history provenance."""
        with self._lock:
            result, self._death_matches = self._death_matches, []
            return result

    def observe(self, sighting):
        """Record a confirmed OCR event without persisting player information."""
        if not isinstance(sighting, dict):
            return
        raw_name = sighting.get('name')
        key, role, event = _name_key(raw_name), sighting.get('role'), sighting.get('event')
        if not key or not isinstance(role, str) or role not in self._ROLES or not isinstance(event, str) or event not in self._ARRIVALS | self._DEPARTURES:
            return
        with self._lock:
            if not self._active and self._status != 'starting':
                return
            if event in self._ARRIVALS and key not in self._name_capture_epochs:
                # Repeated OCR frames of one notification are not a new
                # consented observation after permission changes.
                self._name_capture_epochs[key] = _authorization_epoch()
            now = self._clock()
            self._expire(now)
            for ident, witness in list(self._disconnected_cooperators.items()):
                if key == witness['key']:
                    # The history callback consumes a death before this
                    # method retires its associated role.
                    self._disconnected_cooperators.pop(ident, None)
            for ident, witness in list(self._disconnected_invaders.items()):
                if role == 'invader' and key == witness['key']:
                    # The callback consumes a death before observe() retires
                    # its evidence. Other arrivals/departures invalidate it.
                    self._disconnected_invaders.pop(ident, None)
                elif role in ('ally', 'hunter') and event in self._DEPARTURES:
                    witness['allies'] = tuple(ally for ally in witness['allies'] if ally[2] != key)
            if event in self._DEPARTURES:
                self._name_capture_epochs.pop(key, None)
                self._arrivals.discard(key)
                self._pending.pop(key, None)
                if self._invader_arrival and self._invader_arrival[0] == key:
                    self._invader_arrival = None
                # Departed participants may remain in Steam's snapshot. Do
                # not treat their IDs as new, unassigned arrivals.
                self._retire(((ident, item) for ident, item in self._bindings.items() if item[2] == key),
                             preserve_display=True)
                self._bindings = {ident: item for ident, item in self._bindings.items() if item[2] != key}
                self._invasion_inferred_roles.intersection_update(self._bindings)
                self._prune_defense()
                return
            self._prune_defense()
            defense_invader = (role == 'invader' and event == 'invaded' and
                               sighting.get('mode') == 'Defense' and sighting.get('relation') == 'opponent')
            defense_ally = (role == 'ally' and event == 'joined' and
                            sighting.get('mode') == 'Defense' and sighting.get('relation') == 'ally')
            defense_hunter = (role == 'hunter' and event == 'joined' and
                              sighting.get('mode') == 'Defense')
            coinvader = (role == 'invader' and event == 'invaded' and
                         sighting.get('mode') == 'Invasion' and sighting.get('relation') == 'coinvader')
            if sighting.get('mode') == 'Invasion':
                self._stage_invasion_arrival(sighting, now, confirmed=True)
                self._resolve_invasion_arrivals(now)
                if any(item[1:3] == (role, key) for item in self._bindings.values()):
                    return
            if coinvader:
                # Steam can expose the host only after this notification.
                # Delay name matching until the host is already identified;
                # equal in-game and Steam names do not prove an association.
                self._queue_pending(key, role, raw_name, False, False, now, coinvader=True)
                self._resolve_coinvader_pending()
                return
            if defense_hunter:
                # Invader identity must be established before the hunter's
                # arrival, even if the hunter name happens to match Steam.
                if sighting.get('relation') != 'ally' or not self._defense_invaders:
                    return
                if self._peer_count > 16 or len(self._peers) != self._peer_count:
                    return
                if any(name == key and ident in self._defense_invaders
                       for ident, name in self._peers.items()):
                    return
            if defense_ally:
                # The same ally can be summoned again before Steam removes
                # their connection. Restore only that earlier mapping when
                # the confirmed in-game name is unique and no other unknown
                # connection could be the newly summoned person.
                retired = [ident for ident, item in self._retired_bindings.items()
                           if item == (role, key) and ident in self._peers]
                if retired:
                    unknown = set(self._peers) - set(self._bindings) - self._retired_peers
                    competing = any(item[2] == key for item in self._bindings.values())
                    competing |= any(name == key and ident != retired[0]
                                     for ident, name in self._peers.items())
                    if (len(retired) != 1 or unknown or competing or not self._complete_peers()
                            or key in self._conflicts or retired[0] in self._conflicted_ids):
                        return
                    ident = retired[0]
                    if self._bind(ident, key, role, raw_name):
                        self._retired_peers.remove(ident)
                        self._retired_bindings.pop(ident, None)
                        self._defense_allies.add(ident)
                    return
            matches = sum(name == key for name in self._peers.values())
            if matches > 1 or key in self._conflicts:
                self._pending.pop(key, None)
                return
            if matches == 1:
                matching_id = next(ident for ident, name in self._peers.items() if name == key)
                if (sighting.get('mode') == 'Invasion' and role in ('hunter', 'cooperator')
                        and matching_id == self._invasion_steam_host):
                    return
                if matching_id in self._retired_peers:
                    # Preserve the established exact-name path for a repeated
                    # arrival of the same person in the same role. This is
                    # not a deduction that the retired ID is a new player.
                    if self._retired_bindings.get(matching_id) != (role, key):
                        # The former role must not colour a new conflicting
                        # observation even though it remains quarantined.
                        self._display_retired.pop(matching_id, None)
                        return
                    self._retired_peers.remove(matching_id)
                    self._retired_bindings.pop(matching_id, None)
                previous = self._bindings.get(matching_id)
                # Another confirmed defense participant cannot be recycled
                # as the arrival merely because a Steam name coincides.
                if (defense_ally or defense_invader) and previous and (
                        previous[1] != role or (previous[2] and previous[2] != key)):
                    return
                ident = self._match(key, role, raw_name)
                if ident and defense_invader:
                    self._defense_invaders.add(ident)
                if ident and defense_ally:
                    self._defense_allies.add(ident)
                if ident and defense_hunter:
                    self._defense_hunters.add(ident)
                self._prune_defense()
                self._resolve_arrivals(now)
                return
            if defense_hunter and (self._arrivals.tracks((role, key), now) or
                    (self._complete_peers() and set(self._peers).issubset(set(self._bindings) | self._retired_peers))):
                if self._invader_arrival:
                    other_key, other_name, _, _, _ = self._invader_arrival
                    self._arrivals.stage(('invader', other_key), other_name, self._arrival_bindings(),
                                         self._retired_peers | self._conflicted_ids, now, confirmed=True)
                    # The group resolver must evaluate both notifications
                    # together; the single-invader shortcut would otherwise
                    # claim the first Steam peer before seeing the hunter.
                    self._invader_arrival = None
                self._arrivals.stage((role, key), raw_name, self._arrival_bindings(),
                                     self._retired_peers | self._conflicted_ids, now, confirmed=True)
                self._resolve_arrivals(now)
                return
            if ((defense_ally or defense_invader) and self._arrivals.has_role('hunter')
                    and self._complete_peers()
                    and set(self._peers).issubset(set(self._bindings) | self._retired_peers)):
                # Track competing arrivals even when the caller supplied only
                # a confirmed observation, so an awaiting hunter cannot claim
                # a later peer whose role is ambiguous.
                self._arrivals.stage((role, key), raw_name, self._arrival_bindings(),
                                     self._retired_peers | self._conflicted_ids, now)
            if (defense_ally or defense_invader) and self._arrivals.tracks((role, key), now):
                pending = self._pending.get(key)
                if pending and pending[0] != role:
                    self._queue_pending(key, role, raw_name, defense_invader, defense_ally, now)
                    return
                self._arrivals.stage((role, key), raw_name, self._arrival_bindings(),
                                     self._retired_peers | self._conflicted_ids, now, confirmed=True)
                self._resolve_arrivals(now)
                if not any(item[1:3] == (role, key) for item in self._bindings.values()):
                    self._queue_pending(key, role, raw_name, defense_invader, defense_ally, now)
                return
            if defense_hunter and len(self._peers) == self._peer_count and self._peer_count <= 16:
                # Count every unassigned peer, not just eligible candidates:
                # an older, unknown ally remains a real source of ambiguity.
                unassigned = set(self._peers) - set(self._bindings) - self._retired_peers
                if len(unassigned) == 1:
                    ident = next(iter(unassigned))
                    if ident in self._hunter_candidates and ident not in self._conflicted_ids:
                        if self._bind(ident, key, role, raw_name):
                            self._defense_hunters.add(ident)
                            self._hunter_candidates.discard(ident)
                            return
            if defense_ally and self._defense_invaders and self._complete_peers():
                unassigned = set(self._peers) - set(self._bindings) - self._retired_peers
                if len(unassigned) == 1:
                    ident = next(iter(unassigned))
                    candidate = self._ally_candidates.get(ident)
                    anchors = self._defense_allies | self._defense_invaders | self._defense_hunters
                    if (candidate and now <= candidate[0] and candidate[1].issubset(anchors)
                            and self._bind(ident, key, role, raw_name)):
                        self._defense_allies.add(ident)
                        return
            defense_anchors = self._defense_allies | self._defense_invaders | self._defense_hunters
            if (defense_invader and defense_anchors
                    and not any(item[2] == key for item in self._bindings.values())):
                # The ally is already known; a different arrival notification
                # must never overwrite it while Steam is still catching up.
                if self._infer_defense_invader(key, raw_name, now):
                    return
                if (self._complete_peers() and set(self._peers).issubset(set(self._bindings) | self._retired_peers)
                        and now >= self._invader_ambiguous_until):
                    if self._invader_arrival and self._invader_arrival[0] != key:
                        self._invader_arrival = None
                        self._invader_candidates.clear()
                        self._invader_ambiguous_until = now + self._pending_seconds
                    elif self._invader_arrival is None:
                        self._invader_arrival = (key, raw_name, now + self._pending_seconds,
                                                 frozenset(self._peers), frozenset(defense_anchors))
                return
            allow_unique = sighting.get('mode') == 'Defense' and (
                (role == 'ally' and event == 'joined' and sighting.get('relation') == 'ally') or
                (role == 'invader' and event == 'invaded' and sighting.get('relation') == 'opponent'))
            if allow_unique and self._single_peer and self._single_peer not in self._retired_peers:
                ident = self._match(key, role, raw_name, allow_unique=True)
                if ident and defense_invader:
                    self._defense_invaders.add(ident)
                if ident and defense_ally:
                    self._defense_allies.add(ident)
                self._prune_defense()
                return
            if defense_hunter:
                # Do not let a later Steam snapshot retroactively turn an
                # ambiguous hunter observation into an inferred association.
                return
            self._queue_pending(key, role, raw_name, defense_invader, defense_ally, now)

    def annotate(self, cards):
        """Return copies with roles solely from this tracker, never caller input."""
        with self._lock:
            result = []
            for card in cards:
                if not isinstance(card, dict):
                    continue
                copy = dict(card)
                binding = self._bindings.get(copy.get('id')) if self._active else None
                if not binding and self._active:
                    saved = self._display_retired.get(copy.get('id'))
                    binding = (saved[0] if saved and (not saved[1] or not self._invasion_active
                                                      or self._invasion_host_verified) else None)
                copy['role'] = binding[1] if binding and _steam_name_key(copy.get('id'), copy.get('name')) == binding[0] else None
                if copy['role'] and binding[3]:
                    copy['game_name'] = binding[3]
                else:
                    copy.pop('game_name', None)
                result.append(copy)
            return result
