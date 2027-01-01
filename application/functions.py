from flask import Flask, session, jsonify, request, Response, abort
from datetime import date, datetime
from contextlib import closing
from collections import deque
from screeninfo import get_monitors
from PIL import Image
from pytesseract import pytesseract
from base64 import b64encode
import cv2
import numpy as np
import time
import uuid
import os
import math
import time
import pygetwindow
import pyautogui
import ctypes
import base64
import unicodedata
import re
import html
import threading
import traceback
import sqlite3
from cryptography.fernet import InvalidToken
from io import BytesIO


from __main__ import app


from application.init import load_user, load_settings, initialize_display_settings, update_settings, verify_identity, get_selected_language, update_language, apply_score as add_arena_score, add_capture, get_capture_page, get_capture_before, capture_owner_for_scope, capture_steam_names, get_ratio, update_user_image, update_user_level
from application.mode_stats import mode_user, add_mode_score, correct_invasion_no_result
from application.player_sightings import (SightingTracker, record_sighting, parse_sightings,
                                          clear_recorded_sighting_identity, recorded_sighting_identity)
from application.overlay_peer_roles import RoleTracker, annotate_arena_duelist
from application.steam_lobby_owner import annotate_lobby_owner, retain_session_host, retain_finished_invasion_host, pending_invasion_owner
from application.detection_history import record_detection, update_detection, message_text, read_steam_history
from application.locale_catalog import (tracker_notifications as game_notification_messages, classify, recognize,
                                        messages as game_messages, exact_hunter_notification,
                                        hunter_notification_templates, inventory_limit_notifications)
from application import game_language, game_ocr, capture_speed, notification_region, peer_tracking, steam_history, steam_overlay, profile_legend, ocr_runner
from application import pvp_terminal_events, pvp_departure_events
from application import overlay_settings
from application import capture_backend
from application import store_update
from application import tracker_overlay_event, steam_encounter_counts, peer_rankings, steam_name_hints
from application.defense_peer_absence import DefensePeerAbsence
from application.defense_death_ocr import DefenseDeathObserver, game_frame_for_death, WAITING_DEFENSE
from application.session_summary import SessionSummary
from application.browser_language import browser_language
from application.ui_localization import packs as ui_packs, localize_counter, localize_overlay_time, localize_overlay_event, localize_return_notice, display_game_text
from application.runtime_paths import image_dir, RESOURCE_DIR, tesseract_path, data_dir, STORE_BUILD
from application import usage_metrics
from application import auto_tracking
from application import capture_display, profile_capture, notification_sample
from application import retention
from application import tracker_notifications
from application import sound_notifications
from application import character_view
from application.character_stats import ArenaMatchAlreadyActive
from application import steam_log_auto
from application.invasion_search import SearchVisibility
from application.invasion_host_window import InvasionHostWindow
from application.secur import encrypt_value, decrypt_value, decrypt_rows
#  _   __   _   _   _____  
# | | |  \ | | | | |_   _| 
# | | |   \| | | |   | |   
# | | | |\   | | |   | |   
# | | | | \  | | |   | |   
# |_| |_|  \_| |_|   |_|   

user = load_user()[0]
settings = load_settings()[0]


# Keep the database unset until the first browser request supplies its language.
language_default = not str(user[5]).strip()
langue_select = 'eng' if language_default else get_selected_language()
first_language_lock = threading.Lock()
game_locale = game_language.initialize(langue_select, first_run=language_default)
_legacy_preview = os.path.join(image_dir(), 'template_notif.jpg')
try:
    with Image.open(_legacy_preview) as _legacy_image:
        _legacy_height = _legacy_image.height
except (OSError, ValueError):
    _legacy_height = None
notification_bounds = notification_region.load((settings[4], settings[5]), _legacy_height)
notification_manual_mode = notification_region.manual_mode()
notification_locked_bounds = notification_region.load_locked_bounds()
notification_lock_context = notification_region.load_lock_context()
current_game_geometry = None
game_detected = True
game_running = None  # Unknown until the monitor checks the game window.
steam_overlay_open = False
capture_available = False  # True only after the monitor confirms capture is permitted.
capture_session = None
death_observer_diagnostic = None
mode_select = "Arena"
mode_detected = False
invasion_phase = None
invasion_roles_prepared = False
invasion_search_extent = None
invasion_search_history_id = None
invasion_search_visibility = SearchVisibility()
invasion_host_window = InvasionHostWindow()
invasion_return_pending = None
invasion_return_message = None
invasion_return_stage = None
recent_invasion_no_result = None
opponent_name = ''
monitor_lock = threading.Lock()
# A consent dialog can request an idle stop. Only the monitor, between two
# frames, knows that a result is no longer being written.
_consent_stop_lock = threading.Lock()
_consent_stop_request = None
# Installed by the executable after the local character service is created.
# Imports used by isolated tests do not start a snapshot or a background worker.
character_service = None
run_monitor = False
monitor_ready = False
monitor_error = False
monitor_error_detail = ''
sighting_tracker = SightingTracker()
overlay_invasion_tracker = SightingTracker()
overlay_peer_roles = RoleTracker()
pvp_departure_buffer = pvp_departure_events.DepartureBuffer()
defense_peer_absence = DefensePeerAbsence()
recent_defense_victories = {}
recent_defense_reentries = {}
ally_summoning_last_seen = None
ally_summon_failure_last_seen = None
invasion_failure_last_seen = None
invasion_connection_last_seen = None
hunter_assistance_last_seen = None
hunter_assistance_last_kind = None
inventory_warning_seen = {}
sightings_revision = 0
_sightings_revision_lock = threading.Lock()


def _bump_sightings_revision():
    global sightings_revision
    with _sightings_revision_lock:
        sightings_revision += 1


def lobby_host_session_started_at():
    """Use a recognized invasion search/loading boundary when available."""
    if mode_select == 'Invasion' and invasion_phase == 'fight':
        return invasion_host_window.floor(time_start)
    return time_start


def pending_invasion_host_started_at():
    """Presentation boundary while a recognized invasion is being prepared."""
    if (run_monitor and monitor_ready and not monitor_error and not fight and
            mode_detected and mode_select == 'Invasion'):
        return invasion_host_window.pending_floor(invasion_phase, time.time())
    return None


def _observe_steam_peers(status, peers, owner_observation=None):
    global sightings_revision
    role_snapshot_token = None
    defense_session = (time_start if run_monitor and monitor_ready and not monitor_error and fight
                       and mode_detected and mode_select == 'Defense' else None)
    defense_peer_absence.observe(defense_session, status, peers)
    try:
        # Capture the previous peer snapshot before either subsystem removes
        # its bindings. A Steam disappearance is only a neutral departure.
        pvp_departure_buffer.observe_before_update(
            steam_history, overlay_peer_roles, mode_select if mode_detected else 'Unknown',
            status, peers, enabled=bool(run_monitor and monitor_ready and not monitor_error),
            allow_stage=bool(mode_select == 'Defense' or fight))
    except Exception:
        app.logger.exception('Unable to stage optional Steam departure')
    try:
        if owner_observation is None:
            role_snapshot_token = overlay_peer_roles.update_peers(status if run_monitor else 'stopped', peers)
        else:
            role_snapshot_token = overlay_peer_roles.update_peers(
                status if run_monitor else 'stopped', peers, owner_observation=owner_observation)
        if (run_monitor and monitor_ready and not monitor_error and fight and
                mode_detected and mode_select == 'Invasion'):
            overlay_peer_roles.observe_host(opponent_name)
    except Exception:
        app.logger.exception('Unable to update overlay peer roles')
    mode = mode_select if mode_detected and run_monitor else 'Unknown'
    if owner_observation is None:
        # Preserve compatibility with callers that only publish peer data.
        changed = steam_history.observe(status, peers, mode)
    else:
        # A result sets fight=False before capture and history writes finish.
        # Keep the active session's floor during this short window, but never
        # reuse it after tracking has stopped.
        host_since = (lobby_host_session_started_at()
                      if run_monitor and monitor_ready and not monitor_error
                      and mode in ('Arena', 'Invasion', 'Defense') else None)
        changed = steam_history.observe(status, peers, mode,
                                        owner_observation=owner_observation,
                                        host_since=host_since)
    # History validates ownership against this exact Steam snapshot. Do not
    # hold its lock while updating role evidence, and never infer from an old
    # owner between snapshots.
    try:
        steam_host = (steam_history.active_session_host_id('Invasion')
                      if run_monitor and monitor_ready and not monitor_error and fight
                      and mode == 'Invasion' else '')
        overlay_peer_roles.set_invasion_steam_host(steam_host, role_snapshot_token)
        if steam_host and opponent_name:
            # The lobby owner can resolve an initially multi-player snapshot
            # only after history has validated this very Steam observation.
            overlay_peer_roles.observe_host(opponent_name)
    except Exception:
        app.logger.exception('Unable to validate invasion host for peer roles')
    try:
        # Capture only current OCR bindings while role and history snapshots
        # agree. Stored potential names never enter the role tracker.
        if run_monitor and monitor_ready and not monitor_error and status == 'active':
            from application import steam_game_names
            names = overlay_peer_roles.with_live_game_names(steam_history.live_game_name_candidates)
            steam_game_names.submit_candidates(names, _bump_sightings_revision)
    except Exception:
        app.logger.exception('Unable to retain optional OCR participant names')
    try:
        for match in overlay_peer_roles.take_death_correlations():
            if steam_history.resolve_pvp_death_correlation(match):
                _bump_sightings_revision()
    except Exception:
        app.logger.exception('Unable to resolve optional Steam death correlation')
    _capture_live_defense_roles()
    try:
        steam_history.persist_avatars(status, peers, peer_tracking.avatar_png, _bump_sightings_revision)
    except Exception:
        app.logger.exception('Unable to save a Steam avatar')
    if changed:
        _bump_sightings_revision()


peer_tracking.set_observer(_observe_steam_peers)
cout_total = 0
count = 0
count_limit = 20
cout_max_limit = 10000
fighter_find = False
fight = False
wait_fighter = False
cant_fight = False
fighters_exit = False
fighter_exit = False
victory = user[2]
defeat = user[3]
egality = user[4]
error = False
want_annul = False
connexion_error = False
mod_launch = 0
stape = 0
captur_send = 1
monitor_user_img = False
monitor_user_lvl = False
time_start = time.time()
time_end = time.time()
time_result = time_end - time_start

tampo_text = ""
capture = ""
capture_revision = 0
preview_notification_box = None
preview_notification_version = 0
notification_event_sample = None
notification_sample_revision = 0
preview_condition = threading.Condition()
try:
    _saved_notification_sample = notification_sample.load()
    if _saved_notification_sample and (_saved_notification_sample.get('lines') or 0) >= 2:
        notification_sample_revision = 1
        notification_event_sample = dict(_saved_notification_sample, identity=None, id=notification_sample_revision)
except Exception:
    app.logger.exception('Unable to load notification example')
preview_wait_slots = threading.BoundedSemaphore(2)
# /capture only returns the latest result. Older images are paged from
# storage and must not accumulate in memory throughout a long session.
captures = deque(maxlen=1)
captures_stats = deque(maxlen=1)
array_stats = {
    "run":False,
    "text":"",
    "mode":{},
    "victory":victory,
    "defeat":defeat,
    "egality":egality
}

# Each interface can read the same bounded session stream independently.
tracking_event_lock = threading.Lock()
tracking_events = deque(maxlen=512)
tracking_event_sequence = 0


def _latest_saved_capture():
    from application.init import database_capture, database_user
    from application.capture_ownership import clause
    from application.character_data_scope import view_character
    try:
        owner = view_character(None, database_user)
        with closing(sqlite3.connect(database_capture)) as con:
            predicate, args = clause(con, 'c', owner)
            row = con.execute('SELECT c.id,c.name,c.victory,c.defeat,c.egality,c.mode FROM tabel_captures c WHERE ' + predicate + ' ORDER BY c.id DESC LIMIT 1', args).fetchone()
        if not row:
            return None
        capture_id, name, victory, defeat, draw, mode = decrypt_rows([row])[0]
        result = 'victory' if str(victory) in ('1', 'True') else 'defeat' if str(defeat) in ('1', 'True') else 'draw' if str(draw) in ('1', 'True') else None
        if not result:
            return None
        opponent = name.strip() if isinstance(name, str) else ''
        source = 'game' if opponent else ''
        if not opponent:
            try:
                opponent = capture_steam_names([capture_id], owner=owner).get(capture_id, '').strip()
                source = 'steam' if opponent else ''
            except (sqlite3.Error, InvalidToken, ValueError, TypeError, RuntimeError):
                app.logger.exception('Unable to read latest combat Steam name')
        return {'mode':mode if mode in ('Arena', 'Invasion', 'Defense') else 'Arena',
                'opponent':opponent, 'opponent_source':source, 'result':result}
    except (sqlite3.Error, ValueError, TypeError):
        app.logger.exception('Unable to read latest combat')
        return None

session_summary = SessionSummary(_latest_saved_capture())
_unknown_session_character = object()
try:
    from application.character_data_scope import current_character
    from application.init import database_user as _session_database_user
    _session_character = current_character(_session_database_user)
except (OSError, sqlite3.Error, ValueError):
    _session_character = _unknown_session_character


def refresh_session_character(expected=None, *, monitor_locked=False):
    """Switch session display only after a confirmed, idle character change."""
    global session_summary, _session_character, tampo_text
    acquired = False
    if not monitor_locked:
        acquired = monitor_lock.acquire(blocking=False)
        if not acquired:
            return False
    try:
        if run_monitor or fight:
            return False
        from application.character_data_scope import current_character
        from application.init import database_user
        owner = current_character(database_user)
        if expected is not None and owner != expected:
            return False
        if owner == _session_character:
            return False
        new_summary = SessionSummary(_latest_saved_capture())
        # Expose an unknown scope during the swap, so an in-flight request
        # cannot pair the next profile with the previous session (or reverse).
        _session_character = _unknown_session_character
        session_summary = new_summary
        # A delayed browser poll must not receive a previous character's
        # in-memory capture or event after the selection has changed.
        captures.clear()
        captures_stats.clear()
        with tracking_event_lock:
            tracking_events.clear()
            array_stats['text'] = ''
            tampo_text = ''
        _session_character = owner
        steam_encounter_counts.invalidate()
        return True
    finally:
        if acquired:
            monitor_lock.release()


def _session_snapshot_for_character(owner):
    """Never return another selected character's in-memory session."""
    summary = session_summary
    if _session_character != owner:
        return {'combats':0, 'victories':0, 'defeats':0, 'streak':0, 'last':None}
    value = summary.snapshot()
    if _session_character != owner or summary is not session_summary:
        return {'combats':0, 'victories':0, 'defeats':0, 'streak':0, 'last':None}
    return value

def apply_score(*args):
    result = add_arena_score(*args) if mode_select == 'Arena' else add_mode_score(mode_select, *args)
    if args[3]:
        session_summary.combat_started(mode_select, opponent_name if mode_select != 'Arena' else '')
    elif args[0] or args[1] or args[2] or args[4] or args[5] or args[7] or args[8]:
        outcome = ('victory' if args[0] else 'defeat' if args[1] else 'draw' if args[2]
                   else 'connection_error' if args[7] else 'no_result')
        steam_name = steam_history.arena_opponent_name() if mode_select == 'Arena' else ''
        session_summary.combat_finished(outcome, steam_name)
    return result
correspondly_en = ["The combatant has left combat <br> Leaving combat ",
                   "All combatants have left combat <br> Leaving combat ",
                   "Echec du matchmaking <br> Failed to join session",
                   "A connection error occurred <br> Leaving combat ",
                   "Please wait until all combatants are assembled.",
                   "Matchmaking canceled",
                   "Matchmaking failed",
                   "Cancel matchmaking ? ",
                   "All combatants have assembled",
                   "Commencing combat",
                   "Combat ends in your victory ! ",
                   "Error of stape",
                   "Combat ends in your loss ",
                   "Leaving combat <br> Sorry we couldn't capture the end of the fight ",
                   "2 combatants",
                   "Prohibited",
                   "All players",
                   "No preference",
                   "Royal Colosseum",
                   "to Desktop",
                   "Le combat s\'achève par une égalité",
                   "Fin du combat <br> Le jeu c'est fermé pendant le combat",
                   "Quitter la partie"
                   ]

correspondly_fr = ["Le combattant a quitté le combat <br> Fin du combat ",
                   "Tous les combattants ont quitté le combat <br> Fin du combat ",
                   "Echec du matchmaking <br> Impossible de rejoindre la session",
                   "Une erreur de connexion est survenue <br> Fin du combat ",
                   "Veuillez attendre que tous les combattants soient rassemblés.",
                   "Le matchmaking a été annulé",
                   "Matchmaking annulé",
                   "Vous voulez annuler le duel ? ",
                   "Tous les combattants sont rassemblés",
                   "Début du combat",
                   "Vous remportez la victoire ! ",
                   "Erreur de suivi du combat",
                   "Vous avez perdu ",
                   "Fin du combat <br> Désolé, nous n'avons pas pu capturer la fin du combat ",
                   "2 combattants",
                   "Interdit",
                   "Tous les joueurs",
                   "Aucune préférence",
                   "Colisée royal",
                   "sur le bureau",
                   "Le combat s\'achève par une égalité",
                   "Fin du combat <br> Le jeu s'est fermé pendant le combat",
                   "Quitter la partie"
                   ]

detect_mod_fr = ['Duel', '2 combattants', 'Interdit', 'Tous les joueurs', 'Aucune pr', 'royal']
detect_mod_en = ['Duel', '2 combatants', 'Prohibited', 'AII players', 'No preference', 'Royal Colosseum']









# A French arena start must contain the combat text: the generic word
# "COMMENCER" can also be read outside a combat notification.
detect_text_fr = ['but du combat', 'la victoire', 'Vous remportez', 'Tous les combattants sont', 'Annuler le matchmaking', 'Matchmaking annul','Le matchmaking a', 'Veuillez attendre que tous les combattants soient','Une erreur de connexion est survenue', 'Vous avez perdu', 'chec du matchmaking', 'Tous les combattants ont quitt', 'a quitt', 'but du combat', 'avez perdu','Le combat s\'achève par une égalité','Fin du combat']
detect_text_en = ['Commencing combat', 'Combat ends in your victory', 'in your victory', 'All combatants have assembled', 'Cancel matchmaking', 'Matchmaking failed', 'Matchmaking canceled', 'Please wait until all combatants are assembled','A connection error occurred', 'Combat ends in your loss', 'Failed to join', 'All combatants have left combat', 'has left combat','cing combat', 'in your loss', 'Le combat s\'achève par une égalité','Fin du combat']

detect_mod_active = ['']
detect_text_active = ['']
correspondly_active = ['']
if langue_select == "eng":
        detect_mod_active = detect_mod_en
        detect_text_active = detect_text_en
        correspondly_active = ui_packs()['eng']['backend']
        langue_select = "eng"
if langue_select == "fra":
        detect_mod_active = detect_mod_fr
        detect_text_active = detect_text_fr
        correspondly_active = correspondly_fr
        langue_select = "fra"
if langue_select not in ('fra', 'eng') and langue_select in ui_packs():
        correspondly_active = ui_packs()[langue_select]['backend']

# Arena matching follows the language of the game, not the UI language.
# Other languages are adapted to the internal French event vocabulary.
if game_locale == 'engus':
    detect_mod_active, detect_text_active = detect_mod_en, detect_text_en
else:
    detect_mod_active, detect_text_active = detect_mod_fr, detect_text_fr
     

base_dir = str(image_dir())
path_finish_fight = os.path.join(base_dir, 'finish_.jpg')   
path_start_fight = os.path.join(base_dir, 'start_.jpg')          
        
def _apply_interface_language(language):
    global langue_select, correspondly_active, language_default
    langue_select = language
    correspondly_active = correspondly_fr if language == 'fra' else ui_packs()[language]['backend']
    update_language(language)
    language_default = False


def _set_game_language(locale):
    global game_locale, detect_mod_active, detect_text_active, mode_detected, invasion_phase
    if locale not in game_language.LANGUAGES:
        return 'invalid_language', 400
    if fight:
        return 'combat_active', 409
    model = game_language.LANGUAGES[locale][1]
    if not os.path.isfile(os.path.join(RESOURCE_DIR, 'locales', 'tessdata', model + '.traineddata')):
        return 'model_missing', 503
    game_language.save(locale)
    if locale != game_locale:
        invasion_host_window.reset()
        mode_detected = False
        invasion_phase = None
        sighting_tracker.pending.clear()
        overlay_invasion_tracker.pending.clear()
        overlay_peer_roles.clear()
    game_locale = locale
    if locale == 'engus':
        detect_mod_active, detect_text_active = detect_mod_en, detect_text_en
    else:
        detect_mod_active, detect_text_active = detect_mod_fr, detect_text_fr
    return None


def _game_correspondence():
    code = next((key for key, locale in game_language.UI_TO_GAME.items() if locale == game_locale), 'eng')
    return correspondly_fr if code == 'fra' else ui_packs()[code]['backend']


