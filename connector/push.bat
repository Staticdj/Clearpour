@echo off
REM Clearpour daily POS push - point Windows Task Scheduler at this file to run
REM each morning (e.g. 7:30am, after the trading day closes). It reads the
REM Idealpos database and sends every venue's daily summary to the cloud.
cd /d "%~dp0"
python pos_push.py >> pos_push.log 2>&1
