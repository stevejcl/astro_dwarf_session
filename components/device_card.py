"""Card summarizing one DwarfSession's status, used on the dashboard.
Matches the 'dwarf_multi_dashboard_mobile' mockup already validated.

DeviceCardView builds its DOM ONCE. update() only rebuilds the banner
area when its STRUCTURAL kind changes (error / capturing /
connection_lost / disconnected / connected) - values that legitimately
change on their own WITHIN the same kind (battery percentage while
connected, stacked/count while capturing) are pushed via
label.set_text() on an existing element instead.

An earlier version put those changing values directly in the change-
detection key, which caused a full clear()+rebuild of the banner every
time the battery percentage ticked (i.e. most polls) - that's what was
actually causing the reported "cards oscillating" symptom to persist
even after the bigger per-card/per-list rebuilds were eliminated."""
from __future__ import annotations

from typing import Callable

from nicegui import ui
from components.telemetry_icons import TelemetryIcon
from components.telemetry_warnings import (
    LOW_BATTERY_PCT,
    LOW_DISK_GB,
    is_low_battery,
    is_low_storage,
)

from dwarf_python_api.get_config_data import config_to_dwarf_id_str
from dwarf_python_api.lib.dwarf_session import DwarfSession
from dwarf_python_api.lib.dwarf_session_socket import get_client_status

from components import connection_health, capture_stall, current_activity, device_lock, device_task, scheduler_loop, scheduler_runner
from components.camera_stream import (
    build_dashboard_thumbnail,
    dashboard_thumbnail_refresh_source,
    dashboard_thumbnail_should_show,
)
from components.i18n import t
from device_registry import device_name
from components.status_banner import status_banner


_DEVICE_TYPE_ICONS = {
    # dwarf_type -> (short_label, full_label, image filename in
    # /images). Two label lengths (clarified Sep 2026): the
    # disconnected view has room for the FULL name since it's the only
    # thing shown; the connected/session views pair the name with
    # Battery/Temp/Disk (and, in-session, a small icon too), so a SHORT
    # label keeps that row compact. Derived from dwarf_model_id
    # (config.py's own DWARF_ID, kept fresh by BLE pairing/Force
    # Bluetooth) rather than config.ini's own "device_type" field,
    # which is a static template default ("Dwarf II") never actually
    # updated after pairing - user-identified as unused/stale (Sep
    # 2026). Images are AI-generated icons (Gemini, user-provided Sep
    # 2026), not manufacturer product photos - no copyright concern,
    # served locally from astro_dwarf_ui/images/ via
    # app.add_static_files("/images", ...) in astro_dwarf_ui.py.
    "2": ("D II", "Dwarf II", "dwarf2.png"),
    "3": ("D 3", "Dwarf 3", "dwarf3.png"),
    "5": ("Mini", "Dwarf Mini", "dwarf_mini.png"),
}


def _device_type_info(session: DwarfSession) -> tuple[str, str, str]:
    """Returns (short_label, full_label, image filename in /images) for
    this session's device model - see _DEVICE_TYPE_ICONS's own
    docstring for how it's derived and why there are two label
    lengths."""
    dwarf_type = config_to_dwarf_id_str(session.config.dwarf_model_id) or "2"
    return _DEVICE_TYPE_ICONS.get(dwarf_type, _DEVICE_TYPE_ICONS["2"])


def _device_type_badge(session: DwarfSession) -> None:
    """Small icon + SHORT name - used in the in-session view, where the
    live camera image already takes the large left-hand spot."""
    short_label, _full_label, filename = _device_type_info(session)
    with ui.row().classes("items-center gap-1"):
        ui.image(f"/images/{filename}").style("width: 24px; height: 24px;").classes("rounded")
        ui.label(short_label).classes("text-xs font-medium text-grey-8")


def _connection_color(connected: bool) -> str:
    return "positive" if connected else "negative"


# Responsive size for the large device-type icon (disconnected/
# connected-idle views only - the in-session camera image now has its
# own full-width sizing in camera_stream.py's build_dashboard_
# thumbnail(), since the two no longer share a visual slot after that
# layout was revised). 128px by default, growing at Tailwind's md
# (768px+)/xl (1280px+)/2xl (1536px+) breakpoints up to 224px on very
# large screens (user follow-up, Sep 2026: "un reglage plus grand sur
# grand ecran" - the earlier xl-only cap topped out at 192px). Tailwind
# classes ONLY - no inline width/height style, which would win over
# these by CSS specificity and defeat the whole point.
_LARGE_VISUAL_CLASSES = "rounded w-32 h-32 md:w-40 md:h-40 xl:w-48 xl:h-48 2xl:w-56 2xl:h-56"

