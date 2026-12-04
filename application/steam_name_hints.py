"""Present previously observed game names without treating them as live evidence."""


def annotate(peers, *, owner):
    """Add at most one remembered hint, leaving live game names and roles intact."""
    from application import steam_game_names

    names = steam_game_names.snapshot([peer.get('id') for peer in peers], owner=owner)
    for peer in peers:
        peer.pop('possible_game_name', None)
        if isinstance(peer.get('game_name'), str) and peer['game_name'].strip():
            continue
        candidates = names.get(peer.get('id'))
        if isinstance(candidates, (list, tuple)) and candidates and isinstance(candidates[0], str):
            value = ' '.join(candidates[0].split())[:100]
            if value:
                peer['possible_game_name'] = value
    return peers
