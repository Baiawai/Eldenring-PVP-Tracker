from flask import Flask, jsonify, request
import sqlite3
import re
import os
import wmi
import pythoncom
import ctypes
import platform
from contextlib import closing
from __main__ import app
from application.secur import encrypt_value, decrypt_value, decrypt_rows
from application.runtime_paths import image_dir, initialize_data_dir, database_path
from application.score import calculate_score




elden_counter_dir_path = str(initialize_data_dir())

database_user = str(database_path('database_user.db'))
database_capture = str(database_path('database_capture.db'))
database_multi = str(database_path('database_multi.db'))
database_setting = str(database_path('database_setting.db'))





def verify_identity():
    system_info = platform.uname()
    pythoncom.CoInitialize()
    try:
        c = wmi.WMI()
        adapter = c.Win32_NetworkAdapterConfiguration(IPEnabled=True)[0]
        mac_address = adapter.MACAddress
    finally:
        pythoncom.CoUninitialize()
    identity = ".".join([mac_address, system_info.node])
    macId = encrypt_value(identity).decode("utf-8")
    
    con = sqlite3.connect(database_user) 
    cursor = con.cursor()
    cursor.execute("SELECT * FROM tabel_user")
    result = cursor.fetchall()
    delet_file = False
    
    if str(result) != "[]":  
        user =  load_user()[0]
        user_macID = user[8]
       
        if decrypt_value(macId).decode("utf-8") != user_macID:
            delet_file = True
    else:
            delet_file = True   
    
    if delet_file == True:
            base_dir = str(image_dir())
            path_user_img = os.path.join(base_dir, 'user.jpg')
            path_notif_template = os.path.join(base_dir, 'template_notif.jpg') 
            path_user_panel = os.path.join(base_dir, 'user_panel.jpg')  
            path_steam = os.path.join(base_dir, 'steam.jpg')  
            path_finish_fight = os.path.join(base_dir, 'finish_.jpg')   
            path_start_fight = os.path.join(base_dir, 'start_.jpg') 
            if os.path.exists(path_finish_fight):
                os.remove(path_finish_fight)
            if os.path.exists(path_start_fight):
                os.remove(path_start_fight)
            if os.path.exists(path_steam):
                os.remove(path_steam) 
            if os.path.exists(path_notif_template):
                os.remove(path_notif_template)
            if os.path.exists(path_user_img):
                os.remove(path_user_img)
            if os.path.exists(path_user_panel):
                os.remove(path_user_panel)  
        
        
        
          
    return delet_file






def connect_user():
    return sqlite3.connect(database_user)

def connect_captures():
    return sqlite3.connect(database_capture)

def connect_multiplayer():
    return sqlite3.connect(database_multi)

def connect_settings():
    return sqlite3.connect(database_setting)


def _is_qualifying_result(victory, defeat, mode):
    truthy = lambda value: str(value).strip().lower() in ('1', 'true')
    return str(mode).strip().lower() in ('arena', 'invasion', 'defense') and (truthy(victory) != truthy(defeat))


