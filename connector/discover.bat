@echo off
REM Double-click to search this PC for your Idealpos database.
REM It lists the SQL Server instances it finds and the Idealpos database on them.
cd /d "%~dp0"
if exist ClearpourSetup.exe (
  ClearpourSetup.exe --find
) else (
  python --version >nul 2>&1
  if errorlevel 1 (
    echo.
    echo Python is not installed yet.
    echo Please install Python from https://www.python.org/downloads/
    echo IMPORTANT: on the first screen, tick "Add python.exe to PATH".
    echo Then double-click discover.bat again.
    echo.
    pause
    exit /b 1
  )
  python clearpour.py --find
)
