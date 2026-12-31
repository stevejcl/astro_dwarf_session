@echo off
setlocal EnableExtensions
title Astro Dwarf Session - Windows Launcher
set "LAUNCHER_DIR=%~dp0"
set "PROJECT_DIR=%LAUNCHER_DIR%..\"

if not exist "%PROJECT_DIR%\astro_dwarf_ui.py" (
    echo ERROR: astro_dwarf_ui.py was not found in the parent folder.
    echo Expected location: %PROJECT_DIR%\astro_dwarf_ui.py
    echo Put the complete launcher folder inside AstroDwarfSession.
    pause
    exit /b 1
)

REM Use the project's existing virtual environment if available.
if exist "%PROJECT_DIR%\myenv\Scripts\python.exe" (
    "%PROJECT_DIR%\myenv\Scripts\python.exe" "%LAUNCHER_DIR%astro_dwarf_launcher.py"
    goto finished
)

REM No virtual environment yet: use installed Python to create one.
where py >nul 2>nul
if not errorlevel 1 (
    py -3 "%LAUNCHER_DIR%astro_dwarf_launcher.py"
    goto finished
)
where python >nul 2>nul
if errorlevel 1 (
    echo ERROR: Python 3 was not found. Install Python 3, then try again.
    pause
    exit /b 1
)
python "%LAUNCHER_DIR%astro_dwarf_launcher.py"

:finished
set "EXITCODE=%ERRORLEVEL%"
if not "%EXITCODE%"=="0" (
    echo.
    echo Launcher exited with error code %EXITCODE%.
    pause
)
exit /b %EXITCODE%