def create_tables():
    """Create missing base tables without replacing existing user data."""
    schemas = (
        (database_user, "CREATE TABLE IF NOT EXISTS tabel_user (id INTEGER PRIMARY KEY, name TEXT, victory TEXT, defeat TEXT, egality TEXT, language TEXT, base64 TEXT, ratio TEXT, macId TEXT, combats TEXT, noResult TEXT, fight_exit TEXT, abandon TEXT, maxVictory TEXT, maxDefeat TEXT, ratioTime TEXT, score TEXT, connexionError TEXT, gameExit TEXT, userLevel TEXT)"),
        (database_capture, "CREATE TABLE IF NOT EXISTS tabel_captures (id INTEGER PRIMARY KEY, name TEXT, victory BOOL, defeat BOOL, egality BOOL, time TEXT, date TEXT, mode TEXT, base64 TEXT)"),
        (database_multi, "CREATE TABLE IF NOT EXISTS table_multi (id INTEGER PRIMARY KEY, number TEXT, name TEXT, victory TEXT, defeat TEXT, egality TEXT, language TEXT, ratio TEXT, base64 TEXT, macId TEXT, combats TEXT, noResult TEXT, fight_exit TEXT, abandon TEXT, maxVictory TEXT, maxDefeat TEXT, ratioTime TEXT, score NUMBER, userLevel TEXT, connexionError TEXT, gameExit TEXT)"),
        (database_setting, "CREATE TABLE IF NOT EXISTS table_setting (id INTEGER PRIMARY KEY, resolutionHeight TEXT, resolutionWidth TEXT, scale TEXT, topCustom TEXT, bottomCustom TEXT, autoStart BOOL, apiLink TEXT, apiDont TEXT)"),
    )
    for path, sql in schemas:
        with closing(sqlite3.connect(path, timeout=10)) as con:
            with con:
                con.execute(sql)
    with closing(sqlite3.connect(database_capture, timeout=10)) as con, con:
        # Freeze the exact legacy set before any later capture can be written.
        con.execute('BEGIN IMMEDIATE')
        from application.capture_ownership import ensure_schema
        ensure_schema(con)
        # Keep Steam identities separate from character names and preserve the
        # legacy nine-column capture rows used by older tracker versions.
        con.execute('CREATE TABLE IF NOT EXISTS capture_steam_names (id INTEGER PRIMARY KEY, steam_name BLOB NOT NULL)')
        # These triggers also protect databases opened later by older versions:
        # a removed or reused capture ID must never inherit another Steam name.
        con.execute('''CREATE TRIGGER IF NOT EXISTS capture_steam_names_on_delete
                       AFTER DELETE ON tabel_captures BEGIN
                           DELETE FROM capture_steam_names WHERE id=OLD.id;
                       END''')
        con.execute('''CREATE TRIGGER IF NOT EXISTS capture_steam_names_on_insert
                       AFTER INSERT ON tabel_captures BEGIN
                           DELETE FROM capture_steam_names WHERE id=NEW.id;
                       END''')
        con.execute('CREATE TABLE IF NOT EXISTS tracker_onboarding (id INTEGER PRIMARY KEY CHECK(id=1), first_capture INTEGER NOT NULL CHECK(first_capture=1))')
        con.execute('CREATE TABLE IF NOT EXISTS tracker_first_game_event (id INTEGER PRIMARY KEY CHECK(id=1))')
        has_result = con.execute('SELECT 1 FROM tracker_onboarding WHERE id=1').fetchone() is not None
        has_event = con.execute('SELECT 1 FROM tracker_first_game_event WHERE id=1').fetchone() is not None
        if not has_result or not has_event:
            for row in con.execute('SELECT id, victory, defeat, mode FROM tabel_captures'):
                try:
                    _, victory, defeat, mode = decrypt_rows([row])[0]
                    if str(mode).strip().lower() in ('arena', 'invasion', 'defense'):
                        con.execute('INSERT OR IGNORE INTO tracker_first_game_event(id) VALUES(1)')
                        has_event = True
                    if _is_qualifying_result(victory, defeat, mode):
                        con.execute('INSERT OR IGNORE INTO tracker_onboarding(id, first_capture) VALUES(1, 1)')
                        has_result = True
                    if has_result and has_event:
                        break
                except Exception:
                    app.logger.exception('Unable to inspect an existing capture for onboarding')

    # An explicitly resolved historic character may already exist at startup.
    # If not, keep the frozen candidates for a later confirmed selection.
    try:
        from application.capture_ownership import migrate_legacy
        migrate_legacy(database_capture, database_user)
    except (OSError, sqlite3.Error, ValueError):
        app.logger.exception('Unable to assign legacy captures to their resolved character')


create_tables()


