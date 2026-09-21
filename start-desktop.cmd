@echo off
cd /d "%~dp0"
if exist .venv\Scripts\pythonw.exe (
  start "MatPilot" .venv\Scripts\pythonw.exe desktop_entry.py
) else (
  echo Create .venv and install requirements-desktop.txt first.
  pause
)
