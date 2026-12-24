@echo off
rem Create a shortcut here (and, if you answer y, on the desktop and in the
rem Start menu) that starts the app with the venv's pythonw.exe and no console
rem window. Double-click this file; run it again after moving the folder,
rem recreating the venv or changing the name in studio\branding.py.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\make_shortcut.ps1"
pause