def update_settings(resolutionHeight, resolutionWidth, scale, topCustom, bottomCustom, autoStart):
    sql = "UPDATE table_setting SET resolutionHeight = ?, resolutionWidth = ?, scale = ?, topCustom = ?, bottomCustom = ?, autoStart = ? WHERE id = ?"
    val = (resolutionHeight, resolutionWidth, scale, topCustom, bottomCustom, autoStart, 1)
    with closing(sqlite3.connect(database_setting)) as con:
        with con:
            con.execute(sql, val)
    return "ok"
def load_settings():
    with closing(sqlite3.connect(database_setting)) as con:
        result = con.execute("SELECT * FROM table_setting").fetchall()
   
    
    if str(result) == "[]":
        resolutionHeight = 0
        resolutionWidth = 0
        scale = 0
        topCustom = 0
        bottomCustom = 0
        autoStart = False
        # print(app_insert('ⓔ ⒺDontTOucheMePLs♇'))
        apiLink = ""
        apiDont = ""
        sql = "INSERT INTO table_setting (id, resolutionHeight, resolutionWidth, scale, topCustom, bottomCustom, autoStart, apiLink, apiDont) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
        val = (1, resolutionHeight, resolutionWidth, scale, topCustom, bottomCustom, autoStart, apiLink, apiDont)
        with closing(sqlite3.connect(database_setting)) as con:
            with con:
                con.execute(sql, val)
    
    with closing(sqlite3.connect(database_setting)) as con:
        resulta = con.execute("SELECT * FROM table_setting").fetchall()
    
    return resulta

def load_user():
    
    con = sqlite3.connect(database_user) 
    cursor = con.cursor()
    cursor.execute("SELECT * FROM tabel_user")
    result = cursor.fetchall()
   
    if str(result) == "[]":
        
        system_info = platform.uname()
        c = wmi.WMI()
        adapter = c.Win32_NetworkAdapterConfiguration(IPEnabled=True)[0]
        mac_address = adapter.MACAddress
        macId = ".".join([mac_address, system_info.node])
        
    
    
        
        name = ""
        victory = 0
        defeat = 0
        egality = 0
        ratio = 0
        language = " "
        base64 = ""
        combats = 0
        noResult = 0
        fight_exit = 0
        abandon = 0
        maxVictory = 0
        maxDefeat = 0
        ratioTime = 0
        score = 0
        connexionError = 0
        gameExit = 0
        userLevel = 0
        sql = "INSERT INTO tabel_user ( name, victory, defeat, egality, language, base64, ratio, macId, combats, noResult, fight_exit, abandon, maxVictory, maxDefeat, ratioTime, score, connexionError, gameExit, userLevel ) VALUES ( ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        val = ( encrypt_value(name), encrypt_value(victory), encrypt_value(defeat), encrypt_value(egality), encrypt_value(language), encrypt_value(base64), encrypt_value(ratio), encrypt_value(macId), encrypt_value(combats), encrypt_value(noResult), encrypt_value(fight_exit), encrypt_value(abandon), encrypt_value(maxVictory), encrypt_value(maxDefeat), encrypt_value(ratioTime), encrypt_value(score), encrypt_value(connexionError), encrypt_value(gameExit), encrypt_value(userLevel))
        con = sqlite3.connect(database_user)
        cur = con.cursor()
        cur.execute(sql, val)
        con.commit()
        base_dir = str(image_dir())
        path_exemple_template = os.path.join(base_dir, 'template_notif.jpg') 
       
        if os.path.exists(path_exemple_template) == True:
            os.remove(path_exemple_template)
   
    con = sqlite3.connect(database_user)
    cur = con.cursor()
    cur.execute("SELECT * FROM tabel_user")
    result = cur.fetchall()
    
    rows = decrypt_rows(result)
    for row in rows:
        # Recompute old stored scores on read, without rewriting user data.
        score = calculate_score(int(row[2]), int(row[3]), int(row[4]), int(row[11]), int(row[18]))
        row[16] = str(score)
    return rows


