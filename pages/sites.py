"""Sites management page: CRUD for the Wifi network + location
"profiles" a Dwarf gets provisioned with (see site_registry.py) - used
by pages/manual_config.py to pre-fill the no-BLE wizard. A natural
follow-up (not done here) would be having pages/pairing.py's own Wifi
fields pull from a Site too, instead of only find_shared_config_value()
against already-paired devices."""
from __future__ import annotations

import base64
from datetime import datetime

from nicegui import events, run, ui

from components.geolocation import fetch_current_location
from components.i18n import t
from components.native_save import in_app_window, save_path
from components.pwa import add_pwa_head_tags
from components.theme import apply_theme
from components.themes import page_kicker, theme_banner
import dwarf_python_api.lib.my_logger as log
from site_registry import (
    SiteEntry,
    add_site_entry,
    list_site_entries,
    remove_site_entry,
    update_site_entry,
)
from spot_registry import (
    SpotEntry,
    list_spot_entries,
    parse_hrz,
    remove_spot_entry,
    rename_site_spots,
    save_spot_entry,
    stellarium_landscape,
)


def _horizon_svg(horizon: list[float]) -> str:
    """Small profile of a horizon, North to North, 0 to 70 degrees."""
    points = " ".join(f"{az},{70 - max(0.0, min(70.0, alt)):.1f}"
                      for az, alt in enumerate(horizon + horizon[:1]))
    compass = [n.strip() for n in t("planner_compass").split(",")]
    labels = "".join(
        f'<text x="{az + 3}" y="10" font-size="11" fill="#888">{compass[az // 45]}</text>'
        f'<line x1="{az}" y1="0" x2="{az}" y2="70" stroke="#888" stroke-opacity="0.25"/>'
        for az in (0, 90, 180, 270) if len(compass) == 8
    )
    return (f'<svg viewBox="0 0 360 70" preserveAspectRatio="none" style="width:100%;height:56px">'
            f'<polygon points="0,70 {points} 360,70" fill="#6b8e5a" fill-opacity="0.55"/>'
            f'{labels}</svg>')


def _compass() -> list[str]:
    names = [n.strip() for n in t("planner_compass").split(",")]
    return names if len(names) == 8 else ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]


def _keep_capture(data: bytes, site_name: str, name: str, saved: str | None = None):
    """Computes and saves the spot of a finished capture, without the page.
    An existing spot of that name is left alone: the new one gets the date.
    `saved` is the name already used for this capture. Returns (built, name)."""
    from dwarf_python_api.lib import horizon_builder

    built = horizon_builder.build_from_zip(data)
    if saved is None:
        taken = {spot.name for spot in list_spot_entries(site_name)}
        saved = f"{name} ({datetime.now():%d/%m %Hh%M})" if name in taken else name
    save_spot_entry(SpotEntry(site_name, saved, built[2]))
    log.info(f"Horizon: spot '{saved}' saved on site '{site_name}'")
    return built, saved


