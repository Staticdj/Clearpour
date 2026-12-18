@echo off
REM Clearpour daily POS push - point Windows Task Scheduler at this file to run
REM each morning (e.g. 7:30am, after the trading day closes). It reads the
REM Idealpos database and sends every venue's daily summary to the cloud.
cd /d "%~dp0"
REM No pause here: this runs unattended from Task Scheduler.
python --version >nul 2>&1
if errorlevel 1 (
  echo %date% %time% Python is not installed - daily push skipped. Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".>> pos_push.log
  echo Python is not installed yet - see pos_push.log.
  exit /b 1
)
python pos_push.py >> pos_push.log 2>&1
