"""Read-only presentation of an explicitly selected character.

The historic profile and aggregate totals are never overwritten. A missing
or inconsistent character protocol fails closed rather than showing another
character's scores or avatar as if they belonged to the selected one.
"""
from contextlib import closing
from pathlib import Path
import sqlite3

from application import character_profiles, character_stats
from application.leaderboard_namespaces import active_namespace
from application.score import calculate_score


def _number(value):
    return str(int(value)) if float(value).is_integer() else str(value)


def project_with_owner(profile, mode, database_path, *, namespace=None):
    """Return presentation and its UUID from the same database snapshot."""
    if mode not in character_stats.MODES or len(profile) < 20:
        raise ValueError('invalid_profile_view')
    uri = Path(database_path).resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
        db.execute('BEGIN')
        selected = character_profiles.selected_on_connection(db)
        if selected is None:
            return list(profile), None
        ns = active_namespace() if namespace is None else namespace
        ident = (character_stats.selected_character(db) if ns.origin is None else
                 character_stats.selected_character(db, namespace=ns))
        if ident != selected['id']:
            raise ValueError('character_selection_changed')
        data = character_stats.snapshot(db, ident)[mode]
        avatar = character_profiles.avatar_for(db, ident)
    result = list(profile)
    result[1] = selected['name']
    # Images are explicitly captured and confirmed for the selected UUID.
    result[6] = avatar
    result[19] = str(selected['level'])
    for index, key in ((2, 'victory'), (3, 'defeat'), (4, 'egality'), (9, 'combats'),
                       (10, 'noResult'), (11, 'fight_exit'), (12, 'abandon'),
                       (13, 'maxVictory'), (14, 'maxDefeat'), (15, 'ratioTime'),
                       (17, 'connexionError'), (18, 'gameExit')):
        result[index] = _number(data[key])
    total = data['victory'] + data['defeat'] + data['egality']
    result[7] = _number(round(data['victory'] / total * 100, 2) if total else 0)
    result[16] = _number(calculate_score(data['victory'], data['defeat'], data['egality'],
                                         data['fight_exit'], data['gameExit']))
    return result, ident


def project(profile, mode, database_path, *, namespace=None):
    """Return the legacy response layout with the selected character's data."""
    return project_with_owner(profile, mode, database_path, namespace=namespace)[0]
