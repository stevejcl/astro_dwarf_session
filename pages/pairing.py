"""BLE pairing screen.

Reuses connect_ble_direct_dwarf() (dwarf_ble_connect/lib/
connect_direct_bluetooth.py) rather than re-implementing the scan/WiFi
handoff by hand - this is the hardware-validated version (scan,
retries, config.py write via update_config_data()), just without the
Tkinter window from connect_ble_dwarf_win() (incompatible with a
headless/NiceGUI server).

TWO IMPORTANT FINDINGS from building this screen, worth confirming on
the astro_dwarf_session side:

1. update_config_data() requires the TARGET config.py to already exist
   (it does a line-by-line search/replace, it never creates anything) -
   so for a genuinely new device, a config.py/config.ini must first be
   materialized from a template (see device_provisioning.py, shared
   with pages/manual_config.py's no-BLE wizard).

2. The current Install/config.py has NO "DWARF_UID = ..." line -
   without that line, update_config_data('dwarf_uid', ...) finds
   nothing to replace and writes NOTHING, silently (it still returns
   True, "Value not found, file not changed"). device_provisioning.py's
   template adds the missing line - but Install/config.py itself
   probably deserves the same fix so setupBLE.py etc. aren't hit by the
   same gap.

SITE AS SOURCE OF TRUTH (user-requested Sep 2026): Wifi SSID/password
are no longer typed here directly - they come from the chosen Site
(components/site_picker.py), same as pages/manual_config.py. Once BLE
pairing itself succeeds, the Site's location/city_name are ALSO written
into the fresh config.ini (device_provisioning.apply_site_to_ini(),
include_wifi=False since write_ble_credentials() below already covers
the Wifi fields) - previously this page only ever wrote Wifi
credentials, leaving location to be filled in by hand afterward on
pages/settings.py.

CONCURRENCY: set_config_data() redirects a GLOBAL state at the
get_config_data module level (not per-session) - two simultaneous
pairing operations would write into each other's target file.
_pairing_lock therefore serializes pairing: only one at a time, even
with several NiceGUI tabs/clients open."""
from __future__ import annotations

import os
import threading

from nicegui import run, ui

import dwarf_python_api.get_config_data as get_config_data
from dwarf_python_api.lib.dwarf_config import DwarfConfig
from dwarf_python_api.lib.dwarf_session import get_manager

from components.ble_pairing import connect_ble, scan_dwarf_devices, write_ble_credentials
from components.https_card import render_https_card
from components.i18n import t
from components.network_info import qr_svg, wake_url
from components.pwa import add_pwa_head_tags
from components.site_picker import site_picker
from components.theme import apply_theme
from components.themes import page_kicker, theme_banner
from device_provisioning import apply_site_to_ini, ensure_config_files, slugify
from device_registry import add_device_entry
from site_registry import SiteEntry

# IMPORTANT (found while wiring this screen, needs an upstream fix):
# dwarf_ble_connect/lib/connect_direct_bluetooth.py unconditionally
# imports `from bleak.backends.winrt.util import allow_sta` (+ tkinter)
# at the top of the file, even though allow_sta is only used inside
# connect_ble_dwarf_win() (the Windows Tkinter flow). Result: importing
# this module at all crashes on Linux/macOS (bleak has no WinRT backend
# there), even for connect_ble_direct_dwarf() which doesn't need it.
# Deferred import + graceful degradation here in the meantime (proper
# fix upstream: move those imports inside connect_ble_dwarf_win(), or
# guard them behind `if sys.platform == "win32"`).

_pairing_lock = threading.Lock()


