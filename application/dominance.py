"""Count head-to-head arena results without joining unrelated identities."""


def summarize(events):
    """Return counts of Steam opponents with more wins or more losses.

    Arena results are recorded only for a sole observed participant. Older
    recorded arena results predate the result_scope marker. Results from
    invasion and defense do not establish whether a peer was an opponent.
    """
    scores = {}
    seen = set()
    for event in events:
        event_id = event.get('id')
        if type(event_id) is not int or event_id < 1 or event_id in seen:
            continue
        seen.add(event_id)
        if event.get('mode') != 'Arena':
            continue
        steam = event.get('steam')
        if not isinstance(steam, dict):
            continue
        sid = steam.get('id')
        if not isinstance(sid, str) or len(sid) != 17 or not sid.isascii() or not sid.isdigit():
            continue
        if steam.get('result_scope') not in (None, 'tracker_encounter_v1'):
            continue
        outcome = steam.get('outcome')
        if outcome not in ('victory', 'defeat'):
            continue
        score = scores.setdefault(sid, [0, 0])
        score[0 if outcome == 'victory' else 1] += 1
    return {
        'dominated': sum(wins > losses for wins, losses in scores.values()),
        'dominant': sum(losses > wins for wins, losses in scores.values()),
    }
