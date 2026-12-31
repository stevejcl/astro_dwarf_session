#!/usr/bin/env python3
"""Idempotent Windows installer and startup menu for Astro Dwarf Session."""
from __future__ import annotations

import hashlib
import time
import json
import os
from pathlib import Path
import subprocess
import sys
import re
import shutil
import tempfile
import urllib.request
import zipfile

from launcher_i18n import tr, select_language

LAUNCHER_DIR = Path(__file__).resolve().parent
ROOT = LAUNCHER_DIR.parent  # The Astro Dwarf Session application root
VENV = ROOT / 'myenv'
PYTHON = VENV / 'Scripts' / 'python.exe'
STAMP = VENV / '.astro_dwarf_launcher_install.json'
REQUIREMENTS = (ROOT / 'requirements.txt', ROOT / 'requirements-local.txt')
FFMPEG_DIR = LAUNCHER_DIR / 'tools' / 'ffmpeg'
FFMPEG_EXE = FFMPEG_DIR / 'ffmpeg.exe'
# Cache is outside the Git repository; keep verified archives for offline reinstall.
FFMPEG_CACHE = Path(os.environ.get('LOCALAPPDATA') or (Path.home() / 'AppData' / 'Local')) / 'DwarfiumLite' / 'ffmpeg-cache'
GITHUB_RELEASES = (
    ('GyanD GitHub releases', 'GyanD/codexffmpeg', 'essentials_build.zip'),
    ('BtbN GitHub releases', 'BtbN/FFmpeg-Builds', 'win64-gpl.zip'),
)
GYAN_URL = 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip'
USER_AGENT = 'DwarfiumLiteLauncher/1.4 (FFmpeg local installer)'
TIMEOUT = 25
# Skip a very slow mirror; fail over instead of waiting indefinitely.
MIN_SPEED_BYTES_SEC = 180 * 1024
SLOW_AFTER_SECONDS = 18


def use_local_ffmpeg() -> None:
    if FFMPEG_EXE.is_file():
        os.environ['PATH'] = str(FFMPEG_DIR) + os.pathsep + os.environ.get('PATH', '')


def ffmpeg_status() -> str:
    use_local_ffmpeg()
    exe = shutil.which('ffmpeg')
    if not exe:
        return tr('ffmpeg_missing')
    test = subprocess.run([exe, '-version'], capture_output=True, text=True, errors='replace')
    if test.returncode != 0:
        return tr('ffmpeg_bad', path=exe)
    return tr('ffmpeg_available', path=exe)


def _request(url: str, accept: str = '*/*'):
    return urllib.request.Request(url, headers={
        'User-Agent': USER_AGENT, 'Accept': accept,
    })