def get_selected_language():
    con = sqlite3.connect(database_user)
    cur = con.cursor()
    cur.execute("SELECT * FROM tabel_user")
    result = cur.fetchall()
    
    if str(result) != "[]":
        return decrypt_value(result[0][5]).decode("utf-8")
    else:
        return 0
    
def update_language(language_selected):
    sql = "UPDATE tabel_user SET language = ? WHERE id = ?"
    val = (encrypt_value(language_selected), 1)
    con = sqlite3.connect(database_user)
    cur = con.cursor()
    cur.execute(sql, val)
    con.commit()



def apply_score(victory, defeat, egality, combats, noResult, fight_exit, abandon, connexionError, gameExit, *, namespace=None):
    if namespace is None:
        from application.leaderboard_namespaces import active_namespace
        active = active_namespace()
        namespace = active if active.origin is not None else None
    if namespace is not None:
        from application.leaderboard_namespaces import LeaderboardNamespace
        if not isinstance(namespace, LeaderboardNamespace):
            raise ValueError('invalid_leaderboard_namespace')
    con = sqlite3.connect(database_user) 
    cursor = con.cursor()
    cursor.execute("SELECT * FROM tabel_user")
    result = cursor.fetchall()
    result = decrypt_rows(result)[0]
    new_victory = int(result[2]) + victory
    new_defeat = int(result[3]) + defeat
    new_egality = int(result[4]) + egality
    new_combats = int(result[9]) + combats
    if new_victory != 0 or new_defeat != 0:
        
        if new_victory != 0 or new_defeat != 0:
            if new_combats > 5000:
                new_ration = str(round(((new_victory / (new_victory + new_defeat + new_egality)) * 100), 4))
            elif new_combats > 1000:
                new_ration = str(round(((new_victory / (new_victory + new_defeat + new_egality)) * 100), 3))
            else:
                new_ration = str(round(((new_victory / (new_victory + new_defeat + new_egality)) * 100), 2))

    else:
        new_ration = int(result[7])
 
    new_noResult = int(result[10]) + noResult
    new_fight_exit = int(result[11]) + fight_exit
    new_connexionError = int(result[17]) + connexionError
    new_gameExit = int(result[18]) + gameExit
    new_abandon = new_combats - (new_victory + new_defeat + new_egality) - (new_noResult + abandon + new_fight_exit + new_connexionError + new_gameExit)
    
    if victory != 0 or defeat != 0 or egality != 0:
        new_maxVictory = 0
        if victory != 0:
            new_maxVictory = 1
            if int(result[13]) != 0:
                new_maxVictory = int(result[13]) + new_maxVictory
                
        new_maxDefeat = 0
        if defeat != 0:
            new_maxDefeat = 1
            if int(result[14]) != 0:
                new_maxDefeat = int(result[14]) + new_maxDefeat
    else:
        new_maxVictory = int(result[13])
        new_maxDefeat = int(result[14])
        
    new_score = calculate_score(new_victory, new_defeat, new_egality, new_fight_exit, new_gameExit)
        
    sql = "UPDATE tabel_user SET victory = ?, defeat = ?, egality = ?, ratio = ?, combats = ?, noResult = ?, fight_exit = ?, abandon = ?, maxVictory = ?, maxDefeat = ?, score = ?, connexionError = ? , gameExit = ? WHERE id = ?"
    val = (encrypt_value(new_victory), encrypt_value(new_defeat), encrypt_value(new_egality), encrypt_value(new_ration), encrypt_value(new_combats), encrypt_value(new_noResult), encrypt_value(new_fight_exit), encrypt_value(new_abandon), encrypt_value(new_maxVictory), encrypt_value(new_maxDefeat), encrypt_value(new_score), encrypt_value(new_connexionError), encrypt_value(new_gameExit), 1)
    con = sqlite3.connect(database_user)
    cur = con.cursor()
    try:
        cur.execute(sql, val)
        delta = (victory, defeat, egality, combats, noResult, fight_exit, abandon, connexionError, gameExit)
        from application.character_stats import record_selected_delta
        network = {} if namespace is None else {'namespace': namespace}
        selected_character = record_selected_delta(con, 'Arena', delta, **network)
        try:
            from application.leaderboard_events import record_delta
            record_delta(con, 'Arena', delta, database_setting, **network)
        except Exception:
            # With character-specific scores, the outbox and both counters
            # must never diverge. Preserve the legacy behaviour otherwise.
            if selected_character:
                raise
            app.logger.exception('Unable to queue leaderboard event')
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    
_UNRESOLVED_CAPTURE_OWNER = object()


