"""Active connectivity verification, on top of DwarfSession.is_connected.

DwarfSession.is_connected only checks whether a client_instance/websocket
OBJECT REFERENCE exists - confirmed in dwarf_python_api's
send_socket_message() (dwarf_session_socket.py): the ERROR_TIMEOUT branch
just logs and returns False, it never calls stop_event_loop() or clears
client_instance/websocket the way the DISCONNECTED branch right above it
does. So a Wi-Fi glitch that causes a command timeout mid-session (rather
than a clean protocol-level disconnect) leaves is_connected stuck at True
forever - the UI would keep showing "Connected" even though every
subsequent command times out.

This module tracks, per dwarf_uid, whether the last ACTIVE check (a real
round-trip command, not just reading cached fields via get_client_status)
actually succeeded, and exposes is_actually_connected() for the UI to
combine with session.is_connected.

IMPORTANT LATENCY NOTE (found via real hardware testing): the check
itself (perform_get_device_state_info) can take anywhere from ~30s to
the full 150s (dwarf_python_api's gb_timeout) to come back False during
a real outage, DEPENDING on whether session.client_instance still looks
alive at the time - if it does (the common case, since nothing clears
it on a plain command timeout, see above), connect_socket() reuses it
via send_socket_message()'s 150s gb_timeout rather than the faster ~30s
init_socket() connection-establishment path. That's a much longer
"blind window" than the ~12s check cadence below suggests on its own -
see _PRESUMED_LOST_AFTER_S.

CONCURRENCY NOTE (found via a `cmd_send: None` anomaly in a real log):
session.client_instance.command is a SINGLE, UNLOCKED attribute in
dwarf_python_api (websockets_utils.py) - send_message() sets it, the
receive loop reads it to tag which outstanding request a reply belongs
to, and send_socket_message() resets it to None once done. There's no
locking around any of this. dwarf_python_api's own send_socket_message()
already defends against a MISMATCHED reply for the SAME request being
wrongly accepted (process_command() compares cmd_send/cmd_recv and
retries on a mismatch) - but nothing stops TWO DIFFERENT commands for
the SAME session from being sent concurrently in the first place, which
is exactly what could make that field race. This module's
try_acquire_command_slot()/release_command_slot() close that gap on our
side: every call site that sends a command for a given session - this
module's own active check AND every user-triggered action in
pages/session.py - claims the same per-uid slot first, so at most one
command is ever in flight for a given Dwarf regardless of which page or
tab triggered it.

AUTO-RECONNECT: mirrors a feature added to the Dwarfium project - when
the active check confirms a device has actually dropped, this module
automatically retries reconnecting up to _MAX_AUTO_RECONNECT_ATTEMPTS
times before giving up. Deliberately does NOT resend whatever command
was in flight when the drop happened - only the link is re-established,
never a replay of the interrupted action, to avoid risking a duplicate
(e.g. a capture command firing twice on the device).

The reconnect step itself: SET_TIME (opening the socket sends
GET_DEVICE_STATE_INFO), timezone and location, then astro mode entered
again only when nothing runs - no program of this app, no camera / motor
/ focus operation reported by the device (_enter_astro_mode_if_idle()).
A network drop doesn't necessarily mean the device left astro mode - a
capture may still be running fine on its side, and switching modes then
could disrupt it. But a Dwarf that restarted has its camera closed
(user log, Oct 2026: the Mini powered off and back on, auto-reconnected,
then its autofocus refused CAMERA_TELE_CLOSED until a manual Reconnect).
The manual Connect / Reconnect (connect_and_enter_astro_mode()) does the
same since Oct 2026 - astro mode switched during a capture hung a DWARF 3.

If all auto-reconnect attempts fail, the device is left in the existing
"connection lost" state for the user to retry manually via pages/
session.py's Reconnect button, which also clears the "exhausted" flag
so auto-reconnect gets another fresh shot next time.

PRIORITY OVER SCHEDULED STARTS AND MANUAL ACTIONS (user-reported Sep
2026, real overnight log): a scheduled program's start was starved for
a full 18 minutes - this module's own ~_CHECK_INTERVAL_S poll cadence
happened to phase-lock against scheduler_loop's own retry cadence (same
interval), so every single scheduler_runner.start_run() attempt lost
the slot-acquire race to a health_check that had *just* grabbed it
moments earlier, over and over, until health_check finally stalled to
its full 150s worst case (see the latency note above) and released it
for good. The same race hits a one-off manual action button too
(components/actions_section.py's _run_and_notify(), user-reported
separately: "appareil occupe" when clicking an Actions button, roughly
every ~_CHECK_INTERVAL_S). mark_priority_pending()/clear_priority_
pending() (called from both start_run() and _run_and_notify() around
their own acquire attempt) make maybe_check() back off entirely while
either kind of higher-priority request is pending for a uid, so it
always gets the very next opening instead of having to out-race a
periodic check indefinitely.

EVENT LOOP CLEANUP: a device-initiated disconnect (CMD_NOTIFY_POWER_OFF)
calls WebSocketClient.disconnect() internally (websockets_utils.py) and
correctly clears self.websocket, so session.is_connected does flip to
False - but that low-level disconnect() has no reference to the owning
DwarfSession, so it can't call stop_event_loop() to actually join
session.event_loop_thread. Left alone, that thread just sits idle
forever (a real, if fairly harmless, leak - seen as noisy "Task was
destroyed" messages when the process eventually exits). Fixed here
instead, in maybe_check(): the first time a poll tick notices
is_connected went False while a thread is still around, it calls
stop_event_loop() to join it properly - this is the right layer for
that cleanup, since only the application (holding the DwarfSession)
can call it, not the protocol-level WebSocketClient itself."""
from __future__ import annotations

