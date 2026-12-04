"""Runs an astro_dwarf_session "program" (dwarf_session.start_dwarf_session())
for a given DwarfSession, exposing live, thread-safe progress state for a
NiceGUI page to poll and display.

Deliberately does NOT pre-compute an expected step list: start_dwarf_
session()'s internal branching (auto_focus vs infinite_focus, calibration's
five sub-steps, goto_solar vs goto_manual, wait-for-completion steps...) is
non-trivial, and some step keys (e.g. "step_1a") are reused for more than
one distinct action within a single run. Mirroring that branching here to
predict the steps ahead of time would be a second copy of that logic,
liable to silently drift out of sync with the real one whenever dwarf_
session.py changes. Instead, this appends each step to a live log AS it
actually happens, in real execution order - a strictly more honest source
of truth, and this module never needs updating when the step sequence in
dwarf_session.py changes.

Threading note: start_dwarf_session() is synchronous and can run for
HOURS (a real astro capture session). It runs via run.io_bound() wrapped
in a detached background task (nicegui.background_tasks.create) rather
than awaited directly - the caller must not block waiting for it. The
progress_callback it invokes therefore runs on a WORKER THREAD, not the
UI's event loop: it only mutates this module's plain, thread-safe state
objects, never touches a NiceGUI element directly. The UI polls that
state via its own ui.timer instead (same pattern as connection_health.py
and every other background operation in this app).

NAMING NOTE: `dwarf_session.py` here is astro_dwarf_session's own
top-level scheduler/session-orchestration module (start_dwarf_session(),
STEP_DESCRIPTIONS) - NOT dwarf_python_api.lib.dwarf_session (the
DwarfSession/DwarfManager registry classes used everywhere else in this
UI). Same base name, two unrelated modules in two different packages -
easy to mix up when skimming imports.

COMMAND SLOT: start_dwarf_session() sends MANY individual commands
internally over the course of a run (goto, calibration, camera setup,
capture, wait-for-completion...), all on the same session.client_
instance - but none of that internal traffic goes through connection_
health.py's try_acquire_command_slot(). Without holding that slot for
the WHOLE run, connection_health's periodic active check (or its own
auto-reconnect, or a user clicking a manual action on the session page)
could send a GET_DEVICE_STATE_INFO - or worse - concurrently with a
step the program is mid-way through, hitting the exact
client_instance.command race documented in connection_health.py's
CONCURRENCY NOTE. start_run() therefore claims the slot up front and
holds it for the run's entire duration (released in _run_blocking()'s
finally, whether the run succeeds, fails, or is stopped) - this also
means connection_health's health check and any manual action correctly
back off / report "device busy" while a program is running, which is
the right behaviour anyway, not just a side effect.

FILE LIFECYCLE (ToDo/Current/Done/Error): astro_dwarf_scheduler.py's own
check_and_execute_commands() is what normally moves a session's JSON
file between these folders and updates its id_command bookkeeping
(process/result/message/starting_date/processed_date/dwarf/
exposure_actual/gain_actual/ir_actual) as it runs it - but THAT function
is never called here; this module calls start_dwarf_session() directly
instead. Without replicating that bookkeeping, a program run from this
UI would execute correctly but its file would just sit in ToDo forever,
and pages/programs.py's Results tab (which only scans Done/Error) would
never see it. _update_process_status()/_move_to_current()/
_finalize_to_done()/_finalize_to_error() below port that exact logic
field-for-field from astro_dwarf_scheduler.py, rather than inventing a
new bookkeeping scheme - a file produced by either path looks the same.

MAX_RETRIES (user-found bug, Sep 2026): the program's own
id_command.max_retries field was silently unused everywhere - astro_
dwarf_scheduler.py HAS a retry_procedure() that reads it and re-runs a
failed session up to that many times, but that function is never
actually called anywhere in that file either (start_dwarf_session() is
called directly, bypassing it) - confirmed dead code in the upstream
project, not something broken by this port. Implemented properly here
instead: _run_blocking() below wraps start_dwarf_session() in its own
retry loop reading max_retries directly, since this module never went
through astro_dwarf_scheduler.py's orchestration anyway."""
from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from nicegui import background_tasks, run

import dwarf_python_api.lib.my_logger as log
import dwarf_session as astro_dwarf_session
from dwarf_session import STEP_DESCRIPTIONS
from dwarf_python_api.lib.dwarf_session import get_manager

from dwarf_python_api.get_config_data import config_to_dwarf_id_str
from dwarf_python_api.lib.dwarf_session_socket import get_client_status
from dwarf_python_api.lib.dwarf_utils import perform_read_camera_params_http_v3
from dwarf_python_api.lib.dwarf_utils import perform_is_camera_actually_busy
from dwarf_python_api.lib.dwarf_utils import perform_read_astro_stacking_status_v3

from components import connection_health
from components.json_files import write_json_atomic
from components.session_dirs import session_dirs_for
from components.site_time import session_now, site_from_timestamp


@dataclass
class StepEvent:
    key: str
    label: str
    status: str  # "success" | "failed"
    seq: int


@dataclass
class RunState:
    dwarf_uid: str
    program: dict | None = None  # raw program dict - kept so a force-stop
                                 # (check_stuck_runs) can finalize the Current->Error
                                 # file move even if this run's own worker thread
                                 # never gets back to its finally block to do so
    current_path: str | None = None   # Current-dir file path for this run, if any
    last_saved_path: str | None = None  # absolute path of the Done/Error file this
        # run last wrote - set by both _run_blocking()'s own finalization AND
        # check_stuck_runs()'s _force_stop(), so a later reconciliation
        # (reconcile_after_reconnect(), see below) can find and correct it
        # without recomputing dirs/filenames from scratch.
    running: bool = True
    stop_event: threading.Event = field(default_factory=threading.Event)
    stop_requested: bool = False  # user-requested Sep 2026
    steps: list[StepEvent] = field(default_factory=list)
    error: str | None = None
    finished_ok: bool | None = None  # None while running, True/False once done
    program_name: str = ""  # user-requested (Sep 2026): shown by program_section.py's
    # simplified "running" view regardless of HOW the run was started (a
    # direct upload here, or a relaunch from pages/programs.py's Scripts/
    # Results tabs) - populated once in start_run() from the program's
    # own id_command.description, not tracked separately by each caller.
    shots_taken: int | None = None  # user-requested Sep 2026: same numbers
    shots_stacked: int | None = None  # _capture_shots_result() writes into
    # id_command (for the Results tab's card - see pages/programs.py),
    # mirrored here too so program_section.py's LIVE view can show them
    # right after a run finishes without re-reading the just-written
    # Done/Error JSON file back off disk.
    # Same mirroring, for exposure/gain (user-reported Sep 2026: these
    # were missing from program_section.py's own live/just-finished
    # view - "expo, gain et count total se sont pas affiches dans les
    # infos en cours" - _capture_actual_camera_settings() already wrote
    # them onto id_command, just never got mirrored here like shots_
    # taken/stacked were). "Count total" itself doesn't need a new
    # field - requested_count_tele/requested_count_wide below already
    # cover that.
    exposure_actual: str = ""
    gain_actual: str = ""
    # A megastack's stack so far (components/megastack.py): its thumbnail
    # on the Dwarf, re-read when preview_version (the images stacked)
    # changes - "" for a capture
    preview_url: str = ""
    preview_version: int = 0
    # Filled LIVE from on_progress()'s own "Exposure:"/"Gain:"/"IR
    # Filter:" parsing below (user-requested Sep 2026: "les parametres
    # affiches ne sont pas bon, il se rafraichissent juste a la fin" -
    # program_section.py's own display, and watch_device.py's Dwarf-II-
    # during-capture fallback, both want a value available THROUGH the
    # run, not just once _capture_actual_camera_settings() runs at the
    # very end) - a plain live echo of what dwarf_session.py itself
    # just configured, not a fresh device read like the end-of-run
    # mirroring above.
    ir_filter_actual: str = ""
    end_time_display: str = ""  # "" when no scheduled end time was set for this run
    # user-reported Sep 2026: the device's own progress notification
    # carries a total_count field, but dwarf_python_api only logs it
    # (websockets_utils.py) and never stores it - current_count
    # (confusingly cached as "takePhotoCount"/"takeWidePhotoCount") is
    # the only number that survives into get_client_status(), and it's
    # "captured so far", not the target. The target IS available here
    # though - it's simply what the program itself asked for
    # (setup_camera/setup_wide_camera's own "count" field) - so
    # device_card.py's capturing banner and pages/watch_device.py read
    # it from here instead of needing a dwarf_python_api change.
    #
    # Kept as TWO separate fields, one per camera (user-reported Sep
    # 2026, second report: a single shared field applied to whichever
    # camera actually ran, wrongly showed "0/20" on the OTHER camera
    # too - e.g. Wide showing a target of 20 it was never actually
    # asked to shoot, just because Tele's setup_camera.count was 20 and
    # this field didn't distinguish which section was do_action=True) -
    # each defaults to "" when that camera's do_action is False, so a
    # camera that was never part of this run shows no total at all.
    requested_count_tele: str = ""
    requested_count_wide: str = ""
    force_stopped: bool = False  # set by check_stuck_runs()._force_stop() - lets a
        # stuck _run_blocking() call that eventually unblocks anyway (late, after the
        # stale event loop was torn down) recognize its result is stale: it must not
        # overwrite the forced-failure outcome with a late "success", nor release a
        # slot a LATER operation (auto_reconnect, a new run...) may have since
        # legitimately acquired.

# One RunState per dwarf_uid - a given device can only run one program at
# a time (mirrors astro_dwarf_scheduler.py's own one-session-at-a-time
# model). Kept even after completion so the final step log/result stays
# visible until the user starts a new run or navigates away.
_runs: dict[str, RunState] = {}


