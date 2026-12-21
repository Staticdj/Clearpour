@echo off
REM Clearpour live relay - keep this running so managers can see live data
REM (Brief / Overview / Flags / Ask) on their phones. It serves requests from
REM the cloud dashboard against this PC's Idealpos database. Read-only.
cd /d "%~dp0"
call "%~dp0ensure-python.bat"
if errorlevel 1 goto nopython
%PY% relay.py >> relay.log 2>&1
exit /b

:nopython
echo %date% %time% Python is not installed - relay not started. Run setup.bat to install it.>> relay.log
echo.
echo Python is not installed yet.
echo Double-click setup.bat to install it, then double-click serve.bat again.
echo.
pause
exit /b 1