import asyncio
import time

from components import device_lock, device_prefs
import dwarf_python_api.lib.my_logger as log

from nicegui import background_tasks, run

from dwarf_python_api.lib.dwarf_session import DwarfSession
from dwarf_python_api.lib.dwarf_session_socket import stop_event_loop
from dwarf_python_api.lib.dwarf_utils import (
    perform_disconnect,
    perform_enter_astro_mode,
    perform_get_device_state_info,
    perform_read_astro_stacking_status_v3,
    perform_set_location,
    perform_time,
    perform_timezone,
)

# How often to actively probe a session that LOOKS connected (seconds).
# Deliberately much longer than the UI's ~2s display refresh - this
# sends a real command to the device, unlike the cheap in-memory status
# reads (get_client_status) used for the rest of the polling.
_CHECK_INTERVAL_S = 12.0
# How long a change of a setting waits for the command being sent
_SLOT_WAIT_S = 6.0

# If a check has been running (unresolved) for longer than this, treat
# the session as disconnected FOR DISPLAY PURPOSES already, rather than
# silently keep showing "Connected" for up to gb_timeout=150s while the
# underlying blocking call is still stuck waiting for a reply that will
# never come. The slow call keeps running in its own thread regardless
# (it can't be cancelled mid-flight - dwarf_python_api has no support
# for that) and _last_check_ok / the command slot are updated normally
# once it eventually does return, this just stops the UI from lying in
# the meantime.
_PRESUMED_LOST_AFTER_S = 15.0

# Auto-reconnect only actually STARTS once the active check's own
# up-to-150s round trip finally comes back False (see the LATENCY NOTE
# above) - it does not fire the moment _PRESUMED_LOST_AFTER_S flips the
# UI to "connection lost". A known, accepted limitation for v1: the
# display goes stale-looking (~15s) well before the automatic recovery
# attempt actually begins (up to 150s later). Tightening that gap would
# mean racing to reconnect while the original stuck call might still be
# running in its own thread - left as a possible future improvement.
_MAX_AUTO_RECONNECT_ATTEMPTS = 3
_AUTO_RECONNECT_DELAY_S = 3.0

_last_check_at: dict[str, float] = {}
_last_check_ok: dict[str, bool] = {}
_check_started_at: dict[str, float] = {}

# Shared across ALL command-sending call sites for a session (this
# module's own active check AND every user action in pages/session.py) -
# see the CONCURRENCY NOTE above for why this needs to be a single
# shared registry rather than each call site guarding only itself.
_command_in_flight: set[str] = set()
# Diagnostic only (user-requested Sep 2026: "device busy" shown often
# when sending a schedule, unclear whether it's a brief/expected
# contention or a slot stuck forever - traced here rather than actively
# debugged right now). Records WHO holds each uid's slot and WHEN it was
# acquired, purely for the log lines below - not used for any logic.
_command_in_flight_since: dict[str, float] = {}
_command_in_flight_caller: dict[str, str] = {}

