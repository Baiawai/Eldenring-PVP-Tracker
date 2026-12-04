"""Brief synthetic event benchmark; no real profile, image or Steam I/O.

Run from the repository root with the project's Python interpreter. Results are one
sample per scenario, not an end-to-end or real-game latency measurement.
"""
import sys, os, time, types, webbrowser, re, json, tempfile, statistics
from pathlib import Path
from contextlib import ExitStack
from unittest.mock import patch
import numpy as np
ROOT=Path(__file__).resolve().parents[2]; sys.path.insert(0,str(ROOT))
temporary = tempfile.TemporaryDirectory(prefix='elden-event-benchmark-', ignore_cleanup_errors=True)
os.environ['APPDATA']=temporary.name
from application import runtime_paths
images=Path(temporary.name)/'images'; images.mkdir(); runtime_paths.image_dir=lambda: images
image=images/'frame.jpg'; image.write_bytes(b'synthetic')
webbrowser.open_new=lambda *a,**k: True
module=types.ModuleType('__main__'); module.__file__=str(ROOT/'ELDENRING_Tracker.py'); module.__dict__['__name__']='isolated_benchmark'; sys.modules['__main__']=module
exec(compile(Path(module.__file__).read_bytes(),module.__file__,'exec'),module.__dict__)
from application import functions as f, init, player_sightings
from application.overlay_peer_roles import RoleTracker
from application.defense_peer_absence import DefensePeerAbsence
from application import locale_catalog as loc
init.create_tables()
f.path_start_fight = str(image)
f.path_finish_fight = str(images / 'finish.jpg')
catalog=loc.messages()['frafr']; loc.classify('aucun message','frafr')
grey=np.zeros((12,12),dtype=np.uint8)
real_db=f.record_detection; real_emit=f.emit_tracking_event
real_db('Initialisation synthétique', 'Arena')
records=[]; emits=[]
def timed_db(*a,**k):
    start=time.perf_counter_ns()
    try: return real_db(*a,**k)
    finally: records.append((time.perf_counter_ns()-start)/1e6)
def timed_emit(*a,**k):
    start=time.perf_counter_ns()
    try: return real_emit(*a,**k)
    finally: emits.append((time.perf_counter_ns()-start)/1e6)
def reset(event):
    f.game_locale='frafr'; f.langue_select='fra'
    f.mode_select, f.mode_detected, f.fight = 'Arena',False,False
    f.invasion_phase=None
    if event.startswith(('ally_','defense_','hunter_','cooperator_','invader_')):
        f.mode_select,f.mode_detected,f.fight='Defense',True,True
    if event.startswith('invasion_') or event in ('connection_error','returned_to_world'):
        f.mode_select,f.mode_detected,f.fight='Invasion',True,event in ('invasion_victory','invasion_defeat','connection_error','returned_to_world')
        f.invasion_phase='fight' if f.fight else 'loading'
    if event.startswith('arena_'):
        f.mode_select,f.mode_detected,f.fight='Arena',True,event in ('arena_victory','arena_defeat','arena_draw','arena_all_left')
    if event=='player_died': f.mode_select,f.mode_detected,f.fight='Defense',True,True
    f.time_start=time.time()-20; f.run_monitor=True; f.monitor_ready=True; f.monitor_error=False
    f.opponent_name='Synthetic'; f.hunter_assistance_last_seen=None; f.hunter_assistance_last_kind=None
    f.invasion_failure_last_seen=f.invasion_connection_last_seen=None
    f.invasion_return_pending=f.invasion_return_message=None
    f.invasion_return_stage=f.recent_invasion_no_result=None
    f.invasion_roles_prepared=False; f.invasion_search_extent=None; f.invasion_search_history_id=None
    f.sighting_tracker=player_sightings.SightingTracker(); f.overlay_invasion_tracker=player_sightings.SightingTracker(); f.overlay_peer_roles=RoleTracker(); f.defense_peer_absence=DefensePeerAbsence(); f.invasion_search_visibility.reset()
    f.fighter_find=f.fighters_exit=f.fighter_exit=False
    f.error=f.want_annul=f.wait_fighter=f.connexion_error=False; f.mod_launch=0; f.stape=2
with ExitStack() as stack:
    for name in ('_capture_live_defense_roles','_stage_defense_arrivals','_begin_pvp_encounter','apply_score'):
        stack.enter_context(patch.object(f,name))
    stack.enter_context(patch.object(f,'_finish_pvp_result',return_value=('',None,None)))
    stack.enter_context(patch.object(f.sound_notifications,'notify'))
    stack.enter_context(patch.object(f,'record_detection',side_effect=timed_db))
    stack.enter_context(patch.object(f,'emit_tracking_event',side_effect=timed_emit))
    stack.enter_context(patch.object(f.cv2,'imread',return_value=np.zeros((12,12,3),dtype=np.uint8)))
    stack.enter_context(patch.object(f.cv2,'imwrite',return_value=True))
    stack.enter_context(patch.object(f,'add_capture',return_value=1))
    stack.enter_context(patch.object(f.steam_history,'seal_pvp_duration'))
    stack.enter_context(patch.object(f.steam_history,'finish_arena',return_value=False))
    stack.enter_context(patch.object(f,'_pvp_steam_display_name',return_value=''))
    stack.enter_context(patch.object(f,'_arena_steam_display_name',return_value=''))
    results=[]
    for event, ids in loc._EVENTS.items():
        sample=next((catalog[i] for i in ids if i in catalog),None)
        if sample is None: continue
        text=re.sub(r'<\?[A-Za-z][A-Za-z0-9_]*\?>','Testeur',sample)
        classification=[]
        for _ in range(3):
            start=time.perf_counter_ns()
            recognized=loc.classify(text,'frafr')
            classification.append((time.perf_counter_ns()-start)/1e6)
        reset(event); records.clear(); emits.clear(); before=(f.mode_select,f.mode_detected,f.fight,f.invasion_phase); error=None
        start=time.perf_counter_ns()
        try: f.process_game_text(text,str(image),grey,notification_text=text)
        except Exception as e: error=type(e).__name__
        ms=(time.perf_counter_ns()-start)/1e6; after=(f.mode_select,f.mode_detected,f.fight,f.invasion_phase)
        results.append(dict(event=event,classification_ms=round(statistics.median(classification),3),recognized=any(x['event']==event for x in recognized),process_ms=round(ms,3),emit_ms=[round(x,3) for x in emits],db_ms=[round(x,3) for x in records],before=before,after=after,error=error))
    print(json.dumps(results,ensure_ascii=False))