def _do_pairing(
    device_name: str, ble_psd: str, site: SiteEntry, auto_select: str = ""
) -> tuple[bool, str]:
    """All the blocking work (files + BLE scan + WiFi handoff), run
    outside the NiceGUI event loop via run.io_bound(). Returns
    (success, message).

    auto_select: pass a specific device's Bluetooth name (from
    scan_dwarf_devices()'s "multiple" result, after the user picked
    one in the UI) to connect to THAT device specifically - see
    components/ble_pairing.py's connect_ble() docstring."""
    try:
        from dwarf_ble_connect.lib import connect_direct_bluetooth  # noqa: F401 - import check only
    except Exception as e:
        # Deliberately broad: on Linux/macOS the import breaks with an
        # AttributeError (not an ImportError) partway through bleak's
        # winrt backend import chain - see the module docstring. Better
        # to degrade gracefully here than let any import exception
        # bubble up to the "Pair" button.
        return False, t(
            "pairing_ble_unavailable", error_type=type(e).__name__, error=str(e)
        )

    slug = slugify(device_name)
    config_py, config_ini = ensure_config_files(slug)

    # Redirects update_config_data()'s writes to THIS file pair - same
    # mechanism as connect_bluetooth_cmd.py --config-py.
    get_config_data.set_config_data(
        config_file=config_py,
        config_file_tmp=config_py + ".tmp",
        lock_file=config_py + ".lock",
    )

    connected = connect_ble(ble_psd, site.wifi_ssid, site.wifi_password, auto_select)
    if not connected:
        return False, t("pairing_connection_failed")

    cfg = DwarfConfig.from_files(config_py, config_ini)
    if not cfg.dwarf_uid:
        return False, t("pairing_uid_not_written", config_py=config_py)
    # A Dwarf already registered: not a second entry (the second replaced
    # the first in the list - user-reported Oct 2026)
    same = next((s for s in get_manager().all() if s.dwarf_uid == cfg.dwarf_uid
                 and os.path.abspath(s.config.config_py_path) != os.path.abspath(config_py)), None)
    if same is not None:
        from device_registry import device_name as _name_of
        return False, t("device_uid_exists", uid=cfg.dwarf_uid, name=_name_of(same))

    # Persisted for later reuse by settings.py's "Force Bluetooth"
    # (user-requested Sep 2026) - config.ini already had ble_psd/
    # ble_sta_ssid/ble_sta_pwd fields, just never actually written here.
    write_ble_credentials(config_ini, ble_psd, site.wifi_ssid, site.wifi_password)
    # Location + city_name, from the same Site - include_wifi=False
    # since write_ble_credentials() just covered ble_sta_ssid/pwd.
    apply_site_to_ini(config_ini, site, include_wifi=False)

    get_manager().add(cfg)
    add_device_entry(name=device_name, config_py=config_py, config_ini=config_ini)
    return True, t(
        "pairing_success", device_name=device_name, dwarf_uid=cfg.dwarf_uid, dwarf_ip=cfg.dwarf_ip
    )


async def _handle_pair(
    device_name: str,
    ble_psd: str,
    site: SiteEntry | None,
    status_label: ui.label,
    pair_button: ui.button,
    choice_container: ui.column,
) -> None:
    if not device_name.strip():
        ui.notify(t("pairing_name_required"), type="negative")
        return
    if site is None:
        ui.notify(t("manual_config_site_required"), type="negative")
        return

    if not _pairing_lock.acquire(blocking=False):
        ui.notify(t("pairing_already_in_progress"), type="warning")
        return

    pair_button.disable()
    choice_container.clear()
    status_label.set_text(t("pairing_searching"))
    try:
        outcome, names = await run.io_bound(scan_dwarf_devices)
    except Exception as e:
        _pairing_lock.release()
        pair_button.enable()
        status_label.set_text(t("pairing_ble_unavailable", error_type=type(e).__name__, error=str(e)))
        return

    if outcome == "none":
        _pairing_lock.release()
        pair_button.enable()
        status_label.set_text(t("pairing_connection_failed"))
        return

    if outcome == "single":
        # Release BEFORE calling _finish_pairing() - that function
        # acquires this SAME lock itself (shared with the "multiple
        # devices, user picks one" path below, which re-scans by name
        # and needs its own serialization). threading.Lock is NOT
        # reentrant, so calling it here while still holding the lock
        # from above guaranteed a self-block: _finish_pairing()'s own
        # acquire() would always fail, firing "pairing_already_in_
        # progress" on every single-device pairing attempt (user-
        # reported Sep 2026) - not an actually-stuck lock from a prior
        # crash, just this call site never releasing first.
        _pairing_lock.release()
        await _finish_pairing(device_name, ble_psd, site, "", status_label, pair_button)
        return

    # outcome == "multiple": show a real choice instead of connect_ble_
    # dwarf()'s own blind "10s then pick #1" fallback (see module
    # docstring) - the lock/button stay held/disabled until the user
    # actually picks one and the second (name-matching) scan completes.
    status_label.set_text(t("pairing_multiple_found", count=len(names)))
    with choice_container:
        choice = ui.radio(names, value=names[0]).classes("w-full")
        ui.label(t("pairing_rescan_note")).classes("text-xs text-grey-5")

        async def _connect_chosen() -> None:
            choice_container.clear()
            await _finish_pairing(device_name, ble_psd, site, choice.value, status_label, pair_button)

        ui.button(t("pairing_connect_to_selected"), on_click=_connect_chosen).props(
            "color=primary"
        )
    pair_button.enable()  # re-enable "Pair" itself in case the user wants to restart the scan instead
    _pairing_lock.release()


