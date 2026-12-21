@echo off
cd /d "%~dp0"
if exist .venv goto ready
call "%~dp0ensure-python.bat" install "run.bat"
if errorlevel 1 goto fail
echo First run: creating a Python environment and installing packages...
%PY% -m venv .venv
if errorlevel 1 goto setupfail
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if errorlevel 1 goto setupfail
goto start

:ready
call .venv\Scripts\activate.bat
:start
python server.py
pause
exit /b

:setupfail
REM Remove the half-made environment so the next run starts setup again.
call .venv\Scripts\deactivate.bat >nul 2>&1
rmdir /s /q .venv >nul 2>&1
echo.
echo Setup did not finish. Check the messages above, then double-click run.bat again.
:fail
pause
exit /b 1