@app.route('/languages', methods={'POST'})
def languages():
    # Compatibility with older cached clients: this endpoint selects the game language.
    locale = game_language.UI_TO_GAME.get(request.form.get('language', ''))
    error = _set_game_language(locale)
    if error:
        return jsonify(request='error', reason=error[0]), error[1]
    return jsonify(request='success', language=langue_select, game_language=game_locale)


INTERFACE_LANGUAGES = {
    'fra':'Français', 'eng':'English', 'deu':'Deutsch', 'ita':'Italiano',
    'spaes':'Español (España)', 'spaar':'Español (Latinoamérica)', 'por':'Português (Brasil)',
    'pol':'Polski', 'rus':'Русский', 'jap':'日本語', 'kor':'한국어', 'chi':'简体中文',
    'zht':'繁體中文', 'tha':'ไทย', 'ara':'العربية', 'nld':'Nederlands', 'tur':'Türkçe',
    'ukr':'Українська', 'ces':'Čeština', 'ron':'Română', 'hun':'Magyar', 'ell':'Ελληνικά',
    'swe':'Svenska', 'dan':'Dansk', 'nor':'Norsk bokmål', 'fin':'Suomi',
    'ind':'Bahasa Indonesia', 'vie':'Tiếng Việt', 'hin':'हिन्दी', 'ptpt':'Português (Portugal)',
}


@app.route('/interface-language', methods={'GET', 'POST'})
def interface_language_setting():
    if request.method == 'POST':
        language = request.form.get('language', '')
        if language not in INTERFACE_LANGUAGES or (language != 'fra' and language not in ui_packs()):
            return jsonify(request='error', reason='invalid_language'), 400
        with first_language_lock:
            _apply_interface_language(language)
    return jsonify(request='success', language=langue_select,
                   languages=[{'id': key, 'name': name} for key, name in INTERFACE_LANGUAGES.items()
                              if key == 'fra' or key in ui_packs()])


@app.before_request
def configure_first_browser_language():
    if request.method != 'GET' or request.path not in ('/', '/init') or not language_default:
        return None
    with first_language_lock:
        if language_default:
            _apply_interface_language(browser_language(request.accept_languages))
    return None


@app.route('/steam-peers', methods={'GET', 'POST'})
def steam_peers():
    if request.method == 'POST':
        value = request.form.get('enabled')
        if value not in ('true', 'false'):
            return jsonify({'request':'error', 'reason':'invalid_setting'}), 400
        peer_tracking.set_enabled(value == 'true')
    result = peer_tracking.snapshot()
    # Copy the local peer snapshot before adding presentation data: the Steam
    # monitor owns the original dictionaries and must not receive UI fields.
    peers = result.get('peers')
    if isinstance(peers, list):
        peers = [dict(peer) for peer in peers if isinstance(peer, dict)]
    else:
        peers = []
    for peer in peers:
        for key in ('role', 'game_name', 'possible_game_name', 'rank', 'wins', 'losses', 'draws', 'combats', 'ratio', 'history_unverified', 'encounters', 'tracker_member'):
            peer.pop(key, None)
    active = result.get('enabled') is True and result.get('status') == 'active'
    detected_mode = (mode_select if run_monitor and monitor_ready and not monitor_error and mode_detected
                     and mode_select in ('Arena', 'Invasion', 'Defense') else '')
    if active and run_monitor and monitor_ready and not monitor_error:
        try:
            peers = overlay_peer_roles.annotate(peers)
            participant_id = (steam_history.active_arena_participant_id()
                              if detected_mode == 'Arena' and fight and len(peers) == 1 else
                              overlay_peer_roles.display_arena_duelist_id()
                              if detected_mode == 'Arena' and not fight else '')
            peers = annotate_arena_duelist(peers, mode=mode_select, mode_detected=mode_detected,
                running=run_monitor, ready=monitor_ready, error=monitor_error, fight=fight,
                participant_id=participant_id)
        except Exception:
            app.logger.exception('Unable to prepare Steam peer roles')
            for peer in peers:
                peer['role'] = None
                peer.pop('game_name', None)
    else:
        for peer in peers:
            peer['role'] = None
    live_host_peer = steam_history.active_session_host_id(detected_mode) if fight else ''
    validated_host_peer = (steam_history.active_session_host_id_for_snapshot(
        detected_mode, result.get('lobby_owner_revision'), result.get('lobby_owner_seen_at')) if fight else '')
    pending_host_since = pending_invasion_host_started_at()
    pending_host = pending_invasion_owner(result, pending_host_since,
                                         steam_history.previous_session_owner_revision())
    peers = annotate_lobby_owner(peers, mode=detected_mode, active=active and run_monitor
                                 and monitor_ready and not monitor_error, fight=fight or pending_host,
                                 owner_observed=result.get('lobby_owner_observed') is True,
                                 owner_seen_at=result.get('lobby_owner_seen_at'),
                                 session_started_at=(pending_host_since if pending_host else lobby_host_session_started_at()),
                                 validated_host_peer_id=validated_host_peer)
    if fight or not pending_host:
        peers = retain_session_host(peers, validated_host_peer if detected_mode == 'Invasion' else live_host_peer)
    if active and run_monitor and monitor_ready and not monitor_error and not fight and pending_host_since is None:
        peers = retain_finished_invasion_host(peers, overlay_peer_roles.display_finished_invasion_host_id(),
                                              mode=detected_mode, active=True, fight=False)
    if active and peers:
        if run_monitor and monitor_ready and not monitor_error:
            try:
                steam_name_hints.annotate(peers, owner=_session_character)
            except Exception:
                app.logger.exception('Unable to read possible game names')
        try:
            overlay_options = overlay_settings.options()
            counts = steam_encounter_counts.snapshot(
                [peer.get('id') for peer in peers],
                enabled=bool(overlay_options.get('show_player_stats')))
            for peer in peers:
                peer['encounters'] = counts.get(peer.get('id'))
        except Exception:
            app.logger.exception('Unable to read Steam encounter counts')
        try:
            matches = peer_rankings.tracker_members(
                [peer.get('id') for peer in peers],
                enabled=overlay_settings.options().get('show_tracker_user', True) is True)
            for peer in peers:
                if matches.get(peer.get('id')) is True:
                    peer['tracker_member'] = True
        except Exception:
            app.logger.exception('Unable to read confirmed tracker participants')
    if peer_tracking.hold_first_peer_cards(result, peers, enabled=bool(
            run_monitor and monitor_ready and not monitor_error and detected_mode != 'Defense')):
        peers = []
    result.pop('_first_peer_wait_until', None)
    result.pop('_first_peer_observed_at', None)
    result['peers'] = peers
    result['mode_id'] = detected_mode
    # Host identity comes only from the same unambiguous live association as
    # the overlay, never from whichever Steam peer happens to be listed first.
    if run_monitor and fight and mode_select == 'Invasion':
        host_ids = [peer.get('id') for peer in peers if peer.get('role') == 'host']
        result['world_host'] = {'name': (opponent_name or '').strip(),
                                'peer_id': host_ids[0] if len(host_ids) == 1 else None}
    else:
        result['world_host'] = None
    return jsonify(result)


@app.route('/steam-peer-avatar/<steam_id>', methods={'GET'})
def steam_peer_avatar(steam_id):
    # Only a currently observed peer is eligible; never proxy arbitrary URLs.
    if len(steam_id) != 17 or not steam_id.isascii() or not steam_id.isdigit() or not peer_tracking.enabled():
        abort(404)
    data = peer_tracking.avatar_png(steam_id)
    if not data:
        abort(404)
    response = Response(data, mimetype='image/png')
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.route('/steam-log-auto', methods={'GET', 'POST'})
def steam_log_auto_setting():
    if request.method == 'POST':
        value = request.form.get('enabled')
        if value not in ('true', 'false'):
            return jsonify({'request': 'error', 'reason': 'invalid_setting'}), 400
        steam_log_auto.set_enabled(value == 'true')
    return jsonify({'request': 'success', 'enabled': steam_log_auto.get_enabled()})


@app.route('/steam-log-auto/retry', methods={'POST'})
def steam_log_auto_retry():
    # The global local-session guard protects this action like the other
    # configuration routes. The worker coalesces and limits repeated clicks.
    return jsonify({'request': 'success', **steam_log_auto.request_retry(peer_tracking.enabled)})


@app.route('/overlay-settings', methods={'GET', 'POST'})
def overlay_setting():
    if request.method == 'POST':
        if request.is_json:
            body = request.get_json(silent=True)
            if not isinstance(body, dict) or set(body) != {'options'}:
                return jsonify({'request': 'error', 'reason': 'invalid_setting'}), 400
            try:
                overlay_settings.set_options(body['options'])
            except ValueError:
                return jsonify({'request': 'error', 'reason': 'invalid_setting'}), 400
        else:
            value = request.form.get('enabled')
            if value not in ('true', 'false'):
                return jsonify({'request': 'error', 'reason': 'invalid_setting'}), 400
            overlay_settings.set_enabled(value == 'true')
    from application import tracker_overlay
    return jsonify({'request': 'success', 'enabled': overlay_settings.enabled(),
                    'status': tracker_overlay.status(), 'options': overlay_settings.options()})


@app.route('/steam-profile', methods={'POST'})
def steam_profile_open():
    steam_id = request.form.get('steam_id', '')
    if peer_tracking.open_profile(steam_id):
        return jsonify({'request':'success'})
    # Only allow historical IDs that really belong to a recorded Steam profile.
    if len(steam_id) == 17 and steam_id.isascii() and steam_id.isdigit():
        if any(str(event['steam'].get('id', '')) == steam_id for event in read_steam_history()):
            if peer_tracking.open_profile(steam_id, allow_historical=True):
                return jsonify({'request':'success'})
    return jsonify({'request':'error'}), 409


@app.route('/steam-ping', methods={'POST'})
def steam_ping_activate():
    if not peer_tracking.activate_ping():
        return jsonify({'request':'error', 'reason':'game_closed_or_disabled'}), 409
    return jsonify({'request':'success'})


_notification_save_condition = threading.Condition()
_pending_notification_save = None
_notification_save_started = False
_notification_save_busy = False


def _notification_sample_writer():
    global _pending_notification_save, _notification_save_busy
    while True:
        with _notification_save_condition:
            _notification_save_condition.wait_for(lambda: _pending_notification_save is not None)
            example = _pending_notification_save
            _pending_notification_save = None
            _notification_save_busy = True
        try:
            notification_sample.save(*example)
        except Exception:
            app.logger.exception('Unable to save notification example')
        finally:
            with _notification_save_condition:
                _notification_save_busy = False
                _notification_save_condition.notify_all()


def _queue_notification_sample(image, language, bounds, lines):
    global _pending_notification_save, _notification_save_started
    with _notification_save_condition:
        _pending_notification_save = (image, language, bounds, lines)
        if not _notification_save_started:
            threading.Thread(target=_notification_sample_writer, name='notification-example-writer', daemon=True).start()
            _notification_save_started = True
        _notification_save_condition.notify()


def flush_notification_sample(timeout=2):
    """Allow the queued example to finish before normal application exit."""
    with _notification_save_condition:
        return _notification_save_condition.wait_for(
            lambda: _pending_notification_save is None and not _notification_save_busy, timeout=timeout)


def _remember_notification_event(image_b64, text, language, bounds=None, lines=0):
    """Keep a real game frame only when its OCR contains a known game event."""
    global notification_event_sample, notification_sample_revision
    if not image_b64 or not text or lines < 2:
        return False
    events = classify(text, language)
    if not events:
        return False
    identity = _notification_event_identity(language, bounds is not None, events)
    with preview_condition:
        if notification_event_sample and notification_event_sample['identity'] == identity:
            return False
        notification_sample_revision += 1
        notification_event_sample = {'image':image_b64, 'language':language,
                                     'identity':identity, 'id':notification_sample_revision, 'bounds':bounds, 'lines':lines}
    try:
        _queue_notification_sample(image_b64, language, bounds, lines)
    except Exception:
        # Failure to preserve an example must not interrupt a combat.
        app.logger.exception('Unable to queue notification example')
    return True


def _notification_event_identity(language, has_bounds, events):
    return (language, has_bounds, tuple(sorted({(item['event'], tuple(sorted(item['values'].items()))) for item in events})))


def _notification_localization_needed(events, language, manual, locked_bounds):
    if not events:
        return False
    # Unlocked automatic detection also uses localization to refine OCR, so it
    # must keep running even for a previously observed event.
    if not manual and locked_bounds is None:
        return True
    identity = _notification_event_identity(language, True, events)
    with preview_condition:
        return not notification_event_sample or notification_event_sample.get('identity') != identity


def _notification_preview():
    with preview_condition:
        return dict(notification_event_sample) if notification_event_sample else None


def _publish_preview_frame(image, box):
    """Publish an image and its OCR box together without delaying later frames."""
    global capture, capture_revision, preview_notification_box, preview_notification_version
    with preview_condition:
        if not run_monitor or not game_detected:
            return False
        capture = image
        capture_revision += 1
        if preview_notification_box is not None or box:
            preview_notification_version += 1
        preview_notification_box = {'frame':capture_revision, 'box':box} if box else None
        preview_condition.notify_all()
        return capture_revision


def _publish_preview_box(revision, box):
    """Attach recognition only to its image, already delivered before OCR."""
    global preview_notification_box, preview_notification_version
    with preview_condition:
        if not revision or revision != capture_revision or not run_monitor or not game_detected:
            return False
        notification = {'frame': revision, 'box': box} if box else None
        if notification != preview_notification_box:
            preview_notification_box = notification
            preview_notification_version += 1
            preview_condition.notify_all()
        return True


def _preview_box_pixels(frame, box):
    """Copy the detected pixels so a cached box is never reused after they move."""
    height, width = frame.shape[:2]
    left = max(0, min(width - 1, math.floor(box[0] * width)))
    top = max(0, min(height - 1, math.floor(box[1] * height)))
    right = max(left + 1, min(width, math.ceil(box[2] * width)))
    bottom = max(top + 1, min(height, math.ceil(box[3] * height)))
    return frame[top:bottom, left:right].copy()


def _usable_sample_bounds(sample):
    bounds = (sample or {}).get('bounds')
    return bool(bounds and notification_region.valid(*bounds) and bounds[1] - bounds[0] < .95)


@app.route('/notification-region', methods={'GET', 'POST'})
def notification_region_setting():
    global notification_bounds, notification_manual_mode, notification_locked_bounds, notification_lock_context
    if request.method == 'POST':
        manual = request.form.get('manual')
        lock = request.form.get('locked')
        if manual is not None:
            if manual not in ('true', 'false') or lock is not None:
                return jsonify(request='error', reason='invalid_mode'), 400
            notification_region.set_manual_mode(manual == 'true')
            notification_manual_mode = manual == 'true'
        elif lock is not None:
            if lock not in ('true', 'false'):
                return jsonify(request='error', reason='invalid_mode'), 400
            if notification_manual_mode:
                return jsonify(request='error', reason='manual_mode'), 409
            if lock == 'true':
                sample = _notification_preview()
                if not _usable_sample_bounds(sample):
                    return jsonify(request='error', reason='no_lockable_preview'), 409
                if request.form.get('preview_id') != str(sample['id']):
                    return jsonify(request='error', reason='preview_changed'), 409
                next_bounds = tuple(sample['bounds'])
            else:
                next_bounds = None
            notification_region.set_locked_bounds(next_bounds, current_game_geometry if next_bounds else None)
            notification_locked_bounds = next_bounds
            notification_lock_context = current_game_geometry if next_bounds else None
        else:
            if not notification_manual_mode:
                return jsonify(request='error', reason='automatic_mode'), 409
            try:
                top = float(request.form.get('top', ''))
                bottom = float(request.form.get('bottom', ''))
                if not notification_region.valid(top, bottom):
                    raise ValueError('invalid region')
            except (TypeError, ValueError):
                return jsonify({'request':'error', 'reason':'invalid_region'}), 400
            notification_region.save(top, bottom)
            notification_bounds = (top, bottom)
    sample = _notification_preview()
    effective = notification_bounds if notification_manual_mode else (notification_locked_bounds or (0.0, 1.0))
    return jsonify({'request':'success', 'top':effective[0], 'bottom':effective[1],
                    'manual':notification_manual_mode, 'locked':notification_locked_bounds is not None,
                    'can_lock':_usable_sample_bounds(sample), 'preview':sample['image'] if sample else '',
                    'preview_id':sample['id'] if sample else None})


@app.route('/notification-ocr-test', methods={'POST'})
def notification_ocr_test():
    # The test uses the same event image displayed by the settings page and
    # never sends its result to the tracking state machine.
    sample = _notification_preview()
    bounds = notification_bounds if notification_manual_mode else (notification_locked_bounds or (0.0, 1.0))
    if not sample:
        return jsonify(request='error', reason='no_preview'), 409
    if request.form.get('preview_id') != str(sample['id']):
        return jsonify(request='error', reason='preview_changed'), 409
    try:
        raw = base64.b64decode(sample['image'], validate=True)
        with Image.open(BytesIO(raw)) as image:
            image.load()
            region = image.crop(notification_region.crop_box(*image.size, bounds)).convert('RGB')
        grey = cv2.cvtColor(np.array(region), cv2.COLOR_RGB2GRAY)
        model = game_language.LANGUAGES[sample['language']][1]
        text = pytesseract.image_to_string(grey, lang=model, config='--psm 6 --oem 1' + game_ocr_data_config())
        matched = bool(classify(text, sample['language']))
    except Exception:
        app.logger.exception('Notification OCR test failed')
        return jsonify(request='error', reason='ocr_error'), 503
    return jsonify(request='success', text=text, matched=matched)


@app.route('/auto-game-start', methods={'GET', 'POST'})
def auto_game_start_setting():
    if request.method == 'POST':
        value = request.form.get('enabled')
        if value not in ('true', 'false'):
            return jsonify(request='error', reason='invalid_setting'), 400
        auto_tracking.save(value == 'true')
    return jsonify(request='success', enabled=auto_tracking.enabled())


@app.route('/game-launcher', methods={'GET', 'POST'})
def game_launcher_setting():
    from application import game_launcher
    try:
        if request.method == 'POST':
            data = request.get_json(silent=True)
            if not isinstance(data, dict) or set(data) != {'enabled'} or type(data['enabled']) is not bool:
                return jsonify(request='error', reason='invalid_setting'), 400
            status = game_launcher.set_enabled(data['enabled'])
        else:
            status = game_launcher.get_status()
        response = jsonify(request='success', **status)
        response.headers['Cache-Control'] = 'no-store'
        return response
    except game_launcher.LauncherError as error:
        allowed = {'disabled_by_user', 'disabled_by_policy', 'helper_missing', 'helper_stopped',
                   'startup_conflict', 'invalid_configuration', 'unavailable'}
        return jsonify(request='error', reason=error.reason if error.reason in allowed else 'unavailable'), 409
    except Exception:
        # Do not expose local paths, OS errors or registry contents through HTTP.
        return jsonify(request='error', reason='unavailable'), 503


@app.route('/steam-game-launch', methods={'GET', 'POST'})
def steam_game_launch_setting():
    # The Store build does not yet have a verified stable Steam wrapper.
    if STORE_BUILD:
        return jsonify(request='error', reason='unavailable'), 404
    from application import steam_game_launch
    try:
        if request.method == 'POST':
            data = request.get_json(silent=True)
            if not isinstance(data, dict) or set(data) != {'enabled'} or type(data['enabled']) is not bool:
                return jsonify(request='error', reason='invalid_setting'), 400
            enabled = steam_game_launch.set_enabled(data['enabled'])
        else:
            enabled = steam_game_launch.get_status()
        return jsonify(request='success', enabled=enabled)
    except steam_game_launch.LaunchSettingError as error:
        if error.reason == 'not_ready':
            return jsonify(request='error', reason='not_ready'), 404
        reason = error.reason if error.reason in ('steam_open', 'incompatible', 'unavailable') else 'unavailable'
        return jsonify(request='error', reason=reason), 503 if reason == 'unavailable' else 409


@app.route('/tracking-notifications', methods={'GET', 'POST'})
def tracking_notifications_setting():
    if request.method == 'POST':
        value = request.form.get('enabled')
        if value not in ('true', 'false'):
            return jsonify(request='error', reason='invalid_setting'), 400
        try:
            tracker_notifications.save(request.form.get('kind', ''), value == 'true')
        except ValueError:
            return jsonify(request='error', reason='invalid_setting'), 400
    return jsonify(request='success', settings=tracker_notifications.load())


@app.route('/sound-notifications', methods={'GET', 'POST'})
def sound_notifications_setting():
    if request.method == 'POST':
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(request='error', reason='invalid_setting'), 400
        try:
            sound_notifications.save(data.get('name'), data.get('value'))
        except ValueError:
            return jsonify(request='error', reason='invalid_setting'), 400
    return jsonify(request='success', settings=sound_notifications.load())