def _update_process_status(
    program: dict,
    status: str,
    *,
    result: bool | None = None,
    message: str | None = None,
    session=None,
) -> None:
    """Field-for-field port of astro_dwarf_scheduler.py's own
    update_process_status() - same semantics, including the fact that
    passing status="done" always sets id_command['process']="done"
    regardless of whether the run actually succeeded (the real outcome
    lives in 'result'/'message', not 'process') - that's the existing
    convention, not something introduced here."""
    command = program["command"]["id_command"]
    command["process"] = status
    if result is not None:
        command["result"] = result
    if message:
        command["message"] = message
    # Site time (components/site_time.py) - same clock as the program's
    # own date/time, so realStart/realEnd line up with it.
    now = session_now(session).strftime("%Y-%m-%d %H:%M:%S")
    if status == "pending":
        command["starting_date"] = now
    if status == "done":
        command["processed_date"] = now


def _write_json(path: str, data: dict) -> None:
    write_json_atomic(path, data)


def _capture_actual_camera_settings(id_command: dict, session, is_wide: bool = False) -> None:
    """Best-effort, mirrors astro_dwarf_scheduler.py's own try/except
    around this HTTP read - it may simply be unavailable, not worth
    failing an otherwise-successful run over.

    is_wide (user-reported Sep 2026: "je n'ai rien pour wide" - this
    used to always read cameras[0], which is the TELE camera's own
    params (see components/camera_stream.py's own cam_id mapping:
    0=Tele, 1=Wide) - so a Wide-only program's actual exposure/gain
    never showed up anywhere, on the dashboard OR the Programs page,
    silently reading the WRONG camera's settings instead of failing
    loudly)."""
    try:
        camera_settings = perform_read_camera_params_http_v3(mode_id=2, session=session)
        cam_index = 1 if is_wide else 0
        active_cam = (
            camera_settings.get("cameras", {}).get(cam_index)
            if isinstance(camera_settings, dict)
            else None
        )
        if active_cam:
            ir_cut_value = active_cam.get("filterType")
            if ir_cut_value is not None:
                ir_mapping = {0: "Vis", 1: "Astro Filter", 2: "DUAL Band"}
                id_command["ir_actual"] = ir_mapping.get(ir_cut_value, f"Unknown({ir_cut_value})")
            exposure_info = active_cam.get("exposure") or {}
            gain_info = active_cam.get("gain") or {}
            id_command["exposure_actual"] = exposure_info.get("name")
            id_command["gain_actual"] = gain_info.get("value")
    except Exception:
        pass


def _capture_eq_solving_result(id_command: dict, session) -> None:
    """User-requested Sep 2026: "ajouter une trace visible si l'eq est
    demande" in the final program JSON, alongside ir_actual/exposure_
    actual/gain_actual - azi_err/alt_err are cached on the client
    (websockets_utils.py) after start_polar_align()'s own response,
    read here the same "best-effort, after a successful run" way as
    _capture_actual_camera_settings() above. Only written when EQ
    Solving actually ran during this session - the cache being
    populated at all (None otherwise) already implies that, without
    needing a separate "was eq_solving requested" check here."""
    try:
        full_status = get_client_status(session).get("fullStatus", {})
        azi_err = full_status.get("eqAziErr")
        alt_err = full_status.get("eqAltErr")
        if azi_err is not None and alt_err is not None:
            id_command["eq_azimut_error"] = f"{azi_err:.4f}"
            id_command["eq_altitude_error"] = f"{alt_err:.4f}"
    except Exception:
        pass


def _capture_shots_result(id_command: dict, session) -> None:
    """User-requested Sep 2026: "est ce que le nombre images et
    stackees sont presentes dans le Jason final" - shotsTaken/
    shotsStacked, alongside eq_azimut_error/eq_altitude_error above,
    same best-effort read from the client's own live-tracked counters
    (websockets_utils.py), updated throughout the run from
    CMD_NOTIFY_PROGRESS_CAPTURE_RAW_LIVE_STACKING notifications - not
    re-fetched from the device's own album listing after the fact.

    Tries the tele/mosaic/wide counter pairs in turn and uses whichever
    is non-zero - a session only ever populates ONE of these three
    (matching perform_waitEndAstroPhoto()'s own routing by
    takePhotoStarted/takeWidePhotoStarted), so this reads correctly
    regardless of which kind of capture the program actually ran,
    without needing the caller to already know which one to check."""
    try:
        full_status = get_client_status(session).get("fullStatus", {})
        for count_key, stacked_key in (
            ("takeMosaicCount", "takeMosaicStacked"),
            ("takeWidePhotoCount", "takeWidePhotoStacked"),
            ("takePhotoCount", "takePhotoStacked"),
        ):
            count = full_status.get(count_key)
            stacked = full_status.get(stacked_key)
            if count:
                id_command["shots_taken"] = count
                id_command["shots_stacked"] = stacked
                return
    except Exception:
        pass


def _set_dwarf_field(id_command: dict, session) -> None:
    dwarf_model_id = getattr(session.config, "dwarf_model_id", None)
    if dwarf_model_id:
        id_command["dwarf"] = f"D{config_to_dwarf_id_str(dwarf_model_id)}"
    else:
        id_command["dwarf"] = "Unknown"


def get_run_state(dwarf_uid: str) -> RunState | None:
    return _runs.get(dwarf_uid)


def resolve_active_camera_is_tele(dwarf_uid: str, full_status: dict) -> bool:
    """Which camera (Tele vs Wide) is behind the current capture - for
    displays that need to pick between the two cameras' stats/streams
    (components/device_card.py's capturing banner, components/
    camera_stream.py's dashboard thumbnail; user-requested Sep 2026 to
    share this one spot rather than duplicate it a third time).

    Prefers RunState (set by start_run() from the program's own
    setup_camera/setup_wide_camera do_action - known instantly,
    independent of anything the device itself reports, so it can't
    inherit any device-side staleness). Falls back to the device's own
    takePhotoStarted/takeWidePhotoStarted flags only when no RunState
    exists (e.g. a capture started outside this app's own
    scheduler_runner) - safe to trust for that fallback since
    dwarf_python_api v3.0.8 fixed the device-side bug that could
    otherwise leave takePhotoStarted reading True during a Wide-only
    capture, stale from an earlier Tele one that session. Defaults to
    Tele when nothing usable is available at all."""
    run_state = get_run_state(dwarf_uid)
    if run_state and run_state.requested_count_wide and not run_state.requested_count_tele:
        return False
    if run_state and run_state.requested_count_tele:
        return True
    if full_status.get("takeWidePhotoStarted") and not full_status.get("takePhotoStarted"):
        return False
    return True


def is_running(dwarf_uid: str) -> bool:
    state = _runs.get(dwarf_uid)
    return bool(state and state.running)


def program_capturing(session) -> bool:
    """A program runs on this Dwarf and is in its capture step. The run
    holds the command slot for its whole duration, but while it captures
    it only reads the cached status (dwarf_session.py's
    _wait_for_astro_end(), no command of its own until its end time or a
    stop), so a light switch or the preview source can be sent then
    without the slot instead of reporting the device busy all night."""
    if not is_running(session.dwarf_uid) or not getattr(session, "is_connected", False):
        return False
    full_status = get_client_status(session).get("fullStatus") or {}
    return bool(full_status.get("takePhotoStarted") or full_status.get("takeWidePhotoStarted"))


# Generous safety ceiling (user-agreed Sep 2026, after a confirmed real
# incident) - deliberately loose: a single program's capture step is
# allowed to run essentially all night, since a long winter night in a
# temperate/high latitude can mean 14-16+ hours of real darkness, and
# someone may well want one very long single-target integration in one
# program, not just short mosaic tiles. This only needs to be shorter
# than "an entire day", to still catch a genuinely stuck/leaked thread
# (see check_stuck_runs()'s own docstring) rather than cap any
# realistic legitimate capture.
_MAX_RUN_SECONDS = 20 * 3600