# uids where _MAX_AUTO_RECONNECT_ATTEMPTS auto-reconnect attempts just
# failed in a row - stop auto-retrying until the user manually
# reconnects (which clears this, see mark_just_connected()).
_auto_reconnect_exhausted: set[str] = set()
# ... retried every _SLOW_RETRY_S while a program is in progress on it
# (user-asked Oct 2026: the PC running Tailscale switched off at night, the
# Dwarf not reconnected until morning - its program's end time, end of
# capture and low battery missed). Never stops a capture: reconnecting only
# follows it again (scheduler_runner.reconcile_orphaned_current_files).
_SLOW_RETRY_S = 300
_exhausted_at: dict[str, float] = {}
_auto_reconnect_in_progress: set[str] = set()

# uids where a HIGHER-PRIORITY acquire attempt is currently in flight -
# either scheduler_runner.start_run() (user-reported Sep 2026, real
# overnight log: a scheduled program's start was starved for a FULL 18
# minutes - health_check's own ~15s poll cadence happened to phase-lock
# against scheduler_loop's own ~15s tick, so every single retry lost
# the race to a health_check that had *just* grabbed the slot moments
# earlier, over and over, until health_check finally stalled to its
# full 150s worst case and released it for good) OR a manual action
# button (components/actions_section.py's _run_and_notify() - same
# race, user-reported Sep 2026: "appareil occupe... du a la commande
# qui tourne toutes les 12 secondes" while just trying to fire a single
# one-off command from the Actions section). maybe_check() below backs
# off entirely while a uid is marked here, so either kind of pending
# request always gets the very next opening instead of having to
# out-race a periodic check indefinitely.
_priority_pending: set[str] = set()

_manual_disconnect: set[str] = set()

# Taken over (user-reported Oct 2026, Dwarf Mini): a Dwarf that drops the
# connection _QUICK_DROP_S after each (re)connection is being used by
# another client - the Mini accepts only one connection, whatever the
# client_id (an older Astro Dwarf Session, another PC, the official app).
# Auto-reconnecting would just take it back from that client, which then
# takes it back in turn. After _MAX_QUICK_DROPS such drops in a row, auto-
# reconnect stops until the user connects again themselves.
_QUICK_DROP_S = 60.0
_MAX_QUICK_DROPS = 3
_connected_at: dict[str, float] = {}
_quick_drops: dict[str, int] = {}
_taken_over: set[str] = set()


def _note_drop(dwarf_uid: str) -> None:
    """Records a lost connection (once per connection): a drop within
    _QUICK_DROP_S of connecting counts towards the taken-over state."""
    started = _connected_at.pop(dwarf_uid, None)
    if started is None:
        return
    if time.monotonic() - started < _QUICK_DROP_S:
        _quick_drops[dwarf_uid] = _quick_drops.get(dwarf_uid, 0) + 1
        if _quick_drops[dwarf_uid] >= _MAX_QUICK_DROPS:
            _taken_over.add(dwarf_uid)
            log.warning(
                f"[{dwarf_uid}] Connection dropped {_quick_drops[dwarf_uid]} times right after connecting - "
                "another client is using this Dwarf, auto-reconnect stopped."
            )
    else:
        _quick_drops.pop(dwarf_uid, None)


def is_taken_over(dwarf_uid: str) -> bool:
    """True when auto-reconnect stopped because another client keeps
    taking this Dwarf (see _note_drop())."""
    return dwarf_uid in _taken_over


def clear_taken_over(dwarf_uid: str) -> None:
    """Call on a manual connect: the user decides to take the Dwarf back."""
    _taken_over.discard(dwarf_uid)
    _quick_drops.pop(dwarf_uid, None)


def mark_manual_disconnect(dwarf_uid: str) -> None:
    """Called by the UI's own Disconnect action - suppresses auto_
    reconnect() for this device until the user reconnects it themselves
    (mark_just_connected() or an explicit new connect action clears
    this)."""
    _manual_disconnect.add(dwarf_uid)
    # Not a drop: doesn't count towards the taken-over state
    _connected_at.pop(dwarf_uid, None)


def clear_manual_disconnect(dwarf_uid: str) -> None:
    _manual_disconnect.discard(dwarf_uid)


def is_manually_disconnected(dwarf_uid: str) -> bool:
    return dwarf_uid in _manual_disconnect


def connected_since(dwarf_uid: str, moment: float) -> bool:
    """A connection was made after `moment` (time.monotonic())."""
    return _connected_at.get(dwarf_uid, 0.0) > moment


def mark_priority_pending(dwarf_uid: str) -> None:
    """Call right before attempting to acquire the command slot for a
    higher-priority request (a NEW scheduler_runner run, or a manual
    action button click) - not while that request already holds the
    slot itself, only during the brief acquire race this exists to
    protect."""
    _priority_pending.add(dwarf_uid)


