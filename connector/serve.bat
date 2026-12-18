@echo off
REM Clearpour live relay - keep this running so managers can see live data
REM (Brief / Overview / Flags / Ask) on their phones. It serves requests from
REM the cloud dashboard against this PC's Idealpos database. Read-only.
cd /d "%~dp0"
python --version >nul 2>&1
if errorlevel 1 (
  echo %date% %time% Python is not installed - relay not started.>> relay.log
  echo.
  echo Python is not installed yet.
  echo Please install Python from https://www.python.org/downloads/
  echo IMPORTANT: on the first screen, tick "Add python.exe to PATH".
  echo Then double-click serve.bat again.
  echo.
  pause
  exit /b 1
)
python relay.py >> relay.log 2>&1
