"""Separate PvP statistics while keeping the original arena profile intact."""
import os
import sqlite3
from contextlib import closing
from application.init import database_user, database_setting
from application.score import calculate_score

DATABASE = database_user
MODES = ('Arena', 'Invasion', 'Defense')
FIELDS = ('victory', 'defeat', 'egality', 'combats', 'noResult', 'fight_exit',
          'abandon', 'maxVictory', 'maxDefeat', 'ratioTime', 'score',
          'connexionError', 'gameExit', 'ratio')
INDEXES = (2, 3, 4, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 7)


def _connect():
    con = sqlite3.connect(DATABASE, timeout=10)
    con.execute('CREATE TABLE IF NOT EXISTS mode_stats (mode TEXT PRIMARY KEY, ' +
                ', '.join(name + ' REAL NOT NULL DEFAULT 0' for name in FIELDS) + ')')
    return con


def mode_user(profile, mode):
    user = list(profile)
    if mode not in ('Invasion', 'Defense'):
        return user
    with closing(_connect()) as con:
        row = con.execute('SELECT ' + ', '.join(FIELDS) + ' FROM mode_stats WHERE mode=?', (mode,)).fetchone()
    if row is None:
        row = [0] * len(FIELDS)
    else:
        # Historic stored scores use an older policy. Project the current
        # score from counters without rewriting personal data on read.
        row = list(row)
        row[FIELDS.index('score')] = calculate_score(row[0], row[1], row[2], row[5], row[12])
    for index, value in zip(INDEXES, row):
        user[index] = str(int(value)) if float(value).is_integer() else str(value)
    return user


def add_mode_score(mode, victory, defeat, egality, combats, no_result, fight_exit,
                   abandon, connexion_error, game_exit, *, independent_victory=False,
                   active_match_pending=False, namespace=None):
    if namespace is None:
        from application.leaderboard_namespaces import active_namespace
        active = active_namespace()
        namespace = active if active.origin is not None else None
    if namespace is not None:
        from application.leaderboard_namespaces import LeaderboardNamespace
        if not isinstance(namespace, LeaderboardNamespace):
            raise ValueError('invalid_leaderboard_namespace')
    if mode not in ('Invasion', 'Defense'):
        raise ValueError('Unknown mode')
    if independent_victory and (mode != 'Defense' or (victory, defeat, egality, combats, no_result, fight_exit, abandon, connexion_error, game_exit) != (1, 0, 0, 1, 0, 0, 0, 0, 0)):
        raise ValueError('Invalid independent victory')
    if active_match_pending and not independent_victory:
        raise ValueError('Active match adjustment requires an independent victory')
    with closing(_connect()) as con:
        con.execute('BEGIN IMMEDIATE')
        con.execute('INSERT OR IGNORE INTO mode_stats (mode) VALUES (?)', (mode,))
        row = con.execute('SELECT ' + ', '.join(FIELDS) + ' FROM mode_stats WHERE mode=?', (mode,)).fetchone()
        s = dict(zip(FIELDS, row))
        for key, delta in (('victory', victory), ('defeat', defeat), ('egality', egality),
                           ('combats', combats), ('noResult', no_result), ('fight_exit', fight_exit),
                           ('connexionError', connexion_error), ('gameExit', game_exit)):
            s[key] += delta
        s['abandon'] = max(0, s['combats'] - s['victory'] - s['defeat'] - s['egality'] -
                           s['noResult'] - s['fight_exit'] - s['connexionError'] - s['gameExit'] - abandon - int(active_match_pending))
        if victory or defeat or egality:
            s['maxVictory'] = s['maxVictory'] + 1 if victory else 0
            s['maxDefeat'] = s['maxDefeat'] + 1 if defeat else 0
        total = s['victory'] + s['defeat'] + s['egality']
        s['ratio'] = round(s['victory'] / total * 100, 2) if total else 0
        s['score'] = calculate_score(s['victory'], s['defeat'], s['egality'],
                                     s['fight_exit'], s['gameExit'])
        con.execute('UPDATE mode_stats SET ' + ', '.join(name + '=?' for name in FIELDS) + ' WHERE mode=?',
                    [s[name] for name in FIELDS] + [mode])
        from application.character_stats import record_selected_delta
        network = {} if namespace is None else {'namespace': namespace}
        selected_character = record_selected_delta(
            con, mode, (victory, defeat, egality, combats, no_result, fight_exit, abandon, connexion_error, game_exit),
            independent_victory=independent_victory, active_match_pending=active_match_pending, **network)
        try:
            from application.leaderboard_events import record_delta, record_independent_victory
            if independent_victory:
                record_independent_victory(con, mode, database_setting,
                                           active_match_pending=active_match_pending, **network)
            else:
                record_delta(con, mode, (victory, defeat, egality, combats, no_result, fight_exit, abandon, connexion_error, game_exit), database_setting, **network)
        except Exception:
            if selected_character:
                con.rollback()
                raise
            from __main__ import app
            app.logger.exception('Unable to queue leaderboard event')
        con.commit()


def correct_invasion_no_result(event_id, expected_text, replacement_text, *, namespace=None):
    """Atomically reclassify one known history entry and its mode totals."""
    if namespace is None:
        from application.leaderboard_namespaces import active_namespace
        active = active_namespace()
        namespace = active if active.origin is not None else None
    if namespace is not None:
        from application.leaderboard_namespaces import LeaderboardNamespace
        if not isinstance(namespace, LeaderboardNamespace):
            raise ValueError('invalid_leaderboard_namespace')
    from application.init import database_capture
    from application.secur import decrypt_value, encrypt_value
    with closing(sqlite3.connect(DATABASE, timeout=10)) as con:
        con.execute('ATTACH DATABASE ? AS capture_db', (database_capture,))
        con.execute('BEGIN IMMEDIATE')
        event = con.execute('SELECT mode,message FROM capture_db.detection_history WHERE id=?', (event_id,)).fetchone()
        row = con.execute('SELECT victory,defeat,egality,noResult,fight_exit,abandon,connexionError,gameExit FROM mode_stats WHERE mode=?', ('Invasion',)).fetchone()
        if not event or event[0] != 'Invasion' or decrypt_value(event[1]).decode('utf-8') != expected_text or not row or row[3] < 1:
            con.rollback()
            return False
        victory, defeat, draw, no_result, fight_exit, abandon, connection_error, game_exit = row
        no_result -= 1
        connection_error += 1
        score = calculate_score(victory, defeat, draw, fight_exit, game_exit)
        con.execute('UPDATE mode_stats SET noResult=?, connexionError=?, score=? WHERE mode=?',
                    (no_result, connection_error, score, 'Invasion'))
        con.execute('UPDATE capture_db.detection_history SET message=? WHERE id=?',
                    (encrypt_value(replacement_text), event_id))
        from application.character_stats import record_selected_connection_correction
        network = {} if namespace is None else {'namespace': namespace}
        selected_character = record_selected_connection_correction(con, 'Invasion', **network)
        try:
            from application.leaderboard_events import record_correction
            record_correction(con, 'Invasion', database_setting, **network)
        except Exception:
            if selected_character:
                con.rollback()
                raise
            from __main__ import app
            app.logger.exception('Unable to queue leaderboard correction')
        con.commit()
        return True