@app.route('/sound-notifications/preview', methods={'POST'})
def sound_notifications_preview():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get('sound') not in sound_notifications.SOUNDS:
        return jsonify(request='error', reason='invalid_setting'), 400
    try:
        sound_notifications.play(data['sound'])
    except Exception:
        app.logger.exception('Unable to play notification sound')
        return jsonify(request='error'), 503
    return jsonify(request='success')


@app.route('/monitor-status', methods={'GET'})
def monitor_status():
    # Unlike /interval, this does not consume pending tracker events.
    return jsonify(request='success', running=run_monitor,
                   instance=app.config.get('TRACKER_INSTANCE_ID'))


@app.route('/retention-settings', methods={'GET', 'POST'})
def retention_settings():
    if request.method == 'POST':
        if not monitor_lock.acquire(blocking=False):
            return jsonify(request='error', reason='monitor_active'), 409
        try:
            if run_monitor or fight:
                return jsonify(request='error', reason='monitor_active'), 409
            try:
                days = int(request.form.get('days', ''))
                retention.save(request.form.get('kind', ''), days)
            except (TypeError, ValueError):
                return jsonify(request='error', reason='invalid_setting'), 400
        finally:
            monitor_lock.release()
    return jsonify(request='success', settings=retention.load())


@app.route('/capture-speed', methods={'GET', 'POST'})
def capture_speed_setting():
    if request.method == 'POST':
        try:
            interval = float(request.form.get('interval', ''))
            capture_speed.save(interval)
        except (TypeError, ValueError):
            return jsonify({'request': 'error', 'reason': 'invalid_interval'}), 400
    return jsonify({'request': 'success', 'interval': capture_speed.load(),
                    'intervals': capture_speed.ALLOWED_INTERVALS})


@app.route('/capture-backend', methods={'GET'})
def capture_backend_setting():
    return jsonify(request='success', mode=capture_backend.load(), running=run_monitor,
                   status=dict(capture_session.status) if capture_session else {'backend': 'waiting', 'reason': ''},
                   death_ocr=death_observer_diagnostic.diagnostic() if death_observer_diagnostic else None)


@app.route('/game-language', methods={'GET', 'POST'})
def game_language_setting():
    global game_locale, detect_mod_active, detect_text_active, mode_detected, invasion_phase
    if request.method == 'POST':
        error = _set_game_language(request.form.get('language', ''))
        if error:
            return jsonify(request='error', reason=error[0]), error[1]
    return jsonify({'request':'success', 'language':game_locale,
                    'languages':[{'id':key,'name':value[0]} for key,value in game_language.LANGUAGES.items()]})



def reset_monitor_state():
    global mode_select, mode_detected
    global invasion_phase, invasion_search_extent, invasion_search_history_id, invasion_return_pending, invasion_return_message, recent_invasion_no_result, opponent_name, ally_summoning_last_seen, ally_summon_failure_last_seen, invasion_failure_last_seen, invasion_connection_last_seen, hunter_assistance_last_seen, hunter_assistance_last_kind, inventory_warning_seen
    recent_invasion_no_result = None
    invasion_search_history_id = None
    invasion_search_visibility.reset()
    invasion_host_window.reset()
    _cancel_invasion_return_stage()
    steam_history.cancel_arena()
    _cancel_pvp_encounter()
    mode_select = 'Arena'
    mode_detected = False
    invasion_phase = None
    invasion_search_extent = None
    invasion_return_pending = None
    invasion_return_message = None
    opponent_name = ''
    sighting_tracker.pending.clear()
    overlay_invasion_tracker.pending.clear()
    overlay_peer_roles.clear()
    ally_summoning_last_seen = None
    ally_summon_failure_last_seen = None
    invasion_failure_last_seen = None
    invasion_connection_last_seen = None
    hunter_assistance_last_seen = None
    hunter_assistance_last_kind = None
    inventory_warning_seen.clear()
    global array_stats
    global error
    global want_annul
    global fighter_find
    global fight
    global cant_fight
    global mod_launch
    global wait_fighter
    global stape
    global fighters_exit
    global fighter_exit
    global tampo_text
    global run_monitor
    global game_detected
    global capture_available
    global captur_send
    game_detected = True
    capture_available = False
    run_monitor = False
    fighter_find = False
    fight = False
    wait_fighter = False
    cant_fight = False
    fighters_exit = False
    fighter_exit = False
    error = False
    want_annul = False
    mod_launch = 0
    stape = 0
    array_stats["text"] = ""
    tampo_text = ""
    captur_send = 1


@app.route("/init", methods={"GET"})
def init():
    global captur_send
    global language_default
    # Opening or reloading another browser tab must not stop an active monitor.
    if not run_monitor and not monitor_lock.locked():
        reset_monitor_state()
    captur_send = 1
    verifiy = verify_identity()
    from application.init import database_user
    user, character_id = character_view.project_with_owner(mode_user(load_user()[0], mode_select), mode_select, database_user)
    scope = request.args.get('scope')
    owner = capture_owner_for_scope(scope)
    if scope != 'unassigned' and owner != character_id:
        # Selection changed between the profile and capture snapshots. Never
        # combine one character's counters with another's captures.
        return jsonify(request='error', reason='character_selection_changed'), 409
    captures = get_capture_page(50, captur_send, owner=owner)
    steam_names = capture_steam_names((row[0] for row in captures[0]), owner=owner)
    settings = initialize_display_settings()
    langue_select = get_selected_language()
    
    



    payload = dict(request='success', captures=captures, capture_owner=owner,
                   character_id=character_id, steam_names=steam_names, user=user, notif='',
                   settings=settings, language_default=language_default,
                   interface_language=langue_select, development_build=not STORE_BUILD)
    # This optional runtime preview may be missing or mid-write. The saved
    # notification sample and locked region have a separate persistent source.
    preview = os.path.join(base_dir, 'template_notif.jpg')
    if os.path.isfile(preview):
        try:
            image = cv2.imread(preview)
            if image is not None and image.size:
                ok, encoded = cv2.imencode('.jpg', image)
                if ok:
                    h, w = image.shape[:2]
                    payload.update(notif=base64.b64encode(encoded).decode(),
                                   size_notification=[0, 0, w, h, h, w])
        except cv2.error:
            app.logger.warning('Unable to decode the temporary notification preview')
    return jsonify(payload)

@app.route("/nextCaptures", endpoint="nextCaptures", methods={"GET"})
def next_captures():
    global captur_send
    owner = capture_owner_for_scope(request.args.get('scope'))
    before = request.args.get('before')
    if before is not None:
        try:
            if (not before.isascii() or not before.isdigit() or len(before) > 19 or
                    not 1 <= int(before) <= 9223372036854775807):
                raise ValueError('invalid_cursor')
            before = int(before)
        except (TypeError, ValueError):
            return jsonify(request='error', reason='invalid_cursor'), 400
        captures = get_capture_before(50, before, owner=owner)
        return jsonify(request='success', captures=captures, capture_owner=owner,
                       steam_names=capture_steam_names((row[0] for row in captures[0]), owner=owner))
    page = request.args.get('page')
    if page is None:
        captur_send = captur_send + 1
        page = captur_send
    else:
        try:
            page = int(page)
            if page < 1 or page > 1000000:
                raise ValueError('invalid_page')
        except (TypeError, ValueError):
            return jsonify(request='error', reason='invalid_page'), 400
    captures = get_capture_page(50, page, owner=owner)
    
    return jsonify({"request": "success", "captures":captures, "capture_owner":owner,
                    "steam_names":capture_steam_names((row[0] for row in captures[0]), owner=owner)})



class _CaptureStopped(Exception):
    """The user stopped tracking while Windows temporarily blocked capture."""


def screenshot_with_retry(*args, **kwargs):
    # The secure desktop used by UAC temporarily prevents ImageGrab from
    # accessing the screen. Retry only this known transient failure.
    global capture_available
    while run_monitor:
        try:
            if active_capture_display is None:
                return pyautogui.screenshot(*args, **kwargs)
            filename = args[0] if args else None
            return capture_display.capture(active_capture_display, filename=filename, region=kwargs.get('region'))
        except OSError as exc:
            if 'screen grab failed' not in str(exc).lower():
                raise
            capture_available = False
            time.sleep(0.25)
    raise _CaptureStopped()


def update_game_display(apply_geometry=True):
    """Refresh capture geometry when the game window has a usable monitor."""
    global active_capture_display, width_screen, height_screen
    global current_game_geometry, notification_locked_bounds, notification_lock_context
    detected_display = capture_display.game_display()
    current_game_geometry = None
    if detected_display is not None:
        active_capture_display = detected_display
        width_screen, height_screen = detected_display['width'], detected_display['height']
        geometry = capture_display.game_geometry(detected_display)
        if geometry is not None and apply_geometry:
            current_game_geometry = geometry
            if (notification_locked_bounds is not None and
                    not capture_display.compatible_capture_geometry(notification_lock_context, geometry)):
                notification_region.set_locked_bounds(None)
                notification_locked_bounds = None
                notification_lock_context = None


def _use_capture_geometry(frame):
    global width_screen, height_screen, current_game_geometry
    global notification_locked_bounds, notification_lock_context
    width_screen, height_screen = frame.image.size
    current_game_geometry = frame.geometry
    if (notification_locked_bounds is not None and
            not capture_display.compatible_capture_geometry(notification_lock_context, frame.geometry)):
        notification_region.set_locked_bounds(None)
        notification_locked_bounds = None
        notification_lock_context = None


def _auto_lock_notification(located, crop_recognized):
    """Fix only a verified two-line event in a known display context."""
    global notification_locked_bounds, notification_lock_context
    if (notification_manual_mode or notification_locked_bounds is not None or
            current_game_geometry is None or not crop_recognized or
            not located or located.get('lines', 0) < 2 or
            not _usable_sample_bounds(located)):
        return False
    bounds = tuple(located['bounds'])
    notification_region.set_locked_bounds(bounds, current_game_geometry)
    notification_locked_bounds = bounds
    notification_lock_context = current_game_geometry
    return True


def _cancel_monitor_ping():
    try:
        peer_tracking.cancel_auto_ping()
    except Exception:
        app.logger.exception('Unable to cancel automatic ping')


def _run_monitor():
    global run_monitor, monitor_ready, monitor_error, monitor_error_detail, steam_overlay_open, capture_available
    global recent_invasion_no_result
    try:
        from application.game_ocr import GameOcrSession
        with GameOcrSession() as ocr_executor, DefenseDeathObserver() as death_observer:
            monitor(ocr_executor, death_observer)
    except _CaptureStopped:
        pass
    except Exception as error:
        monitor_error_detail = (type(error).__name__ + ': ' + str(error))[:1000]
        monitor_error = True
        usage_metrics.record_monitor_error()
        from application import error_reports
        error_reports.report('capture', 'other', error)
        details = traceback.format_exc()
        app.logger.error('Capture monitor failed: %s', details)
        try:
            directory = str(data_dir())
            os.makedirs(directory, exist_ok=True)
            with open(os.path.join(directory, 'tracker-errors.log'), 'a', encoding='utf-8') as log:
                log.write(datetime.now().isoformat(timespec='seconds') + ' - capture monitor\n' + details + '\n')
        except OSError:
            app.logger.exception('Unable to save capture error log')
    finally:
        run_monitor = False
        _finish_consent_stop(exiting=True)
        # A capture failure can end tracking without going through /stop.
        _cancel_monitor_ping()
        if capture_session is not None:
            capture_session.close()
        # A stopped worker can no longer receive the follow-up OCR message.
        # Clear the in-memory correction candidate while the monitor lock is
        # still held, including after errors and a stop racing the last event.
        recent_invasion_no_result = None
        # monitor_lock remains held until the stopped worker's pending combat
        # is reconciled. A failed recovery closes the shared start/sync gate.
        try:
            import sys
            from application import character_bootstrap, online_leaderboard, init as tracker_init
            if not character_bootstrap.recover_after_monitor(
                    sys.modules[__name__], online_leaderboard,
                    tracker_init.database_user, tracker_init.database_setting, load_user):
                app.logger.error('Unable to recover the interrupted character match')
        except Exception:
            from application import character_recovery
            character_recovery.finish_startup(success=False)
            app.logger.exception('Unable to recover the interrupted character match')
        overlay_invasion_tracker.pending.clear()
        overlay_peer_roles.clear()
        monitor_ready = False
        steam_overlay_open = False
        capture_available = False
        tracker_notifications.notify('monitor_error' if monitor_error else 'monitor_stop',
                                     monitor_error_detail if monitor_error else '')
        try:
            kind = 'monitor_error' if monitor_error else 'monitor_stop'
            message = 'Suivi arrêté à cause d’une erreur' if monitor_error else 'Suivi arrêté'
            record_detection(message, 'System', kind)
        except Exception:
            app.logger.exception('Unable to record tracking stop in history')
        with preview_condition:
            preview_condition.notify_all()
        monitor_lock.release()


@app.route("/start", methods={"POST"})
def start():
    global run_monitor, monitor_ready, monitor_error, monitor_error_detail, capture, capture_revision, game_running
    global preview_notification_box, preview_notification_version
    global active_capture_display, width_screen, height_screen
    global capture_available
    from application import character_recovery
    if character_recovery.startup_error():
        return jsonify(error='character_recovery_error'), 409
    # Automatic game detection invokes this function directly, without going
    # through Flask's request gate. Do not start a new capture once an update
    # has been found or its mandatory screen is active.
    if store_update.is_pending() or store_update.is_required():
        return jsonify(error='store_update_required'), 423
    # Match the service's lock order: operation first, then monitor. This
    # prevents a concurrent refresh or selection from invalidating the choice
    # between validation and the start of the capture worker.
    service = character_service
    if service is not None:
        service._operation.acquire()
    try:
        if service is not None:
            status = service._tracking_status_locked()
            selected = status.get('selected')
            if (status.get('state') != 'ready' or status.get('requires_selection') or
                    not selected or not selected.get('id')):
                return jsonify(error='character_selection_required'), 409
        if not monitor_lock.acquire(blocking=False):
            if run_monitor:
                return jsonify({"request": "already_running"})
            return jsonify({"request": "error", "reason": "stopping"}), 409
    finally:
        if service is not None:
            service._operation.release()
    try:
        if character_recovery.startup_error():
            monitor_lock.release()
            return jsonify(error='character_recovery_error'), 409
        active_capture_display = None
        width_screen, height_screen = legacy_screen_size
        with tracking_event_lock:
            tracking_events.clear()
        if service is not None:
            refresh_session_character(monitor_locked=True)
        session_summary.start()
        tracker_overlay_event.clear()
        overlay_invasion_tracker.pending.clear()
        overlay_peer_roles.clear()
        game_running = None
        capture_available = False
        run_monitor = True
        try:
            current_peers = peer_tracking.passive_snapshot()
            overlay_peer_roles.update_peers(current_peers.get('status'), current_peers.get('peers'))
        except Exception:
            app.logger.exception('Unable to initialize overlay peer roles')
        monitor_ready = False
        monitor_error = False
        monitor_error_detail = ''
        with preview_condition:
            capture = ""
            capture_revision += 1
            preview_notification_box = None
            preview_notification_version += 1
            preview_condition.notify_all()
        try:
            peer_tracking.request_auto_ping()
        except Exception:
            app.logger.exception('Unable to start Steam peer detection')
        threading.Thread(target=_run_monitor, name='capture-monitor', daemon=True).start()
        try:
            from application import tracker_presence
            tracker_presence.notify_tracking()
        except Exception:
            app.logger.exception('Unable to schedule tracker activity heartbeat')
    except Exception:
        run_monitor = False
        _cancel_monitor_ping()
        monitor_lock.release()
        raise
    return jsonify({"request": "success"})


@app.route("/stop", methods={"POST"})
def stop():

    global run_monitor
    global tampo_text
    tampo_text = ""
    run_monitor = False
    _cancel_monitor_ping()
    reset_monitor_state()
    # Writes run in a separate worker; stopping tracking may wait briefly so
    # its already-measured pings are not discarded at normal shutdown.
    try:
        steam_history.flush_pending_peer_pings(timeout=2.0)
    except Exception:
        app.logger.exception('Unable to flush measured peer pings')
    return jsonify({"request": "success"})


@app.route("/stop-for-consent", methods={"POST"})
def stop_for_consent():
    """Never turn a late click in the ranking settings into a combat stop."""
    global _consent_stop_request
    from concurrent.futures import Future
    with _consent_stop_lock:
        if fight:
            return jsonify(request='error', error='active_combat'), 409
        if not run_monitor:
            return jsonify(request='success')
        if _consent_stop_request is not None:
            return jsonify(request='error', error='busy'), 409
        ticket = _consent_stop_request = Future()
    try:
        reason = ticket.result(timeout=5)
    except TimeoutError:
        # A stalled reader must not stop tracking later, after a retry or
        # even after the player has started another session.
        with _consent_stop_lock:
            if _consent_stop_request is ticket:
                _consent_stop_request = None
                return jsonify(request='error', error='busy'), 409
            reason = ticket.result()
    if reason:
        return jsonify(request='error', error=reason), 409
    return jsonify(request='success')


def _finish_consent_stop(*, exiting=False):
    global _consent_stop_request
    if _consent_stop_request is None:
        return False
    with _consent_stop_lock:
        ticket = _consent_stop_request
        if ticket is None:
            return False
        _consent_stop_request = None
        if exiting or not run_monitor or fight:
            ticket.set_result('active_combat' if fight else 'busy')
            return False
        try:
            with app.app_context():
                stop()
        except Exception:
            ticket.set_result('stop_failed')
            raise
        ticket.set_result(None)
        return True


def _stop_for_pending_store_update():
    """Stop at the capture-loop boundary, after any result has been saved."""
    if not (run_monitor and store_update.is_pending() and not fight):
        return False
    with app.app_context():
        stop()
    return True


@app.route("/autoStart", endpoint="autoStart", methods={"POST"})
def set_auto_start():
    
    auto_start = request.form.get("auto_start")
    settings = load_settings()[0]
    update_settings(settings[1], settings[2], settings[3], settings[4], settings[5], auto_start)
    return jsonify({"request": "success"})

@app.route("/capture", methods={"GET"})
def capture_select():
    from application.init import database_user
    try:
        last = captures_stats[-1]
    except IndexError:
        # A late request can arrive just after the selected character changed.
        return jsonify(request='error', reason='capture_unavailable'), 404
    user, character_id = character_view.project_with_owner(mode_user(load_user()[0], mode_select), mode_select, database_user)
    victory = user[2]
    defeat = user[3]
    egality = user[4]
    ratio = user[7]
    if len(last) > 5:
        image = last[5]
    else:
        try:
            with open(path_start_fight, "rb") as f:
                image = b64encode(f.read()).decode("utf-8")
        except FileNotFoundError:
            return jsonify(request='error', reason='capture_unavailable'), 404
    captures.append(image)
        
    
   
    ref = last[7] if len(last) > 7 else None
    capture_id = int(ref) if isinstance(ref, int) and not isinstance(ref, bool) else None
    response = {"request": "success", "datas":image, "victory":victory, "defeat":defeat, "egality":egality, "date":last[2], "mode": last[3] if len(last) > 3 else 'Arena', "opponent": last[4] if len(last) > 4 else '', "steam_name": last[6] if len(last) > 6 else '', "ratio": ratio, "capture_id": capture_id, "character_id":character_id}
    if capture_id is not None and hasattr(ref, 'character_owner'):
        response['capture_owner'] = ref.character_owner
    return jsonify(response)

@app.route('/live-preview', methods={'GET'})
def live_preview():
    try:
        last_revision = int(request.args.get('after', '-1'))
        previous_box_version = int(request.args['boxAfter']) if 'boxAfter' in request.args else None
    except ValueError:
        return jsonify({'request':'error'}), 400
    previous_detected = request.args.get('detected')
    previous_ready = request.args.get('ready')
    wants_wait = request.args.get('wait') == '1' and last_revision >= 0
    acquired = preview_wait_slots.acquire(blocking=False) if wants_wait else False
    try:
        with preview_condition:
            if acquired:
                preview_condition.wait_for(
                    lambda: capture_revision != last_revision or
                    (previous_box_version is not None and preview_notification_version != previous_box_version) or
                    (previous_ready == '0' and monitor_ready) or
                    (previous_detected in ('0', '1') and game_detected != (previous_detected == '1')),
                    timeout=1.0)
            revision = capture_revision
            return jsonify({'revision': revision, 'gameDetected': game_detected,
                            'monitorRunning': run_monitor, 'monitorReady': monitor_ready,
                            'gameRunning': game_running,
                            'capture': capture if revision != last_revision else None,
                            'notification': preview_notification_box if game_detected and run_monitor else None,
                            'boxVersion': preview_notification_version,
                            'retryAfter': 250 if wants_wait and not acquired else 0})
    finally:
        if acquired:
            preview_wait_slots.release()


