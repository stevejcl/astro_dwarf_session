"""The combined program schedule inside the Dwarfium Lite page shell."""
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

from components.observatory_shell import observatory_header

_BASE_DIR = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
ASSET = _BASE_DIR / "assets" / "program_schedule.html"
STATIC_KEY = re.compile(r"\[\[(\w+)\]\]")
JS_KEY = re.compile(r"""\btr\(['"]([a-z_]+)['"]""")
DEVICE_ERROR_KEYS = ("device_error_-16310", "device_error_-11504")

def register_program_schedule() -> None:
    @ui.page("/program-schedule")
    def program_schedule(dwarf_uid: str = "", lang: str = "") -> None:
        # ?lang=fr in the link (Scope Archive, bookmarks, the old /...-fr links):
        # this page only, the installation language is left as it is
        language = use_language(lang)
        title = t("combined_schedule_title")
        add_pwa_head_tags()
        apply_theme()
        ui.page_title(f"{title} | Dwarfium Lite")
        ui.add_head_html(f'<script>document.documentElement.lang = {json.dumps(language)};</script>')

        page_url = "/program-schedule" + (
            "?dwarf_uid=" + quote(dwarf_uid, safe="")
            if dwarf_uid else ""
        )

        with ui.column().classes("ads-page ads-shell-page w-full mx-auto gap-3 p-4"):
            observatory_header(
                "planning",
                dwarf_uid=dwarf_uid,
                page_url=page_url,
            )

            template = ASSET.read_text(encoding="utf-8")
            style, rest = template.split("</style>", 1)
            markup, script = rest.split("<script>", 1)
            script = script.removesuffix("</script>\n")
            ui.add_head_html(style + "</style>")
            html = STATIC_KEY.sub(lambda match: escape(t("combined_schedule_" + match[1])), markup)
            ui.html(html, sanitize=False).classes("w-full min-w-0")
            keys = set(JS_KEY.findall(script)).union(DEVICE_ERROR_KEYS)
            config = json.dumps({
                "lang": language,
                "dwarfUid": dwarf_uid,
                "messages": {key: t("combined_schedule_" + key) for key in sorted(keys)},
            })

            async def initialize() -> None:
                # Each NiceGUI client mounts its own DOM. A socket reconnect
                # keeps the existing filter and event listeners.
                await ui.run_javascript(f"""
                    (() => {{
                        const root = document.querySelector('.dwarf-program-schedule');
                        if (!root || root.dataset.scheduleReady) return;
                        root.dataset.scheduleReady = 'true';
                        const config = {config};
                        {script}
                    }})();
                """)

            ui.context.client.on_connect(initialize)