async def _finish_pairing(
    device_name: str,
    ble_psd: str,
    site: SiteEntry,
    auto_select: str,
    status_label: ui.label,
    pair_button: ui.button,
) -> None:
    """Runs the actual connect+WiFi-handoff+config-write flow (via
    _do_pairing()) - shared by the "single device found" path (called
    directly, auto_select="") and the "user picked one from multiple"
    path (auto_select=<chosen name>, re-scans and matches by name)."""
    if not _pairing_lock.acquire(blocking=False):
        ui.notify(t("pairing_already_in_progress"), type="warning")
        return

    pair_button.disable()
    status_label.set_text(
        t("pairing_connecting_to", name=auto_select) if auto_select else t("pairing_searching")
    )
    try:
        success, message = await run.io_bound(
            _do_pairing, device_name, ble_psd or "DWARF_12345678", site, auto_select
        )
    finally:
        _pairing_lock.release()
        pair_button.enable()

    status_label.set_text(message)
    if success:
        ui.notify(message, type="positive")
        ui.navigate.to("/")
    else:
        ui.notify(message, type="negative")


def build_pairing_page() -> None:
    @ui.page("/pairing", title="Astro Dwarf Session - Pairing")
    def pairing_page() -> None:
        add_pwa_head_tags()
        apply_theme()
        with ui.column().classes("ads-page w-full max-w-md mx-auto gap-3 p-4"):
            theme_banner()
            ui.button(icon="arrow_back", on_click=lambda: ui.navigate.to("/")).props(
                "flat round"
            )
            page_kicker()
            ui.label(t("add_dwarf")).classes("text-xl")
            ui.label(t("pairing_instructions")).classes("text-sm text-grey-6")

            device_name = ui.input(
                t("device_name"), placeholder=t("device_name_placeholder")
            ).classes("w-full")
            ble_psd = ui.input(
                t("bluetooth_password"), value="DWARF_12345678"
            ).classes("w-full")

            # Site picks Wifi SSID/password for the BLE handoff below
            # (and, once pairing succeeds, location/city_name too - see
            # module docstring) - the "+" lets a first Site be created
            # right here if none exist yet.
            site_select, get_selected_site = site_picker()

            status_label = ui.label("").classes("text-sm text-grey-6")
            choice_container = ui.column().classes("w-full gap-1")

            pair_button = ui.button(t("pair"), icon="bluetooth_searching")
            pair_button.on(
                "click",
                lambda: _handle_pair(
                    device_name.value,
                    ble_psd.value,
                    get_selected_site(),
                    status_label,
                    pair_button,
                    choice_container,
                ),
            )

            ui.label(t("pairing_known_limitation")).classes("text-xs text-grey-5 mt-2")

            # From the phone's Bluetooth instead (user-requested Dec 2026):
            # this PC too far from the Dwarf, or without Bluetooth - see
            # components/phone_pairing.py
            with ui.card().classes("w-full p-0 mt-2"), ui.expansion(
                t("pairing_phone_title"), icon="smartphone", value=False
            ).classes("w-full"):
                ui.label(t("pairing_phone_hint")).classes("text-xs text-grey-6")
                url = wake_url() + "#add"
                ui.html(qr_svg(url)).classes("w-48 h-48")
                ui.link(url, url, new_tab=True).classes("text-xs break-all")
                ui.label(t("settings_wake_chrome")).classes("text-xs text-grey-6")

            # Also here, not only in a Dwarf's Settings: there is none yet
            # when the first Dwarf is paired
            render_https_card()