@app.route("/interval", methods={"GET"})
def interval():
    # Affichage du bandeau, vérification via COOKIE
    global array_stats
    global tampo_text
    global capture
    global time_start
    global fight
    global game_detected
    if character_service is not None and not run_monitor:
        refresh_session_character()
    from application.init import database_user
    user, character_id = character_view.project_with_owner(mode_user(load_user()[0], mode_select), mode_select, database_user)
    time_actuel = time.time() - time_start
    cursor_arg = request.headers.get('X-Tracker-Events-After')
    try:
        event_cursor = None if cursor_arg is None else int(cursor_arg)
        if event_cursor is not None and event_cursor < 0:
            raise ValueError('negative event cursor')
    except ValueError:
        return jsonify({'request':'error', 'reason':'invalid_cursor'}), 400
    with tracking_event_lock:
        array_tampo = array_stats.copy()
        if event_cursor is not None:
            pending = [(number, message) for number, message in tracking_events if number > event_cursor]
            array_tampo['text'] = ', '.join(message for _, message in pending)
            next_event_cursor = pending[-1][0] if pending else max(event_cursor, tracking_event_sequence)
        else:
            # Older clients retain their existing one-consumer behaviour.
            if tampo_text == array_tampo['text']:
                array_tampo['text'] = ''
            if array_tampo['text']:
                tampo_text = array_stats['text']
                array_stats['text'] = ''
    
    
 
    notif_base64 = ""
    size_notification = 0
    path_exemple_template = os.path.join(base_dir, 'template_notif.jpg') 
    if os.path.exists(path_exemple_template):
            
            image_notif = cv2.imread(path_exemple_template)
             # Récupérez la taille de l'image
            (h, w) = image_notif.shape[:2]
            left = 0
            top = 0
            right = int(w)
            bottom = int(h)
            size_notification = [left, top, right, bottom, h, w]
            notif_base64 = base64.b64encode(cv2.imencode('.jpg', image_notif)[1]).decode()
    
    # Current clients receive frames through /live-preview; keep the field for
    # older tabs but avoid repeatedly transferring the full image when asked.
    interval_capture = '' if request.headers.get('X-Tracker-Light') == '1' else capture
    result = {"request": "success", "datas":array_tampo, "capture":interval_capture, "gameDetected": game_detected, "game_running": game_running, "steamOverlay": steam_overlay_open, "time_actuel": time_actuel, "fight":fight, "mode": mode_select, "mode_detected": mode_detected, "sightings_revision": sightings_revision, "monitor_running": run_monitor, "monitor_ready": monitor_ready, "monitor_error": monitor_error, "monitor_error_detail": monitor_error_detail, "session_summary": _session_snapshot_for_character(character_id), "user": user, "character_id":character_id, "notif_base64": notif_base64, "size_notification": size_notification}
    if event_cursor is not None:
        result['events_cursor'] = next_event_cursor
    return jsonify(result)


@app.route('/profile-legend', methods={'GET', 'POST'})
def profile_legend_view():
    if request.method == 'GET':
        if character_service is not None and not run_monitor:
            refresh_session_character()
        from application.character_data_scope import current_character
        from application.init import database_user
        owner = current_character(database_user)
        return jsonify({'request':'success', 'legend':profile_legend.load(),
                        'session':_session_snapshot_for_character(owner), 'character_id':owner})
    try:
        value = profile_legend.save((request.get_json(silent=True) or {}).get('legend'))
    except ValueError:
        return jsonify({'request':'error'}), 400
    return jsonify({'request':'success', 'legend':value})

@app.route('/modeStats', methods={'GET'})
def mode_stats_view():
    selected = request.args.get('mode', 'Arena')
    if selected not in ('Arena', 'Invasion', 'Defense'):
        return jsonify({'request': 'error'}), 400
    from application.init import database_user
    profile, owner = character_view.project_with_owner(mode_user(load_user()[0], selected), selected, database_user)
    if owner is None:
        return jsonify({'request': 'error', 'error': 'selection_required'}), 409
    from application.character_data_scope import current_character, ScopeUnavailable
    try:
        if current_character(database_user) != owner:
            return jsonify({'request': 'error', 'error': 'selection_changed'}), 409
    except ScopeUnavailable:
        return jsonify({'request': 'error', 'error': 'selection_unavailable'}), 503
    return jsonify({'request': 'success', 'mode': selected, 'user': profile, 'character_id': owner})


#Define path to tessaract.exe
path_to_tesseract = tesseract_path()
#Point tessaract_cmd to tessaract.exe
pytesseract.tesseract_cmd = path_to_tesseract




user32 = ctypes.windll.user32
scaling = user32.GetSystemMetrics(0x1000) / 100.0



height_screen = 0
width_screen = 0

for m in get_monitors():
    if str(scaling) != "0.0":
          
            height_screen = m.height / scaling
            width_screen = m.width / scaling
    else:
        height_screen = m.height
        width_screen = m.width
legacy_screen_size = (width_screen, height_screen)
active_capture_display = None
        

def emit_tracking_event(text, mode_override=None, *, opponent='', opponent_source='', outcome='', show_in_overlay=True, unexpected=False):
    global array_stats, invasion_search_history_id, tracking_event_sequence
    marker = ''
    for candidate in ('<!--search-start-->', '<!--search-update-->', '<!--invasion-no-result-->', '<!--connection-correction-->'):
        if text.startswith(candidate):
            marker, text = candidate, text[len(candidate):]
            break
    original_overlay_text, overlay_language = text, langue_select
    # Keep the event's own mode: the current mode at a later poll may be
    # different when multiple events are replayed together.
    event_mode = mode_override if mode_override is not None else (mode_select if mode_detected else 'Unknown')
    result_event = outcome in ('victory', 'defeat', 'draw') or any(
        text.startswith(correspondly_active[index]) for index in (10, 12, 20)
        if correspondly_active[index]
    )
    event_kind = 'unexpected' if unexpected else outcome if outcome in ('victory', 'defeat', 'draw') else next(
        (kind for index, kind in ((10, 'victory'), (12, 'defeat'), (20, 'draw'))
         if correspondly_active[index] and text.startswith(correspondly_active[index])),
        'default')
    duration_mode = event_mode if (result_event or unexpected) and event_mode in ('Arena', 'Invasion', 'Defense') and '<br> Time:' in text else None
    overlay_backend = tuple(correspondly_active)
    # The frontend uses commas as message separators. Preserve literal commas
    # inside translated strings and leave the queue delimiter unambiguous.
    text = localize_counter(text, langue_select)
    if opponent and opponent_source in ('game', 'steam') and outcome in ('victory', 'defeat', 'draw'):
        key, fallback, backend_index, counter_index = {
            'victory': ('victory_against', 'Vous remportez la victoire contre {opponent} !', 10, 8),
            'defeat': ('defeat_against', 'Vous avez perdu contre {opponent}.', 12, 9),
            'draw': ('draw_against', "Le combat s’achève par une égalité avec {opponent}.", 20, 12),
        }[outcome]
        legacy = correspondly_fr[backend_index].strip()
        try:
            pack = ui_packs().get(langue_select, {})
            template = pack.get('modern', {}).get(key, fallback)
            if pack:
                legacy = pack['counter'][counter_index]
        except (OSError, ValueError, TypeError):
            app.logger.exception('Unable to translate combat result')
            template = fallback
        # The comment preserves result detection in already-open older pages.
        # History strips it, while the visible sentence escapes player names.
        sentence = html.escape(template, quote=False).replace('{opponent}', html.escape(str(opponent), quote=False))
        duration = text.partition('<br>')[2]
        text = ('<!--' + html.escape(legacy, quote=False).replace('--', '') +
                '--><span class="combat-result-text" data-opponent="' + html.escape(str(opponent), quote=True) +
                '" data-opponent-source="' + opponent_source + '">' + sentence + '</span>')
        if duration:
            text += '<br>' + duration
    text = marker + text.replace(',', '&#44;')
 
    if(len(array_stats["text"].split(",")[0]) == "Lets go !" and text == "Lets go !"):
        array_stats["text"] = array_stats["text"]
    else:
        if show_in_overlay:
            try:
                def render_overlay_event(language):
                    backend = correspondly_fr if language == 'fra' else ui_packs().get(language, ui_packs()['eng'])['backend']
                    return localize_overlay_event(original_overlay_text, overlay_backend, backend, language,
                                                  opponent=opponent if opponent_source in ('game', 'steam') else '', outcome=outcome,
                                                  mode=duration_mode)
                tracker_overlay_event.publish_html(localize_overlay_time(text, overlay_language, mode=duration_mode),
                                                   language=overlay_language, renderer=render_overlay_event, kind=event_kind,
                                                   opponent=str(opponent) if opponent and opponent_source in ('game', 'steam') and outcome in ('victory', 'defeat', 'draw') else '')
            except Exception:
                app.logger.exception('Unable to prepare tracker overlay event')
        with tracking_event_lock:
            tracking_event_sequence += 1
            presentation = ('<!--unexpected-end-->' if unexpected else '')
            if duration_mode:
                presentation += '<!--duration-mode:' + duration_mode + '-->'
            # Preserve special marker positions: the browser uses these to
            # update existing search and connection-correction entries.
            queue_text = marker + presentation + text[len(marker):] if marker else presentation + text
            tracking_events.append((tracking_event_sequence, queue_text))
            if array_stats["text"] == "":
                array_stats["text"] = text
            else:
                array_stats["text"] = array_stats["text"] + ", "+text
                # Keep the legacy buffer bounded when only modern pages poll.
                if len(array_stats['text']) > 65536:
                    array_stats['text'] = ', '.join(message for _, message in tracking_events)
        event_id = None
        try:
            if marker == '<!--connection-correction-->':
                pass
            elif marker == '<!--search-update-->' and update_detection(invasion_search_history_id, text):
                pass
            else:
                metadata = {'opponent': str(opponent), 'opponent_source': opponent_source} if opponent and opponent_source in ('game', 'steam') and outcome in ('victory', 'defeat', 'draw') else None
                if event_kind in ('victory', 'defeat', 'draw'):
                    metadata = dict(metadata or {}, outcome=event_kind)
                if unexpected:
                    metadata = dict(metadata or {}, event_type='unexpected_end')
                event_id = record_detection(text, event_mode, metadata=metadata)
                if marker in ('<!--search-start-->', '<!--search-update-->'):
                    invasion_search_history_id = event_id
        except Exception:
            app.logger.exception('Unable to record detection history')
        return event_id
            
            
            
            
# Detection du premier plan            
def get_foreground_window():
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    return hwnd

def get_window_text(hwnd):
    length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
    buff = ctypes.create_unicode_buffer(length + 1)
    ctypes.windll.user32.GetWindowTextW(hwnd, buff, length + 1)
    return buff.value

def get_foreground_app():
    hwnd = get_foreground_window()
    encryption_key = get_window_text(hwnd)
    return encryption_key


def get_zoom_level():
    # Ouvre un handle vers l'écran
    hdc = ctypes.windll.user32.GetDC(0)

    # Récupère la valeur de la constante LOGPIXELSX
    log_pixels_x = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)

    # Libère l'handle
    ctypes.windll.user32.ReleaseDC(0, hdc)

    # Calcule et retourne le niveau de zoom en pourcentage
    return 100 * 96 / log_pixels_x 


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long)
    ]

def get_window_resolution(window_name: str) -> tuple:
    # Récupère le handle de la fenêtre du jeu Elden Ring
    window_handle = ctypes.windll.user32.FindWindowA(None, window_name)
    # Crée un objet RECT pour stocker les dimensions de la fenêtre
    rect = RECT()
    # Récupère les dimensions de la fenêtre du jeu
    ctypes.windll.user32.GetWindowRect(window_handle, ctypes.byref(rect))
    # Récupère les dimensions de la fenêtre à partir de l'objet RECT
    width, height = rect.right - rect.left, rect.bottom - rect.top
    # Retourne les dimensions sous forme de tuple (largeur, hauteur)
    return width, height


#  _____   _____   _____    _____    _____   _____   _____   _____   __   _   _____   _      __    __ 
# /  ___| /  _  \ |  _  \  |  _  \  | ____| /  ___/ |  _  \ /  _  \ |  \ | | |  _  \ | |     \ \  / / 
# | |     | | | | | |_| |  | |_| |  | |__   | |___  | |_| | | | | | |   \| | | | | | | |      \ \/ /  
# | |     | | | | |  _  /  |  _  /  |  __|  \___  \ |  ___/ | | | | | |\   | | | | | | |       \  /   
# | |___  | |_| | | | \ \  | | \ \  | |___   ___| | | |     | |_| | | | \  | | |_| | | |___    / /    
# \_____| \_____/ |_|  \_\ |_|  \_\ |_____| /_____/ |_|     \_____/ |_|  \_| |_____/ |_____|  /_/     

def kmp_search(pattern, text):
    # str.find uses CPython's native substring search and returns the same
    # index convention as the previous Python KMP implementation.
    return text.find(pattern)

def measured_game_ocr(*args, **kwargs):
    started = time.monotonic()
    failed = False
    try:
        return ocr_runner.image_to_string(*args, **kwargs)
    except Exception:
        failed = True
        raise
    finally:
        usage_metrics.record_ocr(time.monotonic() - started, failed)


def recognize_game_frame(notification_grey, game_model, ocr_data, reader=None, *, optional=False):
    """Read one region once, retaining word positions for automatic detection."""
    started = time.monotonic()
    failed = False
    try:
        if optional:
            data = reader.confirmation_image_to_data(notification_grey, lang=game_model,
                                                      config='--psm 6 --oem 1' + ocr_data) if reader else None
            if data is None:
                return '', None
        else:
            data = (reader or ocr_runner).image_to_data(notification_grey, lang=game_model,
                                            config='--psm 6 --oem 1' + ocr_data)
        lines = {}
        for i, word in enumerate(data['text']):
            word = str(word).strip()
            if word:
                key = (data['block_num'][i], data['par_num'][i], data['line_num'][i])
                lines.setdefault(key, []).append(word)
        return '\n'.join(' '.join(words) for words in lines.values()), data
    except Exception:
        failed = True
        raise
    finally:
        usage_metrics.record_ocr(time.monotonic() - started, failed)


def locate_notification_crop(data, image, frame_height, crop_top, language):
    """Map OCR coordinates from the selected crop back to the captured frame."""
    height, width = image.shape[:2]
    located = notification_region.analyze_notification(data, height, language, image, width, reference_height=frame_height)
    if not located:
        return None
    top, bottom = located['bounds']
    located['bounds'] = ((crop_top + top * height) / frame_height,
                         (crop_top + bottom * height) / frame_height)
    if located.get('box'):
        left, top, right, bottom = located['box']
        located['box'] = (left, (crop_top + top * height) / frame_height,
                          right, (crop_top + bottom * height) / frame_height)
    return located


def game_ocr_data_config():
    # TESSDATA_PREFIX is configured at startup. Passing a quoted path through
    # pytesseract on Windows leaves literal quotes in the subprocess argument.
    return ''


def normalise_ocr(text):
    return ' '.join(''.join(c for c in unicodedata.normalize('NFKD', text.casefold())
                            if not unicodedata.combining(c)).replace('’', "'").replace('‘', "'").split())


def invasion_return_notice(text):
    """Return the most specific complete game template seen in this OCR frame."""
    identifiers = {'2631200', '2631210', '2611010', '2661210', '2661220', '2661225'}
    catalog = game_messages().get(game_locale, {})
    matches = [item for item in recognize(text, game_locale) if item['id'] in identifiers]
    if not matches:
        return None
    normalized_text = normalise_ocr(text)
    def specificity(item):
        template = normalise_ocr(catalog[item['id']])
        return (sum(char.isalnum() for char in template), template in normalized_text, len(template))
    match = max(matches, key=specificity)
    return catalog[match['id']]


def _invalidate_live_defense_roles(token):
    try:
        steam_history.invalidate_pvp_role_evidence(token)
    except Exception:
        app.logger.exception('Unable to invalidate optional Steam role evidence')


def _capture_live_defense_roles():
    """Snapshot probable roles in role-then-history lock order."""
    token = None
    try:
        token = steam_history.pvp_role_token()
        if token is not None:
            overlay_peer_roles.with_defense_invader_snapshot(
                lambda snapshot: steam_history.capture_pvp_invaders(token, snapshot))
    except Exception:
        app.logger.exception('Unable to capture optional Steam role evidence')
        _invalidate_live_defense_roles(token)


def _record_defense_death(sighting, sighting_reference, *, event_id=None, occurred_at=None):
    """Use a validated death before the role tracker retires its binding."""
    if not run_monitor or not mode_detected or mode_select != 'Defense':
        return False
    try:
        token = steam_history.defense_death_token()
        if token is not None:
            return overlay_peer_roles.with_defense_death_snapshot(
                sighting, lambda snapshot: steam_history.record_defense_death(
                    token, snapshot, sighting=sighting, sighting_reference=sighting_reference,
                    event_id=event_id, occurred_at=occurred_at))
    except Exception:
        app.logger.exception('Unable to record optional defense participant result')
    return False


def _record_invasion_cooperator_death(sighting, sighting_reference, *, event_id=None, occurred_at=None):
    """Record an established role before its death retires the binding."""
    if not run_monitor or not mode_detected or mode_select != 'Invasion' or not fight:
        return False
    try:
        token = steam_history.invasion_death_token()
        if token is not None:
            return overlay_peer_roles.with_invasion_cooperator_death_snapshot(
                sighting, lambda snapshot: steam_history.record_invasion_cooperator_death(
                    token, snapshot, sighting=sighting, sighting_reference=sighting_reference,
                    event_id=event_id, occurred_at=occurred_at))
    except Exception:
        app.logger.exception('Unable to record optional invasion participant result')
    return False


def _record_pvp_participant_death(sighting, sighting_reference, event_id, occurred_at, captured=None):
    """Freeze roles and queue an unlinked death without guessing a Steam ID."""
    if not run_monitor or not mode_detected or mode_select not in ('Invasion', 'Defense'):
        return False
    try:
        token = (steam_history.defense_death_token() if mode_select == 'Defense'
                 else steam_history.invasion_death_token())
        if token is None:
            return False
        if captured is None:
            captured = {}
        def persist(snapshot):
            captured.update(snapshot)
            return steam_history.record_pvp_death(token, snapshot, sighting=sighting,
                                                  sighting_reference=sighting_reference,
                                                  event_id=event_id, occurred_at=occurred_at)
        accepted = overlay_peer_roles.with_pvp_death_snapshot(sighting, persist)
        if accepted and captured.get('subject_steam_id') is None:
            overlay_peer_roles.stage_unidentified_death(sighting, event_id,
                                                         expected_peers=captured.get('peers'))
        return accepted
    except Exception:
        app.logger.exception('Unable to record optional PvP participant event')
        return False


def _begin_pvp_encounter():
    try:
        steam_history.begin_pvp_encounter(mode_select)
        use_snapshot = getattr(peer_tracking, 'with_current_snapshot', None)
        seed_owner = getattr(steam_history, 'seed_invasion_owner', None)
        if mode_select == 'Invasion' and callable(use_snapshot) and callable(seed_owner):
            # The peer/owner snapshot may have arrived just before the OCR
            # start. Bind that same observed generation before the next poll.
            use_snapshot(lambda snapshot: seed_owner(snapshot, lobby_host_session_started_at()))
        _capture_live_defense_roles()
    except Exception:
        app.logger.exception('Unable to start Steam participant observation')


def _seal_pvp_participant():
    try:
        return steam_history.seal_pvp_participant() or ''
    except Exception:
        app.logger.exception('Unable to finish Steam participant observation')
        return ''


def _pvp_steam_display_name():
    try:
        return steam_history.pvp_participant_name() or ''
    except Exception:
        app.logger.exception('Unable to read Steam participant')
        return ''


def _cancel_invasion_return_stage():
    """Discard an uncommitted generic return when a definite result arrives."""
    global invasion_return_stage
    receipt, invasion_return_stage = invasion_return_stage, None
    if receipt:
        try:
            pvp_terminal_events.cancel_return(steam_history, receipt)
        except Exception:
            app.logger.exception('Unable to cancel pending PvP return')


def _freeze_finished_invasion_host():
    try:
        remember = getattr(overlay_peer_roles, 'freeze_finished_invasion_host', None)
        if callable(remember):
            remember()
    except Exception:
        app.logger.exception('Unable to retain optional invasion host display')