def _get_text(url: str) -> str:
    with urllib.request.urlopen(_request(url), timeout=TIMEOUT) as response:
        if response.status != 200:
            raise RuntimeError(f'HTTP {response.status}: {url}')
        return response.read(1024 * 1024).decode('utf-8-sig')


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def _expected_hash(text: str, filename: str = '') -> str:
    """Read single digest or a checksum list, binding a list hash to its filename."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if filename:
        for line in lines:
            match = re.match(r'^([0-9a-fA-F]{64})\s+\*?(.+)$', line)
            if match and Path(match.group(2).replace('\\', '/')).name == filename:
                return match.group(1).lower()
        raise RuntimeError(tr('checksum_missing', filename=filename))
    if len(lines) == 1:
        match = re.match(r'^([0-9a-fA-F]{64})(?:\s+.*)?$', lines[0])
        if match:
            return match.group(1).lower()
    raise RuntimeError(tr('checksum_ambiguous'))


def _github_source(title: str, repo: str, suffix: str) -> dict:
    url = f'https://api.github.com/repos/{repo}/releases/latest'
    release = json.loads(_get_text(url))
    assets = release.get('assets', [])
    archive = next((a for a in assets if a.get('name', '').lower().endswith(suffix)), None)
    if not archive:
        raise RuntimeError(tr('no_zip', repo=repo))
    filename = archive['name']
    digest = archive.get('digest') or ''
    expected = digest[7:].lower() if re.fullmatch(r'sha256:[0-9a-fA-F]{64}', digest) else None
    if not expected:
        # GitHub release checksum manifests; never use one release's checksum
        # for another release's dynamically changing 'latest' archive.
        manifests = [a for a in assets if a.get('name', '').lower() in
                     ('checksums.sha256', 'sha256sums', 'sha256sums.txt', 'checksums.txt')]
        direct = [a for a in assets if a.get('name', '') == filename + '.sha256']
        if direct:
            expected = _expected_hash(_get_text(direct[0]['browser_download_url']))
        elif manifests:
            expected = _expected_hash(_get_text(manifests[0]['browser_download_url']), filename)
        else:
            raise RuntimeError(tr('no_hash', filename=filename))
    return {'title': title, 'url': archive['browser_download_url'],
            'hash': expected, 'name': filename}


def _gyan_source() -> dict:
    # Obtain checksum before starting the potentially slow download.
    checksum = _expected_hash(_get_text(GYAN_URL + '.sha256'))
    return {'title': 'Gyan.dev direct (fallback)', 'url': GYAN_URL,
            'hash': checksum, 'name': 'ffmpeg-release-essentials.zip'}


def _cached_archives() -> list[tuple[Path, str]]:
    """Use only saved archives with the checksum we recorded after verification."""
    items = []
    if not FFMPEG_CACHE.is_dir():
        return items
    for meta in FFMPEG_CACHE.glob('*.json'):
        try:
            data = json.loads(meta.read_text(encoding='utf-8'))
            digest = data.get('sha256', '')
            archive = FFMPEG_CACHE / (meta.stem + '.zip')
            if re.fullmatch(r'[0-9a-f]{64}', digest) and archive.is_file():
                items.append((archive, digest))
        except (OSError, ValueError):
            continue
    return sorted(items, key=lambda item: item[0].stat().st_mtime, reverse=True)


def _download_with_progress(url: str, destination: Path) -> None:
    """Stream progress and abandon an unacceptably slow source for a fallback."""
    with urllib.request.urlopen(_request(url), timeout=TIMEOUT) as response, destination.open('wb') as target:
        if response.status != 200:
            raise RuntimeError(f'HTTP {response.status}')
        raw = response.headers.get('Content-Length', '')
        total = int(raw) if raw.isdigit() else 0
        received = 0
        begin = time.monotonic()
        last_print = 0.0
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            target.write(chunk)
            received += len(chunk)
            elapsed = max(time.monotonic() - begin, 0.001)
            if elapsed - last_print >= 0.2 or (total and received == total):
                speed = received / elapsed / 1048576
                count = f'{received / 1048576:.1f} MB'
                amount = f' / {total / 1048576:.1f} MB' if total else ''
                percent = f'{received * 100 // total:3d}% ' if total else ''
                print(f'\r  {percent}{count}{amount} | {speed:.2f} MB/s', end='', flush=True)
                last_print = elapsed
            if elapsed > SLOW_AFTER_SECONDS and received / elapsed < MIN_SPEED_BYTES_SEC:
                raise RuntimeError(tr('slow_download'))
        print(flush=True)
        if received == 0 or (total and received != total):
            raise RuntimeError(tr('incomplete_download'))


def _extract_verified(archive: Path, destination: Path, temp: Path) -> None:
    """Extract selected tools into staging, verify they execute, then install."""
    with zipfile.ZipFile(archive) as z:
        choices = {}
        for info in z.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace('\\', '/').lower()
            for binary in ('ffmpeg.exe', 'ffprobe.exe', 'ffplay.exe'):
                if name.endswith('/bin/' + binary):
                    choices[binary] = info
        if not {'ffmpeg.exe', 'ffprobe.exe'}.issubset(choices):
            raise RuntimeError(tr('zip_missing_exe'))
        stage = temp / 'extracted'
        stage.mkdir()
        for binary, info in choices.items():
            print(tr('extract', binary=binary, size=info.file_size / 1048576), flush=True)
            with z.open(info) as source, (stage / binary).open('wb') as dest:
                shutil.copyfileobj(source, dest, length=1024 * 1024)
    verification = subprocess.run([str(stage / 'ffmpeg.exe'), '-version'],
                                  capture_output=True, text=True, errors='replace', timeout=30)
    if verification.returncode:
        raise RuntimeError(tr('exe_test_failed'))
    if destination.exists():
        if not destination.is_dir() or any(destination.iterdir()):
            raise RuntimeError(tr('destination_busy', path=destination))
        moved = []
        try:
            for binary in choices:
                shutil.move(str(stage / binary), str(destination / binary))
                moved.append(destination / binary)
        except Exception:
            for file in moved:
                file.unlink(missing_ok=True)
            raise
    else:
        shutil.move(str(stage), str(destination))


def install_ffmpeg() -> None:
    """Prefer local verified cache, then GitHub sources, then Gyan.dev."""
    if FFMPEG_EXE.is_file():
        print(tr('ffmpeg_already', path=FFMPEG_EXE), flush=True)
        print(ffmpeg_status(), flush=True)
        return
    FFMPEG_DIR.parent.mkdir(parents=True, exist_ok=True)
    print(tr('ffmpeg_target', path=FFMPEG_DIR), flush=True)
    print(tr('ffmpeg_cache', path=FFMPEG_CACHE), flush=True)
    with tempfile.TemporaryDirectory(prefix='dwarfium-ffmpeg-') as folder:
        temp = Path(folder)
        selected = None
        for archive, expected in _cached_archives():
            print(tr('ffmpeg_check_saved', name=archive.name), flush=True)
            if _sha256(archive) == expected:
                print(tr('ffmpeg_offline'), flush=True)
                selected = archive
                break
            print(tr('ffmpeg_cache_bad'), flush=True)
        if selected is None:
            sources = list(GITHUB_RELEASES) + [('Gyan.dev direct', None, None)]
            failures = []
            for title, repo, suffix in sources:
                candidate = temp / 'download.zip'
                candidate.unlink(missing_ok=True)
                try:
                    print('\n' + tr('ffmpeg_trying', title=title), flush=True)
                    info = _github_source(title, repo, suffix) if repo else _gyan_source()
                    _download_with_progress(info['url'], candidate)
                    print(tr('ffmpeg_verify'), flush=True)
                    if _sha256(candidate) != info['hash']:
                        raise RuntimeError(tr('hash_mismatch'))
                    print(tr('ffmpeg_verified'), flush=True)
                    FFMPEG_CACHE.mkdir(parents=True, exist_ok=True)
                    # Use content digest in cache filename for immutable identity.
                    cached = FFMPEG_CACHE / ('ffmpeg-' + info['hash'][:20] + '.zip')
                    cache_meta = cached.with_suffix('.json')
                    if not cached.is_file() or _sha256(cached) != info['hash']:
                        shutil.copy2(candidate, cached)
                    cache_meta.write_text(json.dumps({'sha256': info['hash'],
                                                     'source': title,
                                                     'filename': info['name']}, indent=2),
                                          encoding='utf-8')
                    selected = cached
                    break
                except (OSError, RuntimeError, ValueError, KeyError, zipfile.BadZipFile) as exc:
                    failures.append(f'{title}: {exc}')
                    print('  ' + tr('ffmpeg_failed', error=exc), flush=True)
            if selected is None:
                raise RuntimeError(tr('ffmpeg_all_failed', errors='\n'.join(failures)))
        try:
            _extract_verified(selected, FFMPEG_DIR, temp)
        except Exception as exc:
            raise RuntimeError(tr('ffmpeg_install_error', error=exc)) from exc
    use_local_ffmpeg()
    print(tr('ffmpeg_success', path=FFMPEG_EXE), flush=True)
    print(ffmpeg_status(), flush=True)


def run(*cmd: str, check: bool = True) -> int:
    print('> ' + ' '.join(map(str, cmd)), flush=True)
    result = subprocess.run([str(x) for x in cmd], cwd=ROOT, check=False)
    if check and result.returncode:
        raise RuntimeError(tr('command_failed', code=result.returncode))
    return result.returncode


def fingerprint() -> dict:
    return {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in REQUIREMENTS
    }


def stamp_valid(fp: dict) -> bool:
    if not STAMP.exists():
        return False
    try:
        info = json.loads(STAMP.read_text(encoding='utf-8'))
        if info.get('requirements') != fp or info.get('version') != 1:
            return False
        # Local --target install must physically exist; venv must have pip.
        if not (ROOT / 'dwarf_python_api' / '__init__.py').is_file():
            return False
        return run(str(PYTHON), '-m', 'pip', '--version', check=False) == 0
    except (OSError, ValueError, KeyError):
        return False


def install(force: bool = False) -> None:
    for p in REQUIREMENTS:
        if not p.is_file():
            raise RuntimeError(tr('missing_requirements', name=p.name))
    if not PYTHON.is_file():
        print('\n' + tr('installing_venv'), flush=True)
        run(sys.executable, '-m', 'venv', str(VENV))
    fp = fingerprint()
    if not force and stamp_valid(fp):
        print('\n' + tr('deps_current'), flush=True)
        return
    print('\n' + tr('deps_installing'), flush=True)
    # Invalidate marker BEFORE installing to avoid accepting a partial installation.
    STAMP.unlink(missing_ok=True)
    run(str(PYTHON), '-m', 'pip', 'install', '-r', 'requirements.txt')
    # Keep --target . exactly as specified upstream; it is not a venv install.
    run(str(PYTHON), '-m', 'pip', 'install', '-r', 'requirements-local.txt', '--target', '.')
    STAMP.write_text(json.dumps({'version': 1, 'requirements': fp}, indent=2), encoding='utf-8')
    print(tr('install_complete'), flush=True)


def repair_encoding() -> None:
    path = ROOT / 'dwarf_python_api' / 'lib' / 'websockets_testV2.py'
    if not path.exists():
        raise RuntimeError(tr('api_missing', path=path))
    # Only invoke fix if invalid UTF-8; no second backup and no needless rewriting.
    try:
        path.read_bytes().decode('utf-8')
    except UnicodeDecodeError:
        helper = LAUNCHER_DIR / 'fix_source_encoding.py'
        if not helper.is_file():
            raise RuntimeError(tr('fix_script_missing'))
        print('\n' + tr('encoding_repair'), flush=True)
        run(str(PYTHON), str(helper), str(path))
    run(str(PYTHON), '-m', 'py_compile', str(path))



# Readable 5x7 uppercase characters, arranged in two separate title lines.
# Narrower than one long line, so it stays legible at standard CMD widths.
_BANNER_GLYPHS = {
    'D': ('#### ', '#   #', '#   #', '#   #', '#   #', '#   #', '#### '),
    'W': ('#   #', '#   #', '#   #', '# # #', '# # #', '## ##', '#   #'),
    'A': (' ### ', '#   #', '#   #', '#####', '#   #', '#   #', '#   #'),
    'R': ('#### ', '#   #', '#   #', '#### ', '# #  ', '#  # ', '#   #'),
    'F': ('#####', '#    ', '#    ', '#### ', '#    ', '#    ', '#    '),
    'I': ('#####', '  #  ', '  #  ', '  #  ', '  #  ', '  #  ', '#####'),
    'U': ('#   #', '#   #', '#   #', '#   #', '#   #', '#   #', ' ### '),
    'M': ('#   #', '## ##', '# # #', '# # #', '#   #', '#   #', '#   #'),
    'L': ('#    ', '#    ', '#    ', '#    ', '#    ', '#    ', '#####'),
    'T': ('#####', '  #  ', '  #  ', '  #  ', '  #  ', '  #  ', '  #  '),
    'E': ('#####', '#    ', '#    ', '#### ', '#    ', '#    ', '#####'),
}


def _windows_ansi_colors() -> bool:
    """Enable VT escape colors for Windows CMD/PowerShell when supported."""
    if not sys.stdout.isatty():
        return False
    if os.name != 'nt':
        return True
    try:
        import ctypes
        kernel = ctypes.windll.kernel32
        handle = kernel.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_ulong()
        if not kernel.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel.SetConsoleMode(handle, mode.value | 0x0004))
    except (AttributeError, OSError, ValueError):
        return False


def print_dwarfium_banner() -> None:
    """Show a legible two-line title; only 'IUM' uses green text."""
    if os.name == 'nt':
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW('Dwarfium Lite - Launcher')
        except (AttributeError, OSError):
            pass
    colored = _windows_ansi_colors()
    green = '\x1b[92m' if colored else ''
    reset = '\x1b[0m' if colored else ''

    def glyph_row(word: str, row: int) -> str:
        return '  '.join(_BANNER_GLYPHS[letter][row] for letter in word)

    # Split the title so a standard-width Windows command window does not
    # squeeze the letters together. Four spaces separate DWARF and IUM.
    print()
    for row in range(7):
        print('  ' + glyph_row('DWARF', row) + '    '
              + green + glyph_row('IUM', row) + reset)
    print()
    for row in range(7):
        print('  ' + glyph_row('LITE', row))
    print()


def main() -> int:
    os.chdir(ROOT)
    if not select_language():
        return 0
    print_dwarfium_banner()
    print(' ' + tr('title'))
    if sys.version_info < (3, 10):
        print(tr('version_warning'))
    if not (ROOT / 'astro_dwarf_ui.py').is_file():
        raise RuntimeError(tr('missing_application', path=ROOT))
    print(tr('project_directory', path=ROOT))
    install()
    repair_encoding()
    use_local_ffmpeg()
    while True:
        print('\n1. ' + tr('native'))
        print('2. ' + tr('browser'))
        print('3. ' + tr('dependencies'))
        print('4. ' + tr('ffmpeg_install'))
        print('5. ' + tr('ffmpeg_check'))
        print('6. ' + tr('change_language'))
        print('0. ' + tr('exit'))
        try:
            choice = input(tr('choice')).strip()
        except (KeyboardInterrupt, EOFError):
            print()
            return 0
        if choice == '6':
            if not select_language():
                return 0
            continue
        if choice == '5':
            print(ffmpeg_status())
            continue
        if choice == '4':
            try:
                install_ffmpeg()
            except Exception as exc:
                print(tr('ffmpeg_install_failed', error=exc), file=sys.stderr)
                print(tr('ffmpeg_normal_start'))
            continue
        if choice == '0':
            return 0
        if choice == '3':
            install(force=True)
            repair_encoding()
            continue
        if choice in {'1', '2'}:
            use_local_ffmpeg()
            command = [str(PYTHON), 'astro_dwarf_ui.py']
            if choice == '2':
                command.append('--no_native')
            print('\n' + tr('starting') + '\n', flush=True)
            try:
                code = run(*command, check=False)
            except KeyboardInterrupt:
                print('\n' + tr('interrupted'), flush=True)
                code = 130
            print('\n' + tr('app_stopped', code=code), flush=True)
            continue
        print(tr('invalid_choice'))


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print('\n' + tr('error', error=exc), file=sys.stderr, flush=True)
        sys.exit(1)
