"""Pairing a NEW Dwarf from the phone (user-requested Dec 2026): the PC is
often too far from the Dwarf for its own Bluetooth (pages/pairing.py), or
has none. The phone's browser does the Bluetooth part (wake_dwarf.html):
it sends the Site's Wi-Fi to the Dwarf, which answers with its IP. The
page then posts what it learned here (POST /api/pair-dwarf, api_routes.py)
and the Dwarf is saved like the no-Bluetooth wizard does
(pages/manual_config.py).

What comes in is written to config files and any page on the network could
send it: every value is checked, and only this app's own page is accepted
(same_origin()) - the app's CORS is open to all origins."""
from __future__ import annotations

import ipaddress
import threading
from pathlib import Path
from urllib.parse import urlsplit

from dwarf_python_api.lib.dwarf_config import DwarfConfig
from dwarf_python_api.lib.dwarf_session import get_manager

from device_provisioning import (DEFAULT_BLE_PSD, DEVICE_ID_BY_MODEL, ManualDeviceInput, config_filenames,
                                 write_manual_config)
from device_registry import add_device_entry, device_name
from site_registry import get_site_entry

_lock = threading.Lock()


class PairingRefused(Exception):
    """code: worded by the page (wake_dwarf.html's add_err_<code>)."""

    def __init__(self, code: str, name: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.name = name


def same_origin(origin: str | None, host: str | None) -> bool:
    """The request's Origin is this very server (either http or, through
    the HTTPS relay, https: both keep the Host the browser used)."""
    return bool(origin and host) and urlsplit(origin).netloc.lower() == host.lower()


def _text(value, max_length: int) -> str:
    """One line of plain text, safe between the quotes of config.py - else ""."""
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if len(value) > max_length or not value.isprintable() or '"' in value or "\\" in value:
        return ""
    return value


def lan_ip(value) -> str:
    """The IP of a Dwarf on the home network, else "" - 192.168.88.1 is its
    own address on its hotspot."""
    try:
        ip = ipaddress.IPv4Address(value if isinstance(value, str) else "")
    except ValueError:
        return ""
    usable = ip.is_private and not (ip.is_loopback or ip.is_unspecified or ip.is_link_local)
    return str(ip) if usable and str(ip) != "192.168.88.1" else ""


def register_from_phone(body: dict) -> str:
    """Saves the Dwarf the phone has just put on the home Wi-Fi and adds it
    to the running app. Returns its name; raises PairingRefused."""
    name = _text(body.get("name"), 60)
    uid = _text(body.get("dwarfUid"), 60)
    ip = lan_ip(body.get("ip"))
    model = next((m for m, i in DEVICE_ID_BY_MODEL.items() if i == str(body.get("dwarfId"))), "")
    ble_psd = _text(body.get("blePsd") or DEFAULT_BLE_PSD, 64)
    if not name:
        raise PairingRefused("name")
    if not uid.upper().startswith("DWARF") or not ip or not model or not ble_psd:
        raise PairingRefused("data")
    site = get_site_entry(body.get("site") or "")
    if site is None:
        raise PairingRefused("site")

    with _lock:
        same = next((s for s in get_manager().all() if s.dwarf_uid == uid), None)
        if same is not None:
            raise PairingRefused("known", device_name(same))
        try:
            files = write_manual_config(ManualDeviceInput(
                device_name=name, model=model, dwarf_ip=ip, dwarf_uid=uid, site=site, ble_psd=ble_psd))
        except FileExistsError:
            raise PairingRefused("name_used", name) from None
        except Exception:
            # Half written (e.g. a value config.ini can't hold): removed, or
            # the next try would find the name taken. They are ours: the
            # case above is the one where they were there before.
            for path in config_filenames(name):
                Path(path).unlink(missing_ok=True)
            raise
        try:
            cfg = DwarfConfig.from_files(*files)
            get_manager().add(cfg)
            add_device_entry(name=name, config_py=files[0], config_ini=files[1])
        except Exception:
            get_manager().remove(uid)
            for path in files:
                Path(path).unlink(missing_ok=True)
            raise
    return name