def clear_priority_pending(dwarf_uid: str) -> None:
    """Call once the acquire attempt above has resolved, success or
    failure - this flag's only job is to win that one race, not to
    keep suppressing health checks for the whole duration of whatever
    comes after (the slot itself, once actually held, already does
    that)."""
    _priority_pending.discard(dwarf_uid)


def try_acquire_command_slot(dwarf_uid: str, caller: str = "?") -> bool:
    """Claims the exclusive right to send ONE command to this device.
    Returns False if another command - ours or a user action from
    pages/session.py - is already in flight for it; the caller should
    back off (skip this tick, or tell the user to wait) rather than
    risk racing dwarf_python_api's unlocked client_instance.command.

    `caller` is a short label identifying WHO is asking (e.g.
    "api_routes.sync", "session.refresh_schedules", "health_check") -
    diagnostic only, logged so a persistently-busy report can be traced
    to whichever call site is actually (or wrongly still) holding it.
    """
    if dwarf_uid in _command_in_flight:
        held_by = _command_in_flight_caller.get(dwarf_uid, "?")
        held_since = _command_in_flight_since.get(dwarf_uid)
        held_for = f"{time.monotonic() - held_since:.1f}s" if held_since else "?"
        log.info(f"[{dwarf_uid}] slot busy: {caller!r} denied - held by {held_by!r} for {held_for} so far.")
        return False
    _command_in_flight.add(dwarf_uid)
    _command_in_flight_since[dwarf_uid] = time.monotonic()
    _command_in_flight_caller[dwarf_uid] = caller
    log.debug(f"[{dwarf_uid}] slot acquired by {caller!r}.")
    return True


def acquire_with_priority(dwarf_uid: str, caller: str = "?") -> bool:
    """try_acquire_command_slot() for a user action: marked priority
    pending around the attempt (see mark_priority_pending()), so it wins
    the race against this module's own periodic check."""
    mark_priority_pending(dwarf_uid)
    try:
        return try_acquire_command_slot(dwarf_uid, caller=caller)
    finally:
        clear_priority_pending(dwarf_uid)


async def wait_for_command_slot(dwarf_uid: str, caller: str = "?", timeout: float = _SLOT_WAIT_S) -> bool:
    """acquire_with_priority(), waiting for a short command to end first: the
    periodic health check, sent soon after the page opens, made the first
    change of a setting refused (user-reported Jan 2027). A program holds the
    slot until its end: refused at once."""
    from components import scheduler_runner  # local import - imports this module

    until = time.monotonic() + timeout
    mark_priority_pending(dwarf_uid)   # no new health check meanwhile
    try:
        while is_busy(dwarf_uid) and not scheduler_runner.is_running(dwarf_uid) and time.monotonic() < until:
            await asyncio.sleep(0.1)
        return try_acquire_command_slot(dwarf_uid, caller=caller)
    finally:
        clear_priority_pending(dwarf_uid)


def release_command_slot(dwarf_uid: str) -> None:
    held_since = _command_in_flight_since.pop(dwarf_uid, None)
    caller = _command_in_flight_caller.pop(dwarf_uid, "?")
    _command_in_flight.discard(dwarf_uid)
    if held_since is not None:
        held_for = time.monotonic() - held_since
        log_fn = log.warning if held_for > 5.0 else log.debug
        log_fn(f"[{dwarf_uid}] slot released by {caller!r} after {held_for:.1f}s.")


def command_in_flight_duration(dwarf_uid: str) -> float | None:
    """Seconds since the current slot holder (if any) acquired it, or
    None if the slot is free right now. User-requested Sep 2026, after
    a confirmed real stuck-thread incident: scheduler_runner.py's own
    watchdog (see its check_stuck_runs()) uses this to force-release a
    run that's been holding the slot far longer than any real capture
    should - a leaked thread stuck forever inside dwarf_python_api's
    own send_socket_message() (its future_cnx.done() busy-wait can spin
    forever if session.event_loop was torn down mid-wait, e.g. by a
    disconnect during an active capture)."""
    since = _command_in_flight_since.get(dwarf_uid)
    return (time.monotonic() - since) if since is not None else None

def is_busy(dwarf_uid: str) -> bool:
    """Read-only check - does NOT claim the slot. For UI/API code that
    only wants to know/display whether a command is in flight (e.g. a
    manual astro_dwarf_session run) without racing to acquire it."""
    return dwarf_uid in _command_in_flight

