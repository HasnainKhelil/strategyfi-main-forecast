@echo off
cd /d "%~dp0"
if not exist "venv\Scripts\python.exe" (
  echo Python environment missing. See MASTER_TRADER.md for setup.
  pause
  exit /b 1
)
set PYTHONPATH=.
"venv\Scripts\python.exe" main_launch.py
pause