def check_stuck_runs() -> None:
    """Background watchdog (app.timer, astro_dwarf_ui.py) - user-agreed
    Sep 2026, after a confirmed real-world incident: a disconnect
    during an active capture (the ORIGINAL trigger for that specific
    case is now fixed - see dwarf_python_api's result_notification_
    messages() and its own reset_timeout comment) left scheduler_
    runner.start_run() holding the command slot forever, because the
    thread blocked inside it never returned - dwarf_python_api's
    send_socket_message() busy-waits on future_cnx.done(), which can
    spin forever if session.event_loop was torn down while that future
    was still pending. That stuck thread ALSO permanently blocked every
    other operation on the device (health_check, any later start_run
    attempt, everything) until the whole app was restarted - "un
    blocage complet n'est pas permis".

    This does NOT fix the leaked thread itself (it's still running,
    accomplishing nothing) - it only stops that leak from ALSO
    starving every future operation forever, by forcing the SLOT and
    this run's own state back to a normal "not running" shape once
    it's been held unreasonably long. A real, still-healthy multi-hour
    capture never approaches _MAX_RUN_SECONDS, so this should never
    fire during normal use.

    FASTER TRIGGER (user-confirmed Sep 2026, a second real incident -
    this time a genuine WiFi drop, not the reset_timeout bug, which
    left the SAME kind of stuck thread behind): waiting the full 20h
    ceiling is far too slow when the session has ALREADY visibly
    disconnected (session.is_connected is False) - that's a much
    stronger, more immediate signal that the run backing this slot is
    never coming back, vs. still being a legitimate long capture.
    ORIGINALLY only acted once the slot had ALSO been held a couple of
    minutes past that disconnect, meant to give the app's own
    auto-reconnect (connection_health.py's _auto_reconnect()) a chance
    to recover first - but that reasoning was circular (Sep 2026,
    confirmed via real log): _auto_reconnect() itself needs this exact
    same command slot, so it was denied on every attempt for the whole
    grace period, unable to do anything until THIS watchdog released
    it. Shortened to _DISCONNECTED_GRACE_SECONDS instead - long enough
    to not mistake a momentary is_connected flicker for a genuine
    drop, short enough that auto_reconnect gets the slot back quickly
    once a real disconnect is confirmed."""
    
    # Was 120 - see Sep 2026 finding: this grace period was meant to "give
    # auto_reconnect a chance to recover on its own first" (see this
    # function's own docstring), but auto_reconnect can NEVER get that
    # chance during this window - it needs the SAME command slot this run
    # is holding, so it's denied on every attempt until THIS watchdog
    # releases the slot. The two mechanisms were deadlocked against each
    # other: waiting longer here only delayed recovery, it never let
    # anything recover in the meantime. Shortened so a real disconnect
    # hands the slot to auto_reconnect quickly, while still being long
    # enough that a session.is_connected blip lasting a couple of seconds
    # (not a genuine drop) doesn't force-stop a run that was about to
    # recover on its own via the normal WebSocket layer.
    _DISCONNECTED_GRACE_SECONDS = 15

    def _force_stop(dwarf_uid: str, state: RunState, reason: str, keep_in_current: bool = False) -> None:
        log.warning(f"[{dwarf_uid}] Run force-stopped: {reason}")
        state.running = False
        state.finished_ok = False
        state.error = f"Run force-stopped: {reason}"
        state.force_stopped = True
        connection_health.release_command_slot(dwarf_uid)

        if keep_in_current and state.program is not None and state.current_path is not None \
                and os.path.exists(state.current_path):
            # A network drop: the Dwarf goes on capturing. Left in Current/,
            # the reconnection resumes following it (reconcile_orphaned_
            # current_files) and records it once - written to Error/ here,
            # the resume then wrote it to Done/ too (user-seen Oct 2026: the
            # same run in Done and in Error).
            id_command = state.program.setdefault("id_command", {})
            id_command["message"] = f"Connection lost: {reason}"
            try:
                _write_json(state.current_path, {"command": state.program})
            except OSError:
                log.warning(f"[{dwarf_uid}] Could not update the interrupted run's file in Current/.")
            return

        # The worker thread's own finally block normally does the Current->
        # Error file move (see _run_blocking()) - but a force-stopped run's
        # thread is, by definition, stuck and may never reach it (or may
        # arrive too late, after force_stopped already made it skip that
        # block on purpose). Without this, the program's file is left
        # sitting in Current/ forever: never Done, never Error, invisible
        # on the Results tab.
        program = state.program
        if program is not None:
            id_command = program.setdefault("id_command", {})
            id_command["process"] = "error"
            id_command["result"] = False
            id_command["message"] = f"Session failed: {reason}"
            try:
                session = get_manager().get(dwarf_uid)
            except KeyError:
                session = None
            if session is not None:
                _set_dwarf_field(id_command, session)
                _capture_shots_result(id_command, session)

            if state.current_path is not None and os.path.exists(state.current_path):
                try:
                    dirs = session_dirs_for(session) if session is not None else None
                    if dirs is not None:
                        full_program = {"command": program}
                        error_path = os.path.join(dirs["ERROR_DIR"], os.path.basename(state.current_path))
                        os.makedirs(dirs["ERROR_DIR"], exist_ok=True)
                        _update_process_status(full_program, "done", session=session)
                        _write_json(error_path, full_program)
                        os.remove(state.current_path)
                        state.last_saved_path = error_path
                except OSError:
                    log.warning(f"[{dwarf_uid}] Could not move force-stopped run's file to Error dir.")

    manager = get_manager()
    for dwarf_uid, state in list(_runs.items()):
        if not state.running:
            continue
        duration = connection_health.command_in_flight_duration(dwarf_uid)
        if duration is None:
            continue

        try:
            session = manager.get(dwarf_uid)
        except KeyError:
            session = None

        if (
            session is not None
            and not session.is_connected
            and duration > _DISCONNECTED_GRACE_SECONDS
        ):
            _force_stop(
                dwarf_uid,
                state,
                f"session disconnected and slot still held {duration:.0f}s later "
                "(likely a leaked thread after a network drop).",
                keep_in_current=True,
            )
            continue

        if duration > _MAX_RUN_SECONDS:
            _force_stop(
                dwarf_uid,
                state,
                f"slot held {duration:.0f}s > {_MAX_RUN_SECONDS}s - far longer than "
                "any real capture should take (likely a leaked thread).",
            )


def _capture_confirmed(state) -> bool:
    """The Dwarf accepted this run's capture start (Tele or Wide)."""
    return any(ev.key in ("step_11", "step_14") and ev.status == "success" for ev in state.steps)


def _keep_following(session, state, program, id_command, current_path, error) -> None:
    """A run whose capture started and whose following failed: left in
    Current/, then followed again - at once when the Dwarf answers that it
    still captures (_resume_capture), filed by what it saved when it says
    it stopped, else left for the reconnection (reconcile_orphaned_current_
    files). Never stops the capture."""
    dwarf_uid = session.dwarf_uid
    id_command["message"] = f"Capture going on on the Dwarf, its following interrupted: {error}"
    if current_path is not None:
        try:
            _write_json(current_path, {"command": program})
        except OSError:
            pass
    state.error = id_command["message"]
    state.running = False
    connection_health.release_command_slot(dwarf_uid)
    log.warning(f"[{dwarf_uid}] {id_command['message']} - followed again.")
    if current_path is None:
        return
    capturing = _device_capture_state(session)
    if capturing is None:
        return      # no answer: the reconnection follows it again
    dirs = session_dirs_for(session)
    filename = os.path.basename(current_path)
    if capturing:
        _resume_capture(dwarf_uid, session, dirs, filename, current_path, program, id_command)
    else:
        _finalize_orphan_ended_on_device(dwarf_uid, session, dirs, filename, current_path, program, id_command)


def has_program_in_progress(session) -> bool:
    """A program of this Dwarf running here, or left in its Current/ folder
    (followed again once reconnected)."""
    if is_running(session.dwarf_uid):
        return True
    try:
        folder = session_dirs_for(session)["CURRENT_DIR"]
        return any(f.lower().endswith(".json") for f in os.listdir(folder))
    except (OSError, KeyError):
        return False


def reconcile_after_reconnect(dwarf_uid: str, session) -> None:
    """Called by connection_health._auto_reconnect() right after a
    successful reconnect - user-reported Sep 2026: a real network-drop
    test showed the DEVICE finish its capture naturally (20/20,
    "Success ASTRO CAPTURE ENDING") well AFTER check_stuck_runs() had
    already force-stopped the run and written it to Error/ as failed -
    the app had no way to know at force-stop time whether the device
    would come back and finish on its own. ONE-SHOT correction, not
    resumed monitoring: a single status check right after reconnect,
    upgrading the already-written Error file to Done only if the
    device confirms it genuinely finished (not capturing, count >=
    what was requested)."""
    state = _runs.get(dwarf_uid)
    if state is None or not state.force_stopped or state.program is None:
        return
    if state.last_saved_path is None or not os.path.exists(state.last_saved_path):
        return

    camera_type = "Wide" if state.requested_count_wide and not state.requested_count_tele else "Tele"
    status = perform_read_astro_stacking_status_v3(session=session, type=camera_type)
    if not status or status.get("error_connection") or status.get("capturing"):
        return

    try:
        requested = int(state.requested_count_tele or state.requested_count_wide or 0)
    except (TypeError, ValueError):
        requested = 0
    current_count = max(status.get("current_count") or 0, _client_count(session, camera_type))
    if not requested or current_count < requested:
        return  # didn't actually reach the target - leave it recorded as failed

    # right before writing anything:
    if _runs.get(dwarf_uid) is not state:
        log.notice(f"[{dwarf_uid}] A new run started before reconciliation finished - skipping.")
        return

    program = state.program
    id_command = program.setdefault("id_command", {})
    id_command["process"] = "done"
    id_command["result"] = True
    id_command["message"] = "Session completed successfully (confirmed after reconnect)"
    id_command["shots_taken"] = current_count
    id_command["shots_stacked"] = status.get("stacked_count")
    _set_dwarf_field(id_command, session)

    dirs = session_dirs_for(session)
    starting_date = id_command.get("starting_date", session_now(session).strftime("%Y-%m-%d %H:%M:%S"))
    dt_str = starting_date.replace(":", "-").replace(" ", "-")
    new_filename_base = re.sub(
        r"^\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2}_", "", os.path.basename(state.last_saved_path)
    )
    done_path = os.path.join(dirs["DONE_DIR"], f"{dt_str}_{new_filename_base}")
    os.makedirs(dirs["DONE_DIR"], exist_ok=True)

    full_program = {"command": program}
    _update_process_status(full_program, "done", session=session)
    _write_json(done_path, full_program)
    if os.path.exists(state.last_saved_path):
        os.remove(state.last_saved_path)

    state.finished_ok = True
    state.error = None
    state.shots_taken = current_count
    state.shots_stacked = status.get("stacked_count")
    state.last_saved_path = done_path
    log.notice(f"[{dwarf_uid}] Force-stopped run reconciled as successful after reconnect ({current_count}/{requested}).")

# A program left in Current/ by a restart is resumed when its last step
# (usually the capture start - nothing is recorded while it captures) is
# at most this old (user-requested Oct 2026: "pas plus de 15h", a whole
# night), unless the Dwarf reports capturing another target.
_ORPHAN_CORRELATION_MAX_AGE_S = 15 * 3600

def _requeue_orphan_to_todo(dwarf_uid, dirs, filename, path, program, id_command) -> None:
    """Puts an interrupted-before-any-real-progress session back into
    ToDo/ instead of marking it a permanent Error - scheduler_loop.py's
    own _next_due_file() treats a past-due date/time as immediately
    due, so this just gets picked up and re-run from scratch on the
    next tick, no date adjustment needed."""
    id_command["process"] = "pending"
    id_command.pop("shots_taken", None)
    id_command.pop("shots_stacked", None)
    id_command.pop("exposure_actual", None)
    id_command.pop("gain_actual", None)
    id_command.pop("ir_actual", None)
    id_command.pop("eq_azimut_error", None)
    id_command.pop("eq_altitude_error", None)
    id_command.pop("last_step", None)
    id_command.pop("last_step_time", None)

    todo_path = os.path.join(dirs["TODO_DIR"], filename)
    os.makedirs(dirs["TODO_DIR"], exist_ok=True)
    try:
        _write_json(todo_path, {"command": program})
        os.remove(path)
        log.notice(f"[{dwarf_uid}] Orphaned Current/ file requeued to ToDo: {filename}")
    except OSError:
        log.warning(f"[{dwarf_uid}] Could not requeue orphaned file {filename} to ToDo.")