def capture_owner_for_scope(scope=None):
    from application.character_data_scope import view_character
    return view_character(scope, database_user)


def _load_captures(selected_mode, include_images, scope=None, *, owner=_UNRESOLVED_CAPTURE_OWNER):
    """Filter encrypted modes before decrypting the potentially large images."""
    from application.capture_ownership import clause
    if owner is _UNRESOLVED_CAPTURE_OWNER:
        owner = capture_owner_for_scope(scope)
    columns = 'c.*' if include_images else 'c.id, c.name, c.victory, c.defeat, c.egality, c.time, c.date, c.mode'
    filter_mode = selected_mode in ('Arena', 'Invasion', 'Defense')
    captures = []
    with closing(sqlite3.connect(database_capture, timeout=10)) as con:
        predicate, args = clause(con, 'c', owner)
        for row in con.execute('SELECT ' + columns + ' FROM tabel_captures c WHERE ' + predicate + ' ORDER BY c.id', args):
            if filter_mode and decrypt_rows([(0, row[7])])[0][1] != selected_mode:
                continue
            captures.append(decrypt_rows([row])[0])
    return captures


@app.route("/allCapturesChart", endpoint="allCapturesChart", methods={"GET"})
def all_captures_chart():
    owner = capture_owner_for_scope()
    character_required = request.args.get('character_required') == '1'
    if character_required and owner is None:
        return jsonify({"request": "error", "error": "selection_required"}), 409
    captures = _load_captures(request.args.get('mode'), False, owner=owner)
    if character_required and capture_owner_for_scope() != owner:
        return jsonify({"request": "error", "error": "selection_changed"}), 409
    return jsonify({"request": "success", "captures": captures,
                    "capture_owner": owner})


@app.route("/allCaptures", endpoint="allCaptures", methods={"GET"})
def all_captures():
    owner = capture_owner_for_scope(request.args.get('scope'))
    captures = _load_captures(request.args.get('mode'), True, owner=owner)
    return jsonify({"request": "success", "captures": captures,
                    "steam_names": capture_steam_names((row[0] for row in captures), owner=owner), "capture_owner": owner})


def capture_steam_names(capture_ids, *, owner=_UNRESOLVED_CAPTURE_OWNER):
    """Return recorded Steam names for these captures, without merging identities."""
    ids = list(dict.fromkeys(int(ident) for ident in capture_ids))
    if not ids:
        return {}
    result = {}
    with closing(sqlite3.connect(database_capture, timeout=10)) as con:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='capture_steam_names'").fetchone():
            return result
        if owner is not _UNRESOLVED_CAPTURE_OWNER:
            from application.capture_ownership import clause
            predicate, owner_args = clause(con, 'c', owner)
        else:
            predicate, owner_args = '1=1', ()
        # Stay below SQLite's parameter limit even for a large unfiltered list.
        for offset in range(0, len(ids), 500):
            batch = ids[offset:offset + 500]
            placeholders = ','.join('?' for _ in batch)
            rows = con.execute('SELECT s.id,s.steam_name FROM capture_steam_names s JOIN tabel_captures c ON c.id=s.id WHERE s.id IN (' + placeholders + ') AND ' + predicate,
                               (*batch, *owner_args)).fetchall()
            for ident, name in rows:
                result[ident] = decrypt_value(name).decode('utf-8')
    return result

