from __future__ import annotations

from urllib.parse import quote

from nicegui import ui

from components.i18n import (
    AVAILABLE_LANGUAGES,
    get_language,
    set_language,
    t,
)
from components.theme import theme_toggle_button
from components.themes import (
    theme_banner,
    theme_picker_button,
)


def observatory_header(
    active: str = "",
    *,
    dwarf_uid: str = "",
    page_url: str = "",
) -> None:
    # Shared application navigation for integrated pages.
    language = get_language()
    labels = {
        "en": {
            "home": "Home",
            "session": "Session",
            "planning": "Planning",
        },
        "fr": {
            "home": "Accueil",
            "session": "Session",
            "planning": "Planification",
        },
        "nl": {
            "home": "Startpagina",
            "session": "Sessie",
            "planning": "Planning",
        },
    }.get(language, {
        "home": "Home",
        "session": "Session",
        "planning": "Planning",
    })

    uid = quote(dwarf_uid, safe="")
    query = "?dwarf_uid=" + uid if uid else ""

    def navigate(url: str) -> None:
        ui.navigate.to(url)

    def switch_language(code: str) -> None:
        set_language(code)
        if page_url:
            ui.navigate.to(page_url)
        else:
            ui.navigate.reload()

    with ui.column().classes("ads-shell w-full"):
        theme_banner()

        with ui.row().classes("ads-shell-toolbar w-full"):
            with ui.row().classes("ads-shell-navigation"):
                ui.button(
                    labels["home"],
                    icon="home",
                    on_click=lambda: navigate("/"),
                ).props("flat no-caps dense").classes(
                    "ads-shell-button"
                )

                if uid:
                    ui.button(
                        labels["session"],
                        icon="tune",
                        on_click=lambda: navigate(
                            "/session/" + uid
                        ),
                    ).props("flat no-caps dense").classes(
                        "ads-shell-button"
                    )

                    ui.button(
                        t("open_programs"),
                        icon="list",
                        on_click=lambda: navigate(
                            "/session/" + uid + "/programs"
                        ),
                    ).props("flat no-caps dense").classes(
                        "ads-shell-button"
                    )

                with ui.button(
                    labels["planning"],
                    icon="event_note",
                ).props("flat no-caps dense").classes(
                    "ads-shell-button"
                ):
                    with ui.menu():
                        ui.menu_item(
                            {"en": "Combined schedule", "fr": "Planning combiné", "nl": "Gecombineerde planning"}.get(language, "Combined schedule"),
                            on_click=lambda: navigate(
                                "/program-schedule" + query
                            ),
                        )
                        ui.menu_item(
                            {
                                "en": "Plan Target",
                                "fr": "Planifier les cibles",
                                "nl": "Objecten plannen",
                            }.get(language, "Plan Target"),
                            on_click=lambda: navigate(
                                "/plan-target" + query
                            ),
                        )
                        ui.menu_item(
                            {"en": "Milky Way mosaic (Wide)", "fr": "Mosaïque de la Voie lactée (Wide)", "nl": "Melkwegmozaïek (Wide)"}.get(language, "Milky Way mosaic (Wide)"),
                            on_click=lambda: navigate(
                                "/mosaic-planner" + query
                            ),
                        )

                if uid:
                    ui.button(
                        t("nav_explorer"),
                        icon="photo_library",
                        on_click=lambda: navigate(
                            "/session/" + uid + "/explorer"
                        ),
                    ).props("flat no-caps dense").classes(
                        "ads-shell-button"
                    )

                    ui.button(
                        t("open_settings"),
                        icon="settings",
                        on_click=lambda: navigate(
                            "/session/" + uid + "/settings"
                        ),
                    ).props("flat no-caps dense").classes(
                        "ads-shell-button"
                    )

            with ui.row().classes("ads-shell-preferences"):
                if len(AVAILABLE_LANGUAGES) > 1:
                    with ui.button(
                        language.upper(),
                        icon="language",
                    ).props("flat dense no-caps"):
                        with ui.menu():
                            for code, name in AVAILABLE_LANGUAGES.items():
                                ui.menu_item(
                                    name,
                                    on_click=lambda _, c=code:
                                        switch_language(c),
                                )

                theme_toggle_button()
                theme_picker_button()
