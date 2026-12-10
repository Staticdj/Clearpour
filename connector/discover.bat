@echo off
REM Double-click to see which venues/sites the connector can read from your
REM Idealpos database. (Run setup first so config.json exists.)
cd /d "%~dp0"
if exist ClearpourSetup.exe (
  ClearpourSetup.exe --discover
) else (
  python pos_push.py --discover
)
echo.
pause