def get_capture_page(space, captur_send, scope=None, *, owner=_UNRESOLVED_CAPTURE_OWNER):
    from application.capture_ownership import clause
    if owner is _UNRESOLVED_CAPTURE_OWNER:
        owner = capture_owner_for_scope(scope)
    with closing(sqlite3.connect(database_capture, timeout=10)) as con:
        predicate, args = clause(con, 'c', owner)
        count = con.execute('SELECT COUNT(*) FROM tabel_captures c WHERE ' + predicate, args).fetchone()
        space_ligne = space
        actual_offset = count[0] - (space * captur_send)
        if actual_offset < 0:
            actual_offset = 0
            space_ligne = max(0, count[0] - (space * (captur_send - 1)))
        result = con.execute('SELECT c.* FROM tabel_captures c WHERE ' + predicate + ' ORDER BY c.id LIMIT ? OFFSET ?',
                             (*args, space_ligne, actual_offset)).fetchall()
    return [decrypt_rows(result), space, count]


def get_capture_before(space, before, scope=None, *, owner=_UNRESOLVED_CAPTURE_OWNER):
    """Read an ID-bounded page without offsets shifting after new captures."""
    from application.capture_ownership import clause
    if owner is _UNRESOLVED_CAPTURE_OWNER:
        owner = capture_owner_for_scope(scope)
    with closing(sqlite3.connect(database_capture, timeout=10)) as con:
        predicate, args = clause(con, 'c', owner)
        count = con.execute('SELECT COUNT(*) FROM tabel_captures c WHERE ' + predicate, args).fetchone()
        rows = con.execute('SELECT c.* FROM tabel_captures c WHERE ' + predicate +
                           ' AND c.id < ? ORDER BY c.id DESC LIMIT ?', (*args, before, space)).fetchall()
    rows.reverse()
    return [decrypt_rows(rows), space, count]

 
def add_capture(name, victory, defeat, egality, time, date, mode, base64, steam_name=''):
    
    sql = "INSERT INTO tabel_captures (name, victory, defeat, egality, time, date, mode, base64) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
    val = (encrypt_value(name), encrypt_value(victory), encrypt_value(defeat), encrypt_value(egality), encrypt_value(time), encrypt_value(date), encrypt_value(mode), encrypt_value(base64))
    with closing(sqlite3.connect(database_capture, timeout=10)) as con:
        # Hold the selection snapshot through capture insertion so a result
        # cannot be attributed to a different character during a switch.
        con.execute('ATTACH DATABASE ? AS capture_profile', (database_user,))
        with con:
            con.execute('BEGIN IMMEDIATE')
            from application.character_data_scope import current_character_on_connection
            from application.capture_ownership import ensure_schema, migrate_legacy_on_connection
            owner = current_character_on_connection(con, 'capture_profile')
            ensure_schema(con)
            migrate_legacy_on_connection(con, 'capture_profile')
            cursor = con.execute(sql, val)
            if owner is not None:
                con.execute('INSERT INTO capture_character_owner(capture_id,character_id) VALUES(?,?)',
                            (cursor.lastrowid, owner))
            if steam_name:
                con.execute('INSERT INTO capture_steam_names(id,steam_name) VALUES (?,?)',
                            (cursor.lastrowid, encrypt_value(steam_name)))
            con.execute('INSERT OR IGNORE INTO tracker_first_game_event(id) VALUES(1)')
            if _is_qualifying_result(victory, defeat, mode):
                con.execute('INSERT OR IGNORE INTO tracker_onboarding(id, first_capture) VALUES(1, 1)')
    
    from application.capture_ownership import CaptureId
    return CaptureId(cursor.lastrowid, owner)