async def _review_capture(data: bytes, site_name: str, default_name: str, on_saved,
                          built=None, saved: str | None = None) -> None:
    """Builds the horizon of a capture zip, shows it over the panorama and
    saves it as a spot once checked (with manual corrections if needed).
    `saved` is the spot already saved for this capture (_keep_capture)."""
    try:
        # numpy and Pillow are only needed here
        from dwarf_python_api.lib import horizon_builder
    except ImportError as exc:
        ui.notify(t("spots_capture_missing", error=str(exc)), type="negative")
        return

    waiting = ui.notification(t("spots_capture_working"), spinner=True, timeout=None)
    try:
        if built is None:
            built = await run.io_bound(horizon_builder.build_from_zip, data)
        meta, panorama, detected, interpolated, clipped = built
        image = await run.io_bound(horizon_builder.preview, panorama, detected, _compass())
    except (horizon_builder.CaptureError, MemoryError) as exc:
        ui.notify(t("spots_capture_invalid", error=str(exc)), type="negative")
        return
    finally:
        waiting.dismiss()

    state = {"horizon": detected}
    if saved:
        on_saved()
    with ui.dialog().props("persistent") as dialog, ui.card().classes("w-full").style("max-width: 1200px"):
        ui.label(t("spots_capture_check")).classes("text-sm")
        if saved:
            ui.label(t("spots_capture_kept", name=saved)).classes("text-sm text-positive")
        with ui.element("div").classes("w-full").style("overflow-x: auto"):
            picture = ui.image().classes("w-full").style("min-width: 900px")
        alignment = meta.get("alignment")
        if alignment:
            ui.label(t("spots_capture_aligned", count=alignment["matched"], total=alignment["photos"])) \
                .classes("text-sm text-grey-6")
        else:
            ui.label(t("spots_capture_not_aligned")).classes("text-sm text-orange-700")
        if interpolated:
            ui.label(t("spots_capture_gaps", count=len(interpolated))).classes("text-sm text-orange-700")
        if clipped:
            ui.label(t("spots_capture_clipped", count=len(clipped))).classes("text-sm text-orange-700")
        name_input = ui.input(t("spots_name"), value=saved or str(meta.get("spot") or default_name)).classes("w-full")
        corrections = ui.textarea(t("spots_corrections"), placeholder="206 228 14").classes("w-full")

        def show(jpeg: bytes) -> None:
            picture.set_source("data:image/jpeg;base64," + base64.b64encode(jpeg).decode())

        async def apply() -> bool:
            try:
                state["horizon"] = horizon_builder.apply_corrections(detected, corrections.value)
            except horizon_builder.CaptureError as exc:
                ui.notify(t("spots_corrections_invalid", line=str(exc)), type="negative")
                return False
            show(await run.io_bound(horizon_builder.preview, panorama, state["horizon"], _compass()))
            return True

        async def save() -> None:
            name = (name_input.value or "").strip()
            if not name:
                ui.notify(t("sites_name_required"), type="negative")
                return
            if not await apply():
                return
            replaced = save_spot_entry(SpotEntry(site_name, name, state["horizon"]))
            if saved and name != saved:
                remove_spot_entry(site_name, saved)  # renamed
            ui.notify(t("spots_replaced" if replaced and name != saved else "sites_saved", name=name),
                      type="positive")
            dialog.close()
            on_saved()

        show(image)
        with ui.row().classes("w-full justify-end"):
            ui.button(t("cancel"), on_click=dialog.close).props("flat")
            ui.button(t("spots_corrections_apply"), on_click=apply).props("flat")
            ui.button(t("settings_save"), icon="save", on_click=save).props("color=primary")
    dialog.on("hide", dialog.delete)
    dialog.open()