def _finish_pvp_result(outcome, match_date, *, pvp_result_event_id=None):
    try:
        if mode_select == 'Invasion' and outcome != 'victory':
            _freeze_finished_invasion_host()
        if outcome != 'no_result':
            _cancel_invasion_return_stage()
        if mode_select == 'Invasion' and outcome == 'victory' and not pvp_result_event_id:
            try:
                # The owner can change immediately after the host dies.
                # Freeze the OCR result and seal this exact role snapshot
                # together, before slow image/capture work begins.
                result = pvp_terminal_events.record_invasion_victory_and_finish(
                    steam_history, overlay_peer_roles, match_date,
                    before_record=steam_history.seal_pvp_duration,
                    before_finish=lambda: pvp_departure_buffer.finish_session(steam_history))
                if result is not None:
                    if result[1]:
                        _bump_sightings_revision()
                    return result
            except Exception:
                app.logger.exception('Unable to freeze confirmed invasion victory')
            # The combined path had no usable snapshot.  Keep the existing
            # conservative fallback for display and finalization.
            _freeze_finished_invasion_host()
            try:
                steam_history.seal_pvp_duration()
            except Exception:
                app.logger.exception('Unable to capture Steam fight duration')
        if mode_select == 'Invasion' or (mode_select == 'Defense' and outcome != 'victory'):
            try:
                # The world is ending. Do not turn a simultaneous Steam
                # disappearance into a separate, guessed departure event.
                pvp_departure_buffer.finish_session(steam_history)
            except Exception:
                app.logger.exception('Unable to finalize pending PvP departures')
        # A defense victory is already recorded with the invader's death.
        # Other confirmed endings need their own per-participant event before
        # finish_pvp_encounter clears the session and role evidence.
        if outcome != 'no_result' or mode_select == 'Defense':
            try:
                terminal_id = pvp_terminal_events.record_terminal(mode_select, outcome, steam_history, overlay_peer_roles)
                if terminal_id:
                    pvp_result_event_id = terminal_id
            except Exception:
                app.logger.exception('Unable to record optional PvP ending')
        try:
            token = steam_history.pvp_role_token()
        except Exception:
            token = None
            app.logger.exception('Unable to read optional Steam role context')
        if token is None:
            if pvp_result_event_id:
                result = steam_history.finish_pvp_encounter(outcome, match_date, mode_select,
                                                            pvp_result_event_id=pvp_result_event_id)
            else:
                result = steam_history.finish_pvp_encounter(outcome, match_date, mode_select)
        else:
            entered = False
            def finish_with_roles(snapshot):
                nonlocal entered
                entered = True
                try:
                    steam_history.capture_pvp_invaders(token, snapshot)
                except Exception:
                    app.logger.exception('Unable to capture optional Steam role evidence')
                    _invalidate_live_defense_roles(token)
                if pvp_result_event_id:
                    return steam_history.finish_pvp_encounter(outcome, match_date, mode_select,
                                                              pvp_result_event_id=pvp_result_event_id)
                return steam_history.finish_pvp_encounter(outcome, match_date, mode_select)
            try:
                result = overlay_peer_roles.with_defense_invader_snapshot(finish_with_roles)
            except Exception:
                if entered:
                    raise
                app.logger.exception('Unable to read optional Steam role evidence')
                _invalidate_live_defense_roles(token)
                if pvp_result_event_id:
                    result = steam_history.finish_pvp_encounter(outcome, match_date, mode_select,
                                                                pvp_result_event_id=pvp_result_event_id)
                else:
                    result = steam_history.finish_pvp_encounter(outcome, match_date, mode_select)
        if result[1]:
            _bump_sightings_revision()
        return result
    except Exception:
        app.logger.exception('Unable to save Steam fight result')
        return '', None, None
    finally:
        try:
            if mode_select == 'Invasion':
                invasion_host_window.reset()
                overlay_peer_roles.end_invasion()
            elif mode_select == 'Defense':
                overlay_peer_roles.end_defense(opponent_name)
        except Exception:
            app.logger.exception('Unable to clear overlay combat roles')


def _finish_arena_result(outcome):
    try:
        _remember_arena_duelist()
        if steam_history.finish_arena(outcome, datetime.now().strftime('%Y-%m-%d %H:%M:%S')):
            _bump_sightings_revision()
    except Exception:
        app.logger.exception('Unable to save arena Steam result')


def _cancel_pvp_encounter():
    _cancel_invasion_return_stage()
    invasion_host_window.reset()
    try:
        steam_history.cancel_pvp_encounter()
    except Exception:
        app.logger.exception('Unable to cancel Steam participant observation')
    finally:
        try:
            overlay_peer_roles.end_invasion()
        except Exception:
            app.logger.exception('Unable to clear overlay host role')


def _defense_name_key(name):
    return ''.join(c for c in normalise_ocr(name or '') if c.isalnum())


def _is_recent_defense_start_sighting(sighting):
    """Do not report the same defense start again as a generic arrival."""
    if not (fight and mode_select == 'Defense' and sighting['mode'] == 'Defense'
            and sighting['role'] == 'invader' and sighting['relation'] == 'opponent'
            and sighting['event'] == 'invaded' and 0 <= time.time() - time_start < 45):
        return False
    key = lambda value: ' '.join(unicodedata.normalize('NFKC', value or '').split()).casefold()
    return bool(opponent_name and key(opponent_name) == key(sighting['name']))


def _remember_defense_victory(name):
    now = time.monotonic()
    for key, timestamp in list(recent_defense_victories.items()):
        if now - timestamp >= 45:
            recent_defense_victories.pop(key, None)
            recent_defense_reentries.pop(key, None)
    key = _defense_name_key(name)
    if key:
        recent_defense_victories[key] = now
        recent_defense_reentries.pop(key, None)


def _remember_defense_reentry(sighting):
    """Remember a confirmed new arrival only after this run saved a death."""
    if not (fight and mode_select == 'Defense' and sighting['role'] == 'invader'
            and sighting['relation'] == 'opponent' and sighting['mode'] == 'Defense'
            and sighting['event'] == 'invaded'):
        return
    key = _defense_name_key(sighting['name'])
    previous = recent_defense_victories.get(key)
    if previous is not None and 0 <= time.monotonic() - previous < 45:
        recent_defense_reentries[key] = previous


def _recent_saved_defense_victory(key):
    """Avoid counting the same still-visible message after a tracker restart."""
    from application.init import database_capture, database_user
    from application.character_data_scope import view_character
    from application.capture_ownership import clause
    owner = view_character(None, database_user)
    with closing(sqlite3.connect(database_capture, timeout=10)) as db:
        predicate, args = clause(db, 'c', owner)
        rows = db.execute('SELECT c.id,c.name,c.victory,c.mode,c.date FROM tabel_captures c WHERE ' + predicate + ' ORDER BY c.id DESC LIMIT 30', args).fetchall()
    for _, name, victory, mode, date in decrypt_rows(rows):
        if mode != 'Defense' or str(victory) not in ('1', 'True') or _defense_name_key(name) != key:
            continue
        try:
            age = (datetime.now() - datetime.fromisoformat(str(date))).total_seconds()
        except ValueError:
            continue
        if 0 <= age < 45:
            return True
    return False


def _untracked_defense_victory(sighting, path_video_simple):
    """Record another confirmed invader without ending the current defense."""
    global mode_select, mode_detected, invasion_phase, sightings_revision
    name = sighting['name']
    key = _defense_name_key(name)
    now = time.monotonic()
    previous = recent_defense_victories.get(key)
    reentered = previous is not None and recent_defense_reentries.get(key) == previous
    if not key or (previous is not None and now - previous < 45 and not reentered):
        return False
    if fight:
        # The tracked invader still owns the in-progress defense. Their result
        # must go through handle_invasion, but another confirmed invader can
        # be recorded independently without ending or reassigning that fight.
        original_key = _defense_name_key(opponent_name)
        if mode_select != 'Defense' or not original_key or key == original_key:
            return False
    elif invasion_phase in ('search', 'loading', 'fight'):
        return False
    if not reentered and _recent_saved_defense_victory(key):
        _remember_defense_victory(name)
        return False
    with open(path_video_simple, 'rb') as image_file:
        image = b64encode(image_file.read()).decode('utf-8')
    date = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    capture_id = add_capture(name, 1, 0, 0, '—', date, 'Defense', image)
    if fight:
        add_mode_score('Defense', 1, 0, 0, 1, 0, 0, 0, 0, 0,
                       independent_victory=True, active_match_pending=True)
    else:
        add_mode_score('Defense', 1, 0, 0, 1, 0, 0, 0, 0, 0, independent_victory=True)
    session_summary.independent_victory('Defense', name)
    captures_stats.append([True, '—', date, 'Defense', name, image, '', capture_id])
    _remember_defense_victory(name)
    if not fight:
        mode_select, mode_detected, invasion_phase = 'Defense', True, 'finished'
    emit_tracking_event(correspondly_active[10] + '<br> Time: —', mode_override='Defense',
                        opponent=name, opponent_source='game', outcome='victory')
    return True


def _reset_invasion_after_connection_error():
    """Clear a finished invasion only after its event/result is recorded."""
    global mode_select, mode_detected, invasion_phase, invasion_roles_prepared
    global invasion_search_extent, invasion_search_history_id
    global invasion_return_pending, invasion_return_message, opponent_name
    _cancel_invasion_return_stage()
    invasion_host_window.reset()
    invasion_search_visibility.reset()
    invasion_phase = None
    invasion_roles_prepared = False
    invasion_search_extent = None
    invasion_search_history_id = None
    invasion_return_pending = None
    invasion_return_message = None
    opponent_name = ''
    overlay_invasion_tracker.pending.clear()
    try:
        overlay_peer_roles.end_invasion()
    except Exception:
        app.logger.exception('Unable to clear invasion roles after connection error')
    mode_select, mode_detected = 'Arena', False