@app.route('/onboarding-status', methods={'GET'})
def onboarding_status():
    with closing(sqlite3.connect(database_capture, timeout=10)) as con:
        complete = con.execute('SELECT 1 FROM tracker_onboarding WHERE id=1').fetchone() is not None
        first_event = con.execute('SELECT 1 FROM tracker_first_game_event WHERE id=1').fetchone() is not None
    try:
        from application.onboarding_character import completed_combat
        character_id, character_complete = completed_combat(database_user)
        if character_id is not None:
            complete = character_complete
    except (OSError, sqlite3.Error, ValueError):
        # A broken or partially staged profile must not inherit another
        # character's global result, or be mistaken for a new character.
        complete = None
    return jsonify(first_capture=complete, first_event=first_event)



@app.route("/addUser", endpoint="addUser", methods={"POST"})
def update_user_name():
    # A save-selected character has an identity owned by its own profile.
    # This legacy endpoint cannot verify which character the caller edited.
    try:
        from application.character_profiles import selected
        if selected(database_user) is not None:
            return jsonify(request='error', reason='character_profile_capture_required'), 409
    except (OSError, sqlite3.Error, ValueError):
        return jsonify(request='error', reason='character_profile_unavailable'), 409
    pseudo_select = request.form.get("pseudo")
    if len(pseudo_select) >= 3 and len(pseudo_select) <= 21 and bool(re.match('^[a-zA-Z0-9]+$', pseudo_select)):
        

            sql = "UPDATE tabel_user SET name = ? WHERE id = ?"
            val = (encrypt_value(pseudo_select), 1)
            con = sqlite3.connect(database_user)
            cur = con.cursor()
            cur.execute(sql, val)
            con.commit()

            return jsonify({"request": "success", "pseudo": pseudo_select})
    else:  
        return jsonify({"request": "error"})
      
   
  

def update_user_image(img_b64):
    
            sql = "UPDATE tabel_user SET base64 = ? WHERE id = ?"
            val = (encrypt_value(img_b64), 1)
            con = sqlite3.connect(database_user)
            cur = con.cursor()
            cur.execute(sql, val)
            con.commit()
            
            sql = "UPDATE table_multi SET base64 = ? WHERE macId = ?"
            val = (img_b64, 1)
            con = sqlite3.connect(database_multi)
            cur = con.cursor()
            cur.execute(sql, val)
            con.commit()

            
def update_user_level(img_b64):
    
            sql = "UPDATE tabel_user SET userLevel = ? WHERE id = ?"
            val = (encrypt_value(img_b64), 1)
            con = sqlite3.connect(database_user)
            cur = con.cursor()
            cur.execute(sql, val)
            con.commit()
            
            sql = "UPDATE table_multi SET userLevel = ? WHERE macId = ?"
            val = (img_b64, 1)
            con = sqlite3.connect(database_multi)
            cur = con.cursor()
            cur.execute(sql, val)
            con.commit()



def get_ratio():
    con = sqlite3.connect(database_user)
    cur = con.cursor()
    cur.execute("SELECT * FROM tabel_user")
    result = cur.fetchall()
        
    return decrypt_value(result[0][7])


def get_zoom_level():
 
    hdc = ctypes.windll.user32.GetDC(0)
    log_pixels_x = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)
    ctypes.windll.user32.ReleaseDC(0, hdc)
    value = log_pixels_x + 5
    if value > 99 and value < 105:
       value = 100 
    if value > 119 and value < 130:
       value = 125 
    if value > 140 and value < 159:
       value = 150 
    if value > 160 and value < 179:
       value = 175 
    if value > 190 and value < 210:
       value = 200 
    if value > 240 and value < 260:
       value = 250 
    if value > 290 and value < 310:
       value = 300 
    return value




def initialize_display_settings():

    settings = load_settings()[0]
  
    
    user32 = ctypes.windll.user32
    width = user32.GetSystemMetrics(0)
    height = user32.GetSystemMetrics(1)
    update_settings(height, width, get_zoom_level(), settings[4], settings[5], settings[6])
    settings = load_settings()[0]
    
        
    return settings


