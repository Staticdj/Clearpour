@echo off
REM Clearpour MAX gaming feed (AVDA) - visible window for testing/debugging.
REM Needs maxApi.enabled=true in config.json and enrolment done first.
cd /d "%~dp0"
call "%~dp0ensure-python.bat" install "serve-maxfeed.bat"
if errorlevel 1 goto fail
%PY% clearpour.py --maxfeed
pause
exit /b

:fail
pause
exit /b 1