_RESUME_POLL_INTERVAL_S = 2
_RESUME_BUSY_CHECK_EVERY_S = 20  # how often to cross-check with a FRESH device query
_RESUME_SILENT_RECONNECT_S = 10 * 60  # no answer and no new image that long: reconnected
_RESUME_UNKNOWN_MAX_S = 40 * 60  # still that long (no reconnection): the end
_RESUME_ACQUIRE_ATTEMPTS = 3
_RESUME_ACQUIRE_DELAY_S = 3

_LOW_BATTERY_PCT = 10


def _early_stop_note(id_command: dict, session, program: dict) -> str:
    """" - stopped by the Dwarf at 139/400: battery empty (5%)" when the
    capture ended short of its count, not at the program's end time
    (user-asked Oct 2026: the Mini powered off at 6 %, a DWARF 3 stopped at
    5 % - both read "Session completed successfully"); "" otherwise. The
    battery is the client's last level (CMD_NOTIFY_ELE / device state),
    a POWER OFF notification counts as empty. Also writes battery_end."""
    camera = "setup_wide_camera" if (program.get("setup_wide_camera") or {}).get("do_action") \
        and not (program.get("setup_camera") or {}).get("do_action") else "setup_camera"
    try:
        requested = int((program.get(camera) or {}).get("count") or 0)
        taken = int(id_command.get("shots_taken") or 0)
    except (TypeError, ValueError):
        return ""
    if not requested or taken >= requested:
        return ""
    end_time = _program_end_time(program, camera, session_now(session))
    if end_time is not None and session_now(session) >= end_time - timedelta(minutes=2):
        return ""   # its end time: stopped as asked
    client = getattr(session, "client_instance", None)
    battery = getattr(client, "BatteryLevelDwarf", None)
    charging = getattr(client, "IsChargingDwarf", None)
    power_off = bool(getattr(client, "PowerOffNotified", False))
    if battery is not None:
        id_command["battery_end"] = battery
    note = f" - stopped by the Dwarf at {taken}/{requested}"
    if power_off or (battery is not None and battery <= _LOW_BATTERY_PCT and charging is not True):
        note += ": battery empty" + (f" ({battery}%)" if battery is not None else "")
        log.warning(f"[{session.dwarf_uid}] Capture stopped by the Dwarf at {taken}/{requested}: battery empty"
                    + (f" ({battery}%)" if battery is not None else " (power off)"))
    return note

def _program_end_time(program: dict, camera_key: str, now: datetime | None = None) -> datetime | None:
    """End time of a resumed program (user-reported Oct 2026: not applied
    after a restart, so a capture could run long past it). Anchored on the
    program's actual start (starting_date, written when it was launched),
    else its scheduled date/time - not "the next HH:MM from now" like
    dwarf_session._parse_end_time(), which would push an end time already
    past to the next day: end_time "06:10" for a start at 22:39 is 06:10
    the next morning.

    A program run again from an older file keeps its old date/time (user-
    seen Oct 2026: a capture stopped at 03:22, "end time 06:40 reached" -
    the 06:40 of the day before): an end more than 12 h past is not this
    run's, the next HH:MM is. None when blank or unparseable."""
    value = (program.get(camera_key) or {}).get("end_time") or ""
    id_command = program.get("id_command") or {}
    anchor = id_command.get("starting_date") or f"{id_command.get('date', '')} {id_command.get('time', '')}".strip()
    try:
        hour, minute = str(value).strip().split(":")
        start = datetime.strptime(anchor, "%Y-%m-%d %H:%M:%S")
        end = start.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)
    except (ValueError, AttributeError, TypeError):
        return None
    if end <= start:
        end += timedelta(days=1)
    if now is not None:
        while now - end > timedelta(hours=12):
            end += timedelta(days=1)
    return end


def _normalized_name(name) -> str:
    return " ".join(str(name or "").lower().split())


def device_target_match(session, program: dict) -> bool | None:
    """Compares the target the Dwarf reports it is capturing (its
    notifications' target_name, dwarf_python_api's "CurrentTargetName")
    with this program's goto target: True (the program it is still
    running), False (another target), None (either name unknown)."""
    from components.current_activity import program_target  # local: imports this module

    status = get_client_status(session)
    device_name = _normalized_name((status.get("fullStatus") or {}).get("CurrentTargetName"))
    target = _normalized_name(program_target({"command": program}))
    if not device_name or not target:
        return None
    return device_name == target or target in device_name or device_name in target


def device_target_matches(session, program: dict) -> bool:
    return device_target_match(session, program) is True


def _client_count(session, camera_type: str) -> int:
    """Images captured based on the client's counters (single photo or mosaic
    for the Tele) - the 'current_count' from the stacking state does not
    necessarily correspond to the total for a mosaic."""
    full_status = get_client_status(session).get("fullStatus") or {}
    keys = ("takePhotoCount", "takeMosaicCount") if camera_type == "Tele" else ("takeWidePhotoCount",)
    return max((full_status.get(k) or 0) for k in keys)


def _wait_for_resumed_capture(session, camera_type, requested_count, interrupted, end_time=None) -> int:
    """Returns the final current_count once the resumed capture is
    considered finished.

    Deliberately does NOT reuse _wait_for_astro_end()'s "capturing" flag
    (perform_read_astro_stacking_status_v3()'s AstroCapture/
    AstroWideCapture) - field-confirmed (Sep 2026) unreliable here: that
    flag only flips True on a notification whose state matches
    self.command == the exact command THIS process itself last sent (see
    perform_is_camera_actually_busy()'s own docstring in dwarf_utils.py).
    A resumed capture was started by the PREVIOUS process instance
    (before the app restart), so this process's self.command never
    matches it - the flag reads False from the very first poll, and
    _wait_for_astro_end() exited almost immediately in real testing,
    finalizing the run at 7/20 shots.

    Uses current_count reaching requested_count as the primary success
    signal, with a periodic FRESH device query (device_is_actively_
    capturing(), reliable regardless of who started the activity) as the
    fallback stop condition if the count stops moving before reaching
    the target."""
    last_count = 0
    last_busy_check_at = 0.0
    unknown_since = None    # the Dwarf not answering the busy check since
    reconnect_asked = False

    while not interrupted():
        status = perform_read_astro_stacking_status_v3(session=session, type=camera_type)
        if not status or status.get("error_connection"):
            time.sleep(_RESUME_POLL_INTERVAL_S)
            continue

        current_count = max(status.get("current_count") or 0, _client_count(session, camera_type))
        if current_count != last_count:
            last_count = current_count

        if requested_count and current_count >= requested_count:
            return current_count
        if end_time is not None and session_now(session) >= end_time:
            # The program's end time (the caller stops the capture)
            return current_count

        now = time.monotonic()
        if now - last_busy_check_at >= _RESUME_BUSY_CHECK_EVERY_S:
            last_busy_check_at = now
            capturing = _device_capture_state(session)
            if capturing is False:
                # Confirmed by a fresh query, not the stale local flag -
                # the device genuinely isn't shooting anymore.
                return current_count
            if capturing is None:
                # No answer (user's Mini, Oct 2026: one GET_DEVICE_STATE_INFO
                # timed out at 00:45, the run filed in Error at 30/200 - the
                # Mini went on to 190 images): not an end. Given up only
                # when it lasts and the count no longer moves.
                if unknown_since is None:
                    unknown_since = (now, current_count)
                    log.warning(f"[{session.dwarf_uid}] Resumed capture: the Dwarf didn't answer its state - "
                                "still followed.")
                elif current_count != unknown_since[1]:
                    unknown_since = (now, current_count)
                elif now - unknown_since[0] >= _RESUME_UNKNOWN_MAX_S:
                    log.warning(f"[{session.dwarf_uid}] Resumed capture: no answer and no new image for "
                                f"{_RESUME_UNKNOWN_MAX_S // 60} min - its end taken as now.")
                    return current_count
                elif not reconnect_asked and now - unknown_since[0] >= _RESUME_SILENT_RECONNECT_S:
                    # Silent while the connection looks open: closed, so the
                    # watchdog hands the run back (kept in Current/), the
                    # auto-reconnection reconnects and resumes following it
                    reconnect_asked = True
                    log.warning(f"[{session.dwarf_uid}] Resumed capture: no answer and no new image for "
                                f"{_RESUME_SILENT_RECONNECT_S // 60} min - reconnecting.")
                    try:
                        from dwarf_python_api.lib.dwarf_utils import perform_disconnect
                        perform_disconnect(session=session)
                    except Exception as e:
                        log.warning(f"[{session.dwarf_uid}] Disconnect before reconnecting failed: {e}")
            else:
                unknown_since = None

        time.sleep(_RESUME_POLL_INTERVAL_S)

    return last_count


