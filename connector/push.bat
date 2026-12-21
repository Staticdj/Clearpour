@echo off
REM Clearpour daily POS push - point Windows Task Scheduler at this file to run
REM each morning (e.g. 7:30am, after the trading day closes). It reads the
REM Idealpos database and sends every venue's daily summary to the cloud.
cd /d "%~dp0"
REM Never installs or pauses here: this runs unattended from Task Scheduler.
call "%~dp0ensure-python.bat"
if errorlevel 1 goto nopython
%PY% pos_push.py >> pos_push.log 2>&1
exit /b

:nopython
echo %date% %time% Python is not installed - daily push skipped. Run setup.bat to install it.>> pos_push.log
echo Python is not installed yet - see pos_push.log.
exit /b 1
