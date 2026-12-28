"""Reconnects a known Dwarf after the phone put it back on the home Wi-Fi
(user-requested Dec 2026): the hotspot cut its connection, and by the time
it is back the 3 quick auto-reconnect attempts (connection_health.py) are
over - Reconnect had to be tapped on its page, which the phone, on the QR
code's page (wake_dwarf.html), didn't have at hand.

That page posts the IP the Dwarf gave over Bluetooth (POST /api/reconnect-
dwarf, api_routes.py), then asks how it goes (GET, same path): the Dwarf
needs a moment before it answers, so the connection is tried for up to
_GIVE_UP_AFTER_S. A Dwarf running a program, used by another instance or
taken by another app is left alone."""
from __future__ import annotations

import asyncio
import time

import dwarf_python_api.lib.my_logger as log
from dwarf_python_api.lib.dwarf_session import DwarfSession, get_manager
from dwarf_python_api.lib.dwarf_utils import perform_disconnect, perform_get_last_connection_error
from nicegui import background_tasks, run

from components import connection_health, device_lock
from components.phone_pairing import lan_ip
from device_provisioning import update_dwarf_ip

# A health check sent just before the link was cut can hold the command slot
# for 150 s (connection_health.py's LATENCY NOTE): a little more than that
_GIVE_UP_AFTER_S = 180.0
_RETRY_S = 5.0

# dwarf_uid -> "running", "connected", or why not: "unknown", "program",
# "elsewhere", "taken", "wrong", "cancelled", "failed" (worded by the page)
_state: dict[str, str] = {}


def state(dwarf_uid: str) -> str:
    return _state.get(dwarf_uid, "unknown")


def start(dwarf_uid: str, ip) -> str:
    """From the event loop. Starts reconnecting; returns the state."""
    from components import scheduler_runner  # local import - imports connection_health

    if _state.get(dwarf_uid) == "running":
        return "running"
    session = next((s for s in get_manager().all() if s.dwarf_uid == dwarf_uid), None)
    if session is None:
        return "unknown"
    if scheduler_runner.is_running(dwarf_uid):
        return "program"
    if device_lock.held_elsewhere(dwarf_uid):
        return "elsewhere"
    if connection_health.is_taken_over(dwarf_uid):
        return "taken"
    # Asked by the user: an earlier Disconnect no longer holds
    connection_health.clear_manual_disconnect(dwarf_uid)
    _state[dwarf_uid] = "running"
    background_tasks.create(_run(session, lan_ip(ip)), name=f"phone-reconnect-{dwarf_uid}")
    return "running"


async def _run(session: DwarfSession, ip: str) -> None:
    uid = session.dwarf_uid
    result = "failed"
    try:
        result = await _reconnect(session, ip)
    except Exception as e:  # noqa: BLE001 - said on the phone, never left "running"
        log.error(f"[{uid}] Reconnect from the phone: {type(e).__name__}: {e}")
    finally:
        _state[uid] = result
    log.notice(f"[{uid}] Reconnect from the phone: {result}.")


async def _reconnect(session: DwarfSession, ip: str) -> str:
    from components import scheduler_runner

    uid = session.dwarf_uid
    started = time.monotonic()
    ip_to_save = ip if ip and ip != session.config.dwarf_ip else ""
    result = "failed"
    while time.monotonic() - started < _GIVE_UP_AFTER_S:
        if connection_health.is_manually_disconnected(uid):
            return "cancelled"
        if scheduler_runner.is_running(uid):
            return "program"
        if (not ip_to_save and connection_health.connected_since(uid, started)
                and connection_health.is_actually_connected(session)):
            return "connected"      # by the auto-reconnect or the user meanwhile
        if connection_health.acquire_with_priority(uid, caller="phone_reconnect"):
            try:
                # The link from before the hotspot, if it still looks open
                await run.io_bound(perform_disconnect, session=session)
                if ip_to_save:
                    log.notice(f"[{uid}] New IP, given by the Dwarf over Bluetooth: {ip_to_save}")
                    session.config.dwarf_ip = ip_to_save
                    try:
                        update_dwarf_ip(session.config.config_py_path, ip_to_save)
                    except (OSError, ValueError) as e:
                        log.warning(f"[{uid}] New IP not saved: {e}")
                    ip_to_save = ""
                success = await connection_health.connect_and_enter_astro_mode(session)
            except Exception as e:  # noqa: BLE001 - e.g. cut while it joins the Wi-Fi: tried again
                log.warning(f"[{uid}] Reconnect from the phone, attempt failed: {type(e).__name__}: {e}")
                success = False
            finally:
                connection_health.release_command_slot(uid)
            if success:
                connection_health.mark_just_connected(uid)
                await run.io_bound(scheduler_runner.reconcile_orphaned_current_files, uid, session)
                return "connected"
            if perform_get_last_connection_error(session=session) == "DEVICE_OCCUPIED":
                return "taken"
            result = "wrong" if connection_health.wrong_dwarf(uid) else "failed"
        await asyncio.sleep(_RETRY_S)
    return result
