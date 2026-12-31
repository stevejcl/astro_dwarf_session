"""Build script for Astro Dwarf UI - adapted from Dwarfium Scope
Archive's own buildDwarfiumScopeArchive.py (same nicegui-pack/
PyInstaller foundation, same author). Trimmed to what THIS app
actually needs:
  - No db/ (DSO catalog), no astroquery, no CLI tools (quality_scan/
    skybot_scan/astrometry_scan) - all Dwarfium-specific features this
    app doesn't have.
  - Adds dwarf_ble_connect's own connect_dwarf.html (a genuine non-.py
    data file PyInstaller's import-tracing wouldn't pick up on its
    own) - Dwarfium doesn't need this since it never does live BLE
    pairing, only USB/FTP archive access.
  - Copies OUR OWN images/ (device-model icons, see components/
    device_card.py) instead of Dwarfium's image/+db/.

Run from the repo root (same level as astro_dwarf_ui.py):
    python buildAstroDwarfUI.py
"""
import os
import re
import shutil
import subprocess
import sys
import importlib.util
import zipfile
from pathlib import Path

APP_NAME = "AstroDwarfUI"
ICON_NAME = "AstroDwarfUI.ico"
SOURCE_FILE = "astro_dwarf_ui.py"
DIST_DIR = Path("dist")
BUILD_DIR = Path("build")
IMAGES_DIR = Path("images")
DIST_IMAGES_DIR = DIST_DIR / "images"
DIST_LOCALES_DIR = DIST_DIR / "components" / "locales"

# dwarf_ble_connect's own connect_dwarf.html (used somewhere in its BLE
# pairing flow - see dwarf_python_api/lib/dwarf_utils.py's own
# html_file_path reference) - a genuine DATA file PyInstaller's default
# import-tracing doesn't pick up, unlike the .py modules around it.
_ble_connect_html = Path("dwarf_ble_connect") / "connect_dwarf.html"

# catalog.html - external DSO catalog page (external project): NOT bundled, copied
# as a loose file into dist/assets/ (step 3) and read via _external_path().
_catalog_html = Path("assets") / "catalog.html"

# program_fr.html / program_en.html - the combined "local programs +
# native on-device schedule" page, one file per language (components/
# api_routes.py's /Program-{lang} route, user-requested Sep 2026 - same
# fr/en-copies pattern as milky_way_mosaic_planner_{lang}.html, except
# these read through the SAME _bundled_path() as catalog.html above,
# so each needs the exact same --add-data treatment (destination "." =
# root of the PyInstaller extraction dir) - a loose copy next to the
# built .exe would NOT be found, for the same reason catalog.html's
# own note above explains.
sep = os.pathsep  # Cross-platform separator: ; on Windows, : on Unix/macOS

extra_data = []
if _ble_connect_html.exists():
    extra_data.append(f"{_ble_connect_html}{sep}dwarf_ble_connect")
else:
    print(f"Warning: {_ble_connect_html} not found - BLE pairing may break in the built exe.")

# Project HTML pages: bundled in the exe (rebuild needed to change them).
_project_htmls = [
    Path(f"{page}_{lang}.html")
    for page in ("program", "milky_way_mosaic_planner")
    for lang in ("fr", "en")
]

# Single-file pages (texts in both languages inside)
_project_htmls.append(Path("plan_target.html"))
_project_htmls.append(Path("wake_dwarf.html"))

for _html in _project_htmls:
    if _html.exists():
        extra_data.append(f"{_html}{sep}.")
    else:
        print(f"Warning: {_html} not found - its page will be unavailable in the built exe.")

# The Milky Way mosaic planner and the combined programs page are pages of the
# app (components/mosaic_planner.py, components/program_schedule.py): their one
# HTML each, texts through the locale files, read from assets/ of the bundle.
for _page in ("mosaic_planner", "program_schedule"):
    _asset = Path("assets") / f"{_page}.html"
    if _asset.exists():
        extra_data.append(f"{_asset}{sep}assets")
    else:
        print(f"Warning: {_asset} not found - its page will be unavailable in the built exe.")

# Themes (assets/themes/*.css, components/themes.py): bundled; a theme file put in
# assets/themes/ next to the exe is offered too (and wins over the bundled one).
if (Path("assets") / "themes").is_dir():
    extra_data.append(f"{Path('assets') / 'themes'}{sep}{Path('assets') / 'themes'}")
