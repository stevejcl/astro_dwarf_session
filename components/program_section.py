"""Program ("scheduler") UI section for the session page: upload a JSON
program file, run it via components/scheduler_runner.py, and follow
live step-by-step progress.

SIMPLIFIED VIEW WHILE RUNNING (user-requested, Sep 2026): while a
program is actively executing, the upload widget and "Start" button
aren't relevant (you can't start a second one on this device, and
there's nothing to upload towards) - they're hidden in favour of just
the program's name and the live step trace, restored once the run
finishes. program_name comes from RunState (scheduler_runner.py) rather
than this component's own `loaded_program`, since a run can also be
STARTED elsewhere (pages/programs.py's Scripts/Results relaunch) and
this section still needs to show whose steps it's displaying.

SCOPE NOTE: this does NOT reimplement a program editor - the legacy
astro_dwarf_session_UI.py (Tkinter) already has a "Create Session" tab
for that, producing exactly the JSON shape start_dwarf_session() expects
(session_data["command"], per astro_dwarf_scheduler.py's own call site).
This section is upload-and-run plus live progress tracking - the part
that didn't exist yet."""
from __future__ import annotations

from nicegui import events, ui

from components import device_task, scheduler_runner
from components.megastack import megastack_section
from pages.explorer import _format_duration
from components.i18n import t

_STATUS_ICON = {"success": "check_circle", "failed": "cancel"}
_STATUS_COLOR = {"success": "text-green-600", "failed": "text-red-600"}