def _build_spots(site_name: str) -> None:
    """The spots of one site: horizon profiles, delete, .hrz import."""
    with ui.expansion(t("spots_title"), icon="landscape").classes("w-full"):
        ui.label(t("spots_hint")).classes("text-xs text-grey-6")
        spot_list = ui.column().classes("w-full gap-2")

        def refresh() -> None:
            spot_list.clear()
            with spot_list:
                for spot in list_spot_entries(site_name):
                    with ui.column().classes("w-full gap-0"):
                        with ui.row().classes("items-center justify-between w-full"):
                            ui.label(spot.name).classes("text-sm")
                            with ui.row().classes("gap-1"):
                                ui.button(
                                    icon="public", on_click=lambda s=spot: export(s)
                                ).props("flat round dense").tooltip(t("spots_stellarium"))
                                ui.button(
                                    icon="delete", on_click=lambda s=spot: delete(s)
                                ).props("flat round dense color=red")
                        ui.html(_horizon_svg(spot.horizon), sanitize=False).classes("w-full")

        async def export(spot: SpotEntry) -> None:
            site = next((s for s in list_site_entries() if s.name == spot.site), None)
            filename, data = stellarium_landscape(
                spot, t("spots_stellarium_description", name=spot.name),
                *((site.latitude, site.longitude, site.timezone) if site else ()))
            saved_as = filename
            if await in_app_window(ui.context.client):
                # A browser download does nothing in the app's own window
                target = await save_path(filename)
                if target is None:
                    return  # cancelled
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
                except OSError as e:
                    log.error(f"Stellarium export failed: {e}")
                    ui.notify(f"{target}: {e}", type="negative")
                    return
                saved_as = str(target)
            else:
                ui.download(data, filename)
            ui.notify(t("spots_stellarium_hint", file=saved_as), timeout=8000)

        def delete(spot: SpotEntry) -> None:
            remove_spot_entry(spot.site, spot.name)
            ui.notify(t("sites_deleted", name=spot.name), type="positive")
            refresh()

        name_input = ui.input(t("spots_name")).classes("w-full")

        async def handle_upload(e: events.UploadEventArguments) -> None:
            uploader = e.sender
            try:
                horizon = parse_hrz((await e.file.read()).decode("utf-8", errors="replace"))
            except ValueError as exc:
                ui.notify(t("spots_invalid", error=str(exc)), type="negative")
                uploader.reset()
                return
            name = (name_input.value or "").strip() or e.file.name.rsplit(".", 1)[0]
            replaced = save_spot_entry(SpotEntry(site_name, name, horizon))
            ui.notify(t("spots_replaced" if replaced else "sites_saved", name=name), type="positive")
            name_input.value = ""
            uploader.reset()
            refresh()

        ui.upload(label=t("spots_import"), auto_upload=True, on_upload=handle_upload) \
            .props("accept=.hrz,.txt").classes("w-full")

        async def handle_capture(e: events.UploadEventArguments) -> None:
            uploader = e.sender
            data = await e.file.read()
            default = (name_input.value or "").strip() or e.file.name.rsplit(".", 1)[0]
            uploader.reset()
            with dialog_host:
                await _review_capture(data, site_name, default, refresh)

        async def start_capture() -> None:
            try:
                from components.horizon_capture_dialog import open_capture_dialog
            except ImportError as exc:
                ui.notify(t("spots_capture_missing", error=str(exc)), type="negative")
                return

            async def review(data: bytes, spot: str, built, saved) -> None:
                with dialog_host:
                    await _review_capture(data, site_name, spot, refresh, built, saved)

            with dialog_host:
                await open_capture_dialog(
                    (name_input.value or "").strip(), review,
                    lambda data, spot, saved: _keep_capture(data, site_name, spot, saved))

        ui.button(t("spots_scan_button"), icon="panorama_photosphere", on_click=start_capture) \
            .props("outline").classes("w-full mt-2")
        ui.label(t("spots_capture_hint")).classes("text-xs text-grey-6 mt-2")
        ui.upload(label=t("spots_capture_import"), auto_upload=True, on_upload=handle_capture) \
            .props("accept=.zip").classes("w-full")
        dialog_host = ui.element("div")
        refresh()


