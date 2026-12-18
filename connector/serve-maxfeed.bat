@echo off
REM Clearpour MAX gaming feed (AVDA) - visible window for testing/debugging.
REM Needs maxApi.enabled=true in config.json and enrolment done first.
cd /d "%~dp0"
python --version >nul 2>&1
if errorlevel 1 (
  echo.
  echo Python is not installed yet.
  echo Please install Python from https://www.python.org/downloads/
  echo IMPORTANT: on the first screen, tick "Add python.exe to PATH".
  echo Then double-click serve-maxfeed.bat again.
  echo.
  pause
  exit /b 1
)
python clearpour.py --maxfeed
pause