def build_program_section(session) -> None:
    """Call once per page load, like camera_settings.build_camera_settings -
    NOT inside session_view's auto-refreshing body (same reasoning: an
    upload widget or a mid-scroll progress log shouldn't be torn down
    every ~2s). Manages its own faster-cadence timer internally instead,
    active only while a run is actually in progress."""
    dwarf_uid = session.dwarf_uid
    loaded_program: dict = {}

    with ui.column().classes("ads-program-workspace w-full gap-2 mt-2"):
        ui.label(t("program_section")).classes("text-sm text-grey-6 ads-inner-title")

        # --- Idle state: upload + Start (hidden while a run is active) ---
        with ui.column().classes("ads-program-idle w-full gap-2") as idle_section:
            program_name_label = ui.label(t("no_program_loaded")).classes(
                "text-xs text-grey-6"
            )

            async def handle_upload(e: events.UploadEventArguments) -> None:
                nonlocal loaded_program
                try:
                    data = await e.file.json()
                except Exception as exc:
                    ui.notify(t("program_invalid_json", error=str(exc)), type="negative")
                    return
                # astro_dwarf_scheduler.py calls start_dwarf_session(program["command"], ...)
                # - session files store the actual program under a "command"
                # key. Also accept a bare program dict directly (no wrapper),
                # for a hand-authored file.
                loaded_program = data.get("command", data)
                program_name_label.set_text(t("program_loaded", name=e.file.name))

            ui.upload(
                label=t("program_upload"),
                auto_upload=True,
                on_upload=handle_upload,
            ).props("accept=.json").classes("ads-program-upload w-full")

        # --- Running state: program name (visible only while relevant) ---
        running_name_label = ui.label("").classes("ads-program-name text-sm font-medium")
        running_name_label.set_visibility(False)

        progress_container = ui.column().classes("ads-program-progress w-full gap-1 mt-2")
        # A megastack's stack so far: in the Tele frame (components/
        # camera_stream.py), not here (user-requested Oct 2026)

        def render_progress() -> None:
            progress_container.clear()
            state = scheduler_runner.get_run_state(dwarf_uid)

            if state is not None and state.program_name:
                running_name_label.set_text(t("program_name_label", name=state.program_name))
                running_name_label.set_visibility(True)
            else:
                running_name_label.set_visibility(False)

            with progress_container:
                if state is None:
                    return
                for step in state.steps:
                    # no-wrap: a long label (a megastack's result folder)
                    # wraps itself, not below its icon (user-seen)
                    with ui.row().classes("ads-program-step items-center gap-2 no-wrap"):
                        ui.icon(_STATUS_ICON.get(step.status, "circle")).classes(
                            f"ads-program-step-icon text-base shrink-0 {_STATUS_COLOR.get(step.status, '')}"
                        )
                        ui.label(step.label).classes("ads-program-step-label text-xs min-w-0")
                if state.running:
                    with ui.row().classes("ads-program-running items-center gap-2"):
                        ui.spinner(size="1em")
                        label_key = "program_stopping" if state.stop_requested else "program_running"
                        ui.label(t(label_key)).classes("text-xs text-grey-6")
                elif state.finished_ok is True:
                    ui.label(t("program_finished_ok")).classes(
                        "ads-program-result ads-program-success text-xs text-green-700 font-medium mt-1"
                    )
                elif state.finished_ok is False:
                    ui.label(t("program_finished_failed", error=state.error or "")).classes(
                        "ads-program-result ads-program-failure text-xs text-red-700 font-medium mt-1"
                    )

                # Images captured/stacked (user-requested Sep 2026: same
                # numbers already shown on pages/programs.py's Results
                # tab card, via id_command's shots_taken/shots_stacked -
                # RunState.shots_taken/shots_stacked mirror those so this
                # LIVE view shows them too, right after the run finishes,
                # without waiting for a page reload to re-read the Done/
                # Error JSON file). Only meaningful once finished (best-
                # effort read AFTER the capture completes, same as the
                # Results tab) - blank while state.running.
                # A megastack: its progress line, as on the other screens
                # (device_task.megastack_progress_text), not a capture's
                # counts
                megastack_counts = device_task.megastack_counts(session)
                command = (state.program or {}).get("command", state.program or {})
                is_megastack = bool(megastack_section(command))
                if megastack_counts:
                    ui.label(device_task.megastack_progress_text(megastack_counts)).classes(
                        "text-xs text-grey-6"
                    )
                elif is_megastack:
                    # Done: its counts and total exposure (its FITS), no
                    # camera settings - none were used
                    bits = []
                    if state.shots_taken:
                        bits.append(f"{state.shots_stacked or 0}/{state.shots_taken} {t('prog_shots_stacked')}")
                    exposure = (command.get("id_command") or {}).get("total_exposure_s")
                    if exposure:
                        bits.append(f"{t('prog_total_exposure')}: {_format_duration(exposure)}")
                    if bits:
                        ui.label(" \u00b7 ".join(bits)).classes("text-xs text-grey-6")
                elif state.shots_taken:
                    ui.label(
                        f"{state.shots_stacked or 0}/{state.shots_taken} {t('prog_shots_stacked')}"
                    ).classes("text-xs text-grey-6")
                # Same reasoning as shots_taken/shots_stacked above -
                # exposure/gain (user-reported Sep 2026 gap) plus the
                # requested total, from the SAME RunState fields
                # device_card.py's dashboard capturing banner already
                # uses (requested_count_tele/wide - whichever camera
                # this program's setup_camera/setup_wide_camera do_
                # action actually was).
                total = state.requested_count_tele or state.requested_count_wide
                if not megastack_counts and not is_megastack and (
                    state.exposure_actual or state.gain_actual or state.ir_filter_actual or total
                ):
                    bits = []
                    if state.exposure_actual:
                        bits.append(f"{t('exposure')}: {state.exposure_actual}")
                    if state.gain_actual:
                        bits.append(f"{t('gain')}: {state.gain_actual}")
                    if state.ir_filter_actual:
                        bits.append(f"{t('watch_filter')}: {state.ir_filter_actual}")
                    if total:
                        bits.append(f"{t('prog_count')}: {total}")
                    ui.label(" \u00b7 ".join(bits)).classes("text-xs text-grey-6")

            # Hide the upload/Start controls while a run is actively
            # executing (user-requested) - nothing to upload towards and
            # you can't start a second one on this device anyway.
            idle_section.set_visibility(not (state is not None and state.running))

            # Restore the idle button layout once nothing is running, and
            # flip it the other way the moment something IS (user-
            # reported bug, Sep 2026: Start stayed visible even once a
            # capture was actively running - this branch was simply
            # missing before, only the "nothing running" side existed).
            # The timer itself is NEVER deactivated either way (see
            # poll_timer's own comment below for the bug THAT fixes).
            if state is not None and state.running:
                start_button.set_visibility(False)
                stop_button.set_visibility(True)
                stop_button.enable()
            else:
                start_button.set_visibility(True)
                stop_button.set_visibility(False)
                stop_button.enable()

        # ALWAYS active - never gated behind "only while I started a run
        # from THIS widget" (user-reported bug, Sep 2026): a program can
        # also be started EXTERNALLY (pages/programs.py's Scripts/
        # Results relaunch, or scheduler_loop.py's own armed auto-start
        # firing while this page just happens to be open) - if the timer
        # only ever got activated via this widget's own handle_start()
        # and deactivated the moment a run finished, it would never
        # notice a LATER externally-started run at all: the page would
        # keep showing a stale "no program loaded" idle state until the
        # user navigated away and back, forcing a full rebuild (which
        # DOES correctly re-check get_run_state() once, at the bottom of
        # this function - the previous bug was that nothing repeated
        # that check afterward). get_run_state() is a cheap in-memory
        # dict lookup, not a network call - there's no real cost to
        # simply always checking, and render_progress() itself already
        # does nothing when state is None/idle.
        poll_timer = ui.timer(1.0, render_progress)

        with ui.row().classes("ads-program-actions w-full gap-2 mt-2"):
            start_button = ui.button(
                t("program_start"), icon="play_arrow"
            ).classes("ads-program-start")
            stop_button = ui.button(t("program_stop"), icon="stop").props(
                "flat color=negative"
            ).classes("ads-program-stop")
            stop_button.set_visibility(False)

            def handle_start() -> None:
                if not loaded_program:
                    ui.notify(t("program_none_loaded"), type="warning")
                    return
                try:
                    scheduler_runner.start_run(dwarf_uid, loaded_program, session)
                except RuntimeError as exc:
                    ui.notify(str(exc), type="warning")
                    return
                start_button.set_visibility(False)
                stop_button.set_visibility(True)
                render_progress()

            def handle_stop() -> None:
                scheduler_runner.request_stop(dwarf_uid)
                stop_button.disable()

            start_button.on_click(handle_start)
            stop_button.on_click(handle_stop)

        # If a run from before this page load is still active (or just
        # finished) for this device, reflect that immediately instead of
        # showing a blank "not started" state - the always-on poll_timer
        # above takes over from here regardless.
        existing = scheduler_runner.get_run_state(dwarf_uid)
        if existing is not None:
            start_button.set_visibility(not existing.running)
            stop_button.set_visibility(existing.running)
            idle_section.set_visibility(not existing.running)
            render_progress()