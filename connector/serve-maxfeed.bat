@echo off
REM Clearpour MAX gaming feed (AVDA) - visible window for testing/debugging.
REM Needs maxApi.enabled=true in config.json and enrolment done first.
cd /d "%~dp0"
python clearpour.py --maxfeed
pause