# Responsive text/icon size for the Battery/Temperature/Disk readouts
# (user-requested Sep 2026: bigger font on wide screens, while staying
# well within the growing icon's own height above - see
# _LARGE_VISUAL_CLASSES). At 2xl the icon is 224px tall for up to 4
# stacked lines (name + 3 readouts) - even text-lg/text-xl (these
# classes' largest step) comfortably fits multiple times over in that
# space, so there's no risk of the text outgrowing the icon it sits
# beside.
_INFO_TEXT_CLASSES = "text-xs md:text-sm xl:text-base 2xl:text-lg"
_INFO_ICON_CLASSES = "text-sm md:text-base xl:text-lg 2xl:text-xl"

# Safety thresholds for the blinking-red warning below (user-requested
# Sep 2026: "je n'ai pas vu qu'il ne restait que 1 Go de disque dur" -
# low battery/disk are exactly the kind of thing easy to miss glancing
# at a card full of same-colour text, especially checking in on an
# overnight run half-asleep).
_LOW_BATTERY_PCT = LOW_BATTERY_PCT
_LOW_DISK_GB = LOW_DISK_GB


def _apply_warning_style(icon: TelemetryIcon, label: ui.label, is_low: bool) -> None:
    """Red + a soft pulse on both the icon and its value when below a
    safety threshold, back to the normal grey otherwise - called for
    battery AND disk, in BOTH the idle and active-session layouts (4
    call sites in update() below), so the warning is visible whichever
    state the card happens to be in - including mid-capture, which is
    exactly when disk space matters most and was previously hidden
    entirely behind the capture-progress banner. animate-pulse
    (Tailwind's built-in fading pulse) rather than a hard on/off blink -
    reads as "needs attention" without the photosensitivity concerns a
    true blink can raise."""
    if is_low:
        icon.classes(replace=f"text-red-6 animate-pulse {_INFO_ICON_CLASSES}")
        label.classes(replace=f"text-red-6 font-medium animate-pulse {_INFO_TEXT_CLASSES}")
    else:
        icon.classes(replace=f"text-grey-6 {_INFO_ICON_CLASSES}")
        label.classes(replace=f"text-grey-7 {_INFO_TEXT_CLASSES}")


def _activity_title(activity: dict | None) -> str:
    """Banner title for the current target: "M 42" for a program,
    "Schedule name · M 42" for a native schedule task."""
    if not activity or not activity["target"]:
        return ""
    if activity["source"] == "schedule":
        return t("card_schedule_target", schedule=activity["title"], target=activity["target"])
    return activity["target"]


def _schedule_detail(session: DwarfSession, activity: dict) -> str:
    """"Task 2/3 · 21:05–22:30" for a native schedule task."""
    text = t("card_schedule_task", index=activity["index"], total=activity["total"])
    window = current_activity.format_window(session, activity["start"], activity["end"])
    return f"{text} \u00b7 {window}" if window else text



