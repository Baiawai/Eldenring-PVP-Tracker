"""Exact removal of provisional defense evidence from a current event."""

SCOPE = 'observed_during_defense_v1'


def without_revoked_evidence(metadata, *, host=False, role=False):
    """Preserve all newer data and any non-provisional/manual assertion."""
    item = dict(metadata)
    if host and item.get('_session_host_scope') == SCOPE:
        item.pop('_session_host_scope', None)
        if item.get('session_host') == 'reporter' and item.get('session_host_basis') == 'defense_world_v1':
            for key in ('session_host', 'session_host_basis', 'session_host_peer_id', '_session_host_peer_event_id'):
                item.pop(key, None)
    if role and item.get('_peer_role_scope') == SCOPE:
        item.pop('_peer_role_scope', None)
        if item.get('peer_role') == 'invader' and item.get('peer_role_basis') == 'session_inference_v1':
            item.pop('peer_role', None)
            item.pop('peer_role_basis', None)
    return item