else:
    print("Warning: assets/themes/ not found - the themes will be unavailable in the built exe.")

# Pictures of the targets (observation planner, components/target_thumbnails.py)
if (Path("assets") / "targets").is_dir():
    extra_data.append(f"{Path('assets') / 'targets'}{sep}{Path('assets') / 'targets'}")
else:
    print("Warning: assets/targets/ not found - the planner will show no target picture in the built exe.")

# js/ is mounted by app.mount("/js") from _bundled_path("") / "js"
# (app.js, dwarf-scheduler.js, renderMosaic_dwarf.js, ...)
if Path("js").is_dir():
    extra_data.append(f"js{sep}js")
else:
    print("Warning: js/ not found - the /js static mount will be skipped in the built exe.")

print("Current working directory:", os.getcwd())

# Step 1 - Clean old build folders
for folder in [DIST_DIR, BUILD_DIR]:
    if folder.exists():
        print(f"Removing {folder}...")
        shutil.rmtree(folder)

# Step 1b - Extract version from CHANGELOG.md and write version.py
# (same [X.Y.Z] format Dwarfium's own CHANGELOG.md uses, confirmed
# compatible with this same regex).
version_str = "Unknown"
try:
    with open("CHANGELOG.md", "r", encoding="utf-8") as f:
        for line in f:
            m = re.search(r"\[V?([\d.]+[a-z]?)\]", line)
            if m:
                version_str = m.group(1)
                break
except Exception:
    pass

with open("version.py", "w", encoding="utf-8") as f:
    f.write(f'APP_VERSION = "{version_str}"\n')
print(f"Version extracted: {version_str}")

# Step 2 - Run PyInstaller (nicegui-pack's arguments)
print("Building executable...")

if not Path(ICON_NAME).exists():
    print(f"Warning: {ICON_NAME} not found - building without a custom icon.")

# Every requirement importable by THIS Python, the one PyInstaller runs in
# below (user-reported Oct 2026: the rebuilt exe failed with "No module
# named 'qrcode'" while the app ran fine from Python - PyInstaller leaves
# out, silently, a module its own interpreter can't find).
_IMPORT_NAMES = {"protobuf": "google.protobuf", "filelock": "filelock", "pywebview": "webview",
                 "pillow": "PIL", "opencv-python-headless": "cv2"}
missing = []
for line in Path("requirements.txt").read_text(encoding="utf-8").splitlines():
    name = re.split(r"[<>=~!\[; ]", line.strip(), maxsplit=1)[0]
    if not name or name.startswith("#"):
        continue
    module = _IMPORT_NAMES.get(name.lower(), name.lower())
    try:
        found = importlib.util.find_spec(module) is not None
    except ModuleNotFoundError:
        found = False
    if not found:
        missing.append(name)
if importlib.util.find_spec("PyInstaller") is None:
    missing.append("pyinstaller")
# macOS: PyInstaller turns the .ico into an .icns with Pillow (the CI
# workflow installs it for that, build.yml - a build by hand needs it too)
if sys.platform == "darwin" and Path(ICON_NAME).exists() and importlib.util.find_spec("PIL") is None:
    missing.append("Pillow")
if missing:
    extras = [m for m in missing if m in ("pyinstaller", "Pillow")]   # not in requirements.txt
    raise SystemExit(
        f"Not installed for {sys.executable}: {', '.join(missing)}\n"
        f"Run: \"{sys.executable}\" -m pip install -r requirements.txt {' '.join(extras)}".rstrip()
    )

import nicegui  # noqa: E402 - checked just above

icon_args = ["--icon", ICON_NAME] if Path(ICON_NAME).exists() else []
# PyInstaller run by this very Python (what nicegui-pack does on Linux /
# macOS; on Windows it calls the first "pyinstaller" on the PATH, which can
# belong to another Python install) - same arguments as nicegui-pack.
pack_cmd = [
    sys.executable, "-m", "PyInstaller",
    "--name", APP_NAME,
    "--noconfirm",
    "--windowed",
    "--onefile",
    *icon_args,
    "--add-data", f"{Path(nicegui.__file__).parent}{sep}nicegui",
    "--add-data", f"{IMAGES_DIR}{sep}images",
    *[arg for data in extra_data for arg in ["--add-data", data]],
    # imported inside a function (components/network_info.py)
    "--hidden-import", "qrcode", "--hidden-import", "qrcode.image.svg",
    SOURCE_FILE,
]

