@echo off
cd /d "%~dp0"
set PYTHONPATH=%~dp0
if exist "venv\Scripts\python.exe" (
  "venv\Scripts\python.exe" launch.py
) else if exist "..\venv\Scripts\python.exe" (
  "..\venv\Scripts\python.exe" launch.py
) else (
  echo Python environment missing. Keep this folder inside forecast HK.
  echo See README.md for standalone setup.
)
pause
