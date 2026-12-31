# Dwarfium Lite — Multilingual Windows Launcher

A Windows installer and startup menu for **Astro Dwarf Session / Dwarfium Lite**, with **eight selectable languages** and optional local FFmpeg installation.

The launcher can be used with the `themes-skeleton` integration workspace without changing the application's theme system. The launcher interface and the NiceGUI application's language settings are currently **independent**.

## Supported languages

At every startup, the launcher asks you to choose a language:

| Option | Language |
| --- | --- |
| 1 | Nederlands (Dutch) |
| 2 | English |
| 3 | Français (French) |
| 4 | Deutsch (German) |
| 5 | Español (Spanish) |
| 6 | Italiano (Italian) |
| 7 | Português (European Portuguese) |
| 8 | Polski (Polish) |

All launcher menu options and translated launcher messages then use the selected language. **Main-menu option 6** lets you change language without restarting. The launcher asks for a language at every launch; it does not save a permanent language preference.

> Selecting a launcher language does **not** automatically change the language of the NiceGUI application. Choose the application language separately in its interface. The application also needs its own locale files for additional languages.

## Installation

1. Keep the original project and its configuration backed up. Place the `launcher` folder directly inside your Astro Dwarf Session project directory.
2. For a new installation, include the following files:

   ```text
   astro_dwarf_session/
   ├── astro_dwarf_ui.py
   ├── requirements.txt
   ├── requirements-local.txt
   └── launcher/
       ├── Start_Astro_Dwarf_Session.bat
       ├── astro_dwarf_launcher.py
       ├── launcher_i18n.py
       └── fix_source_encoding.py
   ```

3. For an existing working **three-language** launcher, update **only** `launcher/launcher_i18n.py` from the eight-language patch. Keep its existing `astro_dwarf_launcher.py`, BAT file and FFmpeg binaries.
4. Double-click `launcher/Start_Astro_Dwarf_Session.bat` and select your language.

The launcher uses a project-local `myenv` virtual environment. No PowerShell environment activation or system-wide PATH modification is required. Standard use does not require Windows administrator privileges.

## Main menu

The labels are displayed in the selected language. The menu numbers are the same in every language.

| Option | Action |
| --- | --- |
| **1** | Start the native application (Python GUI) |
| **2** | Start in the browser (`--no_native`) |
| **3** | Reinstall or update Python dependencies |
| **4** | Install FFmpeg locally for RTSP live preview |
| **5** | Check FFmpeg availability |
| **6** | Change launcher language |
| **0** | Exit |

For first-time testing of the themes branch, **option 2 (browser)** is recommended. The native interface can be tested afterwards.

## Python dependencies and source encoding

The launcher creates `myenv` if necessary. It checks fingerprints of `requirements.txt` and `requirements-local.txt` to avoid unnecessary dependency reinstalls; option **3** forces a reinstall. It also checks the bundled device API source for invalid UTF-8 and invokes the encoding-repair helper only when required.

Dependency installation may change locally installed Python packages and files installed by the project's requirements. Back up important local work before running a forced reinstall.

## Optional local FFmpeg installation

FFmpeg supports RTSP-based live preview, but **is not required for ordinary application startup**.

Choose **4** to install it, then **5** to verify availability. The launcher:

1. Checks whether `launcher/tools/ffmpeg/ffmpeg.exe` is already installed.
2. Looks for previously downloaded, SHA-256-verified archives in `%LOCALAPPDATA%\DwarfiumLite\ffmpeg-cache` for reuse, including offline installation.
3. Otherwise tries published GitHub release sources (GyanD and BtbN), then **Gyan.dev** as a fallback.
4. Requires a usable publisher SHA-256 checksum and verifies the downloaded archive before extraction. An unverified download is rejected.
5. Extracts the FFmpeg tools into `launcher/tools/ffmpeg/`, validates the executable, and makes the directory available to the launched application by changing **only that process's PATH**.

It does **not** install FFmpeg system-wide. The verified ZIP can remain cached outside the repository for future reinstalls. If every download source fails, the application can still be started without FFmpeg.

> The downloaded archive may be large. A valid, cached archive avoids another download. Do not add `launcher/tools/ffmpeg/` or the local virtual environment to a public repository.

## Development and Git safety

When testing with Steve's `themes-skeleton` branch, use a dedicated working directory such as `H:\Dwarfium_Themes_Integration`. Keep the stable `dwarfium-lite-observatory` workspace separate.

Keep local binaries, `myenv`, logs, device configurations, tokens, and private network details out of Git commits. For a contribution to Steve's repository, consider the launcher as a separate feature from the UI theme changes so it can be reviewed independently.

## Troubleshooting

- **Launcher fails before the menu:** confirm `launcher` is immediately below the project root and that `astro_dwarf_ui.py` is present.
- **New languages do not appear:** check that the updated `launcher_i18n.py` is in the same folder as `astro_dwarf_launcher.py`.
- **Some accented letters display incorrectly:** use a UTF-8-capable Windows console and check its encoding settings.
- **FFmpeg installation fails:** inspect the error, verify internet connectivity, or try again later; the application can run without FFmpeg.
- **Native mode fails but browser mode works:** launch option **2** to isolate native-window dependencies from the web application.

## Verification

The eight-language patch was checked for Python syntax, translation keys, and language choices. The user confirmed the earlier multilingual launcher works. The complete eight-language FFmpeg workflow and the native GUI still require testing on the target Windows system.