def keep_alive(dwarf_uid: str) -> None:
    """For a long task holding the command slot (horizon capture): it is
    talking to the Dwarf, so the connection is not presumed lost."""
    _check_started_at[dwarf_uid] = time.monotonic()

def is_actually_connected(session: DwarfSession) -> bool:
    """session.is_connected AND no active check has failed since AND no
    command has been stuck unresolved for longer than _PRESUMED_LOST_AFTER_S."""
    if not session.is_connected:
        return False

    uid = session.dwarf_uid
    if uid in _command_in_flight:
        started = _check_started_at.get(uid)
        if started is not None and time.monotonic() - started > _PRESUMED_LOST_AFTER_S:
            return False

    return _last_check_ok.get(uid, True)


# Who answers at a Dwarf's IP (user-reported Oct 2026: two Dwarfs with one
# IP in their configs - connecting one reached the other, and Force
# Bluetooth then took the other's identity): uid -> (ip, the other uid
# answering there or None, when checked)
_IDENTITY_TTL_S = 300
_identity: dict[str, tuple[str, str | None, float]] = {}


def check_identity(session) -> str | None:
    """Blocking (2 s at most). The uid (or HTTP name) of ANOTHER Dwarf
    answering at this Dwarf's IP (its HTTP deviceInfo, see _other_dwarf()),
    else None - also when nothing answers there or the model has no such
    API: the connection then goes on as before. Checked again after
    _IDENTITY_TTL_S, or when the IP changed."""
    from device_provisioning import read_device_identity

    uid, ip = session.dwarf_uid, (session.config.dwarf_ip or "").strip()
    if not ip:
        return None
    cached = _identity.get(uid)
    if cached and cached[0] == ip and time.monotonic() - cached[2] < _IDENTITY_TTL_S:
        return cached[1]
    info = read_device_identity(ip, timeout=2)
    other = _other_dwarf(uid, info["uid"]) if info and info.get("uid") else None
    _identity[uid] = (ip, other, time.monotonic())
    if other:
        log.warning(f"[{uid}] {ip} is answered by another Dwarf ({other}): not connected - "
                    "two Dwarfs with the same IP? Update this one's IP (Settings).")
    return other


_HTTP_NAMES_FILE = "http_names.json"