print("PyInstaller command:", " ".join(pack_cmd))
subprocess.run(pack_cmd, check=True)

# Step 3 - Copy additional files into dist
print("Copying extra files into dist...")

DIST_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
for png_file in IMAGES_DIR.glob("*.png"):
    dest = DIST_IMAGES_DIR / png_file.name
    print(f"Copying {png_file} to {dest}")
    shutil.copy2(png_file, dest)

# Locale files into dist/components/locales/ (required for i18n - see
# components/i18n.py, same pattern as Dwarfium's own).
DIST_LOCALES_DIR.mkdir(parents=True, exist_ok=True)
for locale_file in Path("components/locales").glob("*.py"):
    dest = DIST_LOCALES_DIR / locale_file.name
    print(f"Copying {locale_file} to {dest}")
    shutil.copy2(locale_file, dest)

# Milky Way mosaic planner, next to the exe in dist/ (user-requested
# Sep 2026) - a LOOSE companion file, like catalog.html USED to be
# before it needed --add-data (see that decision's own note above):
# this page is still under active iteration, so requiring a full
# rebuild for every tweak would be painful. components/api_routes.py's
# _external_path() (not _bundled_path()) reads it from next to the
# ACTUAL running .exe, so replacing this file after the fact takes
# effect on the next launch, no rebuild at all. Warn rather than fail
# if it's missing from the repo checkout - same reasoning as
# catalog.html's own warning below.
# Two full copies, one per language (user-requested Sep 2026: "on peut
# faire deux version pour l'instant _fr _en" - no real i18n system in
# this standalone file yet). /mosaic-planner-{lang} (components/
# api_routes.py) looks for both by this exact naming.
# Project HTML pages: bundled in the exe (rebuild needed to change them).

# catalog.html comes from an external project: loose file in assets/ next to the exe,
# replaceable without a rebuild (read through _external_path()).
DIST_ASSETS_DIR = DIST_DIR / "assets"
DIST_ASSETS_DIR.mkdir(parents=True, exist_ok=True)
if _catalog_html.exists():
    print(f"Copying {_catalog_html} to {DIST_ASSETS_DIR / _catalog_html.name}")
    shutil.copy2(_catalog_html, DIST_ASSETS_DIR / _catalog_html.name)
else:
    print("Warning: catalog.html not found - /catalog will be unavailable until placed in assets/ next to the built exe.")

# dso_catalog.json: Dwarfium Scope Archive's DSO catalog (program editor's
# "Pick from catalog") - same loose-file treatment, so a newer copy from
# that project can be dropped in without a rebuild (components/dso_catalog.py).
_dso_catalog = Path("assets") / "dso_catalog.json"
if _dso_catalog.exists():
    print(f"Copying {_dso_catalog} to {DIST_ASSETS_DIR / _dso_catalog.name}")
    shutil.copy2(_dso_catalog, DIST_ASSETS_DIR / _dso_catalog.name)
else:
    print("Warning: dso_catalog.json not found - 'Pick from catalog' will be unavailable unless Dwarfium Scope Archive is installed next to the exe.")

# eclipsing_binaries_seed.json: the seed stars' elements (program editor's
# eclipsing binary minima, components/eclipsing_binaries.py) - loose file too.
_eb_seed = Path("assets") / "eclipsing_binaries_seed.json"
if _eb_seed.exists():
    print(f"Copying {_eb_seed} to {DIST_ASSETS_DIR / _eb_seed.name}")
    shutil.copy2(_eb_seed, DIST_ASSETS_DIR / _eb_seed.name)
else:
    print("Warning: eclipsing_binaries_seed.json not found - the seed stars' elements will be fetched from VSX on first use.")


# Step 4 - Zip everything in dist
suffix = os.environ.get("RUNNER_OS", "unknown")  # Windows, Linux, macOS
zip_path = Path(f"{APP_NAME}-{suffix}.zip")
print(f"Creating archive {zip_path}...")

with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zipf:
    for path in DIST_DIR.rglob("*"):
        arcname = path.relative_to(DIST_DIR)
        zipf.write(path, arcname)

print("Build and packaging complete.")
