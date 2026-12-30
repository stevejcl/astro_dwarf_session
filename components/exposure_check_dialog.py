"""Dialog of the exposure check (components/exposure_check.py): the first
test frame, a click on the star, its measure in a few frames. Opened from the
explorer's large view and the View / Check dialog (task_check.py)."""
from __future__ import annotations

import base64

from nicegui import run, ui

import dwarf_python_api.lib.my_logger as log

from components import exposure_check as check
from components.i18n import t


def _source(jpeg: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")


def _circle(x: float, y: float, r: float, width: float) -> str:
    return f'<circle cx="{x}" cy="{y}" r="{r}" fill="none" stroke="#ff5252" stroke-width="{width}" />'


async def open_exposure_check(session, folder: str, title: str) -> None:
    """folder: the session's on the Dwarf, as in its album's paths."""
    from components.api_routes import _exposure_names

    # At page level: the caller's own dialog may close or be rebuilt
    with ui.context.client.content:
        dialog = ui.dialog()
    dialog.on("hide", dialog.delete)
    with dialog, ui.card().classes("w-[min(95vw,1000px)] max-w-none"):
        with ui.row().classes("w-full items-center justify-between no-wrap"):
            ui.label(t("exposure_check_title", name=title or "?")).classes("text-base font-medium")
            ui.button(icon="close", on_click=dialog.close).props("flat round dense")
        body = ui.column().classes("w-full gap-2")
        with body:
            with ui.row().classes("items-center gap-3"):
                ui.spinner(size="md")
                loading = ui.label(t("exposure_check_listing")).classes("text-sm")
    dialog.open()

    progress = {"text": (0, 0)}
    timer = ui.timer(0.5, lambda: progress["text"][1] and loading.set_text(
        t("exposure_check_loading", index=progress["text"][0] + 1, total=progress["text"][1])))

    def _load():
        frames = check.load_frames(
            session.config.dwarf_ip, folder, lambda done, total: progress.update(text=(done, total)))
        return frames, check.view_jpeg(frames[0])

    error = None
    try:
        frames, view = await run.io_bound(_load)
    except check.CheckError as e:
        error = t(f"exposure_check_err_{e.key}")
    except Exception as e:
        log.error(f"Exposure check: {type(e).__name__}: {e}")
        error = t("exposure_check_err_read")
    timer.cancel()
    if dialog.is_deleted:
        return
    body.clear()
    if error:
        with body:
            ui.label(error).classes("text-negative text-sm")
        return

    height, width = frames[0].green.shape
    first = frames[0]
    exposure = check.exposure_s(first)
    # A click on the whole image isn't precise, on a phone above all
    wide_search = max(8, width // 75)
    state = {"busy": False}

    async def _measure(x: float, y: float, search_r: int) -> None:
        if state["busy"]:
            return
        state["busy"] = True

        def _work():
            result = check.measure(frames, x, y, search_r)
            cuts = [s and check.close_up_jpeg(f, s) for f, s in zip(frames, result.stars)] if result else []
            return result, cuts

        try:
            result, cuts = await run.io_bound(_work)
        finally:
            state["busy"] = False
        if dialog.is_deleted:
            return
        results.clear()
        if result is None:
            image.set_content("")
            with results:
                ui.label(t("exposure_check_no_star")).classes("text-warning text-sm")
            return
        star = result.stars[0]
        image.set_content(_circle(star.x, star.y, width / 60, width / 500))
        with results:
            _show(result, cuts)

    def _show(result, cuts) -> None:
        found = [s for s in result.stars if s]
        peak = max(s.peak for s in found)
        share = round(100 * peak / check.SATURATION_ADU)
        if result.clipped:
            ui.label(t("exposure_check_saturated", count=result.clipped, total=len(found))) \
                .classes("text-negative text-base font-medium")
            ui.label(t("exposure_check_saturated_hint")).classes("text-sm")
        elif result.longest_s is None:
            ui.label(t("exposure_check_no_longest")).classes("text-warning text-sm")
        else:
            if result.saturated:
                # Above the limit, not clipped: still computed, less exactly
                ui.label(t("exposure_check_too_bright", count=result.saturated, total=len(found))) \
                    .classes("text-negative text-base font-medium")
            name, is_max = check.exposure_to_use(result.longest_s, _exposure_names(session.config))
            if name is None:
                text = t("exposure_check_too_long", seconds=f"{result.longest_s:.3g}")
            elif is_max:
                text = t("exposure_check_max", exposure=name)
            else:
                key = "exposure_check_approximate" if result.saturated else "exposure_check_longest"
                text = t(key, exposure=name, seconds=f"{result.longest_s:.3g}")
            ui.label(text).classes("text-positive text-base font-medium")
        text = t("exposure_check_peak", peak=round(peak), limit=check.SATURATION_ADU, share=share)
        if result.longest_s is not None:
            text += " " + t("exposure_check_margin")
        ui.label(text).classes("text-sm")
        if result.longest_s is not None:
            ui.label(t("exposure_check_variable")).classes("text-sm text-grey-7")
        with ui.grid().classes("w-full gap-3 grid-cols-3 sm:grid-cols-5"):
            for i, (star, cut) in enumerate(zip(result.stars, cuts)):
                with ui.column().classes("gap-1 min-w-0"):
                    if star is None:
                        ui.label(t("exposure_check_lost", index=i + 1)).classes("text-xs text-warning")
                        continue
                    picture = ui.interactive_image(
                        _source(cut),
                        content=_circle(162, 162, 28, 2),
                        # A click there picks a neighbour (the first frame: the one searched)
                        on_mouse=(lambda e, s=star: _refine(e, s)) if i == 0 else None,
                    ).classes("w-full rounded")
                    if i == 0:
                        picture.classes("cursor-crosshair")
                    ui.label(t("exposure_check_frame", index=i + 1, peak=round(star.peak),
                               background=round(star.background), snr=round(star.snr))).classes("text-xs text-grey-7")
                    if star.clipped:
                        # The peak shown is a mean of two pixels: it can be under 4095
                        ui.label(t("exposure_check_clipped")).classes("text-xs text-negative font-medium")
        ui.label(t("exposure_check_refine")).classes("text-xs text-grey-6")

    async def _refine(e, star) -> None:
        dx, dy = check.close_up_offset(e.image_x, e.image_y)
        await _measure(star.x + dx, star.y + dy, 4)

    async def _on_click(e) -> None:
        await _measure(e.image_x, e.image_y, wide_search)

    with body:
        facts = [t("exposure_check_frames", count=len(frames))]
        if exposure:
            facts.append(f"{exposure:g} s")
        if first.cards.get("GAIN"):
            facts.append(f"{t('explorer_gain')} {first.cards['GAIN']}")
        ui.label(" \u00b7 ".join(facts)).classes("text-sm text-grey-6")
        ui.label(t("exposure_check_click")).classes("text-sm")
        image = ui.interactive_image(_source(view), on_mouse=_on_click).classes("w-full rounded cursor-crosshair")
        results = ui.column().classes("w-full gap-2")