def build_sites_page() -> None:
    @ui.page("/sites", title="Astro Dwarf Session - Sites")
    def sites_page() -> None:
        add_pwa_head_tags()
        apply_theme()

        with ui.column().classes("ads-page w-full max-w-md mx-auto gap-3 p-4"):
            theme_banner()
            ui.button(icon="arrow_back", on_click=lambda: ui.navigate.to("/")).props("flat round")
            page_kicker()
            ui.label(t("sites_title")).classes("text-xl")
            ui.label(t("sites_hint")).classes("text-sm text-grey-6")

            list_container = ui.column().classes("w-full gap-2")
            form_container = ui.column().classes("w-full gap-2")

            def refresh_list() -> None:
                list_container.clear()
                with list_container:
                    for site in list_site_entries():
                        with ui.card().classes("w-full"):
                            with ui.row().classes("items-center justify-between w-full"):
                                with ui.column().classes("gap-0"):
                                    ui.label(site.name).classes("text-base")
                                    ui.label(site.wifi_ssid).classes("text-xs text-grey-6")
                                with ui.row().classes("gap-1"):
                                    ui.button(
                                        icon="edit", on_click=lambda s=site: open_form(s)
                                    ).props("flat round dense")
                                    ui.button(
                                        icon="delete", on_click=lambda s=site: handle_delete(s)
                                    ).props("flat round dense color=red")
                            _build_spots(site.name)

            def handle_delete(site: SiteEntry) -> None:
                remove_site_entry(site.name)
                ui.notify(t("sites_deleted", name=site.name), type="positive")
                refresh_list()

            def open_form(site: SiteEntry | None) -> None:
                form_container.clear()
                editing_name = site.name if site else None

                with form_container:
                    ui.label(t("sites_edit_title") if site else t("sites_new_title")).classes(
                        "text-base mt-2"
                    )
                    name_input = ui.input(t("sites_name"), value=site.name if site else "").classes(
                        "w-full"
                    )
                    ssid_input = ui.input(
                        t("wifi_ssid"), value=site.wifi_ssid if site else ""
                    ).classes("w-full")
                    pwd_input = ui.input(
                        t("wifi_password"), password=True, value=site.wifi_password if site else ""
                    ).classes("w-full")
                    lon_input = ui.number(
                        t("settings_longitude"),
                        value=site.longitude if site else None,
                        format="%.6f",
                    ).classes("w-full")
                    lat_input = ui.number(
                        t("settings_latitude"),
                        value=site.latitude if site else None,
                        format="%.6f",
                    ).classes("w-full")

                    geolocation_status = ui.label("").classes("text-xs")

                    async def handle_use_current_location() -> None:
                        result = await fetch_current_location(geolocation_status)
                        if result is None:
                            return
                        lat, lon = result
                        lon_input.value = lon
                        lat_input.value = lat

                    ui.button(
                        t("settings_use_current_location"),
                        icon="my_location",
                        on_click=handle_use_current_location,
                    ).props("flat")

                    tz_input = ui.input(
                        t("settings_timezone"), value=site.timezone if site else "Europe/Paris"
                    ).classes("w-full")
                    notes_input = ui.textarea(
                        t("sites_notes"), value=site.notes if site else ""
                    ).classes("w-full")

                    form_status = ui.label("").classes("text-xs")

                    def handle_save() -> None:
                        if not name_input.value.strip():
                            form_status.set_text(t("sites_name_required"))
                            form_status.classes(replace="text-xs text-red-700")
                            return

                        entry = SiteEntry(
                            name=name_input.value.strip(),
                            wifi_ssid=ssid_input.value.strip(),
                            wifi_password=pwd_input.value,
                            longitude=float(lon_input.value) if lon_input.value is not None else None,
                            latitude=float(lat_input.value) if lat_input.value is not None else None,
                            timezone=tz_input.value.strip(),
                            notes=notes_input.value.strip(),
                        )
                        try:
                            if editing_name:
                                update_site_entry(editing_name, entry)
                                rename_site_spots(editing_name, entry.name)
                            else:
                                add_site_entry(entry)
                        except (ValueError, KeyError) as e:
                            form_status.set_text(str(e))
                            form_status.classes(replace="text-xs text-red-700")
                            return

                        ui.notify(t("sites_saved", name=entry.name), type="positive")
                        form_container.clear()
                        refresh_list()

                    with ui.row().classes("gap-2"):
                        ui.button(t("settings_save"), icon="save", on_click=handle_save).props(
                            "color=primary"
                        )
                        ui.button(t("cancel"), on_click=form_container.clear).props("flat")

            ui.button(t("sites_add"), icon="add", on_click=lambda: open_form(None)).props(
                "color=primary"
            )

            refresh_list()
