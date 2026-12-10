@echo off
REM Double-click to search this PC for your Idealpos database.
REM It lists the SQL Server instances it finds and the Idealpos database on them.
cd /d "%~dp0"
if exist ClearpourSetup.exe (
  ClearpourSetup.exe --find
) else (
  python clearpour.py --find
)
