@echo off
REM Double-click to search this PC for your Idealpos database.
REM It lists the SQL Server instances it finds and the Idealpos database on them.
cd /d "%~dp0"
if not exist ClearpourSetup.exe goto source
ClearpourSetup.exe --find
exit /b

:source
call "%~dp0ensure-python.bat" install "discover.bat"
if errorlevel 1 goto fail
%PY% clearpour.py --find
exit /b

:fail
pause
exit /b 1
