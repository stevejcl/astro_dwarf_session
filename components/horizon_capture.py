"""Horizon capture with the wide camera of a connected Dwarf: one turn in
30 degree steps, a few rows upwards, zipped in the format horizon_builder reads.

No UI here; every call blocks (use run.io_bound). The caller holds the
device's command slot for the whole capture and passes `heartbeat` to keep
the connection from being presumed lost.

The lenses must never sweep the Sun: the page asks the user to confirm it.
"""
from __future__ import annotations

import io
import json
import math
import threading
import time
import zipfile
from datetime import datetime
from ftplib import FTP, all_errors
from pathlib import Path

from dwarf_python_api.lib import dwarf_utils as du
import dwarf_python_api.lib.my_logger as log

ROTATION, PITCH = 1, 2
# DwarfConfig.dwarf_model_id -> model; the Dwarf II values are not verified
MODELS = {"2": "dwarf3", "4": "mini"}
# motor pitch at which the camera is level
LEVEL_PITCH = {"dwarf3": 79.0, "mini": 93.0}
# Dwarf 3: rotation facing the user's South, and its usable range
CENTER_YAW = 158.0
YAW_RANGE = (8.0, 308.0)
# Dwarf Mini: no rotation position, turned for a duration at this speed
MINI_DEG_PER_S = 5.0
STEP = 30.0
FIRST_ROW, ROW_STEP = 10.0, 20.0
PHOTO_DIRS = ("/Normal_Photos", "/DWARF_II/Normal_Photos")
CAPTURE_DIR = Path("horizon_captures")


class CaptureFailed(Exception):
    """`key` is a translation key, `detail` its optional argument."""

    def __init__(self, key: str, detail: str = ""):
        super().__init__(f"{key} {detail}".strip())
        self.key = key
        self.detail = detail


class Cancelled(CaptureFailed):
    def __init__(self):
        super().__init__("spots_scan_cancelled")


def model_of(session) -> str | None:
    return MODELS.get(str(session.config.dwarf_model_id))


