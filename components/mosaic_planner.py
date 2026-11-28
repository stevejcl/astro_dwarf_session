"""The Wide mosaic planner inside the Dwarfium Lite page shell."""
from __future__ import annotations

import json
import re
import sys
from html import escape
from pathlib import Path
from urllib.parse import quote

from nicegui import ui

from components.i18n import AVAILABLE_LANGUAGES, get_language, set_language, t, use_language
from components.pwa import add_pwa_head_tags
from components.theme import apply_theme

try:
    from components.observatory_shell import observatory_header
except ModuleNotFoundError as error:
    if error.name != "components.observatory_shell":
        raise
    observatory_header = None

_BASE_DIR = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
ASSET = _BASE_DIR / "assets" / "mosaic_planner.html"
STATIC_KEY = re.compile(r"\[\[(\w+)\]\]")
JS_KEY = re.compile(r"\btr\('([a-z_]+)'")
# Some keys are chosen conditionally in JavaScript.
DYNAMIC_KEYS = ("connected", "disconnected", "choose_device", "no_devices",
                "decor_summary_start", "decor_summary_end")


def register_mosaic_planner() -> None:
    @ui.page("/mosaic-planner")
    def mosaic_planner(dwarf_uid: str = "", lang: str = "") -> None:
        # ?lang=fr in the link (Scope Archive, bookmarks, the old /...-fr links):
        # this page only, the installation language is left as it is
        language = use_language(lang)
        title = t("mosaic_title")
        add_pwa_head_tags()
        apply_theme()
        ui.page_title(f"{title} | Dwarfium Lite")
        ui.add_head_html(f'<script>document.documentElement.lang = {json.dumps(language)};</script>')

        if observatory_header is not None:
            observatory_header("programs")

        programs_url = f"/session/{quote(dwarf_uid, safe='')}/programs" if dwarf_uid else "/"
        with ui.column().classes("w-full min-w-0 gap-3"):
            with ui.row().classes("w-full items-center gap-2 obs-command-header"):
                ui.button(
                    t("back"), icon="arrow_back", on_click=lambda: ui.navigate.to(programs_url)
                ).props("flat no-caps")
                if observatory_header is None:
                    ui.label("Dwarfium Lite").classes("text-lg font-bold")
                ui.space()

                page_url = "/mosaic-planner" + ("?dwarf_uid=" + quote(dwarf_uid, safe="") if dwarf_uid else "")

                def switch_language(code: str) -> None:
                    set_language(code)
                    ui.navigate.to(page_url)   # without ?lang=, or it would win over the choice

                if len(AVAILABLE_LANGUAGES) > 1:
                    with ui.button(language.upper(), icon="language").props("flat no-caps"):
                        with ui.menu():
                            for code, name in AVAILABLE_LANGUAGES.items():
                                ui.menu_item(name, on_click=lambda _, c=code: switch_language(c))

            template = ASSET.read_text(encoding="utf-8")
            style, rest = template.split("</style>", 1)
            markup, script = rest.split("<script>", 1)
            script = script.removesuffix("</script>\n")
            ui.add_head_html(style + "</style>")
            html = STATIC_KEY.sub(lambda match: escape(t("mosaic_" + match[1])), markup)
            ui.html(html, sanitize=False).classes("w-full min-w-0")
            keys = set(JS_KEY.findall(script)).union(DYNAMIC_KEYS)
            config = json.dumps({
                "lang": language,
                "dwarfUid": dwarf_uid,
                "messages": {key: t("mosaic_" + key) for key in sorted(keys)},
            })

            async def initialize() -> None:
                # Each NiceGUI client mounts its own DOM. A socket reconnect
                # should keep the current form and its existing listeners.
                await ui.run_javascript(f"""
                    (() => {{
                        const panel = document.querySelector('.mosaic-planner');
                        if (!panel || panel.dataset.mosaicReady) return;
                        panel.dataset.mosaicReady = 'true';
                        const config = {config};
                        {script}
                    }})();
                """)

            ui.context.client.on_connect(initialize)
