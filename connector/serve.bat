@echo off
REM Clearpour live relay - keep this running so managers can see live data
REM (Brief / Overview / Flags / Ask) on their phones. It serves requests from
REM the cloud dashboard against this PC's Idealpos database. Read-only.
REM Double-click it: it starts the relay in the background (no window) and
REM logs to relay.log. Use stop-relay.bat to stop it.
cd /d "%~dp0"
if /i "%~1"=="--hidden" goto hidden

call "%~dp0ensure-python.bat"
if errorlevel 1 goto nopython

REM Don't start a second relay if one is already running.
if not exist relay.pid goto launch
set "RPID="
set /p RPID=<relay.pid
if not defined RPID goto launch
tasklist /FI "PID eq %RPID%" /NH 2>nul | findstr /C:"%RPID%" >nul
if errorlevel 1 goto launch
echo The Clearpour relay is already running in the background.
echo Use stop-relay.bat to stop it.
"%SystemRoot%\System32\timeout.exe" /t 5 >nul
exit /b

:launch
set "CP_SELF=%~f0"
powershell -NoProfile -WindowStyle Hidden -Command "$q=[char]34; Start-Process -FilePath $env:ComSpec -ArgumentList ('/c ' + $q + $q + $env:CP_SELF + $q + ' --hidden' + $q) -WindowStyle Hidden"
if errorlevel 1 goto hidden
echo Clearpour relay started in the background (no window).
echo It logs to relay.log. Use stop-relay.bat to stop it.
"%SystemRoot%\System32\timeout.exe" /t 5 >nul
exit /b

:hidden
call "%~dp0ensure-python.bat"
if errorlevel 1 goto nopythonlog
REM Brief and Ask need 'requests'; PCs set up before setup.bat installed it lack it.
%PY% -c "import requests" >nul 2>&1
if not errorlevel 1 goto run
echo %date% %time% Installing missing 'requests' package.>> relay.log
%PY% -m pip install --quiet --disable-pip-version-check requests >> relay.log 2>&1
if errorlevel 1 echo %date% %time% Could not install 'requests' - Brief and Ask will not work until this PC is online and serve.bat is restarted.>> relay.log
:run
%PY% relay.py >> relay.log 2>&1
exit /b

:nopythonlog
echo %date% %time% Python is not installed - relay not started. Run setup.bat to install it.>> relay.log
exit /b 1

:nopython
echo %date% %time% Python is not installed - relay not started. Run setup.bat to install it.>> relay.log
echo.
echo Python is not installed yet.
echo Double-click setup.bat to install it, then double-click serve.bat again.
echo.
pause
exit /b 1