class DeviceCardView:
    """One card per DwarfSession, built once. Call update(session) on
    every poll instead of recreating the card."""

    async def _identify(self) -> None:
        from components.identify import identify_and_notify
        await identify_and_notify(self._session.config.dwarf_ip)

    def __init__(
        self,
        session: DwarfSession,
        on_open: Callable[[str], None],
        on_toggle_hidden: Callable[[str], None] | None = None,
        hidden: bool = False,
        on_move: Callable[[str, str], None] | None = None,
        watch: bool = False,
    ) -> None:
        """watch: on the watch dashboard - the image opens the watch's
        full-screen view. on_toggle_hidden(uid): called by the card's hide/show button
        (the dashboard moves the card and saves the choice - see
        components/device_prefs.py). hidden: only the header is shown.
        on_move(uid, where): called by the card's order menu, where being
        "first", "up", "down" or "last"."""
        self.dwarf_uid = session.dwarf_uid
        self._session = session         # the latest one (update()), for Identify
        self.hidden = hidden
        self._live_url = f"/watch/{session.dwarf_uid}/live" if watch else f"/live/{session.dwarf_uid}"
        self._adjust_version: str | None = None
        self._banner_kind: str | None = None
        self._dynamic_label: ui.label | None = None
        self._dynamic_detail: ui.label | None = None
        self._thumbnail: ui.image | None = None
        self._stall_label: ui.label | None = None

        with ui.card().classes("ads-devcard ads-device-card w-full cursor-pointer").on(
            "click", lambda: on_open(self.dwarf_uid)
        ) as self.card:
            # The name's block never wider than the card (user-reported Oct
            # 2026: on a phone "DWARF3_3C2E2A · 192.168.1.93" ran out of it) -
            # the buttons still go under it when the card is narrow
            with ui.row().classes("ads-device-card-header items-center justify-between w-full"):
                with ui.row().classes("ads-device-card-identity items-center gap-2 min-w-0 max-w-full no-wrap"):
                    ui.icon("satellite_alt").classes("text-2xl text-grey-6 shrink-0")
                    with ui.column().classes("gap-0 min-w-0 flex-1"):
                        # truncate (user-reported Sep 2026: a long device
                        # name/UID could disrupt the card's layout) -
                        # ellipsis instead of wrapping/overflowing; the
                        # full name is still available in the title
                        # attribute and via the session page this card
                        # opens.
                        # The name given at its addition, its uid under it
                        # (user-reported Oct 2026: only the uid was shown)
                        name = device_name(session)
                        ui.label(name).classes("font-medium truncate").props(
                            f"title='{session.dwarf_uid}'"
                        )
                        ui.label(" · ".join(x for x in (
                            session.dwarf_uid if name != session.dwarf_uid else "",
                            session.config.dwarf_ip or t("unknown_ip")) if x)).classes(
                            "text-xs text-grey-6 break-words"   # wraps after the "·" on a phone
                        )
                with ui.row().classes("ads-device-card-actions items-center gap-1"):
                    if on_move is not None:
                        # Display order: stopPropagation so the menu button
                        # doesn't open the device (the menu itself is
                        # rendered outside the card)
                        with ui.button(icon="swap_vert").props("flat round dense size=sm").classes(
                            "text-grey-6"
                        ).tooltip(t("device_order")).on(
                            "click", js_handler="(e) => e.stopPropagation()"
                        ):
                            with ui.menu():
                                for where, icon, label in (
                                    ("first", "vertical_align_top", "device_move_first"),
                                    ("up", "arrow_upward", "device_move_up"),
                                    ("down", "arrow_downward", "device_move_down"),
                                    ("last", "vertical_align_bottom", "device_move_last"),
                                ):
                                    with ui.menu_item(
                                        on_click=lambda _e, w=where: on_move(self.dwarf_uid, w)
                                    ):
                                        with ui.row().classes("items-center gap-2 no-wrap"):
                                            ui.icon(icon).classes("text-grey-7")
                                            ui.label(t(label))
                    # Identify: its ring light flashes (several Dwarfs on the
                    # table); stopPropagation: not the card's own click
                    ui.button(icon="flare").props("flat round dense size=sm").classes(
                        "text-grey-6"
                    ).tooltip(t("identify_button")).on(
                        "click",
                        lambda: self._identify(),
                        js_handler="(e) => { e.stopPropagation(); emit(); }",
                    )
                    if on_toggle_hidden is not None:
                        # Hide / show this Dwarf (header only, listed last,
                        # not auto-connected); stopPropagation: not the
                        # card's own click, which opens the device
                        ui.button(
                            icon="visibility" if hidden else "visibility_off"
                        ).props("flat round dense size=sm").classes("text-grey-6").tooltip(
                            t("device_show") if hidden else t("device_hide")
                        ).on(
                            "click",
                            lambda: on_toggle_hidden(self.dwarf_uid),
                            js_handler="(e) => { e.stopPropagation(); emit(); }",
                        )
                    # Always present (not conditionally created) so
                    # toggling the scheduler for this device never
                    # reflows the card - just a colour/visibility swap
                    # via classes(replace=...), same pattern as
                    # _status_dot below. The tooltip TEXT is set in
                    # update() below too, not here - a static title set
                    # once at creation would always read "Scheduler
                    # actif" regardless of the real state (this is
                    # exactly the bug reported: the icon's colour was
                    # correctly toggling, but its tooltip text was
                    # frozen on the "on" wording forever).
                    self._scheduler_icon = ui.icon("schedule")
                    self._status_dot = ui.icon("circle")
            # A capture whose count no longer moves, in the card's header
            # (user-asked Oct 2026: a hung DWARF 3 read "Capture in progress
            # 141/500" all night) - see components/capture_stall.py
            self._stall_label = ui.label("").classes(
                "w-full text-sm font-medium text-orange-9 bg-orange-1 rounded px-2 py-1"
            )
            self._stall_label.set_visibility(False)
            # "Mission control" row (user-requested Sep 2026: monitor
            # running sessions across devices with a way to jump to the
            # live stacking view) - a PERSISTENT row, ALWAYS visible,
            # showing one of THREE alternate contents (clarified Sep
            # 2026 - two earlier attempts each collapsed some of these
            # together, which turned out confusing). Only visibility
            # toggles here, no sub-row is ever recreated:
            # - Disconnected: LARGE device-type icon (left) + FULL model
            #   name (right), nothing else - no Battery/Temp/Disk, no
            #   value to show without a connection.
            # - Connected, idle (no active session): LARGE device-type
            #   icon (left, same slot/size as disconnected) + SHORT
            #   model name + Battery/Temperature/Disk (right, each with
            #   its own icon).
            # - Connected, session active (capturing/program_running):
            #   the LIVE CAMERA image (left, same slot/size the device
            #   icon otherwise occupies - see build_dashboard_
            #   thumbnail()'s own note on staying in sync) + a SMALL
            #   device-type icon+short name badge, still followed by
            #   Battery/Temperature/Disk (right) - "idem" to the idle
            #   view's right-hand column, just with the icon shrunk down
            #   since the camera has taken over the large left-hand
            #   spot.
            with ui.row().classes("ads-device-card-content items-center gap-3 w-full") as self._info_row:
                with ui.row().classes(
                    "ads-device-card-disconnected flex-wrap justify-center sm:justify-start items-center text-center sm:text-left gap-3 w-full"
                ) as self._disconnected_content:
                    self._disconnected_icon = ui.image("").classes(_LARGE_VISUAL_CLASSES).props(
                        "fit=contain"
                    )
                    self._disconnected_name_label = ui.label("").classes(
                        "text-sm font-medium text-grey-7 truncate"
                    )
                with ui.column().classes("ads-device-card-idle gap-2 w-full") as self._idle_content:
                    with ui.row().classes(
                        "ads-device-card-idle-layout flex-wrap justify-center sm:justify-between items-center gap-3 w-full"
                    ):
                        self._idle_icon = ui.image("").classes(_LARGE_VISUAL_CLASSES).props(
                            "fit=contain"
                        )
                        # centered when wrapped below the icon on a narrow/
                        # portrait phone (user-requested Sep 2026), right-
                        # aligned next to the icon once there's room for a
                        # single row (sm: 640px+) - justify-between on the
                        # parent row above already pushes this column to the
                        # far right in that wider case, so no ml-auto needed
                        # here anymore.
                        with ui.column().classes(
                            "ads-device-card-telemetry gap-2 items-center sm:items-end"
                        ) as self._idle_info_column:
                            self._idle_name_label = ui.label("").classes(
                                f"font-medium text-grey-8 {_INFO_TEXT_CLASSES}"
                            )
                            with ui.row().classes("items-center gap-1"):
                                self._idle_battery_icon = TelemetryIcon("battery").classes(
                                    f"text-grey-6 {_INFO_ICON_CLASSES}"
                                )
                                self._idle_battery_label = ui.label("").classes(
                                    f"text-grey-7 {_INFO_TEXT_CLASSES}"
                                )
                            with ui.row().classes("items-center gap-1"):
                                TelemetryIcon("temperature").classes(f"text-grey-6 {_INFO_ICON_CLASSES}")
                                self._idle_temperature_label = ui.label("").classes(
                                    f"text-grey-7 {_INFO_TEXT_CLASSES}"
                                )
                            with ui.row().classes("items-center gap-1"):
                                self._idle_disk_icon = TelemetryIcon("storage").classes(
                                    f"text-grey-6 {_INFO_ICON_CLASSES}"
                                )
                                self._idle_disk_label = ui.label("").classes(
                                    f"text-grey-7 {_INFO_TEXT_CLASSES}"
                                )
                    # Last completed run's result (user-reported Sep
                    # 2026: the card reverts straight back to this idle
                    # view the moment a program finishes, with no
                    # lasting sign of whether it actually succeeded -
                    # easy to miss if nobody was watching at that exact
                    # moment, which is the whole point of the scheduled-
                    # end-time feature). scheduler_runner.get_run_state()
                    # keeps the LAST RunState around (only overwritten by
                    # the next run, never cleared on its own), so this is
                    # populated from that, not tracked separately here -
                    # hidden entirely until a run has actually finished
                    # at least once.
                    #
                    # OWN full-width row below the icon+info row (user-
                    # reported Sep 2026: squeezed into the narrow info
                    # column next to the icon, it crowded battery/temp/
                    # disk on a small/portrait screen) - self._idle_content
                    # is now a column precisely so this can sit on its
                    # own line without competing for space with the icon.
                    with ui.row().classes("items-center gap-1 w-full") as self._idle_last_run_row:
                        self._idle_last_run_icon = ui.icon("").classes(_INFO_ICON_CLASSES)
                        self._idle_last_run_label = ui.label("").classes(
                            f"text-grey-7 {_INFO_TEXT_CLASSES}"
                        )
                    self._idle_last_run_row.set_visibility(False)
                with ui.column().classes("ads-device-card-active gap-2 w-full") as self._active_content:
                    self._thumbnail, self._thumbnail_open_button = build_dashboard_thumbnail(session, self._live_url)
                    # Small icon + Battery/Temperature/Disk, all in a
                    # single horizontal LINE below the full-width image
                    # (revised Sep 2026 - the user settled on this
                    # instead of a right-hand column squeezed beside a
                    # smaller image) - flex-wrap as a safety net on very
                    # narrow cards, though the full-width image above
                    # already gives this line the whole card width to
                    # work with.
                    with ui.row().classes("ads-device-card-telemetry items-center gap-3 flex-wrap") as self._info_column:
                        _device_type_badge(session)
                        with ui.row().classes("items-center gap-1"):
                            self._battery_icon = TelemetryIcon("battery").classes(
                                f"text-grey-6 {_INFO_ICON_CLASSES}"
                            )
                            self._battery_label = ui.label("").classes(
                                f"text-grey-7 {_INFO_TEXT_CLASSES}"
                            )
                        with ui.row().classes("items-center gap-1"):
                            TelemetryIcon("temperature").classes(f"text-grey-6 {_INFO_ICON_CLASSES}")
                            self._temperature_label = ui.label("").classes(
                                f"text-grey-7 {_INFO_TEXT_CLASSES}"
                            )
                        with ui.row().classes("items-center gap-1"):
                            self._disk_icon = TelemetryIcon("storage").classes(
                                f"text-grey-6 {_INFO_ICON_CLASSES}"
                            )
                            self._disk_label = ui.label("").classes(
                                f"text-grey-7 {_INFO_TEXT_CLASSES}"
                            )
            # Only this small container is ever cleared/rebuilt, and
            # only when the banner's structural kind changes.
            self._banner_slot = ui.column().classes("ads-device-card-status w-full gap-0")
            if hidden:
                # Header only (name, IP, status dot)
                self._info_row.set_visibility(False)
                self._banner_slot.set_visibility(False)
                self.card.classes("opacity-70")

        self.update(session)

    def update(self, session: DwarfSession) -> None:
        self._session = session
        full_status: dict = {}
        new_values: dict = {}
        if session.is_connected:
            result = get_client_status(session)
            full_status = result.get("fullStatus", {})
            new_values = result.get("newValues", {})

        error = full_status.get("ErrorConnection")
        capturing = full_status.get("takePhotoStarted") or full_status.get(
            "takeWidePhotoStarted"
        )
        connected = connection_health.is_actually_connected(session)
        connection_lost = session.is_connected and not connected
        program_running = scheduler_runner.is_running(session.dwarf_uid)
        # Program of this app or native schedule task running now (target
        # shown in the banner - see components/current_activity.py)
        activity = current_activity.current_activity(session, full_status) if session.is_connected else None
        # A task of the Dwarf's own (a megastack, whoever started it)
        device_task_now = device_task.running_task(session) if session.is_connected else None

        if error:
            kind = "error"
        elif capturing:
            kind = "capturing"
        elif program_running:
            # Covers goto/calibration/camera-setup, BEFORE actual
            # capturing starts - user-reported: those phases had no
            # visible indicator at all before this, only showing up on
            # the Programs page's own step log at the bottom.
            kind = "program_running"
        elif device_task_now is not None and not connection_lost:
            kind = "device_task"
        elif connection_lost:
            kind = "connection_lost"
        elif not session.is_connected and connection_health.is_taken_over(session.dwarf_uid):
            # Dropped right after each reconnection: another client has it
            kind = "taken_over"
        elif not session.is_connected and device_lock.held_elsewhere(session.dwarf_uid):
            # Another Astro Dwarf Session instance on this PC uses it
            kind = "used_elsewhere"
        elif not session.is_connected:
            kind = "disconnected"
        elif activity and activity["source"] == "schedule":
            # Native schedule window (goto/calibration before the capture)
            kind = "schedule_running"
        else:
            kind = "connected"

        # In-place class swap - no element recreation.
        self._status_dot.classes(replace=f"text-xs text-{_connection_color(connected)}")
        armed = scheduler_loop.is_armed(self.dwarf_uid)
        self._scheduler_icon.classes(
            replace=("text-sm text-primary" if armed else "text-sm text-grey-4")
        )
        self._scheduler_icon.props(
            f"title='{t('scheduler_on_tooltip') if armed else t('scheduler_off_tooltip')}'"
        )

        # "Mission control" row: ALWAYS visible - one of THREE alternate
        # contents (see constructor's own note for the full reasoning).
        # No sub-row is ever recreated, only toggled/updated in place.
        # A megastack run by the Dwarf (any app) shows its stack too
        active_session = kind in ("capturing", "program_running", "device_task")
        self._disconnected_content.set_visibility(not session.is_connected)
        self._idle_content.set_visibility(session.is_connected and not active_session)
        self._active_content.set_visibility(session.is_connected and active_session)

        if not session.is_connected:
            _short_label, full_label, filename = _device_type_info(session)
            self._disconnected_icon.set_source(f"/images/{filename}")
            self._disconnected_name_label.set_text(full_label)
        elif not active_session:
            _short_label, full_label, filename = _device_type_info(session)
            self._idle_icon.set_source(f"/images/{filename}")
            self._idle_name_label.set_text(full_label)
            battery = full_status.get("BatteryLevelDwarf")
            self._idle_battery_label.set_text(f"{battery}%" if battery is not None else "")
            # Charging icon (user-requested Sep 2026) - IsCharging comes
            # from get_client_status() (dwarf_python_api), None until
            # the first GET_DEVICE_STATE_INFO response after connecting
            # - falls back to the plain battery icon meanwhile, same as
            # when it's confirmed False.
            self._idle_battery_icon.props(
                f"name={'battery_charging_full' if full_status.get('IsCharging') else 'battery_full'}"
            )
            _apply_warning_style(
                self._idle_battery_icon, self._idle_battery_label,
                is_low_battery(battery),
            )
            temperature = full_status.get("TemperatureLevelDwarf")
            self._idle_temperature_label.set_text(
                f"{temperature}\u00b0C" if temperature is not None else ""
            )
            available = full_status.get("availableSizeDwarf")
            total = full_status.get("totalSizeDwarf")
            self._idle_disk_label.set_text(
                t("dashboard_disk_space", available=available, total=total)
                if available is not None and total is not None
                else ""
            )
            _apply_warning_style(
                self._idle_disk_icon, self._idle_disk_label,
                is_low_storage(available),
            )
            run_state = scheduler_runner.get_run_state(self.dwarf_uid)
            if run_state is not None and run_state.finished_ok is not None:
                self._idle_last_run_row.set_visibility(True)
                if run_state.finished_ok:
                    self._idle_last_run_icon.props("name=check_circle").classes(
                        replace=f"text-green-6 {_INFO_ICON_CLASSES}"
                    )
                    text = t("card_last_run_ok")
                    if run_state.shots_taken:
                        text += f" \u00b7 {run_state.shots_stacked or 0}/{run_state.shots_taken} {t('prog_shots_stacked')}"
                    self._idle_last_run_label.set_text(text)
                else:
                    self._idle_last_run_icon.props("name=error").classes(
                        replace=f"text-red-6 {_INFO_ICON_CLASSES}"
                    )
                    self._idle_last_run_label.set_text(t("card_last_run_failed"))
            else:
                self._idle_last_run_row.set_visibility(False)
        else:
            battery = full_status.get("BatteryLevelDwarf")
            self._battery_label.set_text(f"{battery}%" if battery is not None else "")
            # Same charging-icon reasoning as the idle layout above.
            self._battery_icon.props(
                f"name={'battery_charging_full' if full_status.get('IsCharging') else 'battery_full'}"
            )
            _apply_warning_style(
                self._battery_icon, self._battery_label,
                is_low_battery(battery),
            )
            temperature = full_status.get("TemperatureLevelDwarf")
            self._temperature_label.set_text(
                f"{temperature}\u00b0C" if temperature is not None else ""
            )
            available = full_status.get("availableSizeDwarf")
            total = full_status.get("totalSizeDwarf")
            self._disk_label.set_text(
                t("dashboard_disk_space", available=available, total=total)
                if available is not None and total is not None
                else ""
            )
            _apply_warning_style(
                self._disk_icon, self._disk_label,
                is_low_storage(available),
            )

            # active_session is already True here (this branch is only
            # reached in that case) - only camera availability itself
            # gates the thumbnail now.
            # The display adjustments made in the full-screen view
            # (components/live_view.py), followed when they change
            if self._thumbnail is not None:
                from components import live_view
                version = live_view.adjust_version(self.dwarf_uid)
                if version != self._adjust_version:
                    self._adjust_version = version
                    live_view.apply_adjustments(self.dwarf_uid)
            # A megastack: its stack's thumbnail instead of the Tele preview
            # (nothing to see there meanwhile), re-read on progress
            megastack_thumb = device_task.megastack_preview_url(session)
            if megastack_thumb:
                if self._thumbnail is not None:
                    self._thumbnail.set_visibility(True)
                    if self._thumbnail.source != megastack_thumb:
                        self._thumbnail.set_source(megastack_thumb)
                if self._thumbnail_open_button is not None:
                    self._thumbnail_open_button.set_visibility(False)
            else:
                show_thumbnail = dashboard_thumbnail_should_show(session)
                if self._thumbnail is not None:
                    self._thumbnail.set_visibility(show_thumbnail)
                    if show_thumbnail:
                        dashboard_thumbnail_refresh_source(session, self._thumbnail, new_values)
                if self._thumbnail_open_button is not None:
                    self._thumbnail_open_button.set_visibility(show_thumbnail)

        if kind != self._banner_kind:
            self._banner_kind = kind
            self._dynamic_label = None
            self._dynamic_detail = None
            self._banner_slot.clear()
            with self._banner_slot:
                if kind == "error":
                    status_banner(t("error_with_detail", error=error), kind="danger")
                elif kind == "capturing":
                    # Title: the current target (hidden when unknown),
                    # detail: the capture progress
                    self._dynamic_detail, self._dynamic_label = self._build_dynamic_banner(
                        icon="play_arrow", css="bg-blue-50 text-blue-800", two_lines=True
                    )
                elif kind == "schedule_running":
                    self._dynamic_label, self._dynamic_detail = self._build_dynamic_banner(
                        icon="event", css="bg-blue-50 text-blue-800", two_lines=True
                    )
                elif kind == "program_running":
                    # Dynamic (not a static status_banner()) so the
                    # program name/current step can update in place as
                    # the run progresses, without a full rebuild each
                    # tick - see below.
                    self._dynamic_label, self._dynamic_detail = self._build_dynamic_banner(
                        icon="schedule", css="bg-blue-50 text-blue-800", two_lines=True
                    )
                elif kind == "device_task":
                    self._dynamic_label, self._dynamic_detail = self._build_dynamic_banner(
                        icon="auto_awesome_motion", css="bg-blue-50 text-blue-800", two_lines=True
                    )
                elif kind == "connection_lost":
                    status_banner(t("connection_lost"), kind="danger")
                elif kind == "taken_over":
                    status_banner(t("device_taken_over"), kind="warning",
                                  detail=t("device_taken_over_detail"))
                elif kind == "used_elsewhere":
                    status_banner(t("device_used_elsewhere"), kind="warning",
                                  detail=t("device_used_elsewhere_detail"))
                    port = device_lock.owner_port(self.dwarf_uid)
                    if port:
                        # Same host as this page (phone on the LAN too), the
                        # owner's port; stopPropagation: not the card's click
                        url_js = (f"location.protocol + '//' + location.hostname + ':{port}"
                                  f"/watch/' + encodeURIComponent({self.dwarf_uid!r})")
                        with ui.row().classes("w-full justify-end"):
                            ui.button(t("device_open_owner"), icon="open_in_new").props(
                                "flat dense no-caps"
                            ).on(
                                "click", js_handler=f"(e) => {{ e.stopPropagation(); window.open({url_js}, '_blank'); }}"
                            )
                elif kind == "disconnected":
                    status_banner(t("disconnected"), kind="warning")
                else:  # connected
                    # Battery/Temp/Disk now live in the persistent info
                    # row above (shown whenever connected, not just
                    # here) - a plain static banner avoids duplicating
                    # battery in two places.
                    status_banner(t("connected"), kind="success")

        # Same kind as last tick: only refresh the bit of text that can
        # legitimately change on its own - no DOM rebuild.
        if kind != "capturing":
            self._show_stall(None)
            capture_stall.forget(self.dwarf_uid)
        if kind == "capturing" and self._dynamic_label is not None:
            is_tele = scheduler_runner.resolve_active_camera_is_tele(self.dwarf_uid, full_status)
            run_state = scheduler_runner.get_run_state(self.dwarf_uid)
            stacked_tele = full_status.get("takePhotoStacked", 0) or full_status.get("takeMosaicStacked", 0)
            stacked = stacked_tele if is_tele else full_status.get("takeWidePhotoStacked", 0)
            # NOT the requested total - see RunState's own per-camera
            # requested_count_tele/wide docstring (scheduler_runner.py):
            # this is current_count under a misleading cache key, i.e.
            # "captured so far", not the target.
            current_tele = full_status.get("takePhotoCount", 0) or full_status.get("takeMosaicCount", 0)
            current = current_tele if is_tele else full_status.get("takeWidePhotoCount", 0)
            total = (
                (run_state.requested_count_tele if is_tele else run_state.requested_count_wide)
                if run_state else ""
            ) or ""
            if total:
                text = t("capture_progress_with_total", current=current, total=total, stacked=stacked)
            else:
                text = t("capture_progress_no_total", current=current, stacked=stacked)
            if run_state and run_state.end_time_display and scheduler_runner.is_running(self.dwarf_uid):
                text += " \u00b7 " + t("card_end_time", time=run_state.end_time_display)
            elif activity and activity["source"] == "schedule" and activity["end"]:
                text += " \u00b7 " + t("card_end_time", time=current_activity.format_time(session, activity["end"]))
            stalled = capture_stall.stalled_minutes(self.dwarf_uid, is_tele, (current, stacked), run_state)
            self._show_stall(stalled)
            self._dynamic_label.set_text(text)
            if self._dynamic_detail is not None:
                self._dynamic_detail.set_text(_activity_title(activity))
                self._dynamic_detail.set_visibility(bool(activity and activity["target"]))
        elif kind == "schedule_running" and self._dynamic_label is not None and activity:
            self._dynamic_label.set_text(_activity_title(activity))
            if self._dynamic_detail is not None:
                self._dynamic_detail.set_text(_schedule_detail(session, activity))
        elif kind == "device_task" and self._dynamic_label is not None and device_task_now:
            self._dynamic_label.set_text(
                t("device_task_megastack") if device_task_now["megastack"]
                else t("device_task_other", name=device_task_now["name"])
            )
            if self._dynamic_detail is not None:
                counts = device_task.megastack_counts(session) if device_task_now["megastack"] else None
                self._dynamic_detail.set_text(
                    t("device_task_progress", progress=device_task.megastack_progress_text(counts))
                    if counts else t("device_task_wait")
                )
        elif kind == "program_running" and self._dynamic_label is not None:
            run_state = scheduler_runner.get_run_state(self.dwarf_uid)
            name = (run_state.program_name if run_state else "") or t("program_untitled")
            target = current_activity.program_target(run_state.program if run_state else None)
            if target and target not in name:
                name = f"{name} \u00b7 {target}"
            self._dynamic_label.set_text(name)
            if self._dynamic_detail is not None:
                last_step = run_state.steps[-1].label if run_state and run_state.steps else ""
                # A megastack: its progress, as for one another app runs
                megastack_counts = device_task.megastack_counts(session)
                if megastack_counts:
                    last_step = device_task.megastack_progress_text(megastack_counts)
                if run_state and run_state.end_time_display:
                    end_bit = t("card_end_time", time=run_state.end_time_display)
                    last_step = f"{last_step} \u00b7 {end_bit}" if last_step else end_bit
                self._dynamic_detail.set_text(last_step)

    def _show_stall(self, minutes: int | None) -> None:
        if self._stall_label is None:
            return
        if minutes is not None:
            self._stall_label.set_text(t("capture_stalled", minutes=minutes))
        self._stall_label.set_visibility(minutes is not None)

    @staticmethod
    def _build_dynamic_banner(
        *, icon: str, css: str, static_message: str | None = None, two_lines: bool = False
    ):
        """Builds a banner whose message (or detail line, if
        static_message is given) is meant to be mutated afterwards via
        the returned label rather than rebuilt. Mirrors status_banner()'s
        markup so both look identical.

        two_lines=True (program_running only): returns a (title_label,
        detail_label) tuple instead of a single label - title is the
        program name, detail is the current step, both independently
        mutable without a rebuild."""
        # no-wrap: a long target name wraps inside the text column instead
        # of pushing it under the icon
        with ui.row().classes(f"items-center gap-2 rounded-lg px-3 py-2 w-full no-wrap {css}"):
            ui.icon(icon).classes("text-lg shrink-0")
            with ui.column().classes("gap-0 min-w-0"):
                if static_message is not None:
                    ui.label(static_message).classes("text-sm font-medium")
                    return ui.label("").classes("text-xs opacity-80")
                if two_lines:
                    title = ui.label("").classes("text-sm font-medium")
                    detail = ui.label("").classes("text-xs opacity-80")
                    return title, detail
                return ui.label("").classes("text-sm font-medium")