def handle_invasion(text, path_video_simple, original_grey, *, secondary_text=None,
                    pvp_victory_event_id=None):
    global fight, mode_select, mode_detected, stape, time_start, time_end, time_result
    global fighter_find, fighters_exit, fighter_exit, error, want_annul
    global wait_fighter, connexion_error, mod_launch
    global invasion_phase, invasion_roles_prepared, invasion_search_extent, invasion_return_pending, invasion_return_message, invasion_return_stage, recent_invasion_no_result, opponent_name
    global invasion_failure_last_seen, invasion_connection_last_seen

    original_text = text
    sources = [value for value in (text, secondary_text) if value]
    normalized_sources = [normalise_ocr(value) for value in sources]
    text = normalise_ocr(text)
    # Catalog patterns tolerate missing OCR whitespace. Keep the semantic
    # result so the French transition does not reject a recognized message
    # just because its words were joined together by OCR.
    invasion_events = ({item['event'] for source in sources for item in classify(source, game_locale)}
                       if fight and mode_select == 'Invasion' else set())
    # A later OCR frame may recover the host name after the invasion was
    # already recognized without it. It can only complete the same live host
    # association; RoleTracker never transfers a host to a replacement peer.
    if (fight and mode_select == 'Invasion' and not opponent_name and
            "invasion d'un autre monde" in text and 'terrassez' in text and
            'hote des doigts' in text):
        match = re.search(r'terrassez\s+(.{1,80}?)\s*,\s*h[oô]te\s+des\s+doigts',
                          original_text, re.IGNORECASE | re.DOTALL)
        if match:
            opponent_name = ' '.join(match.group(1).split())
            try:
                overlay_peer_roles.observe_host(opponent_name, observed=True)
            except Exception:
                app.logger.exception('Unable to update overlay invasion host')
    connection_problem = (any('erreur de connexion' in source or 'a connection error occurred' in source
                              for source in normalized_sources)
                          or 'connection_error' in invasion_events)
    error_message = 'Une erreur de connexion est survenue.<br>Retour dans votre monde…'
    if not fight and mode_select == 'Invasion' and connection_problem and recent_invasion_no_result:
        previous = recent_invasion_no_result
        if time.monotonic() <= previous['deadline']:
            expected = previous['message']
            replacement = message_text(localize_counter(error_message, langue_select))
            if correct_invasion_no_result(previous['id'], expected, replacement):
                try:
                    pvp_terminal_events.correct_return(steam_history, previous.get('pvp_terminal_event_id'), 'connection_error')
                except Exception:
                    app.logger.exception('Unable to correct optional PvP return')
                try:
                    if steam_history.correct_pvp_no_result(previous.get('steam_event_id'), previous.get('steam'), 'Invasion'):
                        _bump_sightings_revision()
                except Exception:
                    app.logger.exception('Unable to correct Steam fight result')
                session_summary.correct_connection_error()
                recent_invasion_no_result = None
                emit_tracking_event('<!--connection-correction-->' + error_message, unexpected=True)
                invasion_connection_last_seen = time.monotonic()
                _reset_invasion_after_connection_error()
                return True
        else:
            recent_invasion_no_result = None
    host_start = re.search(r'le\s+(?:doigt\s+sanglant|(?:doigt\s+)?r[ée]fractaire)\s+(.{1,80}?)\s+a\s+envahi\s+votre\s+monde', original_text, re.IGNORECASE | re.DOTALL)
    if not fight and host_start:
        if mode_select != 'Defense':
            try:
                overlay_peer_roles.begin_defense_display()
            except Exception:
                app.logger.exception('Unable to clear previous world role presentation')
        invasion_host_window.reset()
        fight = True
        mode_select = 'Defense'
        mode_detected = True
        stape = 1
        invasion_phase = 'fight'
        opponent_name = ' '.join(host_start.group(1).split())
        recent_defense_victories.pop(_defense_name_key(opponent_name), None)
        recent_defense_reentries.pop(_defense_name_key(opponent_name), None)
        time_start = time.time()
        fighter_find = fighters_exit = fighter_exit = error = want_annul = False
        wait_fighter = connexion_error = False
        mod_launch = 0
        _begin_pvp_encounter()
        original_image = cv2.imread(path_video_simple)
        height, width = original_image.shape[:2]
        cv2.imwrite(path_start_fight, original_image[0:int(height / 3), int(width / 4):int(width - width / 4)])
        apply_score(0, 0, 0, 1, 0, 0, 1, 0, 0)
        safe_name = html.escape(opponent_name.replace(',', ' '))
        emit_tracking_event(safe_name + ' a envahi votre monde')
        sound_notifications.notify('defense_invader')
        return True
    if not fight and "vous tentez d'envahir un autre monde" in text:
        prior_mode = mode_select
        mode_select = 'Invasion'
        mode_detected = True
        is_menu = "selectionnez l'etendue" in text
        extent = None
        if not is_menu:
            extent_match = re.search(r'etend(?:ue)?\s*:\s*proches\s*(uniquement|[/,]\s*distants|et\s+distants)', text)
            if extent_match:
                extent = 'proches uniquement' if extent_match.group(1) == 'uniquement' else 'proches et distants'
        if invasion_phase != 'search' or prior_mode != 'Invasion':
            invasion_host_window.search(time.time())
        if invasion_phase != 'search':
            invasion_phase = 'search'
            invasion_failure_last_seen = None
            invasion_connection_last_seen = None
            recent_invasion_no_result = None
            invasion_search_extent = extent
            message = "Vous tentez d'envahir un autre monde"
            if extent:
                message += " · Étendue : " + extent
            emit_tracking_event('<!--search-start-->' + message)
        elif extent and extent != invasion_search_extent:
            invasion_search_extent = extent
            emit_tracking_event("<!--search-update-->Vous tentez d'envahir un autre monde · Étendue : " + extent)
        return True
    if not fight and "invasion d'un autre monde" in text and 'terrassez' not in text:
        prior_mode, prior_phase = mode_select, invasion_phase
        mode_select = 'Invasion'
        mode_detected = True
        if prior_phase != 'loading' or prior_mode != 'Invasion':
            invasion_host_window.loading(time.time(), prior_mode, prior_phase)
        if invasion_phase != 'loading':
            invasion_phase = 'loading'
            if prior_phase != 'search' or prior_mode != 'Invasion':
                invasion_connection_last_seen = None
            invasion_roles_prepared = False
            # A confirmed loading notification identifies a world transition.
            # Keep current Steam peers, but discard roles from the old world
            # before they can be displayed on participants in the new one.
            try:
                overlay_peer_roles.begin_invasion()
                overlay_invasion_tracker.pending.clear()
                invasion_roles_prepared = True
            except Exception:
                app.logger.exception('Unable to clear roles for invasion loading')
            emit_tracking_event("Invasion d'un autre monde…")
        return True
    if not fight and "invasion d'un autre monde" in text and 'terrassez' in text and 'hote des doigts' in text:
        prior_mode, prior_phase = mode_select, invasion_phase
        loading_was_detected = mode_select == 'Invasion' and invasion_phase == 'loading' and invasion_roles_prepared
        invasion_roles_prepared = False
        mode_select = 'Invasion'
        mode_detected = True
        stape = 1
        invasion_phase = 'fight'
        if prior_phase not in ('search', 'loading') or prior_mode != 'Invasion':
            invasion_connection_last_seen = None
        _cancel_invasion_return_stage()
        invasion_return_pending = None
        invasion_return_message = None
        match = re.search(r'terrassez\s+(.{1,80}?)\s*,\s*h[oô]te\s+des\s+doigts', original_text, re.IGNORECASE | re.DOTALL)
        opponent_name = ' '.join(match.group(1).split()) if match else ''
        try:
            # Loading already prepared this world. Reinitializing again could
            # erase a concurrent association made for the same invasion.
            if not loading_was_detected:
                overlay_peer_roles.begin_invasion()
                overlay_invasion_tracker.pending.clear()
            overlay_peer_roles.observe_host(opponent_name, observed=True)
        except Exception:
            app.logger.exception('Unable to identify overlay invasion host')
        time_start = time.time()
        invasion_host_window.fight(time_start, prior_mode, prior_phase)
        fight = True
        fighter_find = fighters_exit = fighter_exit = error = want_annul = False
        wait_fighter = connexion_error = False
        mod_launch = 0
        _begin_pvp_encounter()
        original_image = cv2.imread(path_video_simple)
        height, width = original_image.shape[:2]
        cv2.imwrite(path_start_fight, original_image[0:int(height / 3), int(width / 4):int(width - width / 4)])
        apply_score(0, 0, 0, 1, 0, 0, 1, 0, 0)
        safe_name = html.escape(opponent_name.replace(',', ' '))
        emit_tracking_event(('Vous avez envahi le monde de ' + safe_name) if safe_name else 'Vous avez envahi un autre monde')
        sound_notifications.notify('invasion_started')
        return True

    if not fight or mode_select not in ('Invasion', 'Defense'):
        return False
    if mode_select == 'Invasion':
        victory = (any('hote des doigts vaincu' in source and 'retour dans votre monde' in source
                       for source in normalized_sources)
                   or 'invasion_victory' in invasion_events)
        defeat = (any('vous avez peri' in source and 'retour dans votre monde' in source
                      for source in normalized_sources)
                  or 'invasion_defeat' in invasion_events)
    else:
        name = ''.join(c for c in normalise_ocr(opponent_name) if c.isalnum())
        victory = False
        for line in original_text.splitlines():
            result = re.search(r'\b(?:doigt\s+sanglant|(?:doigt\s+)?refractaire)\s+(.+?)\s+(?:est\s+mort|a\s+peri)\b', normalise_ocr(line))
            if result and name and ''.join(c for c in result.group(1) if c.isalnum()) == name:
                victory = True
                break
        defeat = 'vous avez peri' in text
    if mode_select == 'Invasion' and sum((victory, defeat, connection_problem)) > 1:
        # Two OCR readings can disagree. Do not count either result until a
        # subsequent frame identifies a consistent outcome.
        return True
    if connection_problem and not (victory or defeat):
        was_invasion = mode_select == 'Invasion'
        _cancel_invasion_return_stage()
        apply_score(0, 0, 0, 0, 0, 0, 0, 1, 0)
        _finish_pvp_result('connection_error', datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
        fight = False
        stape = 0
        connexion_error = True
        invasion_phase = 'finished'
        invasion_return_pending = None
        recent_invasion_no_result = None
        emit_tracking_event(error_message, unexpected=True)
        if was_invasion:
            invasion_connection_last_seen = time.monotonic()
            _reset_invasion_after_connection_error()
        return True
    if mode_select == 'Invasion' and not (victory or defeat):
        notices = [notice for source in sources if (notice := invasion_return_notice(source))]
        notice = max(notices, key=len) if notices else None
        if notice and (not invasion_return_message or len(notice) > len(invasion_return_message)):
            invasion_return_message = notice
        if ((any('retour dans votre monde' in source for source in normalized_sources) or notice is not None)
                and invasion_return_pending is None):
            invasion_return_pending = time.monotonic()
            try:
                # Freeze roles on the first recognized return, not after the
                # four-second wait during which Steam peers may disconnect.
                invasion_return_stage = pvp_terminal_events.stage_return(steam_history, overlay_peer_roles)
            except Exception:
                invasion_return_stage = None
                app.logger.exception('Unable to stage optional PvP return')
        # Leave time for the result to appear in the next OCR readings.
        if invasion_return_pending is not None and time.monotonic() - invasion_return_pending >= 4:
            return_receipt, invasion_return_stage = invasion_return_stage, None
            committed_return = False
            if return_receipt:
                try:
                    pvp_departure_buffer.finish_session(steam_history)
                    committed_return = pvp_terminal_events.commit_return(steam_history, return_receipt)
                except Exception:
                    app.logger.exception('Unable to commit optional PvP return')
            time_end = time.time()
            time_result = time_end - time_start
            apply_score(0, 0, 0, 0, 1, 0, 0, 0, 0)
            if committed_return:
                _, steam_event_id, steam = _finish_pvp_result('no_result', datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                                                             pvp_result_event_id=return_receipt)
            else:
                _, steam_event_id, steam = _finish_pvp_result('no_result', datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
            fight = False
            stape = 0
            invasion_phase = 'finished'
            invasion_return_pending = None
            notice = invasion_return_message or game_messages()[game_locale]['2631200']
            invasion_return_message = None
            display_notice = localize_return_notice(notice, langue_select, source_locale=game_locale)
            rendered_notice = html.escape(display_notice if display_notice is not None else display_game_text(notice), quote=False).replace('\n', '<br>')
            event_id = emit_tracking_event('<!--invasion-no-result-->' + rendered_notice)
            recent_invasion_no_result = {'id':event_id, 'deadline':time.monotonic() + 30,
                                         'message':message_text(rendered_notice),
                                         'steam_event_id':steam_event_id, 'steam':steam,
                                         'pvp_terminal_event_id':return_receipt} if event_id else None
            return True
    if victory or defeat:
        if mode_select == 'Invasion' and not victory:
            # Remember the host for display at the first confirmed result,
            # before Steam can transfer lobby ownership after the death.
            _freeze_finished_invasion_host()
        _cancel_invasion_return_stage()
        invasion_return_pending = None
        time_end = time.time()
        time_result = time_end - time_start
        invasion_finished = mode_select == 'Invasion'
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        if invasion_finished and victory:
            # The combined finalizer freezes the display, duration, and host
            # event under one role snapshot before another Steam poll can
            # change ownership. It also returns the unique Steam name, if
            # one exists, before removing the active session.
            result = _finish_pvp_result('victory', now)
            candidate_steam_name = result[0] if result and result[0] else ''
            fight = False
            stape = 0
            invasion_phase = 'finished'
        else:
            try:
                steam_history.seal_pvp_duration()
            except Exception:
                app.logger.exception('Unable to capture Steam fight duration')
            candidate_steam_name = _pvp_steam_display_name()
        game_name = (opponent_name or '').strip()
        if mode_select == 'Defense' and victory:
            _remember_defense_victory(game_name)
        steam_name = candidate_steam_name if victory and not game_name else ''
        if invasion_finished and not victory:
            # An invasion result must be frozen before encoding or writing a
            # capture: Steam can transfer lobby ownership immediately after
            # the host's death.  The counter still changes only after the
            # capture has been saved successfully.
            _finish_pvp_result('defeat', now)
            fight = False
            stape = 0
            invasion_phase = 'finished'
        with open(path_video_simple, 'rb') as image_file:
            image = b64encode(image_file.read()).decode('utf-8')
        capture_id = add_capture(opponent_name, int(victory), int(defeat), 0, str(math.ceil(time_result)), now, mode_select, image, steam_name=steam_name)
        apply_score(int(victory), int(defeat), 0, 0, 0, 0, 0, 0, 0)
        if not invasion_finished and mode_select == 'Defense' and victory and pvp_victory_event_id:
            _finish_pvp_result('victory', now, pvp_result_event_id=pvp_victory_event_id)
        elif not invasion_finished:
            _finish_pvp_result('victory' if victory else 'defeat', now)
        captures_stats.append([victory, str(math.ceil(time_result)), now, mode_select, opponent_name, image, steam_name, capture_id])
        cv2.imwrite(path_finish_fight, original_grey)
        fight = False
        stape = 0
        invasion_phase = 'finished'
        result_message = correspondly_active[10 if victory else 12] + '<br> Time: ' + str(math.ceil(time_result)) + ' s'
        if game_name or steam_name:
            emit_tracking_event(result_message, opponent=game_name or steam_name,
                                opponent_source='game' if game_name else 'steam',
                                outcome='victory' if victory else 'defeat')
        else:
            emit_tracking_event(result_message)
    return True


def _inventory_warning_notice(readings, language):
    """Accept only one unambiguous complete game notice from separate reads."""
    notices = {}
    for text in readings:
        if not text:
            continue
        for notice in inventory_limit_notifications(text, language):
            key = (notice['id'], normalise_ocr(notice.get('item') or ''))
            notices.setdefault(key, notice)
    return next(iter(notices.values())) if len(notices) == 1 else None


def _arena_steam_display_name():
    """Best-effort Steam label; a missing profile must never stop tracking."""
    try:
        _remember_arena_duelist()
        return steam_history.seal_arena_participant() or ''
    except Exception:
        app.logger.exception('Unable to read arena Steam participant')
        return ''


def _remember_arena_duelist():
    """Keep the verified arena peer for presentation after the duel ends."""
    try:
        overlay_peer_roles.remember_arena_duelist_verified(
            steam_history.active_arena_participant_id)
    except Exception:
        app.logger.exception('Unable to retain arena peer presentation')


def _stage_defense_arrivals(primary, alternate=None):
    """Keep first-reading candidates without treating them as confirmed roles."""
    try:
        overlay_peer_roles.stage_arrivals([
            sighting for text in (primary, alternate)
            for sighting in parse_sightings(text, 'Defense', True, in_combat=True)])
    except Exception:
        app.logger.exception('Unable to stage participant arrival candidates')


def _close_unresolved_defense_for_new_activity():
    """Finish a missed defense once, without guessing whether the host died."""
    global fight, stape, invasion_phase, invasion_return_pending, invasion_return_message
    global fighter_find, fighters_exit, fighter_exit, error, want_annul
    global wait_fighter, connexion_error, mod_launch
    apply_score(0, 0, 0, 0, 1, 0, 0, 0, 0)
    _finish_pvp_result('no_result', datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
    fight = False
    stape = 0
    invasion_phase = 'finished'
    invasion_return_pending = None
    invasion_return_message = None
    fighter_find = fighters_exit = fighter_exit = False
    error = want_annul = wait_fighter = connexion_error = False
    mod_launch = 0
    emit_tracking_event(correspondly_active[13], unexpected=True)


def _defense_peers_observed_empty():
    """A sustained healthy Steam absence is only a hint, never a result."""
    return defense_peer_absence.sustained(time_start)


def _defense_death_session():
    """Separate a scored defense combat from an unscored world observation."""
    if not (run_monitor and monitor_ready and not monitor_error and mode_detected and mode_select == 'Defense'):
        return None
    return time_start if fight else WAITING_DEFENSE


def _observe_defense_death(observer, frame, session, model, image_path, grey, *, detected=None, known_death=False):
    """Apply a fresh central banner only to the same defense context."""
    if observer is None:
        return
    def active():
        return session is not None and _defense_death_session() == session
    if not active():
        if (known_death and session is not None and session != WAITING_DEFENSE and
                _defense_death_session() == WAITING_DEFENSE):
            observer.combat_finished()
        else:
            observer.suspend()
        return
    if detected is None:
        detected = observer.update(frame, session, game_locale, model)
    elif not detected:
        # The central OCR runs in parallel with the notification OCR. Its
        # result may already be available without waiting for another frame.
        detected = observer.poll(session, game_locale)
    if detected:
        if active() and observer.confirmation_fresh(session, game_locale):
            if session == WAITING_DEFENSE:
                # The player can die in their own world while a cooperator is
                # present, without any invader or scored PvP combat. Preserve
                # the game's text as a neutral event, without a fight result.
                # emit_tracking_event localizes this catalog-backed key using
                # the interface language, including translated UI-only packs.
                banner = game_messages().get('frafr', {}).get('game:331305')
                if banner:
                    emit_tracking_event(html.escape(display_game_text(banner), quote=False), mode_override='Defense')
            else:
                handle_invasion('VOUS AVEZ PÉRI', image_path, grey)
                if _defense_death_session() == WAITING_DEFENSE:
                    observer.combat_finished()
        else:
            observer.suspend()


def _missing_defense_frame(observer, capture_status, overlay_blocked):
    """Keep an in-flight OCR only across a short, benign no-frame gap."""
    if observer is None:
        return
    session = _defense_death_session()
    if (isinstance(capture_status, dict) and capture_status.get('reason') == 'no_frame'
            and not overlay_blocked and session is not None):
        observer.missing_frame(session, game_locale)
    elif ((overlay_blocked or (isinstance(capture_status, dict) and capture_status.get('reason') == 'overlay'))
          and session is not None):
        observer.suspend(reason='overlay')
    else:
        observer.suspend()


def process_game_text(text_simple, path_video_simple, original_grey, notification_text=None, *, role_confirmation=None,
                      search_absence_reliable=True):
    global array_stats
    global detect_text_active
    global error
    global want_annul
    global fighter_find
    global fight
    global cant_fight
    global victory
    global defeat
    global egality
    global mod_launch
    global wait_fighter
    global stape
    global time_start
    global time_end
    global time_result
    global fighters_exit
    global fighter_exit
    global mode_select, mode_detected, invasion_phase, invasion_search_extent, invasion_search_history_id, invasion_roles_prepared, invasion_failure_last_seen, invasion_connection_last_seen
    global invasion_return_pending, invasion_return_message
    global sightings_revision, ally_summoning_last_seen, ally_summon_failure_last_seen, hunter_assistance_last_seen, hunter_assistance_last_kind, inventory_warning_seen
    global connexion_error
    # The original invasion/player detectors understand French notifications.
    # Preserve the source OCR as well: arena and on-screen capture logic still
    # consume the original language, while translated IDs supply PvP events.
    raw_notification_readings = (text_simple, notification_text)
    recognized = [classify(text, game_locale) if text else []
                  for text in raw_notification_readings]
    events_by_source = [{item['event'] for item in events} for events in recognized]
    assistance_events = set().union(*events_by_source) & {'hunter_assistance_enabled', 'hunter_assistance_disabled'}
    # Contradictory OCR readings cannot establish which setting the player
    # saw. Wait for a later unambiguous reading instead of fabricating order.
    if len(assistance_events) == 1:
        assistance_kind = next(iter(assistance_events))
        assistance_id = '2120200' if assistance_kind == 'hunter_assistance_enabled' else '2120201'
        notice = exact_hunter_notification(raw_notification_readings, game_locale, assistance_id=assistance_id)
        if notice:
            same_frame_events = set().union(*events_by_source)
            other_activity = same_frame_events & {
                'arena_started', 'arena_assembled', 'arena_waiting', 'arena_all_left',
                'arena_victory', 'arena_defeat', 'arena_draw',
                'invasion_search_near', 'invasion_search_any', 'invasion_loading',
                'invasion_started', 'invasion_failed', 'invasion_victory', 'invasion_defeat',
                'returned_to_world', 'hunter_victory', 'connection_error',
            }
            # Automatic hunter assistance applies to invasions of our own
            # world. It establishes a provisional defense mode only while
            # no mode or fight has already been identified; it does not
            # start a combat or override stronger evidence from this frame.
            if (assistance_kind == 'hunter_assistance_enabled' and
                    run_monitor and monitor_ready and not monitor_error and
                    not mode_detected and not fight and not other_activity and
                    invasion_phase not in ('search', 'search_absent', 'loading', 'fight')):
                mode_select, mode_detected = 'Defense', True
            now = time.monotonic()
            if (hunter_assistance_last_kind != assistance_kind or hunter_assistance_last_seen is None
                    or now - hunter_assistance_last_seen > 8):
                emit_tracking_event(html.escape(notice, quote=False).replace('\n', '<br>'))
            hunter_assistance_last_seen = now
            hunter_assistance_last_kind = assistance_kind
    # Inventory and connection notices can coexist in one frame. Process
    # their independent complete readings before a connection return ends
    # this pass, without combining fragments from different OCR sources.
    inventory_notice = _inventory_warning_notice(raw_notification_readings, game_locale)
    if inventory_notice:
        identifier, item = inventory_notice['id'], inventory_notice.get('item')
        key = (identifier, normalise_ocr(item or ''))
        now = time.monotonic()
        if key not in inventory_warning_seen or now - inventory_warning_seen[key] > 12:
            if identifier == 'dialogue:334520':
                notice = game_messages()['frafr'][identifier]
                emit_tracking_event(html.escape(display_game_text(notice), quote=False).replace('\n', '<br>'))
            else:
                safe_item = html.escape(item.replace(',', ' '))
                partial = ' en totalité' if identifier == 'dialogue:334511' else ''
                emit_tracking_event('Impossible d’acquérir ' + safe_item + partial + '.<br><span class="inventory-warning">Pensez à retirer une partie de cet objet de votre inventaire ou de votre stockage pour ne pas gêner la détection.</span>')
        inventory_warning_seen[key] = now
    # A connection error can occur during loading, before the invasion-start
    # notification ever marks a combat as active. Recognize the complete
    # catalogued notice from one OCR source; do not combine separate fragments
    # or manufacture a combat, result, score, or Steam encounter.
    connection_notice = any('connection_error' in events for events in events_by_source)
    if not fight and connection_notice:
        same_frame_events = set().union(*events_by_source)
        if same_frame_events & {'invasion_search_near', 'invasion_search_any', 'invasion_loading',
                                'invasion_started', 'invasion_victory', 'invasion_defeat',
                                'invasion_failed', 'defense_invaded', 'ally_summoning',
                                'ally_joined', 'arena_started', 'arena_assembled', 'arena_waiting',
                                'arena_all_left', 'arena_victory', 'arena_defeat', 'arena_draw',
                                'hunter_victory', 'player_died'}:
            # Separate OCR readings can disagree about the current activity.
            # Wait for an unambiguous frame rather than ending an unproven
            # invasion or manufacturing a result from conflicting text.
            return
        canonical_error = 'Une erreur de connexion est survenue.<br>Retour dans votre monde…'
        if mode_select == 'Invasion' and recent_invasion_no_result:
            if handle_invasion(canonical_error.replace('<br>', '\n'), path_video_simple, original_grey):
                return
        now = time.monotonic()
        known_invasion = bool(mode_detected and mode_select == 'Invasion')
        if invasion_connection_last_seen is None or now - invasion_connection_last_seen > 8:
            emit_tracking_event(canonical_error, mode_override='Invasion' if known_invasion else 'Unknown')
        invasion_connection_last_seen = now
        if mode_select == 'Invasion':
            _reset_invasion_after_connection_error()
        return
    invasion_failed = any('invasion_failed' in events for events in events_by_source)
    if invasion_failed and not fight:
        now = time.monotonic()
        if invasion_failure_last_seen is None or now - invasion_failure_last_seen > 8:
            # Failure to join is not a combat and must not create a score or
            # a participant result. A new search re-arms this notification.
            mode_select, mode_detected = 'Invasion', True
            invasion_phase, invasion_roles_prepared = None, False
            invasion_search_extent = invasion_search_history_id = None
            invasion_search_visibility.reset()
            invasion_host_window.reset()
            emit_tracking_event("Échec de l'invasion.<br>Impossible de rejoindre la session.", mode_override='Invasion')
        invasion_failure_last_seen = now
        return
    summon_failed = any('ally_summon_failed' in events for events in events_by_source)
    arena_all_left = any('arena_all_left' in events for events in events_by_source)
    if game_locale != 'frafr':
        first = game_notification_messages(text_simple or '', game_locale)
        second = game_notification_messages(notification_text or '', game_locale)
        if first:
            text_simple = (text_simple or '') + '\n' + '\n'.join(first)
        if second:
            notification_text = (notification_text or '') + '\n' + '\n'.join(second)
    sighting_primary, sighting_alternate = text_simple, notification_text
    if role_confirmation:
        # Two same-frame readings are evidence only for participant roles;
        # scoring and combat transitions keep their original primary input.
        sighting_primary = (text_simple or '') + '\n' + role_confirmation[0]
        sighting_alternate = (notification_text or '') + '\n' + role_confirmation[1]
    arena_markers = {'arena_started', 'arena_assembled', 'arena_waiting'}
    primary_arena = bool(events_by_source[0] & arena_markers)
    secondary_arena = bool(events_by_source[1] & arena_markers)
    defense_result = bool((events_by_source[0] | events_by_source[1]) &
                          {'invader_died', 'player_died', 'invasion_defeat', 'connection_error'})
    defense_result_with_new_invasion = bool(fight and mode_select == 'Defense' and defense_result and
        (events_by_source[0] | events_by_source[1]) &
        {'invasion_search_near', 'invasion_search_any', 'invasion_loading', 'invasion_started'})
    invasion_events = events_by_source[0] | events_by_source[1]
    invasion_transition = bool(invasion_events & {'invasion_loading', 'invasion_started'})
    if not invasion_transition and invasion_events & {'invasion_search_near', 'invasion_search_any'}:
        # A previous search notification can linger while the world is being
        # invaded. Only use it with a healthy, empty Steam observation. A
        # completed loading/start notice is stronger and does not rely on
        # Steam: the new world's participants may already be connected.
        invasion_transition = _defense_peers_observed_empty() if fight and mode_select == 'Defense' else False
    if fight and mode_select == 'Defense' and invasion_transition and not defense_result:
        _close_unresolved_defense_for_new_activity()
    conflicting_invasion = bool(invasion_events & {
        'invasion_search_near', 'invasion_search_any', 'invasion_loading', 'invasion_started',
    }) or "vous tentez d'envahir un autre monde" in normalise_ocr(
        '\n'.join(text or '' for text in raw_notification_readings)).replace('’', "'")
    if not fight and invasion_phase in ('search', 'search_absent') and not conflicting_invasion and (
            arena_all_left or ((primary_arena or secondary_arena) and not defense_result)):
        # A confirmed different activity invalidates the remembered search,
        # rather than letting it leak across world transitions.
        invasion_phase = None
        invasion_search_extent = None
        invasion_search_history_id = None
        invasion_search_visibility.reset()
        invasion_host_window.reset()
    if (primary_arena or secondary_arena) and not defense_result:
        if fight and mode_select == 'Defense':
            # A complete, catalogued arena notification identifies a new
            # activity even if the preceding defense result was missed.
            # Close the earlier combat without inventing its outcome.
            _close_unresolved_defense_for_new_activity()
        # The arena detector below historically reads only the main OCR text.
        # Use a separately recognized second reading when it is the only one
        # that contains a complete arena notification.
        if not fight and secondary_arena and not primary_arena:
            text_simple = (text_simple or '') + '\n' + (notification_text or '')
    combined_ocr = normalise_ocr((text_simple or "") + "\n" + (notification_text or "")).replace("’", "'")
    in_other_world = ((fight and mode_select in ('Invasion', 'Arena')) or
                      (mode_select == 'Invasion' and invasion_phase in ('loading', 'fight')))
    if run_monitor and not in_other_world:
        # Freeze the candidate snapshot at the first readable notification;
        # a later Steam arrival must not erase that evidence while OCR confirms.
        _stage_defense_arrivals(sighting_primary, sighting_alternate)
    elif run_monitor and fight and mode_detected and mode_select == 'Invasion':
        try:
            overlay_peer_roles.stage_arrivals([
                sighting for text in (sighting_primary, sighting_alternate)
                for sighting in parse_sightings(text, 'Invasion', True, in_combat=True)])
        except Exception:
            app.logger.exception('Unable to stage invasion participant arrivals')
    role_ocr = normalise_ocr((sighting_primary or '') + '\n' + (sighting_alternate or ''))
    if run_monitor and not in_other_world and 'a envahi votre monde' in role_ocr:
        # This explicit notification identifies an invader even before the
        # tracking mode has been established. Keep it separate from tracking
        # decisions and require the same OCR confirmation as other sightings.
        # An invasion or arena already in progress is a different world: a
        # co-invader there is not evidence that our world is being defended.
        try:
            arrivals = overlay_invasion_tracker.observe(sighting_primary, sighting_alternate, 'Defense', True, in_combat=True)
            for arrival in arrivals:
                if arrival['role'] == 'invader' and arrival['event'] == 'invaded':
                    overlay_peer_roles.observe(arrival)
                    _capture_live_defense_roles()
        except Exception:
            app.logger.exception('Unable to identify overlay invader')
    search_visible = "vous tentez d'envahir un autre monde" in combined_ocr
    search_context = invasion_phase in ('search', 'search_absent') and not fight
    search_resumed = (search_context and search_absence_reliable and search_visible
                      and invasion_search_visibility.awaiting_visible)
    if invasion_search_visibility.observe(search_context, search_visible, time.monotonic(),
                                           absence_reliable=search_absence_reliable):
        # A missing OCR reading cannot prove that matchmaking was cancelled:
        # the same game notice can reappear while one search is still running.
        # Resume the search and its existing history entry, but start a fresh
        # lobby-evidence window because its ownership may have changed.
        invasion_host_window.search(time.time())
        invasion_phase = 'search'
    elif invasion_phase == 'search' and invasion_search_visibility.absence_confirmed:
        invasion_host_window.reset()
        # A sustained reliable absence ends the active search for combat
        # logic, but preserves its history identity until the next evidence.
        invasion_phase = 'search_absent'
    elif invasion_phase == 'search_absent' and search_visible:
        # A gap or focus change made the apparent absence inconclusive.
        if search_absence_reliable:
            invasion_host_window.search(time.time())
        else:
            invasion_host_window.reset()
        invasion_phase = 'search'
    elif invasion_phase == 'search' and search_resumed:
        # A search seen after a focus change can begin a fresh lobby-evidence
        # window even when its history entry remains the same.
        invasion_host_window.search(time.time())
    if summon_failed:
        now = time.monotonic()
        if ally_summon_failure_last_seen is None or now - ally_summon_failure_last_seen > 8:
            emit_tracking_event("Impossible d'invoquer l'allié.")
        ally_summon_failure_last_seen = now
    if "invocation de l'allie" in combined_ocr and not (fight and mode_select in ("Invasion", "Arena")):
        now = time.monotonic()
        if ally_summoning_last_seen is None or now - ally_summoning_last_seen > 8:
            if not fight:
                mode_select = "Defense"
                mode_detected = True
            emit_tracking_event("Invocation de l’allié…")
        ally_summoning_last_seen = now
    confirmed_defense_deaths = []
    # Keep an identified game template only with the matching pending hunter
    # sighting and this exact world. A noisy second OCR frame may confirm the
    # name without retaining the original wording.
    try:
        stage_templates = getattr(sighting_tracker, 'stage_hunter_templates', None)
        world_context = getattr(overlay_peer_roles, 'hunter_notice_context', None)
        if callable(stage_templates) and callable(world_context):
            stage_templates(hunter_notification_templates(raw_notification_readings, game_locale),
                            (game_locale, world_context()))
    except Exception:
        app.logger.exception('Unable to stage optional hunter notification template')
    for sighting in sighting_tracker.observe(sighting_primary, sighting_alternate, mode_select, mode_detected, in_combat=fight):
        exact_hunter_arrival = None
        if sighting.get('role') == 'hunter' and sighting.get('event') == 'joined':
            if sighting.get('_hunter_game_ambiguous'):
                continue
            template = sighting.get('_hunter_game_template')
            exact_hunter_arrival = (template.replace('<?joinName?>', sighting.get('name', ''))
                                    if isinstance(template, str) else
                                    exact_hunter_notification(raw_notification_readings, game_locale,
                                                              name=sighting.get('name')))
            if exact_hunter_arrival is None:
                # Do not record a player from an incomplete or ambiguous OCR
                # phrase, nor replace it with a guessed game notification.
                continue
        is_invader_death = sighting.get('role') == 'invader' and sighting.get('event') == 'died'
        is_cooperator_death = (sighting.get('role') == 'cooperator' and sighting.get('event') == 'died'
                               and sighting.get('mode') == 'Invasion' and sighting.get('relation') == 'opponent')
        is_participant_death = (sighting.get('event') == 'died' and
                                sighting.get('role') in ('invader', 'ally', 'hunter', 'cooperator') and
                                sighting.get('mode') in ('Invasion', 'Defense'))
        recorded = None
        if is_participant_death:
            departure_marker = pvp_departure_buffer.begin_death()
            death_snapshot = {}
            try:
                # Deduplicate first, then snapshot roles before observe()
                # retires the defeated invader's existing binding.
                clear_recorded_sighting_identity()
                recorded = record_sighting(sighting)
                if recorded and run_monitor:
                    death_id, death_at = str(uuid.uuid4()), time.time()
                    if is_invader_death:
                        _record_defense_death(sighting, recorded_sighting_identity(),
                                              event_id=death_id, occurred_at=death_at)
                    elif is_cooperator_death:
                        _record_invasion_cooperator_death(sighting, recorded_sighting_identity(),
                                                           event_id=death_id, occurred_at=death_at)
                    accepted_pvp = _record_pvp_participant_death(sighting, recorded_sighting_identity(), death_id, death_at,
                                                                  captured=death_snapshot)
                    if (accepted_pvp and sighting.get('mode') == 'Defense'
                            and sighting.get('role') == 'invader'
                            and sighting.get('relation') == 'opponent'):
                        name = ''.join(char for char in normalise_ocr(sighting.get('name') or '') if char.isalnum())
                        if name:
                            confirmed_defense_deaths.append((name, death_id))
            except Exception:
                recorded = False
                app.logger.exception('Unable to record player sighting')
            finally:
                # Unknown or ambiguous victim: suppress nearby exits instead
                # of manufacturing a second, possibly identical event.
                pvp_departure_buffer.finish_death(steam_history, departure_marker,
                                                  death_snapshot.get('subject_steam_id'))
        elif sighting.get('event') in ('left', 'dismissed', 'completed'):
            try:
                # The name binding may be retired by observe() below, so
                # freeze a confirmed departure before updating the overlay.
                recorded = record_sighting(sighting)
                if recorded and run_monitor and mode_detected:
                    pvp_departure_buffer.stage_confirmed(steam_history, overlay_peer_roles,
                                                         mode_select, sighting)
            except Exception:
                recorded = False
                app.logger.exception('Unable to stage optional player departure')
        if run_monitor:
            try:
                overlay_peer_roles.observe(sighting)
                _capture_live_defense_roles()
            except Exception:
                app.logger.exception('Unable to update overlay player role')
        try:
            if sighting['role'] == 'ally' and not fight:
                mode_select = 'Defense'
                mode_detected = True
            if recorded is None:
                recorded = record_sighting(sighting)
            if recorded:
                _remember_defense_reentry(sighting)
                _bump_sightings_revision()
                role = {'ally': 'Allié', 'cooperator': 'Allié adverse',
                        'hunter': 'Chasseur', 'invader': 'Envahisseur'}[sighting['role']]
                if sighting['role'] == 'invader' and sighting['relation'] == 'coinvader':
                    role = 'Autre envahisseur'
                role += {'joined': ' arrivé', 'summoning': ' en cours d’invocation',
                         'left': ' reparti', 'dismissed': ' renvoyé dans son monde', 'died': ' mort', 'invaded': ' arrivé'}.get(sighting['event'], ' observé')
                if (sighting['role'] == 'invader' and sighting['relation'] == 'opponent'
                        and sighting['mode'] == 'Defense' and sighting['event'] == 'invaded'):
                    message = html.escape(sighting['name'].replace(',', ' ')) + ' a envahi votre monde'
                elif exact_hunter_arrival is not None:
                    message = html.escape(exact_hunter_arrival, quote=False).replace('\n', '<br>')
                elif sighting['role'] == 'hunter' and sighting['event'] == 'completed':
                    message = ("Son objectif accompli, le Chasseur " + html.escape(sighting['name']) +
                               " s'en est retourné dans son monde.")
                else:
                    message = role + ' : ' + html.escape(sighting['name'].replace(',', ' '))
                if not _is_recent_defense_start_sighting(sighting):
                    if (fight and mode_select == 'Defense' and sighting['mode'] == 'Defense' and sighting['role'] == 'invader'
                            and sighting['relation'] == 'opponent' and sighting['event'] == 'invaded'):
                        sound_notifications.notify('defense_invader')
                    if sighting['mode'] == 'Unknown':
                        emit_tracking_event(message, mode_override='Unknown')
                    else:
                        emit_tracking_event(message)
                if sighting['role'] == 'invader' and sighting['event'] == 'died' and sighting['relation'] != 'coinvader':
                    _untracked_defense_victory(sighting, path_video_simple)
        except Exception:
            app.logger.exception('Unable to record player sighting')
    # A legacy defense score may refer to exactly one separately confirmed
    # invader death in this same OCR processing pass. Carry its UUID only
    # when the game name matches the tracked opponent without ambiguity.
    defense_event_id = None
    if fight and mode_select == 'Defense' and opponent_name:
        target = _defense_name_key(opponent_name)
        matches = [ident for name, ident in confirmed_defense_deaths if name == target]
        if target and len(matches) == 1:
            defense_event_id = matches[0]
    defense_event_kwargs = {'pvp_victory_event_id': defense_event_id} if defense_event_id else {}
    def resume_invasion_after_defense_result():
        # Two readings from the same frame can show the old result and the
        # new activity. Process the confirmed result first, then replay only
        # the reading containing the new catalogued invasion notification.
        if not defense_result_with_new_invasion or mode_select != 'Defense':
            return
        result_events = invasion_events & {'invader_died', 'player_died', 'invasion_defeat', 'connection_error'}
        if fight and result_events == {'invader_died'} and invasion_transition:
            # A different invader may have died without resolving the
            # tracked opponent. That independent result was already handled
            # above; the confirmed new activity still closes the old fight.
            _close_unresolved_defense_for_new_activity()
        if fight:
            return
        for index, source in enumerate((text_simple, notification_text)):
            if source and events_by_source[index] & {'invasion_search_near', 'invasion_search_any',
                                                     'invasion_loading', 'invasion_started'}:
                if handle_invasion(source, path_video_simple, original_grey):
                    return
    if fight and mode_select == 'Invasion':
        # Keep readings separate so fragments from different sources cannot
        # combine into a victory, defeat, or connection error.
        handle_invasion(text_simple or '', path_video_simple, original_grey,
                        secondary_text=notification_text or '')
        return
    if notification_text and handle_invasion(notification_text, path_video_simple, original_grey, **defense_event_kwargs):
        if search_visible and not search_absence_reliable and not fight and invasion_phase == 'search':
            invasion_search_visibility.suspend()
            invasion_host_window.reset()
        if fight and mode_select in ('Invasion', 'Defense'):
            handle_invasion(text_simple, path_video_simple, original_grey, **defense_event_kwargs)
        resume_invasion_after_defense_result()
        return
    if handle_invasion(text_simple, path_video_simple, original_grey, **defense_event_kwargs):
        resume_invasion_after_defense_result()
        if search_visible and not search_absence_reliable and not fight and invasion_phase == 'search':
            invasion_search_visibility.suspend()
            invasion_host_window.reset()
        return
    if not fight and (arena_all_left or any(kmp_search(detect_text_active[i], text_simple) != -1 for i in (0, 3, 7, 13))):
        invasion_host_window.reset()
        if invasion_phase == 'search_absent':
            invasion_phase = None
            invasion_search_extent = None
            invasion_search_history_id = None
            invasion_search_visibility.reset()
        if mode_select != 'Arena':
            try:
                overlay_peer_roles.begin_arena()
            except Exception:
                app.logger.exception('Unable to clear overlay roles for arena')
        mode_select = 'Arena'
        mode_detected = True
    
    startReady = True
    if kmp_search(detect_text_active[13], text_simple) != -1 and ( kmp_search(detect_text_active[9], text_simple) != -1 and (kmp_search(detect_text_active[1], text_simple) != -1 or kmp_search(detect_text_active[2], text_simple) != -1)):
        startReady = False
        
    if kmp_search(detect_mod_active[0], text_simple) != -1 and kmp_search(detect_text_active[13], text_simple) != -1 and kmp_search(detect_text_active[3], text_simple) != -1:
       startReady = False

    if startReady == True:
      
        
        if mode_select == 'Arena' and (arena_all_left or kmp_search(detect_text_active[11], text_simple) != -1):
            # The game can abort assembly before a duel has started. Record
            # that departure once, without inventing a fight or its duration.
            if fighters_exit or fighter_exit:
                return
            started = fight
            mode_detected = True
            fighters_exit = True
            fighter_find = False
            cant_fight = False
            fight = False
            wait_fighter = False
            want_annul = False
            stape = 0
            mod_launch = 0
            message = correspondly_active[1]
            if started:
                time_end = time.time()
                time_result = time_end - time_start
                apply_score(0, 0, 0, 0, 0, 1, 0, 0, 0)
                _finish_arena_result('opponent_left')
                message += "<br> Time: " + str(math.ceil(time_result - 5)) + " s"
            emit_tracking_event(message, unexpected=True)
            return
        
        # A lobby error cannot end a duel. Otherwise the next start would
        # collide with the active character match still held in SQLite.
        if not fight and not cant_fight and kmp_search(detect_text_active[10], text_simple) != -1:
            cant_fight = True
            fight = False
            wait_fighter = False
            want_annul = False
            stape = 0
            mod_launch = 0
            emit_tracking_event(correspondly_active[2])
        
        if kmp_search(detect_text_active[8], text_simple) != -1 and connexion_error == False and time.time() - time_start >= 8 and fight == True:
            # ERROR DE CONNEXION
            time_end = time.time()
            time_result = time_end - time_start
            connexion_error = True
            wait_fighter = False
            want_annul = False
            mod_launch = 0
            fight = False
            stape = 0
            apply_score(0, 0, 0, 0, 0, 0, 0, 1, 0)
            _finish_arena_result('connection_error')
            emit_tracking_event(correspondly_active[3]+"<br> Time: "+ str(math.ceil(time_result - 5))+" s", unexpected=True)
        
        if kmp_search(detect_text_active[7], text_simple) != -1 and wait_fighter == False:
            # EN ATTENTE DE JOUEURS
            if fight == False:
                emit_tracking_event(correspondly_active[4])
                fighter_exit = False
                fighters_exit = False
                wait_fighter = True
                want_annul = False
                mod_launch = 1
                stape += 1
                
                path_exemple_template = os.path.join(base_dir, 'template_notif.jpg') 
                original_image = cv2.imread(path_video_simple)
                exemple_template = cv2.imwrite(path_exemple_template, original_image)
            else:
                fight = False
                mod_launch = 0
                connexion_error = True
                wait_fighter = False
                want_annul = False
                fight = False
                stape = 0
                apply_score(0, 0, 0, 0, 1, 0, 0, 0, 0)
                _finish_arena_result('no_result')
                emit_tracking_event(correspondly_active[13], unexpected=True)
        if kmp_search(detect_text_active[3], text_simple) != -1 and fighter_find == False:
            if fight == False:
                emit_tracking_event(correspondly_active[8])
                fighter_exit = False
                fighters_exit = False
                fighter_find = True
                sound_notifications.notify('arena_assembled')
                error = False
                want_annul = False
                mod_launch = 1
                wait_fighter = False
                stape += 1
            else:
                fight = False
                mod_launch = 0
                connexion_error = True
                wait_fighter = False
                want_annul = False
                fight = False
                stape = 0
                apply_score(0, 0, 0, 0, 1, 0, 0, 0, 0)
                _finish_arena_result('no_result')
                emit_tracking_event(correspondly_active[13], unexpected=True)
        if (kmp_search(detect_text_active[0], text_simple) != -1 or kmp_search(detect_text_active[13], text_simple) != -1) and fight == False:
        #    début du combat
            # If the assembly notification was missed, the confirmed start
            # is the fallback; never play both for the same duel.
            try:
                apply_score(0, 0, 0, 1, 0, 0, 1, 0, 0)
            except ArenaMatchAlreadyActive:
                # The score transaction rolled back. Reattach only to the same
                # character and preserve the original Steam session and image.
                fight = True
                stape = max(1, stape)
                fighter_find = fighters_exit = fighter_exit = False
                wait_fighter = want_annul = cant_fight = connexion_error = False
                mod_launch = 0
                return
            if not fighter_find:
                sound_notifications.notify('arena_assembled')
            fight = True
            fighter_find = False
            fighters_exit = False
            fighter_exit = False
            error = False
            want_annul = False
            wait_fighter = False
            connexion_error = False
            mod_launch = 0
            stape += 1
            time_start = time.time()
            try:
                overlay_peer_roles.begin_arena()
                steam_history.begin_arena()
            except Exception:
                app.logger.exception('Unable to associate arena Steam participants')
            original_image = cv2.imread(path_video_simple)
         
            start_fight = cv2.imwrite(path_start_fight, original_image)
            emit_tracking_event(correspondly_active[9])
 
        elif (kmp_search(detect_text_active[1], text_simple) != -1 or kmp_search(detect_text_active[2], text_simple) != -1) and fight == True and time.time() - time_start >= 8 :
            # VICTORY
            mod_launch = 0
            fight = False
            error = False
            wait_fighter = False
            time_end = time.time()
            time_result = time_end - time_start
           
            if stape >= 1:
                now = datetime.now()
                steam_name = _arena_steam_display_name()
                # 
                
                with open(path_start_fight, "rb") as f:
                    image_binary = f.read()
                    image = b64encode(image_binary).decode("utf-8")
                    capture_id = add_capture("", 1, 0, 0, str(math.ceil(time_result - 5)), str(now.strftime("%Y-%m-%d %H:%M:%S")), mode_select, image, steam_name=steam_name)
                apply_score(1, 0, 0, 0, 0, 0, 0, 0, 0)
                try:
                    if steam_history.finish_arena('victory', now.strftime('%Y-%m-%d %H:%M:%S')):
                        _bump_sightings_revision()
                except Exception:
                    app.logger.exception('Unable to save arena Steam result')
                stape = 0
                captures_stats.append([True, str(math.ceil(time_result - 5)), str(now.strftime("%Y-%m-%d %H:%M:%S")), mode_select, '', image, steam_name, capture_id])
                
                
                finish_fight = cv2.imwrite(path_finish_fight, original_grey)
                result_message = correspondly_active[10]+"<br> Time: "+ str(math.ceil(time_result - 5))+" s"
                if steam_name:
                    emit_tracking_event(result_message, opponent=steam_name, opponent_source='steam', outcome='victory')
                else:
                    emit_tracking_event(result_message)
            else:
                
                emit_tracking_event(correspondly_active[11]+"<br> Time: "+ str(math.ceil(time_result - 5))+" s", unexpected=True)
            time_start = time.time()
            time_end = time.time()
        
            
        
        elif (kmp_search(detect_text_active[9], text_simple) != -1 or kmp_search(detect_text_active[14], text_simple) != -1) and fight == True and time.time() - time_start >= 8 :
            # DEFEAT
            mod_launch = 0
            fight = False
            error = False
            wait_fighter = False
            time_end = time.time()
            time_result = time_end - time_start
          
            if stape >= 2:
                now = datetime.now()
                steam_name = _arena_steam_display_name()
                
                
                with open(path_start_fight, "rb") as f:
                    image_binary = f.read()
                    image = b64encode(image_binary).decode("utf-8")
                    capture_id = add_capture("", 0, 1, 0, str(math.ceil(time_result - 5)), str(now.strftime("%Y-%m-%d %H:%M:%S")), mode_select, image, steam_name=steam_name)
                apply_score(0, 1, 0, 0, 0, 0, 0, 0, 0)
                try:
                    if steam_history.finish_arena('defeat', now.strftime('%Y-%m-%d %H:%M:%S')):
                        _bump_sightings_revision()
                except Exception:
                    app.logger.exception('Unable to save arena Steam result')
                stape = 0
                captures_stats.append([False, str(math.ceil(time_result - 5)), str(now.strftime("%Y-%m-%d %H:%M:%S")), mode_select, '', image, steam_name, capture_id])
                
            
                finish_fight = cv2.imwrite(path_finish_fight, original_grey)
                result_message = correspondly_active[12]+"<br> Time: "+ str(math.ceil(time_result - 5))+" s"
                if steam_name:
                    emit_tracking_event(result_message, opponent=steam_name, opponent_source='steam', outcome='defeat')
                else:
                    emit_tracking_event(result_message)
            time_start = time.time()
            time_end = time.time()
        elif kmp_search(detect_text_active[15], text_simple) != -1  and fight == True :    
            # elif (kmp_search(detect_text_active[15], text_simple) != -1 or kmp_search(detect_text_active[16], text_simple) != -1) and fight == True :
            # EGALITY
            mod_launch = 0
            fight = False
            error = False
            wait_fighter = False
            time_end = time.time()
            time_result = time_end - time_start
      
            if stape >= 2:
                now = datetime.now()
                steam_name = _arena_steam_display_name()
                
                
                with open(path_start_fight, "rb") as f:
                    image_binary = f.read()
                    image = b64encode(image_binary).decode("utf-8")
                    capture_id = add_capture("", 0, 0, 1, str(math.ceil(time_result - 5)), str(now.strftime("%Y-%m-%d %H:%M:%S")), mode_select, image, steam_name=steam_name)
                apply_score(0, 0, 1, 0, 0, 0, 0, 0, 0)
                try:
                    if steam_history.finish_arena('draw', now.strftime('%Y-%m-%d %H:%M:%S')):
                        _bump_sightings_revision()
                except Exception:
                    app.logger.exception('Unable to save arena Steam result')
                stape = 0
                captures_stats.append([None, str(math.ceil(time_result - 5)), str(now.strftime("%Y-%m-%d %H:%M:%S")), mode_select, '', image, steam_name, capture_id])
                
            
                finish_fight = cv2.imwrite(path_finish_fight, original_grey)
                result_message = correspondly_active[20]+"<br> Time: "+ str(math.ceil(time_result - 5))+" s"
                if steam_name:
                    emit_tracking_event(result_message, opponent=steam_name, opponent_source='steam', outcome='draw')
                else:
                    emit_tracking_event(result_message)
            time_start = time.time()
            time_end = time.time()
        if kmp_search(detect_text_active[12], text_simple) != -1 and fighter_exit == False and fight == True:
            # LE COMBATANT X A QUITTER LA PARTIE
            fighter_exit = True
            cant_fight = False
            fight = False
            wait_fighter = False
            want_annul = False
            stape = 0
            mod_launch = 0
            time_end = time.time()
            time_result = time_end - time_start
            apply_score(0, 0, 0, 0, 0, 1, 0, 0, 0)
            _finish_arena_result('opponent_left')
            emit_tracking_event(correspondly_active[0]+"<br> Time: "+ str(math.ceil(time_result - 5))+" s", unexpected=True)
            




#      ___  ___   _____   __   _   _   _____   _____   _____   
#     /   |/   | /  _  \ |  \ | | | | |_   _| /  _  \ |  _  \  
#    / /|   /| | | | | | |   \| | | |   | |   | | | | | |_| |  
#   / / |__/ | | | | | | | |\   | | |   | |   | | | | |  _  /  
#  / /       | | | |_| | | | \  | | |   | |   | |_| | | | \ \  
# /_/        |_| \_____/ |_|  \_| |_|   |_|   \_____/ |_|  \_\ 





def monitor(ocr_executor, death_observer=None):
    global capture_session, death_observer_diagnostic
    death_observer_diagnostic = death_observer if isinstance(death_observer, DefenseDeathObserver) else None
    capture_session = capture_backend.CaptureSession(capture_backend.load())
   

    now = datetime.now()
    emit_tracking_event("Let's gooo ! [ "+str(now.strftime("%Y-%m-%d %H:%M:%S"))+" ]", show_in_overlay=False)
    global count
    global count_limit
    global cout_total
    global cout_max_limit
    global newpath_folder
    global run_monitor, monitor_ready
    global capture, capture_revision
    global preview_notification_box, preview_notification_version
    global game_detected, game_running, steam_overlay_open, capture_available
    global langue_select
    global mod_launch
    global mode_select
    global connexion_error
    global wait_fighter
    global want_annul
    global stape
    global fight
    global monitor_user_img
    global monitor_user_lvl
    base_dir = str(image_dir())
    monitor_ready = bool(run_monitor)
    with preview_condition:
        preview_condition.notify_all()
    
    # path__runes = os.path.join(base_dir, 'runes.jpg') 
    # path_icon_runes = os.path.join(base_dir, 'icon_runes.png')  
    # icon_runes = cv2.imread(path_icon_runes, cv2.IMREAD_GRAYSCALE)
     
    was_game_visible = False
    overlay_detector = steam_overlay.OverlayDetector()
    participant_verifier = game_ocr.ParticipantNotificationVerifier()
    last_preview_key = None
    last_preview_box = None
    last_preview_pixels = None
    while(True):
        # Do not stop from the Store checker thread: a result handler may set
        # fight=False before it has finished writing the capture and score.
        if _finish_consent_stop() or _stop_for_pending_store_update():
            return
        if count < count_limit and run_monitor == True:
            # Process consecutive frames as soon as the previous analysis ends.
            
            # A game can appear or move after tracking starts. Keep the last
            # usable screen while it is minimized or temporarily unavailable.
            update_game_display(apply_geometry=False)

            windows = pygetwindow.getAllWindows()
            window_titles = [(window, window.title) for window in windows]
            elden_find = any("ELDEN RING™" in title for _, title in window_titles)
            game_running = elden_find

            # Windows may temporarily hide game windows on the secure desktop.
            # Only probe the screen if a running combat would otherwise be
            # terminated; retry until accessible, then recheck the windows.
            if fight and (not elden_find or
                          (mode_select == 'Arena' and (time.time() - time_start) - 1 >= 190)):
                screenshot_with_retry()
                windows = pygetwindow.getAllWindows()
                window_titles = [(window, window.title) for window in windows]
                elden_find = any("ELDEN RING™" in title for _, title in window_titles)
                game_running = elden_find

            if (fight == True and mode_select == 'Arena' and (time.time() - time_start) - 1 >= 190) or (fight == True and elden_find == False):
                    fight = False
                    mod_launch = 0
                    connexion_error = True
                    wait_fighter = False
                    want_annul = False
                    fight = False
                    stape = 0
                    if elden_find == False: 
                        apply_score(0, 0, 0, 0, 0, 0, 0, 0, 1)
                        if mode_select == 'Arena':
                            _finish_arena_result('game_closed')
                        else:
                            _finish_pvp_result('game_closed', datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
                        emit_tracking_event(correspondly_active[21], unexpected=True)
                        mode_select = 'Arena'
                    else:
                        apply_score(0, 0, 0, 0, 1, 0, 0, 0, 0)
                        _finish_arena_result('no_result')
                        emit_tracking_event(correspondly_active[13], unexpected=True)
            
            game_windows = [(window, title) for window, title in window_titles if 'ELDEN RING' in title.upper()]
            foreground_hwnd = get_foreground_window()
            game_in_foreground = bool(game_windows) and get_window_text(foreground_hwnd) == "ELDEN RING™"
            if not game_in_foreground and invasion_phase in ('search', 'search_absent') and not fight:
                # This must happen even if no frame is captured while the game
                # is hidden; an absence cannot span an unobserved focus change.
                invasion_search_visibility.suspend()
                # The player may have started a different attempt while the
                # window was hidden; older lobby ownership is no longer safe.
                invasion_host_window.reset()
            game_hwnd = next((window._hWnd for window, title in game_windows if title == "ELDEN RING™"), None)
            overlay_window = bool(game_hwnd and not game_in_foreground and
                                  steam_overlay.is_steam_overlay_window(foreground_hwnd, game_hwnd))
            steam_overlay_open = overlay_detector.update(foreground_hwnd if game_in_foreground else None,
                                                         overlay_window=overlay_window)
            # Pause immediately on a candidate overlay, before confirmation.
            captured_frame = capture_session.capture(game_hwnd, active_capture_display,
                                                      overlay_detector.capture_blocked)
            captured_at = time.monotonic() if captured_frame is not None else None
            capture_available = captured_frame is not None
            if capture_available:
                _use_capture_geometry(captured_frame)
                was_game_visible = True
        
                if game_detected == False:
                    with preview_condition:
                        game_detected = True
                        preview_condition.notify_all()
                if game_detected:
                   
                    
                    if monitor_user_img == True or monitor_user_lvl == True:
                        sub_monitor(captured_frame.image)
                    # Remember the exact defense that was active when this
                    # frame was acquired. Never attach a late banner to a
                    # defense that started during its notification OCR.
                    defense_frame_session = (_defense_death_session()
                                             if not overlay_detector.capture_blocked else None)
                    defense_frame = None
                    if defense_frame_session is not None and death_observer is not None:
                        if captured_frame.backend == 'wgc':
                            defense_frame = game_frame_for_death(captured_frame, None, None)
                        elif captured_frame.backend == 'screen' and capture_display.foreground_game(game_hwnd):
                            defense_frame = game_frame_for_death(captured_frame, active_capture_display,
                                                                 capture_display.window_state(game_hwnd))
                        if defense_frame is None:
                            defense_frame_session = None
                    # Schedule the central OCR immediately on this frame.
                    # Its decision is applied only after the normal OCR so
                    # a simultaneous confirmed notification has priority.
                    game_model = game_language.LANGUAGES[game_locale][1]
                    death_detected = None
                    if defense_frame_session is not None and defense_frame is not None:
                        death_detected = death_observer.update(defense_frame, defense_frame_session,
                                                               game_locale, game_model,
                                                               captured_at=captured_at)
                    
             
            
            
                    path_video_simple = os.path.join(base_dir, 'simple_'+str(count)+'.jpg') 
                    path_notif_simple = os.path.join(base_dir, 'simple_notif_'+str(count)+'.jpg')       
                  
                    img_simple = capture_display.tracker_crop(captured_frame.image)
                    # Result handling still needs this file; preview and OCR
                    # reuse the bytes without reading it back from disk.
                    image_binary = capture_display.write_tracker_frame(img_simple, path_video_simple)
                    original_grey = cv2.imdecode(np.frombuffer(image_binary, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
                    if original_grey is None:
                        raise ValueError('Unable to decode captured game frame')
                    image_b64 = b64encode(image_binary).decode('utf-8')
                    # Deliver this image immediately; recognition will annotate
                    # only this revision, without sending the image twice.
                    preview_revision = _publish_preview_frame(image_b64, None)
                    #Extract text from image
                    ocr_data = game_ocr_data_config()
                    frame_manual = notification_manual_mode
                    frame_locked = None if frame_manual else notification_locked_bounds
                    # Search the central capture only until automatic detection
                    # has fixed a zone; manual and locked modes read that zone.
                    frame_bounds = notification_bounds if frame_manual else (frame_locked or (0.0, 1.0))
                    crop_box = notification_region.crop_box(*img_simple.size, frame_bounds)
                    notification_image = img_simple.crop(crop_box)
                    notification_grey = cv2.cvtColor(np.array(notification_image.convert('RGB')), cv2.COLOR_RGB2GRAY)
                    text_simple, positioned = recognize_game_frame(notification_grey, game_model, ocr_data, reader=ocr_executor)
                    detected_box = None
                    events = []
                    try:
                        combined = text_simple
                        events = classify(combined, game_locale)
                        preview_key = (_notification_event_identity(game_locale, True, events), img_simple.size, frame_bounds) if events else None
                        same_pixels = bool(events and preview_key == last_preview_key and last_preview_box and
                                           last_preview_pixels is not None and
                                           np.array_equal(_preview_box_pixels(original_grey, last_preview_box), last_preview_pixels))
                        if _notification_localization_needed(events, game_locale, frame_manual, frame_locked) or (events and not same_pixels):
                            located = locate_notification_crop(positioned, notification_grey, img_simple.height, crop_box[1], game_locale)
                            if located:
                                last_preview_key, last_preview_box = preview_key, located.get('box')
                                last_preview_pixels = _preview_box_pixels(original_grey, last_preview_box) if last_preview_box else None
                                if not frame_manual and frame_locked is None:
                                    _auto_lock_notification(located, bool(events))
                                _remember_notification_event(image_b64, combined, game_locale, located['bounds'], located['lines'])
                            else:
                                last_preview_key, last_preview_box, last_preview_pixels = None, None, None
                        elif not events:
                            last_preview_key, last_preview_box, last_preview_pixels = None, None, None
                        if events and preview_key == last_preview_key and last_preview_box:
                            detected_box = last_preview_box
                    except Exception:
                        # The optional automatic zone and preview must not interrupt tracking.
                        app.logger.exception('Unable to prepare notification event preview')
                    _publish_preview_box(preview_revision, detected_box)
                    role_confirmation = None
                    in_other_world = ((fight and mode_select in ('Invasion', 'Arena')) or
                                      (mode_select == 'Invasion' and invasion_phase in ('loading', 'fight')))
                    if not in_other_world:
                        # The optional second OCR read can overlap another
                        # Steam arrival: keep the first reading's candidates.
                        _stage_defense_arrivals('\n'.join(game_notification_messages(text_simple or '', game_locale)))
                    elif fight and mode_detected and mode_select == 'Invasion':
                        # Freeze the initial Steam snapshot before an optional
                        # second read can overlap a new peer connection.
                        try:
                            overlay_peer_roles.stage_arrivals([
                                sighting for text in game_notification_messages(text_simple or '', game_locale)
                                for sighting in parse_sightings(text, 'Invasion', True, in_combat=True)])
                        except Exception:
                            app.logger.exception('Unable to stage invasion participant arrivals')
                    if not in_other_world or (fight and mode_detected and mode_select == 'Invasion'):
                        role_confirmation = participant_verifier.confirm(
                            events, game_locale, notification_grey,
                            lambda image: recognize_game_frame(image, game_model, ocr_data,
                                                               reader=ocr_executor, optional=True)[0],
                            primary_text=text_simple)
                    process_game_text(text_simple, path_video_simple, original_grey, role_confirmation=role_confirmation,
                                      search_absence_reliable=game_in_foreground)
                    # Notification results have priority over a simultaneous
                    # central banner. Only apply a fresh, independently read
                    # death to the same still-active defense.
                    _observe_defense_death(death_observer, defense_frame, defense_frame_session,
                                           game_model, path_video_simple, original_grey,
                                           detected=death_detected,
                                           known_death=(any(item.get('event') in ('player_died', 'invasion_defeat')
                                                            for item in events) or
                                                        'vous avez peri' in normalise_ocr(text_simple or '')))
                
                # try:
                #     # Result(text_simple, "")
                #         correspondly(text_simple, originalImage)              
                        
                
                # except:
                #     prunt("/!\ ERROR ! Merci de vous arreter /!\\")
                #     print("/!\ ERROR! Please stop ! ERROR ! Merci de vous arreter /!\\")
                        
                       
                
                if count == count_limit:
                    cv2.destroyAllWindows()
                    break
            else:
                _missing_defense_frame(death_observer, capture_session.status,
                                       overlay_detector.capture_blocked)
                last_preview_key, last_preview_box, last_preview_pixels = None, None, None
                with preview_condition:
                    if game_detected:
                        game_detected = False
                        if preview_notification_box is not None:
                            preview_notification_box = None
                            preview_notification_version += 1
                        preview_condition.notify_all()
                # A black foreground frame can be a loading transition. Keep
                # the notification armed if the game actually disappears next.
                if was_game_visible and capture_session.status.get('reason') != 'screen_blank':
                    was_game_visible = False
                    if game_running and not overlay_detector.capture_blocked:
                        tracker_notifications.notify('game_hidden')
                time.sleep(.05)
                
                
        else:
            cv2.destroyAllWindows()
            break
        if count == count_limit - 1 :
            count = 0 
        count+=1
        cout_total+=1
    
    



user_img_tampo = ""
def sub_monitor(frame=None):
                    
                        global user_img_tampo
                        global monitor_user_img
                        global monitor_user_lvl
                        
                    
                        user_img_tampo = ""
                        base_dir = str(image_dir())
                        path_user_img = os.path.join(base_dir, 'user.jpg')  
                        path_user_lvl = os.path.join(base_dir, 'user_lvl.jpg')  
                        path_user_img_panel = os.path.join(base_dir, 'user_panel.jpg')  
                        # path_user_img = '/Video/user.jpg'
                        
                        width_crop_left = 3
                        width_crop_right = 4
                        height_crop_top = 2
                        height_crop_bottom = 4
                    
                        if frame is not None:
                            frame.save(path_user_img_panel)
                        else:
                            screenshot_with_retry(path_user_img_panel)
                        img_user_panel = Image.open(path_user_img_panel)
                        left = int(width_screen / width_crop_left )
                        top = int(height_screen / height_crop_top)
                        right = int(width_screen)
                        bottom = int(height_screen - (height_screen / 4))
                        img_user_panel = img_user_panel.crop((left, top, right, bottom))
                        img_user_panel.save(path_user_img_panel, 'JPEG', optimize=True, quality=100)   
                        
                        text_user = pytesseract.image_to_string(img_user_panel, lang=game_language.LANGUAGES[game_locale][1], config=game_ocr_data_config())
                     
                        if (text_user.find(_game_correspondence()[19]) != -1 or text_user.find(_game_correspondence()[22]) != -1) and monitor_user_img == True:
                            
                                width_crop_left = 2
                                width_crop_right = 4.5
                                height_crop_top = 3
                                height_crop_bottom = 2.5

                                
                                if frame is not None:
                                    frame.save(path_user_img)
                                else:
                                    screenshot_with_retry(path_user_img)
                                img_user = Image.open(path_user_img)
                                left = int(width_screen / width_crop_left)
                                top = int(height_screen / height_crop_top)
                                right = int(width_screen - (width_screen / width_crop_right))
                                bottom = int(height_screen - (height_screen / height_crop_bottom))
                                img_user = img_user.crop((left, top, right, bottom))
                                img_user.save(path_user_img, 'JPEG', optimize=True, quality=100)  
                                
                            
                                user = load_user()[0]
                                tampo_base64 = user[6]
                                with open(path_user_img, "rb") as f:
                                    image_binary_bis = f.read()
                                    image_b64_bis = b64encode(image_binary_bis).decode("utf-8")
                                    if tampo_base64 != image_b64_bis and image_b64_bis != "":
                                
                                        user_img_tampo = image_b64_bis
                                        monitor_user_img = False
                                        
                        if (text_user.find(_game_correspondence()[19]) != -1 or text_user.find(_game_correspondence()[22]) != -1) and monitor_user_lvl == True:
                        
                            width_crop_left = 5
                            height_crop_top = 2.5
                            width_crop_right = 2.4
                            height_crop_bottom = 2.1
                            
                            if frame is not None:
                                frame.save(path_user_lvl)
                            else:
                                screenshot_with_retry(path_user_lvl)
                            img_lvl = Image.open(path_user_lvl)
                            left = int(width_screen / width_crop_left)
                            top = int(height_screen / height_crop_top)
                            right = int(width_screen / width_crop_right)
                            bottom = int(height_screen / height_crop_bottom)
                            img_lvl = img_lvl.crop((left, top, right, bottom))
                            img_lvl.save(path_user_lvl, 'JPEG', optimize=True, quality=100)
                            
                            text_lvl = pytesseract.image_to_string(img_lvl, lang=game_language.LANGUAGES[game_locale][1], config=game_ocr_data_config())
                            number = ""
                            for char in text_lvl:
                                if char.isdigit():
                                    number += char
                            number = int(number)
                           
                            if number < 714 and number > 0:
                                user_img_tampo = str(number)
                                monitor_user_lvl = False
                      
                          
                                
                                     
                                
_profile_candidate_lock = threading.Lock()
_profile_candidate = None


@app.route('/profile-capture', methods={'POST'})
def capture_profile():
    global _profile_candidate
    import secrets
    from application import init
    from application import character_profiles
    action = request.form.get('action')
    if action == 'read':
        try:
            selected = character_profiles.selected(init.database_user)
            selected_id = selected['id'] if selected else None
        except (OSError, sqlite3.Error, character_profiles.CharacterProfileError):
            return jsonify(request='error', reason='character_selection_changed'), 409
        try:
            image = capture_display.capture_profile_frame()
            if image is None:
                return jsonify(request='waiting')
            candidate = profile_capture.read(image, game_language.LANGUAGES[game_locale][1],
                                             expected_name=selected.get('name') if selected else None)
        except (OSError, pytesseract.TesseractError):
            app.logger.exception('Unable to read character profile')
            return jsonify(request='error'), 503
        if not candidate:
            return jsonify(request='waiting')
        token = secrets.token_urlsafe(32)
        with _profile_candidate_lock:
            _profile_candidate = (token, time.monotonic(), candidate, selected_id)
        return jsonify(request='success', token=token, profile=candidate)
    if action == 'save':
        token = request.form.get('token', '')
        with _profile_candidate_lock:
            candidate = _profile_candidate
            if not candidate or not token.isascii() or len(token) > 100 or time.monotonic() - candidate[1] > 300 or not secrets.compare_digest(token, candidate[0]):
                return jsonify(request='error'), 400
            profile = candidate[2]
            selected_id = candidate[3]
            try:
                with closing(sqlite3.connect(init.database_user, timeout=10)) as db, db:
                    db.execute('BEGIN IMMEDIATE')
                    selected = character_profiles._selection(db)
                    current_id = selected[0] if selected else None
                    if current_id != selected_id:
                        raise character_profiles.CharacterProfileError('character_selection_changed')
                    if selected_id:
                        character_profiles.save_captured_avatar(db, selected_id, profile)
                    else:
                        db.execute('UPDATE tabel_user SET name=?, base64=?, userLevel=? WHERE id=1',
                                   (encrypt_value(profile['name']), encrypt_value(profile['avatar']), encrypt_value(profile['level'])))
            except character_profiles.CharacterProfileError as error:
                _profile_candidate = None
                return jsonify(request='error', reason=error.code), 409
            except sqlite3.Error:
                return jsonify(request='error', reason='profile_unavailable'), 503
            _profile_candidate = None
        return jsonify(request='success', profile=profile)
    return jsonify(request='error'), 400


@app.route("/monitor_user", methods={"POST"})
def monitor_user():
    
    global monitor_user_img
    global user_img_tampo
    global monitor_user_lvl
    # Legacy capture reads avatar or level independently and cannot confirm
    # which game character produced it. Use the reviewed complete capture for
    # character-specific profiles, while preserving old installations.
    from application import character_profiles, init
    try:
        if character_profiles.selected(init.database_user):
            return jsonify(request='error', reason='character_profile_capture_required'), 409
    except (OSError, sqlite3.Error, character_profiles.CharacterProfileError):
        return jsonify(request='error', reason='character_selection_changed'), 409
    mod_select = request.form.get("mode")
    if mod_select == "img_avatar":
        if monitor_user_img == False and user_img_tampo == "":
            monitor_user_img = True
        user = load_user()[0]
        tampo_base64 = user[6]
        if tampo_base64 != user_img_tampo and user_img_tampo != "":
            update_user_image(user_img_tampo)
            result = user_img_tampo
            user_img_tampo = ""
            return jsonify({"request": "success", "interval":result}) 
        else:
            return jsonify({"request": "success", "interval":""}) 
    elif mod_select == "img_lvl": 
        if monitor_user_lvl == False and user_img_tampo == "":
            monitor_user_lvl = True
        if user_img_tampo != "":
            monitor_user_lvl = False
            update_user_level(user_img_tampo)
            result = user_img_tampo
            user_img_tampo = ""
            return jsonify({"request": "success", "interval":result}) 
        else:
            return jsonify({"request": "success", "interval":""}) 
           
 
                                   
                                
@app.route("/updateNotify", endpoint="updateNotify", methods={"POST"})
def update_notification_region():
    top = request.form.get("top")
    bottom = request.form.get("bottom")
    settings = load_settings()[0]
   
    update_settings(settings[1], settings[2], settings[3], str(top), str(bottom), settings[6])
    return jsonify({"request": "success", "settings": settings})
