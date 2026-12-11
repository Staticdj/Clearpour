@echo off
REM Clearpour live relay - keep this running so managers can see live data
REM (Brief / Overview / Flags / Ask) on their phones. It serves requests from
REM the cloud dashboard against this PC's Idealpos database. Read-only.
cd /d "%~dp0"
python relay.py >> relay.log 2>&1