def _parse_requested_count(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _resume_capture(dwarf_uid, session, dirs, filename, path, program, id_command) -> None:
    from dwarf_python_api.lib.dwarf_utils import perform_stopAstroPhoto, perform_stopAstroWidePhoto
    # note: no longer imports _wait_for_astro_end/_parse_end_time - see
    # _wait_for_resumed_capture()'s own docstring for why.

    take_photo = program.get('setup_camera', {}).get('do_action')
    take_widephoto = program.get('setup_wide_camera', {}).get('do_action')
    if not take_photo and not take_widephoto:
        return

    state = RunState(dwarf_uid=dwarf_uid, program=program, current_path=path)
    state.requested_count_tele = (program.get("setup_camera", {}).get("count") if take_photo else "") or ""
    state.requested_count_wide = (program.get("setup_wide_camera", {}).get("count") if take_widephoto else "") or ""
    state.program_name = id_command.get("description") or ""
    _runs[dwarf_uid] = state

    acquired = False
    for attempt in range(1, _RESUME_ACQUIRE_ATTEMPTS + 1):
        acquired = connection_health.try_acquire_command_slot(
            dwarf_uid, caller="scheduler_runner.resume_capture"
        )
        if acquired:
            break
        if attempt < _RESUME_ACQUIRE_ATTEMPTS:
            time.sleep(_RESUME_ACQUIRE_DELAY_S)

    if not acquired:
        state.running = False
        state.error = "Could not acquire command slot to resume orphaned capture."
        log.warning(f"[{dwarf_uid}] {state.error} Will retry on next reconnect/orphan check.")
        return

    def interrupted() -> bool:
        # force_stopped: the watchdog took the run back (connection lost) -
        # this thread stops following, the reconnection resumes it
        return state.stop_requested or state.force_stopped

    success = True
    try:
        try:
            if take_photo:
                requested = _parse_requested_count(state.requested_count_tele)
                end_time = _program_end_time(program, "setup_camera", session_now(session))
                final_count = _wait_for_resumed_capture(session, "Tele", requested, interrupted, end_time)
                if state.force_stopped:
                    return      # left in Current/: resumed again on reconnection
                if interrupted():
                    perform_stopAstroPhoto(session=session)
                    success = False
                elif end_time is not None and session_now(session) >= end_time:
                    # End time reached: stopped like a normal run does
                    log.notice(f"[{dwarf_uid}] Resumed capture: end time {end_time:%H:%M} reached - stopping.")
                    perform_stopAstroPhoto(session=session)
                elif requested and final_count < requested:
                    success = False  # device stopped short of the target

            if success and take_widephoto:
                requested = _parse_requested_count(state.requested_count_wide)
                end_time = _program_end_time(program, "setup_wide_camera", session_now(session))
                final_count = _wait_for_resumed_capture(session, "Wide", requested, interrupted, end_time)
                if state.force_stopped:
                    return
                if interrupted():
                    perform_stopAstroWidePhoto(session=session)
                    success = False
                elif end_time is not None and session_now(session) >= end_time:
                    log.notice(f"[{dwarf_uid}] Resumed capture: end time {end_time:%H:%M} reached - stopping.")
                    perform_stopAstroWidePhoto(session=session)
                elif requested and final_count < requested:
                    success = False
        except Exception as e:
            log.warning(f"[{dwarf_uid}] Resume of orphaned capture failed: {e}")
            success = False

        full_program = {"command": program}
        _set_dwarf_field(id_command, session)
        # Same as a normal run: the actual filter / exposure / gain, read
        # from the camera at the end (user-seen: a resumed run's card had
        # none of it)
        _capture_actual_camera_settings(id_command, session, is_wide=bool(take_widephoto and not take_photo))
        _capture_shots_result(id_command, session)

        if _runs.get(dwarf_uid) is not state:
            return

        id_command["process"] = "done" if success else "error"
        id_command["result"] = success
        id_command["message"] = (
            "Session completed successfully (resumed after restart)"
            if success else "Session failed (resumed after restart)"
        ) + _early_stop_note(id_command, session, program)
        cam = program.get("setup_camera", {})
        id_command["count_info"] = state.requested_count_tele or state.requested_count_wide
        id_command["mosaic_info"] = bool(cam.get("doMosaic") and cam.get("do_action"))
        _update_process_status(full_program, "done", session=session)

        dest_dir = dirs["DONE_DIR"] if success else dirs["ERROR_DIR"]
        dest_path = os.path.join(dest_dir, filename)
        os.makedirs(dest_dir, exist_ok=True)
        try:
            _write_json(dest_path, full_program)
            os.remove(path)
            state.last_saved_path = dest_path
            log.notice(f"[{dwarf_uid}] Resumed orphaned capture finalized: {filename} -> {'Done' if success else 'Error'} ({id_command.get('shots_taken')}/{state.requested_count_tele or state.requested_count_wide})")
        except OSError:
            log.warning(f"[{dwarf_uid}] Could not finalize resumed orphaned file {filename}.")

        state.finished_ok = success
        state.shots_taken = id_command.get("shots_taken")
        state.shots_stacked = id_command.get("shots_stacked")
    finally:
        state.running = False
        connection_health.release_command_slot(dwarf_uid)


# Current/ files already reported as unreadable (warned once, not every tick)
_unreadable_warned: set[str] = set()


def _warn_unreadable(path: str, error: Exception) -> None:
    """A Current/ file that isn't valid JSON (e.g. hand-edited, user-
    reported Oct 2026: a trailing comma) was skipped silently, so its
    program was never resumed - now logged once per file and error."""
    key = f"{path}|{error}"
    if key not in _unreadable_warned:
        _unreadable_warned.add(key)
        log.warning(f"Program file not readable, skipped: {path} ({error})")


def orphan_matching_device_target(session) -> str | None:
    """Cheap check for scheduler_loop's resume retry (no device command):
    the newest Current/ file of this device when its program's target is
    the one the Dwarf reports capturing, else None. reconcile_orphaned_
    current_files() runs right after a reconnect, usually before the
    Dwarf's first progress notification has brought the target name."""
    if is_running(session.dwarf_uid):
        return None
    current_dir = session_dirs_for(session)["CURRENT_DIR"]
    try:
        files = [f for f in os.listdir(current_dir) if f.endswith(".json")]
    except OSError:
        return None
    if not files:
        return None
    newest = max(files, key=lambda f: os.path.getmtime(os.path.join(current_dir, f)))
    try:
        with open(os.path.join(current_dir, newest), "r", encoding="utf-8") as f:
            full_program = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        _warn_unreadable(os.path.join(current_dir, newest), e)
        return None
    program = full_program.get("command", full_program)
    return newest if device_target_matches(session, program) else None


def _error_time(id_command: dict, session) -> datetime | None:
    for key in ("processed_date", "last_step_time"):
        try:
            return datetime.strptime(str(id_command.get(key) or ""), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return None


def can_force_resume(dwarf_uid: str, session, program: dict) -> bool:
    """Programs page's "Force resume" button for a program in Error/
    (user-requested Oct 2026, e.g. a run ended in error after 3 failed
    attempts while the Dwarf went on capturing): shown when no run is in
    progress, the Dwarf is connected and capturing this program's target
    (CurrentTargetName) and the error is at most _ORPHAN_CORRELATION_
    MAX_AGE_S old. Cheap: no device command."""
    if is_running(dwarf_uid) or not getattr(session, "is_connected", False):
        return False
    full_status = get_client_status(session).get("fullStatus") or {}
    capturing = full_status.get("takePhotoStarted") or full_status.get("takeWidePhotoStarted") or full_status.get("AstroCapture")
    if not capturing or not device_target_matches(session, program):
        return False
    when = _error_time(program.get("id_command") or {}, session)
    return when is not None and (session_now(session) - when).total_seconds() <= _ORPHAN_CORRELATION_MAX_AGE_S


def force_resume_from_error(dwarf_uid: str, session, filepath: str) -> bool:
    """Moves an Error/ program back to Current/ as an interrupted run
    (process "pending", last step = now; dwarf, shots_taken/stacked and
    processed_date removed) and runs the normal resume check, which
    confirms with a fresh device query that it is capturing this target.
    Blocking (run.io_bound). True when the resume started."""
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            full_program = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        _warn_unreadable(filepath, e)
        return False
    program = full_program.get("command", full_program)
    id_command = program.setdefault("id_command", {})
    id_command["process"] = "pending"
    id_command["result"] = False
    id_command["message"] = "Resume forced after an error"
    id_command["last_step"] = "Resume forced"
    id_command["last_step_time"] = session_now(session).strftime("%Y-%m-%d %H:%M:%S")
    for key in ("dwarf", "shots_taken", "shots_stacked", "processed_date"):
        id_command.pop(key, None)

    dirs = session_dirs_for(session)
    os.makedirs(dirs["CURRENT_DIR"], exist_ok=True)
    current_path = os.path.join(dirs["CURRENT_DIR"], os.path.basename(filepath))
    try:
        _write_json(current_path, {"command": program})
        os.remove(filepath)
    except OSError as e:
        log.warning(f"[{dwarf_uid}] Could not move {filepath} back to Current/: {e}")
        return False
    log.notice(f"[{dwarf_uid}] Resume forced: {os.path.basename(filepath)} moved back to Current/.")

    if not connection_health.try_acquire_command_slot(dwarf_uid, caller="scheduler_runner.force_resume"):
        return False  # left in Current/: resumed by the next reconnect / target check
    try:
        reconcile_orphaned_current_files(dwarf_uid, session)
    finally:
        connection_health.release_command_slot(dwarf_uid)
    return True


def reconcile_orphaned_current_files(dwarf_uid: str, session) -> None:
    if dwarf_uid in _runs and _runs[dwarf_uid].running:
        return
    dirs = session_dirs_for(session)
    current_dir = dirs["CURRENT_DIR"]
    if not os.path.isdir(current_dir):
        return
    leftover_files = [f for f in os.listdir(current_dir) if f.endswith(".json")]
    if not leftover_files:
        return

    parsed = []
    for filename in leftover_files:
        path = os.path.join(current_dir, filename)
        try:
            with open(path, "r", encoding="utf-8") as f:
                full_program = json.load(f)
            program = full_program.get("command", full_program)
        except (OSError, json.JSONDecodeError) as e:
            _warn_unreadable(path, e)
            continue
        id_command = program.setdefault("id_command", {})
        last_step_time = id_command.get("last_step_time")
        try:
            ts = datetime.strptime(last_step_time, "%Y-%m-%d %H:%M:%S") if last_step_time else None
        except ValueError:
            ts = None
        if ts is None:
            try:
                ts = site_from_timestamp(os.path.getmtime(path), getattr(session, "config", None))
            except OSError:
                ts = datetime.min
        parsed.append((ts, filename, path, program, id_command))
    if not parsed:
        return

    # Only the most recent file is ever a plausible match for what the device
    # is doing right now. Any older leftovers (shouldn't normally happen) are
    # not a match for anything - finalize them straight to Error.
    parsed.sort(key=lambda item: item[0], reverse=True)
    newest, *older = parsed
    for ts, filename, path, program, id_command in older:
        _finalize_orphan_to_error(dwarf_uid, dirs, filename, path, program, id_command)

    ts, filename, path, program, id_command = newest
    device_busy = _device_capture_state(session)
    if device_busy is None:
        # No answer: can't tell - left in Current/ for the next connection
        # (never filed nor requeued on a guess)
        log.warning(f"[{dwarf_uid}] Program in progress {filename}: the Dwarf didn't answer its state - left as is.")
        return
    if device_busy:
        age = (session_now(session) - ts).total_seconds()
        # The Dwarf reports this program's target, or no target name yet
        # and a last step within _ORPHAN_CORRELATION_MAX_AGE_S (user-
        # reported Oct 2026: last step at 22:39 - the capture start - and
        # a restart at 01:00 wasn't resumed with the former 5 min limit).
        # Never when the Dwarf reports capturing another target.
        match = device_target_match(session, program)
        if match is True or (match is None and age <= _ORPHAN_CORRELATION_MAX_AGE_S):
            background_tasks.create(
                run.io_bound(
                    _resume_capture, dwarf_uid, session, dirs, filename, path, program, id_command
                ),
                name=f"resume-orphan-{dwarf_uid}",
            )
        return
    if _capture_had_started(id_command):
        # The Dwarf captures on its own once started: the app stopped
        # (a Windows update at 4:30, user-reported Oct 2026) and the
        # capture went on to its end - requeued, it would be run again
        _finalize_orphan_ended_on_device(dwarf_uid, session, dirs, filename, path, program, id_command)
        return
    _requeue_orphan_to_todo(dwarf_uid, dirs, filename, path, program, id_command)


# Last steps once the capture has started (dwarf_session.STEP_DESCRIPTIONS)
_CAPTURE_STEP_LABELS = {STEP_DESCRIPTIONS[k] for k in ("step_11", "step_12", "step_14", "step_15", "step_16")}


def _capture_had_started(id_command: dict) -> bool:
    return id_command.get("last_step") in _CAPTURE_STEP_LABELS


def _album_check(session, program: dict) -> dict | None:
    """What the Dwarf saved for this program, from its album (task_check:
    the session of its target within its window, and its shotsInfo.json
    - images taken / stacked). None when it can't be told (album not
    reachable, session not found, no shotsInfo.json). Blocking, HTTP."""
    from components import task_check   # lazy: it imports pages
    try:
        task = task_check.program_task(program, getattr(session, "config", None))
        if task is None:
            return None
        summary = task_check.summarize(session, task)
    except Exception as e:
        log.warning(f"[{session.dwarf_uid}] Album check of an orphaned program failed: {e}")
        return None
    return summary if summary.get("status") in ("ok", "empty") else None


def _check_final_stack(ip: str, folder_name: str, mosaic: bool) -> tuple[str, str]:
    """(status, detail) from final file "stacked-16_..." from parent directory:
    "valid", "invalid" (present but  but truncated/illegible), "missing"
    or "unknown" (Dwarf unreachable). Lightweight check, without a full download:
    header for a FITS file, end of archive for a ZIP file"""
    import math
    import struct
    from ftplib import FTP, all_errors
    from components.dwarf_media import FTP_PORT

    ext = ".zip" if mosaic else ".fits"
    try:
        ftp = FTP()
        ftp.connect(ip.split(":")[0], FTP_PORT, timeout=10)
        ftp.login("Anonymous", "")
        ftp.set_pasv(True)
        ftp.voidcmd("TYPE I")
    except all_errors as e:
        return "unknown", f"no FTP ({e})"
    try:
        path = size = None
        for root in ("/Astronomy", "/DWARF_II/Astronomy"):
            try:
                names = [n.rstrip("/").rsplit("/", 1)[-1] for n in ftp.nlst(f"{root}/{folder_name}")]
            except all_errors:
                continue
            found = [n for n in names if n.startswith("stacked-16_") and n.lower().endswith(ext)]
            if found:
                path = f"{root}/{folder_name}/{found[0]}"
                break
        if path is None:
            return "missing", f"no stacked-16_*{ext} in {folder_name}"
        size = ftp.size(path)
        if not size:
            return "invalid", f"{path}: empty"

        if ext == ".fits":
            conn = ftp.transfercmd(f"RETR {path}")
            head = b""
            try:
                while len(head) < 2880 * 4:
                    chunk = conn.recv(2880 * 4 - len(head))
                    if not chunk:
                        break
                    head += chunk
            finally:
                conn.close()
            try:
                ftp.voidresp()
            except all_errors:
                pass
            if not head.startswith(b"SIMPLE"):
                return "invalid", f"{path}: not a FITS header"
            cards = [head[i:i + 80].decode("ascii", "replace") for i in range(0, len(head) - 79, 80)]
            end = next((i for i, c in enumerate(cards) if c.startswith("END")), None)
            if end is None:
                return "invalid", f"{path}: FITS header without END"
            header_len = math.ceil((end + 1) * 80 / 2880) * 2880
            keys = {}
            for c in cards[:end]:
                if "=" in c[:10]:
                    keys[c[:8].strip()] = c[10:].split("/")[0].strip()
            try:
                bitpix, naxis = abs(int(keys["BITPIX"])), int(keys["NAXIS"])
                data = bitpix // 8
                for n in range(1, naxis + 1):
                    data *= int(keys[f"NAXIS{n}"])
            except (KeyError, ValueError):
                return "invalid", f"{path}: unreadable FITS keywords"
            if size < header_len + data:
                return "invalid", f"{path}: truncated ({size} < {header_len + data} bytes)"
            return "valid", f"{path}: {size} bytes"

        # ZIP : archive End (EOCD) read via offset
        start = max(0, size - 65557)
        tail = bytearray()
        ftp.retrbinary(f"RETR {path}", tail.extend, rest=start)
        pos = tail.rfind(b"PK\x05\x06")
        if pos < 0 or len(tail) - pos < 22:
            return "invalid", f"{path}: no end-of-archive record (truncated zip)"
        _sig, _d, _cd, _n_disk, n_entries, cd_size, cd_offset, comment = struct.unpack("<4sHHHHIIH", bytes(tail[pos:pos + 22]))
        if 0xFFFFFFFF in (cd_size, cd_offset) or n_entries == 0xFFFF:
            return "valid", f"{path}: zip64, {size} bytes (structure not checked further)"
        eocd_abs = start + pos
        if n_entries == 0 or cd_offset + cd_size > eocd_abs or eocd_abs + 22 + comment > size:
            return "invalid", f"{path}: inconsistent zip structure"
        return "valid", f"{path}: {n_entries} entries, {size} bytes"
    except all_errors as e:
        return "unknown", f"FTP error ({e})"
    finally:
        try:
            ftp.quit()
        except all_errors:
            pass


def _finalize_orphan_ended_on_device(dwarf_uid, session, dirs, filename, path, program, id_command) -> None:
    """A Current/ program whose capture had started, the Dwarf no longer
    capturing: it ended on the Dwarf while the app was stopped - never
    back to ToDo. How it ended comes from the Dwarf's album (images taken
    and stacked for that session): to Done when it reached the count
    asked, to Error when fewer images or none stacked. When the album
    can't tell, from the Dwarf's counters if it still reports them, else
    to Done, marked as not confirmed."""
    take_photo = program.get("setup_camera", {}).get("do_action")
    requested = (program.get("setup_camera", {}).get("count") if take_photo
                 else program.get("setup_wide_camera", {}).get("count")) or ""
    _set_dwarf_field(id_command, session)
    id_command["count_info"] = requested
    cam = program.get("setup_camera", {})
    id_command["mosaic_info"] = bool(cam.get("doMosaic") and cam.get("do_action"))
    try:
        asked = int(requested or 0)
    except (TypeError, ValueError):
        asked = 0

    album = _album_check(session, program)
    if album is not None:
        id_command["shots_taken"], id_command["shots_stacked"] = album.get("taken"), album.get("stacked")
        source = "confirmed by its album"
    else:
        _capture_shots_result(id_command, session)
        source = "its end was not followed"
    try:
        taken = int(id_command.get("shots_taken") or 0)
    except (TypeError, ValueError):
        taken = 0

    final_stack, stack_detail = None, ""
    folder_name = (album or {}).get("folder")
    if folder_name:
        status_stack, stack_detail = _check_final_stack(
            session.config.dwarf_ip, folder_name,
            bool(program.get("setup_camera", {}).get("doMosaic") and take_photo))
        final_stack = True if status_stack == "valid" else (False if status_stack in ("missing", "invalid") else None)
        log.notice(f"[{dwarf_uid}] Final stack check: {status_stack} - {stack_detail}")

    if album is not None and album.get("status") == "empty":
        failed, message = True, "Capture ended on the Dwarf while the app was stopped, no image stacked (its album)"
    elif taken and asked and taken < asked and final_stack is not True:
        failed = True
        message = f"Capture stopped on the Dwarf before its end ({taken}/{asked}) while the app was stopped ({source})"
    else:
        failed = False
        counts = f" - {taken} taken, {id_command.get('shots_stacked')} stacked" if album is not None else ""
        note = ""
        if final_stack is True:
            note = ", final stack file present"
            if taken and asked and taken < asked:
                note += f", ended at {taken}/{asked}"
        message = f"Capture ended on the Dwarf while the app was stopped ({source}{note}){counts}"

    status, result, dest_dir = ("error", False, dirs["ERROR_DIR"]) if failed else ("done", True, dirs["DONE_DIR"])

    starting_date = id_command.get("starting_date") or session_now(session).strftime("%Y-%m-%d %H:%M:%S")
    dt_str = starting_date.replace(":", "-").replace(" ", "-")
    new_filename = f"{dt_str}_" + re.sub(r"^\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2}_", "", filename)
    full_program = {"command": program}
    _update_process_status(full_program, status, result=result, message=message, session=session)
    if status == "error":
        id_command["processed_date"] = session_now(session).strftime("%Y-%m-%d %H:%M:%S")
    os.makedirs(dest_dir, exist_ok=True)
    try:
        _write_json(os.path.join(dest_dir, new_filename), full_program)
        os.remove(path)
        log.notice(f"[{dwarf_uid}] Orphaned Current/ file: capture ended on the Dwarf, moved to "
                   f"{'Error' if failed else 'Done'}: {filename} ({message})")
    except OSError:
        log.warning(f"[{dwarf_uid}] Could not move orphaned file {filename} out of Current/.")

def _finalize_orphan_to_error(dwarf_uid, dirs, filename, path, program, id_command) -> None:
    id_command["process"] = "error"
    error_path = os.path.join(dirs["ERROR_DIR"], filename)
    os.makedirs(dirs["ERROR_DIR"], exist_ok=True)
    try:
        _write_json(error_path, {"command": program})
        os.remove(path)
        log.notice(f"[{dwarf_uid}] Stale orphaned Current/ file moved to Error: {filename}")
    except OSError:
        log.warning(f"[{dwarf_uid}] Could not finalize stale orphaned file {filename} to Error.")        


def device_is_actively_capturing(session) -> bool:
    """Checks the DEVICE's real, live state via a FRESH
    CMD_GLOBAL_TASK_GET_DEVICE_STATE_INFO query - NOT get_client_status()'s
    AstroCapture/takePhotoStarted/takeWidePhotoStarted flags.

    CORRECTION (this function previously used those three flags - traced
    through dwarf_python_api/lib/websockets_utils.py and confirmed they
    are UNRELIABLE for this purpose): each only flips True on a
    notification whose state matches `self.command == the exact command
    THIS process itself last sent` (e.g. the CMD_ASTRO_START_CAPTURE_RAW_
    LIVE_STACKING block). A session started by the OFFICIAL Dwarf app, or
    an on-device native shooting-schedule task, never sets self.command to
    any of those values here - so those flags silently stay False for it
    even while the device is genuinely capturing, which is exactly the
    scenario this check exists to catch. perform_is_camera_actually_busy()
    instead sends a fresh request and reads the device's real answer,
    regardless of who started the activity.

    Fails OPEN (returns False) if the query itself fails/times out, same
    as perform_is_camera_actually_busy() - see its own docstring.
    """
    if not session.is_connected:
        return False
    return perform_is_camera_actually_busy(session=session)

def _device_capture_state(session) -> bool | None:
    """True / False: a camera of the Dwarf runs an exclusive activity (a
    capture) or not, from a fresh GET_DEVICE_STATE_INFO; None when it can't
    be told - not connected, no answer (timeout), no state received. Unlike
    device_is_actively_capturing(), which fails open (False) - right before
    starting a program, wrong for a capture being followed."""
    from dwarf_python_api.lib import websockets_utils
    from dwarf_python_api.lib.dwarf_utils import perform_get_device_state_info
    if not session.is_connected:
        return None
    code = perform_get_device_state_info(session=session)
    if code == websockets_utils.ERROR_SLAVEMODE:
        return True
    if code != 0:
        return None
    info = getattr(getattr(session, "client_instance", None), "last_device_state_info", None)
    if info is None:
        return None
    for camera in (info.tele_camera_state_info, info.wide_camera_state_info):
        which = camera.exclusive_state.WhichOneof("current_state")
        if which and getattr(getattr(camera.exclusive_state, which), "state", None) == 1:   # OPERATION_STATE_RUNNING
            return True
    return False


# How long a run start waits for a health check already in flight to give
# the slot back (usually a few seconds) before giving up for this try.
_SLOT_WAIT_S = 30


def _run_starting_blocking(
    dwarf_uid,
    program,
    session,
    state,
    source_filepath,
):
    # This is now running in the io_bound worker thread.
    try:
        # A task of the Dwarf's own (a megastack, maybe started by the
        # official app): nothing else can run meanwhile
        from components import device_task
        reason = device_task.busy_reason(session)
        if reason:
            state.running = False
            state.error = reason[0].upper() + reason[1:] + " - the program will start after it."
            return

        # The slot BEFORE device_is_actively_capturing()'s own
        # GET_DEVICE_STATE_INFO, not after (user-reported Oct 2026: a
        # mosaic night lost 150s between 3 of its 5 tile changes). A
        # health check that grabbed the slot just as the previous tile
        # ended sent the same command at the same time: both share one
        # result queue, one answer got taken by the other request, and
        # the start waited for gb_timeout. priority_pending (set by
        # start_run()) already keeps NEW health checks out, so only an
        # in-flight one is waited for here.
        acquired = False
        deadline = time.monotonic() + _SLOT_WAIT_S
        while True:
            acquired = connection_health.try_acquire_command_slot(
                dwarf_uid,
                caller="scheduler_runner.start_run",
            )
            if acquired or time.monotonic() >= deadline:
                break
            time.sleep(1.0)
        if not acquired:
            state.running = False
            state.error = "A command is already in progress for this device."
            return

        try:
            capturing = device_is_actively_capturing(session)
        except Exception:
            connection_health.release_command_slot(dwarf_uid)
            raise
        if capturing:
            connection_health.release_command_slot(dwarf_uid)
            state.running = False
            state.error = (
                "The Dwarf is already capturing - "
                "refusing to start a new session."
            )
            return
    finally:
        # try/finally (not a plain call after the acquire, as in an
        # earlier version) so mark_priority_pending() from start_run()
        # below always gets cleared here even if something above raises
        # - a leaked pending flag would otherwise starve health_check
        # for this device FOREVER, the same failure mode this exists to
        # fix, just permanent instead of an 18-minute window.
        connection_health.clear_priority_pending(dwarf_uid)

    _run_blocking(
        program,
        session,
        state,
        source_filepath,
    )

def _reset_capture_counts(session) -> None:
    client = getattr(session, "client_instance", None)
    if client is not None and hasattr(client, "initialize_count"):
        try:
            client.initialize_count()
        except Exception:
            pass


def _run_blocking(
    program: dict, session, state: RunState, source_filepath: str | None
) -> None:
    """Executed on a run.io_bound() worker thread - see module docstring
    for why this must not touch any NiceGUI element directly. Holds the
    command slot for the whole run - see the COMMAND SLOT note above.

    source_filepath: the ToDo file this program came from, if any (None
    for a run started without a backing file, e.g. a quick upload-and-
    run with no intent to track it in Scripts/Results). When given, this
    reproduces astro_dwarf_scheduler.py's own ToDo -> Current -> Done/
    Error file lifecycle - see the module docstring's FILE LIFECYCLE
    note for why that can't just be skipped."""
    full_program = {"command": program}
    id_command = program.setdefault("id_command", {})
    current_path = None
    # The previous capture's counts are still in the client until this
    # capture's first progress (user-seen Oct 2026: "1/13" shown at a
    # program's start, then 0/0)
    _reset_capture_counts(session)

    if source_filepath is not None:
        dirs = session_dirs_for(session)
        filename = os.path.basename(source_filepath)
        current_path = os.path.join(dirs["CURRENT_DIR"], filename)
        os.makedirs(dirs["CURRENT_DIR"], exist_ok=True)
        try:
            os.replace(source_filepath, current_path)
        except OSError:
            # Already moved (e.g. a previous crash left it in Current) -
            # proceed treating current_path as the working copy either way.
            pass

        id_command["process"] = "running"
        id_command["result"] = False
        id_command["message"] = "Session started"
        id_command.pop("shots_taken", None)
        id_command.pop("shots_stacked", None)
        id_command.pop("exposure_actual", None)
        id_command.pop("gain_actual", None)
        id_command.pop("ir_actual", None)
        id_command.pop("eq_azimut_error", None)
        id_command.pop("eq_altitude_error", None)
        id_command.pop("count_info", None)
        id_command.pop("mosaic_info", None)
        _update_process_status(full_program, "pending", session=session)
        id_command["time"] = session_now(session).strftime("%H:%M:%S")
        _write_json(current_path, full_program)

    # Stashed on RunState so check_stuck_runs()'s _force_stop() can finalize
    # the Current->Error file move itself, in case this run's own worker
    # thread never gets back to its finally block to do so (see RunState.
    # program/current_path docstrings).
    state.program = program
    state.current_path = current_path

    seq = 0

    def on_progress(step_key: str, status: str) -> None:
        nonlocal seq
        seq += 1
        label = STEP_DESCRIPTIONS.get(step_key, step_key)
        state.steps.append(StepEvent(key=step_key, label=label, status=status, seq=seq))

        # Not after a force-stop: the stuck call returning late recreated
        # the file in Current/, and it was resumed and recorded a second time
        if current_path is not None and not state.force_stopped:
            id_command["last_step"] = label
            id_command["last_step_time"] = session_now(session).strftime("%Y-%m-%d %H:%M:%S")
            try:
                _write_json(current_path, full_program)
            except OSError:
                pass

        # Live echo (user-requested Sep 2026) - dwarf_session.py already
        # sends these exact "Exposure: X"/"Gain: X"/"IR Filter: X"
        # messages right when it configures them, well before capture
        # actually starts (Setup Astro Photo Parameters, both Tele and
        # Wide) - parsing them here as they arrive gives program_
        # section.py's live view and watch_device.py's Dwarf-II fallback
        # a value for the WHOLE run, not just once it finishes.
        if status == "success" and ":" in step_key:
            prefix, _, value = step_key.partition(":")
            value = value.strip()
            if prefix == "Exposure":
                state.exposure_actual = value
            elif prefix == "Gain":
                state.gain_actual = value
            elif prefix == "IR Filter":
                state.ir_filter_actual = value

    # MAX_RETRIES: see module docstring - astro_dwarf_scheduler.py's own
    # retry_procedure() would do this, but it's never actually called
    # there either (confirmed dead code upstream). Clamped to [1, 10] -
    # matches the editor's own spinbox range, defends against an
    # absurd hand-edited value hammering the device.
    try:
        max_retries = int(id_command.get("max_retries", 3) or 3)
    except (TypeError, ValueError):
        max_retries = 3
    max_retries = max(1, min(10, max_retries))

    succeeded = False
    capture_lost = False
    last_exception: Exception | None = None
    attempt = 0

    while attempt < max_retries:
        if state.stop_event.is_set():
            last_exception = RuntimeError("Session interrupted by user.")
            break
        attempt += 1
        try:
            astro_dwarf_session.start_dwarf_session(
                program, stop_event=state.stop_event, session=session, progress_callback=on_progress
            )
            succeeded = True
            break
        except Exception as e:  # noqa: BLE001 - matches retry_procedure()'s own broad catch
            last_exception = e
            seq += 1
            if _capture_confirmed(state) and not state.stop_event.is_set():
                # The capture runs on the Dwarf (user-set rule, Oct 2026): only
                # its end, the Dwarf's stop or Stop end it - never run again
                # from its goto (that would stop it). Followed again below.
                capture_lost = True
                state.steps.append(StepEvent(
                    key="retry", label=f"Capture following interrupted: {e} - followed again, the capture goes on",
                    status="failed", seq=seq))
                break
            will_retry = attempt < max_retries and not state.stop_event.is_set()
            state.steps.append(
                StepEvent(
                    key="retry",
                    label=(
                        f"Attempt {attempt}/{max_retries} failed: {e} - retrying..."
                        if will_retry
                        else f"Attempt {attempt}/{max_retries} failed: {e} - giving up."
                    ),
                    status="failed",
                    seq=seq,
                )
            )
            if not will_retry:
                break
            # Not in the original retry_procedure() (which loops with no
            # delay at all) - added here as basic defensive spacing so a
            # real hardware fault isn't hammered instantly, since this
            # loop runs up to 10x now instead of never running at all.
            time.sleep(3)

    if state.force_stopped:
        log.warning(f"[{session.dwarf_uid}] Stuck call finally returned after force-stop - discarding its stale result.")
        return

    if capture_lost:
        _keep_following(session, state, program, id_command, current_path, last_exception)
        return

    try:
        if succeeded:
            state.finished_ok = True

            id_command["process"] = "done"
            id_command["result"] = True
            id_command["message"] = "Session completed successfully"
            _set_dwarf_field(id_command, session)
            from components.megastack import megastack_section
            if megastack_section(program):
                # A megastack: no capture - its counts (and total exposure)
                # are already in id_command (components/megastack.py), not
                # the camera's settings of the moment (user-seen: the Sun's
                # 1/10000 shown as its exposure)
                pass
            else:
                _capture_actual_camera_settings(
                    id_command, session,
                    is_wide=bool(program.get("setup_wide_camera", {}).get("do_action")),
                )
                _capture_eq_solving_result(id_command, session)
                _capture_shots_result(id_command, session)
                id_command["count_info"] = state.requested_count_tele if state.requested_count_tele else state.requested_count_wide
                id_command["mosaic_info"] = bool(program.get("setup_camera", {}).get("doMosaic") and program.get("setup_camera", {}).get("do_action"))
                if not id_command["mosaic_info"]:
                    id_command["message"] += _early_stop_note(id_command, session, program)
            state.shots_taken = id_command.get("shots_taken")
            state.shots_stacked = id_command.get("shots_stacked")
            state.exposure_actual = id_command.get("exposure_actual") or ""
            state.gain_actual = id_command.get("gain_actual") or ""

            if current_path is not None:
                dirs = session_dirs_for(session)
                starting_date = id_command.get(
                    "starting_date", session_now(session).strftime("%Y-%m-%d %H:%M:%S")
                )
                dt_str = starting_date.replace(":", "-").replace(" ", "-")
                new_filename_base = re.sub(
                    r"^\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2}_", "", os.path.basename(current_path)
                )
                new_filename = f"{dt_str}_{new_filename_base}"
                done_path = os.path.join(dirs["DONE_DIR"], new_filename)
                os.makedirs(dirs["DONE_DIR"], exist_ok=True)

                _update_process_status(full_program, "done", session=session)
                _write_json(done_path, full_program)
                if os.path.exists(current_path):
                    os.remove(current_path)
                state.last_saved_path = done_path
        else:
            e = last_exception
            state.error = str(e)
            state.finished_ok = False
            id_command["process"] = "error"
            id_command["result"] = False
            id_command["message"] = (
                f"Session failed after {attempt} attempt(s): {e}" if attempt > 1 else f"Session failed: {e}"
            )
            _set_dwarf_field(id_command, session)
            _capture_shots_result(id_command, session)  # <-- ADD: best-effort - if this
                # run made real progress before failing, record it here instead of
                # leaving shots_taken/shots_stacked empty (see id_command.pop() reset
                # at run start - this is what fills them back in when there IS
                # genuine data for THIS run).
            state.shots_taken = id_command.get("shots_taken")
            state.shots_stacked = id_command.get("shots_stacked")

            if current_path is not None:
                dirs = session_dirs_for(session)
                error_path = os.path.join(dirs["ERROR_DIR"], os.path.basename(current_path))
                os.makedirs(dirs["ERROR_DIR"], exist_ok=True)
                _update_process_status(full_program, "done", session=session)
                _write_json(error_path, full_program)
                if os.path.exists(current_path):
                    os.remove(current_path)
                state.last_saved_path = error_path
    finally:
        # Its end-of-session settings for what follows (components/end_of_night.py),
        # before the run is seen as over
        from components import end_of_night
        end_of_night.program_ended(session.dwarf_uid, id_command, bool(state.stop_requested))
        state.running = False
        #clear_run(session.dwarf_uid)
        connection_health.release_command_slot(session.dwarf_uid)


def start_run(
    dwarf_uid: str, program: dict, session, source_filepath: str | None = None
) -> RunState:
    """Starts a new run for this device (raises if one is already
    running, or if a command is otherwise in flight for it right now)
    and returns its RunState immediately - the caller polls it (e.g. via
    a ui.timer) rather than awaiting completion, since a real astro
    session can run for hours. Uses background_tasks.create()
    (fire-and-forget, exception-safe, GC-safe) rather than a bare
    asyncio.create_task(), matching how NiceGUI itself schedules this
    kind of detached work internally (e.g. AwaitableResponse).

    source_filepath: pass the ToDo file's path (see pages/programs.py's
    relaunch()) so this run's progress/outcome gets tracked into Current
    then Done/Error, same as astro_dwarf_scheduler.py would - omit only
    for a throwaway run with nothing to track."""
    print("start_run")

    if is_running(dwarf_uid):
        raise RuntimeError("A program is already running for this device.")
    from components import device_lock  # local import, as connection_health's
    if not device_lock.claim(dwarf_uid):
        raise RuntimeError("This Dwarf is used by another Astro Dwarf Session instance on this PC.")
    from components import connection_health
    if connection_health.wrong_dwarf(dwarf_uid):
        # Another Dwarf answers at its IP (last check, no network here): the
        # program would run on that one
        raise RuntimeError(connection_health.wrong_dwarf_text(session))

    # Marked here, BEFORE the background thread even starts (user-
    # reported Sep 2026: a real overnight log showed a scheduled
    # program's start starved for 18 minutes straight - health_check's
    # own poll cadence happened to phase-lock against scheduler_loop's
    # retry cadence, so it kept winning the slot-acquire race every
    # single time). Cleared in _run_starting_blocking() below the
    # moment its own acquire attempt actually resolves - see
    # connection_health.clear_priority_pending()'s own docstring for why
    # this shouldn't linger any longer than that.
    connection_health.mark_priority_pending(dwarf_uid)

    # Neither check above knows about activity astro_dwarf_session didn't
    # itself start (a manual session from the official Dwarf app, or an
    # on-device native shooting-schedule task currently running) - without
    # this, start_run() would happily fire goto/calibration/capture-start
    # commands on top of whatever's already happening, interrupting it.
    # The Dwarf's OWN scheduling logic already queues a shooting-schedule
    # task behind a running capture gracefully (field-confirmed) - but
    # that graceful handling is on the RECEIVING end for a schedule sync,
    # not for a full manual start_dwarf_session() run, which actively
    # drives goto/calibration/capture from the first step.

    state = RunState(dwarf_uid=dwarf_uid)
    state.program_name = program.get("id_command", {}).get("description") or ""
    # Surfaced by device_card.py's "capturing"/"program_running" banner
    # (user-requested Sep 2026: "peut etre l'heure final si presente") -
    # whichever camera section is actually active carries the optional
    # end_time (see program_editor.py's prog_end_time field); "" if
    # neither is set, in which case the banner just omits it.
    state.end_time_display = (
        program.get("setup_camera", {}).get("end_time")
        or program.get("setup_wide_camera", {}).get("end_time")
        or ""
    )
    state.requested_count_tele = (
        program.get("setup_camera", {}).get("count")
        if program.get("setup_camera", {}).get("do_action")
        else ""
    ) or ""
    state.requested_count_wide = (
        program.get("setup_wide_camera", {}).get("count")
        if program.get("setup_wide_camera", {}).get("do_action")
        else ""
    ) or ""
    _runs[dwarf_uid] = state
    
    background_tasks.create(
        run.io_bound(
            _run_starting_blocking,
            dwarf_uid,
            program,
            session,
            state,
            source_filepath,
        ),
        name=f"scheduler-{dwarf_uid}",
    )

    return state


def request_stop(dwarf_uid: str) -> None:
    """Signals stop_event - dwarf_session.py's own interrupted() checks
    this between steps and short-circuits try_attemps()'s retry loop.
    Does not forcibly kill the worker thread (not possible/safe to do
    from here); the run stops at its next checkpoint, not necessarily
    instantly."""
    state = _runs.get(dwarf_uid)
    if state:
        state.stop_requested = True
        state.stop_event.set()


def clear_run(dwarf_uid: str) -> None:
    """Drops the finished run's state so the UI can start fresh (e.g.
    after reviewing a completed/failed run's step log)."""
    if not is_running(dwarf_uid):
        _runs.pop(dwarf_uid, None)