class HorizonCapture:
    def __init__(self, session, spot: str, rows: int = 3, level_pitch: float | None = None,
                 heartbeat=lambda: None):
        self.session = session
        self.model = model_of(session)
        if self.model is None:
            raise CaptureFailed("spots_scan_unsupported")
        self.spot = spot
        self.rows = rows
        self.level = LEVEL_PITCH[self.model] if level_pitch is None else level_pitch
        self.heartbeat = heartbeat
        self.cancel = threading.Event()
        self.shots: list[dict] = []
        self.images: dict[str, bytes] = {}
        self.done = 0
        self.total = round(360 / STEP) * rows
        self._offset = 0.0  # Mini: degrees turned right since South

    # ---- low level -------------------------------------------------------

    def _wait(self, seconds: float) -> None:
        self.heartbeat()
        if self.cancel.wait(seconds):
            raise Cancelled()

    def _position(self, motor: int):
        return du.perform_get_motor_position_full(motor, session=self.session)

    def _move(self, motor: int, target: float):
        """Absolute move, then wait for it to settle. Returns the angle read."""
        self._wait(0)
        if not du.perform_motor_run_to_v3(motor, target, 10, session=self.session):
            raise CaptureFailed("spots_scan_motor", f"{motor} -> {target:.0f}")
        last = None
        deadline = time.time() + 60
        while time.time() < deadline:
            self._wait(1)
            now = self._position(motor)
            if now is not None and last is not None and abs(now - last) < 0.2:
                break
            last = now
        self._wait(1.5)  # let the vibrations die
        final = self._position(motor)
        if final is None:
            raise CaptureFailed("spots_scan_motor", f"{motor} -> {target:.0f}")
        if abs(final - target) > 1:
            log.warning(f"Horizon: motor {motor} target {target}, read {final}")
        return final

    def _turn_mini(self, degrees: float) -> None:
        """Turns by `degrees` (positive = right): run, wait, stop. The stop is
        sent whatever happens, a cancel included."""
        if abs(degrees) < 0.1:
            return
        self._wait(0)
        asked = time.monotonic()
        stopped = False
        try:
            if not du.perform_motor_run_v3(ROTATION, MINI_DEG_PER_S, degrees < 0,  # True = left
                                           session=self.session):
                raise CaptureFailed("spots_scan_motor", "rotation")
            answered = time.monotonic()
            self._wait(abs(degrees) / MINI_DEG_PER_S)
        finally:
            stopping = time.monotonic()
            stopped = du.perform_motor_stop_v3(ROTATION, session=self.session)
            if not stopped:
                log.error("Horizon: motor stop not confirmed, switch the Dwarf off if it keeps turning")
        if not stopped:
            raise CaptureFailed("spots_scan_motor", "stop")
        # late answers make a timed turn longer than asked
        log.info(f"Horizon: turned {degrees:+.0f} degrees, run answered in {answered - asked:.2f} s, "
                 f"stop in {time.monotonic() - stopping:.2f} s")
        self._offset += degrees
        self._wait(1)

    def _wide_photos(self) -> set[str]:
        found = set()
        with FTP() as ftp:
            ftp.connect(self.session.config.dwarf_ip, timeout=10)
            ftp.login("Anonymous", "")
            for folder in PHOTO_DIRS:
                try:
                    ftp.cwd(folder)
                    names = ftp.nlst()
                except all_errors:
                    continue
                found.update(f"{folder}/{n}" for n in names
                             if "WIDE" in n.upper() and n.lower().endswith(".jpg"))
        return found

    def _download(self, remote: str) -> bytes:
        data = io.BytesIO()
        with FTP() as ftp:
            ftp.connect(self.session.config.dwarf_ip, timeout=10)
            ftp.login("Anonymous", "")
            ftp.retrbinary(f"RETR {remote}", data.write)
        return data.getvalue()

    def _shoot(self) -> tuple[str, bytes]:
        try:
            before = self._wide_photos()
            if not du.perform_takeWidePhoto(session=self.session):
                raise CaptureFailed("spots_scan_photo")
            for _ in range(20):
                self._wait(1)
                new = self._wide_photos() - before
                if new:
                    self._wait(1)  # let the Dwarf finish writing
                    remote = sorted(new)[-1]
                    return remote, self._download(remote)
        except all_errors as exc:
            raise CaptureFailed("spots_scan_ftp", str(exc)) from None
        raise CaptureFailed("spots_scan_photo")

    def _take(self, azimuth: float, pitch: float, **extra) -> None:
        pitch_read = self._move(PITCH, pitch)
        remote, jpeg = self._shoot()
        name = f"{len(self.shots):02d}.jpg"
        self.images[name] = jpeg
        self.shots.append({"file": name, "remote": remote, "azimuth": round(azimuth % 360, 1),
                           "pitch_target": pitch, "pitch_read": pitch_read,
                           "altitude": round(pitch_read - self.level, 1), **extra})
        self.done += 1

    def _pitches(self) -> list[float]:
        return [self.level + FIRST_ROW + row * ROW_STEP for row in range(self.rows)]

    # ---- steps -----------------------------------------------------------

    def prepare(self) -> None:
        """Motor homing, camera level and centred: the user then turns the
        support towards South."""
        session = self.session
        du.set_HostMaster(session=session)
        if self.model != "mini" and not du.motor_action(5, session=session):
            raise CaptureFailed("spots_scan_motor", "reset 1")
        if not du.motor_action(6, session=session):
            raise CaptureFailed("spots_scan_motor", "reset 2")
        self._wait(2)
        if self.model != "mini":
            self._move(ROTATION, CENTER_YAW)
        self._move(PITCH, self.level)

    def scan(self) -> None:
        """The turn, South being straight ahead."""
        session = self.session
        du.perform_time(session=session)
        du.perform_enter_photo_mode(session=session)
        self._wait(1)
        du.perform_open_widecamera(session=session)
        self._wait(2)
        count = round(360 / STEP)
        if self.model == "mini":
            offsets = [i * STEP for i in range(count)]
            for row, pitch in enumerate(self._pitches()):
                # back and forth: the next row starts where this one ends
                for offset in offsets if row % 2 == 0 else offsets[::-1]:
                    self._turn_mini(offset - self._offset)
                    self._take(180 + offset, pitch, azimuth_measured=False)
            # back to South by the shortest way
            self._turn_mini((-self._offset + 180) % 360 - 180)
        else:
            low, high = YAW_RANGE
            yaws = [low + i * (high - low) / (count - 1) for i in range(count)]
            for row, pitch in enumerate(self._pitches()):
                for yaw in yaws if row % 2 == 0 else yaws[::-1]:
                    yaw_read = self._move(ROTATION, yaw)
                    # the motor angle increases towards the left
                    self._take(180 - (yaw_read - CENTER_YAW), pitch, yaw_target=yaw, yaw_read=yaw_read)
            self._move(ROTATION, CENTER_YAW)

    def scan_north(self) -> None:
        """Dwarf 3 only, support turned to face North: fills the gap behind."""
        self.total += self.rows
        for pitch in self._pitches():
            self._take(0, pitch, yaw_target=CENTER_YAW, yaw_read=CENTER_YAW)

    def finish(self) -> None:
        """Back to the astro mode, best effort."""
        try:
            du.perform_enter_astro_mode(session=self.session)
        except Exception as exc:
            log.warning(f"Horizon: astro mode not entered: {exc}")

    def archive(self) -> bytes | None:
        """The capture as a zip (also saved in horizon_captures/), None when
        no photo was taken."""
        if not self.shots:
            return None
        meta = {"model": self.model, "spot": self.spot, "level_pitch": self.level, "shots": self.shots}
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("capture.json", json.dumps(meta, indent=2))
            for name, jpeg in self.images.items():
                archive.writestr(name, jpeg)
        try:
            CAPTURE_DIR.mkdir(exist_ok=True)
            path = CAPTURE_DIR / f"{datetime.now():%Y%m%d_%H%M%S}_{self.model}.zip"
            path.write_bytes(data.getvalue())
            log.info(f"Horizon: capture saved in {path.resolve()}")
        except OSError as exc:
            log.warning(f"Horizon: capture not saved on disk: {exc}")
        return data.getvalue()
