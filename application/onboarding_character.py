"""Read the selected character's completed combats for the introductory guide."""
from contextlib import closing
from pathlib import Path
import sqlite3

from application import character_stats
from application.leaderboard_namespaces import active_namespace


def completed_combat(database_path, *, namespace=None):
    """Return (selected ID, has completed combat), or (None, None) for legacy.

    Read identity, counters and in-progress matches from a single snapshot. An
    unreadable or inconsistent selection raises instead of borrowing global
    statistics or pretending the character has no recorded combats.
    """
    uri = Path(database_path).resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
        db.execute('BEGIN')
        ns = active_namespace() if namespace is None else namespace
        ident = (character_stats.selected_character(db) if ns.origin is None else
                 character_stats.selected_character(db, namespace=ns))
        if ident is None:
            return None, None
        for name in ('tracker_character_stats', ns.table('tracker_character_match_state')):
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone():
                raise ValueError('character_statistics_unavailable')
        totals = character_stats.snapshot(db, ident)
        active = {}
        for mode, owner in db.execute('SELECT mode,active_character_id FROM ' + ns.quoted('tracker_character_match_state') + ' '
                                      'WHERE active_character_id IS NOT NULL'):
            if mode not in character_stats.MODES or owner != ident or mode in active:
                raise ValueError('character_match_state_inconsistent')
            active[mode] = 1
        outcomes = ('victory', 'defeat', 'egality', 'noResult', 'fight_exit',
                    'connexionError', 'gameExit')
        for mode, values in totals.items():
            in_progress = active.get(mode, 0)
            if values['combats'] < in_progress:
                raise ValueError('character_match_state_inconsistent')
            if (values['combats'] > in_progress or any(values[name] > 0 for name in outcomes) or
                    (not in_progress and values['abandon'] > 0)):
                return ident, True
        return ident, False