def _http_names() -> dict:
    import json
    from components.my_targets import USER_DIR
    try:
        data = json.loads((USER_DIR / _HTTP_NAMES_FILE).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _remember_http_name(uid: str, name: str) -> None:
    from components.json_files import write_json_atomic
    from components.my_targets import USER_DIR
    names = _http_names()
    if names.get(uid) == name:
        return
    names[uid] = name
    try:
        USER_DIR.mkdir(parents=True, exist_ok=True)
        write_json_atomic(str(USER_DIR / _HTTP_NAMES_FILE), names)
    except OSError as e:
        log.warning(f"[{uid}] its HTTP name not kept: {e}")


def _other_dwarf(uid: str, name: str) -> str | None:
    """Whether the deviceName answering at this Dwarf's IP is another
    Dwarf's. It isn't always the dwarf_uid (its Bluetooth name - user-
    reported Oct 2026: DWARF3_3AD946 answers DWARF3_3AD246 over HTTP), so:
    this uid or the name this Dwarf gave before -> itself; another
    registered Dwarf's uid or HTTP name -> that one; else, the first time,
    kept as this Dwarf's name; a name differing from the one kept -> another
    Dwarf."""
    from dwarf_python_api.lib.dwarf_session import get_manager

    names = _http_names()
    known = names.get(uid)
    if name == uid or name == known:
        return None
    for session in get_manager().all():
        if session.dwarf_uid != uid and name in (session.dwarf_uid, names.get(session.dwarf_uid)):
            return session.dwarf_uid
    if known is None and _close_names(uid, name):
        log.notice(f"[{uid}] answers {name} over HTTP: kept as its name")
        _remember_http_name(uid, name)
        return None
    return name


def _close_names(uid: str, name: str) -> bool:
    """The same model ("DWARF3_") and at most 2 characters apart - a
    Dwarf's HTTP name next to its Bluetooth one (3AD946 / 3AD246), not
    another Dwarf (3C2E2A): learning that one, with the IPs already
    swapped, would hide the mix-up for good."""
    prefix_a, _, rest_a = uid.rpartition("_")
    prefix_b, _, rest_b = name.rpartition("_")
    if prefix_a != prefix_b or len(rest_a) != len(rest_b):
        return False
    return sum(1 for x, y in zip(rest_a.upper(), rest_b.upper()) if x != y) <= 2


def wrong_dwarf(uid: str) -> str | None:
    """The other Dwarf found at this one's IP by the last check_identity()
    (no network), None when none."""
    cached = _identity.get(uid)
    return cached[1] if cached else None


def wrong_dwarf_text(session) -> str:
    from components.i18n import t
    from device_registry import device_name
    from dwarf_python_api.lib.dwarf_session import get_manager

    other = wrong_dwarf(session.dwarf_uid) or ""
    same = next((s for s in get_manager().all() if s.dwarf_uid == other), None)
    return t("wrong_dwarf_at_ip", ip=session.config.dwarf_ip, name=device_name(session),
             other=device_name(same) if same is not None else other)


async def connect_and_enter_astro_mode(session) -> bool:
    """The manual Connect / Reconnect (pages/session.py, the dashboard's
    Connect all). Time, timezone and location pushed as the official app
    does on every connection (the native schedule runs on the device
    clock), then astro mode entered only when nothing runs
    (_enter_astro_mode_if_idle())."""
    if not device_lock.claim(session.dwarf_uid):
        # Another Astro Dwarf Session instance on this PC uses this Dwarf
        return False
    if await run.io_bound(check_identity, session):   # another Dwarf at its IP
        return False
    # Connected first (SET_TIME opens the socket, which asks
    # GET_DEVICE_STATE_INFO), astro mode only when nothing runs (user log,
    # Oct 2026: Connect clicked at 00:20 on a DWARF 3 capturing for 3 h -
    # its SWITCH_SHOOTING_MODE was never answered, nor any command after,
    # the capture stopped at 141 images and its stacked FITS was never
    # written). As the auto-reconnect does.
    if await run.io_bound(perform_time, session=session) is False:
        return False
    for label, func in (("timezone", perform_timezone), ("location", perform_set_location)):
        if await run.io_bound(func, session=session) is False:
            log.warning(f"[{session.dwarf_uid}] Device {label} not synced.")
    await run.io_bound(_enter_astro_mode_if_idle, session)
    return True


def _device_busy(session: DwarfSession) -> bool:
    """True when the GET_DEVICE_STATE_INFO received on connect shows a
    camera, motor or focus operation in progress (capture, goto,
    tracking, calibration, autofocus...), or when there is no such
    answer to look at - in doubt, busy."""
    client = getattr(session, "client_instance", None)
    info = getattr(client, "last_device_state_info", None)
    if info is None:
        return True
    for holder in (
        info.tele_camera_state_info.exclusive_state,
        info.wide_camera_state_info.exclusive_state,
        info.motion_motor_state_info.exclusive_state,
        info.focus_motor_state_info.exclusive_state,
    ):
        which = holder.WhichOneof("current_state")
        if which is None:
            continue
        # OperationState / AstroState: 0 IDLE, 3 STOPPED - anything else
        # (RUNNING, STOPPING, PLATE_SOLVING) means something is going on.
        if getattr(getattr(holder, which), "state", 0) not in (0, 3):
            return True
    return False


def _enter_astro_mode_if_idle(session: DwarfSession) -> None:
    """Blocking (run.io_bound); the caller holds the command slot.

    An automatic connection enters astro mode like the manual Connect
    does: at startup (user-reported Oct 2026: else no SWITCH_SHOOTING_MODE
    / ENTER_CAMERA, so no RTSP live view until a manual Disconnect /
    Connect) and after a reconnect - a Dwarf that restarted has its camera
    closed (user log, Oct 2026: autofocus refused CAMERA_TELE_CLOSED).
    Skipped when a program runs here or the device reports an operation in
    progress (e.g. a capture going on through a network drop, or left
    running by a previous app instance and resumed by
    reconcile_orphaned_current_files() right after): switching modes then
    could disrupt it. Best effort: a failure is logged, the connection
    itself is not failed."""
    uid = session.dwarf_uid
    from components import scheduler_runner  # local import - imports this module

    if scheduler_runner.is_running(uid) or _device_busy(session):
        log.notice(f"[{uid}] Connection: device busy (capture, goto...), astro mode not entered.")
        return
    try:
        ok = perform_enter_astro_mode(session=session)
    except Exception as e:  # never break a connect over this
        ok = False
        log.warning(f"[{uid}] Connection: entering astro mode failed: {e}")
    if ok is False:
        log.warning(f"[{uid}] Connection: astro mode not entered.")


async def _auto_reconnect(session: DwarfSession) -> None:
    """Runs as a detached background task (see maybe_check()) - never
    awaited by the poll loop, since a reconnect sequence can itself
    take a while per attempt.

    Time / timezone / location, then astro mode only when nothing runs
    (_enter_astro_mode_if_idle()) - not connect_and_enter_astro_mode():
    see the module docstring's AUTO-RECONNECT section."""
    uid = session.dwarf_uid
    if uid in _auto_reconnect_in_progress:
        return
    if not device_lock.claim(uid):
        # Used by another instance on this PC: connecting would drop it
        # (same client_id). Not counted as a failed attempt - retried on
        # the next poll tick, so this instance takes over once it's free.
        return
    _auto_reconnect_in_progress.add(uid)
    try:
        if await run.io_bound(check_identity, session):   # another Dwarf at its IP: not this one
            return
        for attempt in range(1, _MAX_AUTO_RECONNECT_ATTEMPTS + 1):
            if not try_acquire_command_slot(uid, caller="auto_reconnect"):
                return
            try:
                await run.io_bound(perform_disconnect, session=session)
                # The reconnect is opened by SET_TIME itself (user-tested,
                # Oct 2026: ~5 s instead of ~11 s). Opening the socket
                # already sends GET_DEVICE_STATE_INFO (send_message_init),
                # so the former explicit perform_get_device_state_info()
                # only asked the same thing twice. This also covers the
                # automatic connection at app startup: the device clock is
                # set like the official app does on every connection.
                result = await run.io_bound(perform_time, session=session)
                success = result is not False
                if success:
                    # Best effort, never the success criterion: both return
                    # False (without sending) when the timezone / location
                    # is not configured, which must not count as a failed
                    # reconnect.
                    for label, func in (("timezone", perform_timezone), ("location", perform_set_location)):
                        if await run.io_bound(func, session=session) is False:
                            log.warning(f"[{uid}] Device {label} not synced.")
                    await run.io_bound(_enter_astro_mode_if_idle, session)
                    # Reconciliation runs here, still holding the slot -
                    # see reconcile_after_reconnect()'s own docstring
                    # (user-reported Sep 2026: a force-stopped run's
                    # device can go on to finish its capture on its own;
                    # done here, before release, so no new run can start
                    # sending commands to this device concurrently while
                    # we're correcting its Error/Done file).
                    from components import scheduler_runner
                    await run.io_bound(scheduler_runner.reconcile_after_reconnect, uid, session)
                    await run.io_bound(scheduler_runner.reconcile_orphaned_current_files, session.dwarf_uid, session)
            finally:
                release_command_slot(uid)

            if success:
                mark_just_connected(uid)
                _auto_reconnect_exhausted.discard(uid)
                return

            if attempt < _MAX_AUTO_RECONNECT_ATTEMPTS:
                await asyncio.sleep(_AUTO_RECONNECT_DELAY_S)

        _auto_reconnect_exhausted.add(uid)
        _exhausted_at[uid] = time.monotonic()
    finally:
        _auto_reconnect_in_progress.discard(uid)

async def _cleanup_stale_event_loop(session: DwarfSession) -> None:
    """See the module docstring's EVENT LOOP CLEANUP section.

    Two things fixed here after a real crash caught this in testing:
    1) stop_event_loop() is BLOCKING (thread.join() etc.) - it must go
       through run.io_bound() like every other dwarf_python_api call in
       this app, never called directly from an async function (that
       would freeze NiceGUI's single event loop, and every client with
       it, for however long the join takes).
    2) It must go through the SAME command slot as every other operation
       on this session. Without that guard, this cleanup - running on
       every poll tick for a disconnected session - could close
       session.event_loop out from under a concurrent user action (e.g.
       clicking Connect right as a poll tick ran), which is exactly what
       produced a real "Event loop is closed" crash inside
       perform_enter_astro_mode(). If the slot is already held, some
       real operation (or another cleanup pass) owns this session right
       now - skip and let a later poll tick retry instead of racing it.
    """
    thread = getattr(session, "event_loop_thread", None)
    if thread is None or not thread.is_alive():
        return

    uid = session.dwarf_uid
    if not try_acquire_command_slot(uid, caller="cleanup_stale_loop"):
        return
    try:
        await run.io_bound(stop_event_loop, session=session)
    except Exception as e:  # noqa: BLE001 - best-effort cleanup, never worth crashing a poll tick over
        import dwarf_python_api.lib.my_logger as log

        log.warning(f"[{uid}] Error cleaning up stale event loop: {e}")
    finally:
        release_command_slot(uid)


def _slow_retry_due(session: DwarfSession) -> bool:
    """An exhausted auto-reconnect tried again: _SLOW_RETRY_S after the last
    failed round, while a program is in progress on this Dwarf. Not when it
    was taken over (another client, the official app: manual mode) or
    disconnected by the user - the caller checks those."""
    uid = session.dwarf_uid
    if time.monotonic() - _exhausted_at.get(uid, 0.0) < _SLOW_RETRY_S:
        return False
    from components import scheduler_runner  # local import - imports this module
    if not scheduler_runner.has_program_in_progress(session):
        return False
    _exhausted_at[uid] = time.monotonic()
    log.notice(f"[{uid}] A program is in progress on this Dwarf: trying to reconnect again.")
    return True


async def maybe_check(session: DwarfSession) -> None:
    """Call this on every poll tick for a session that looks connected.
    Only actually probes the device every _CHECK_INTERVAL_S, and backs
    off entirely if a command (ours or a user action) is already in
    flight for this device - see try_acquire_command_slot(). If the
    check confirms the device has dropped, kicks off _auto_reconnect()
    as a detached background task (unless already exhausted or already
    running for this uid)."""
    if not session.is_connected:
        await _cleanup_stale_event_loop(session)
        forget(session.dwarf_uid)
        uid = session.dwarf_uid
        _note_drop(uid)
        if (
            uid not in _manual_disconnect
            and uid not in _taken_over
            # Hidden on the dashboard: not used for now, no auto-connect
            and not device_prefs.is_hidden(uid)
            and (uid not in _auto_reconnect_exhausted or _slow_retry_due(session))
            and uid not in _auto_reconnect_in_progress
        ):
            background_tasks.create(_auto_reconnect(session), name=f"auto-reconnect-{uid}")
        return

    uid = session.dwarf_uid
    if uid in _priority_pending:
        return
    now = time.monotonic()
    if now - _last_check_at.get(uid, 0.0) < _CHECK_INTERVAL_S:
        return
    from components import scheduler_runner  # local import - imports this module

    if scheduler_runner.is_running(uid):
        # A program (or a run resumed after a restart) holds the slot for
        # its whole duration and follows the device itself: no check to
        # send (user-reported Oct 2026: a resumed run logged a "slot busy"
        # denial for the health check every second, all night).
        return
    if not try_acquire_command_slot(uid, caller="health_check"):
        # Busy with a one-off command: next try after the normal interval,
        # not on every poll tick of every open page.
        _last_check_at[uid] = now
        return

    _check_started_at[uid] = time.monotonic()
    try:
        result = await run.io_bound(perform_get_device_state_info, session=session)
        ok = result is not False
        _last_check_ok[uid] = ok
        _last_check_at[uid] = time.monotonic()
    finally:
        release_command_slot(uid)
        _check_started_at.pop(uid, None)

    if not ok:
        _note_drop(uid)
    elif uid in _connected_at and time.monotonic() - _connected_at[uid] >= _QUICK_DROP_S:
        # Held long enough: earlier quick drops were not a takeover
        _quick_drops.pop(uid, None)
    if (
        not ok
        and uid not in _auto_reconnect_exhausted
        and uid not in _auto_reconnect_in_progress
        and uid not in _taken_over
    ):
        background_tasks.create(_auto_reconnect(session), name=f"auto-reconnect-{uid}")


def forget(dwarf_uid: str) -> None:
    """Call after a manual disconnect so a stale failed check doesn't
    linger and immediately re-flag a fresh connection as dead."""
    _last_check_ok.pop(dwarf_uid, None)
    _last_check_at.pop(dwarf_uid, None)


def mark_just_connected(dwarf_uid: str) -> None:
    """Call right after a successful connect/reconnect (manual or
    automatic). Without this, a freshly-connected device has no
    _last_check_at entry yet, so the very NEXT poll tick (up to ~2s
    later, not the intended _CHECK_INTERVAL_S) would immediately fire an
    active check - this sets "now" as the baseline instead. Also clears
    _auto_reconnect_exhausted, so a device the user just fixed manually
    (or that recovered on its own) is eligible for auto-reconnect again
    next time it drops."""
    _last_check_ok.pop(dwarf_uid, None)
    _last_check_at[dwarf_uid] = time.monotonic()
    _connected_at[dwarf_uid] = time.monotonic()
    _auto_reconnect_exhausted.discard(dwarf_uid)
