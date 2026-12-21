@echo off
REM ensure-python.bat - finds Python 3.10+ for the Clearpour scripts and sets PY
REM to the command to run it with (e.g. python, py -3, or a full path).
REM
REM   call ensure-python.bat install "name.bat"
REM       If Python is missing, offer to download and install it (per-user,
REM       no admin), then tell the user to run name.bat again if that fails.
REM   call ensure-python.bat
REM       Only look; never install. For unattended scripts.
REM
REM Exit code 0 = found (PY is set), 1 = not available.
REM
REM To move to a newer Python, change the three PY_* values below. Take the
REM SHA-256 from python.org's release page for the "Windows installer (64-bit)".
setlocal
set "PY_VER=3.14.11"
set "PY_DIR=Python314"
set "PY_SHA256=6151191bc5710e215e92edd214056313415330105e563c8028b78054539dabae"
set "PY_URL=https://www.python.org/ftp/python/%PY_VER%/python-%PY_VER%-amd64.exe"
set "PY_HOME=%LOCALAPPDATA%\Programs\Python\%PY_DIR%"

set PY=python
call :try
if not errorlevel 1 goto found
set PY=py -3
call :try
if not errorlevel 1 goto found
set PY="%PY_HOME%\python.exe"
call :try
if not errorlevel 1 goto found

if /i not "%~1"=="install" exit /b 1

echo.
echo Python is not installed on this PC. Clearpour needs it to run.
set "ANS="
set /p "ANS=Download and install Python %PY_VER% now? About 30 MB, no admin needed. [Y/n] "
if /i "%ANS%"=="n" goto manual
if /i "%ANS%"=="no" goto manual

set "PY_EXE=%TEMP%\clearpour-python-%PY_VER%-amd64.exe"
del "%PY_EXE%" >nul 2>&1
echo Downloading Python %PY_VER% from python.org...
curl.exe -fsSL --retry 2 -o "%PY_EXE%" "%PY_URL%" >nul 2>&1
if errorlevel 1 powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol='Tls12'; Invoke-WebRequest -UseBasicParsing -Uri $env:PY_URL -OutFile $env:PY_EXE" >nul 2>&1

REM Only run the installer if it is byte-for-byte the official file.
powershell -NoProfile -ExecutionPolicy Bypass -Command "if (-not (Test-Path -LiteralPath $env:PY_EXE)) { exit 2 }; if ((Get-FileHash -LiteralPath $env:PY_EXE -Algorithm SHA256).Hash -ne $env:PY_SHA256) { exit 1 }"
set "RC=%errorlevel%"
if "%RC%"=="2" (
  echo Could not download Python. Check this PC's internet connection.
  goto manual
)
if not "%RC%"=="0" (
  del "%PY_EXE%" >nul 2>&1
  echo The downloaded file did not match the official Python installer, so it was not run.
  goto manual
)

echo Installing Python %PY_VER%. This takes a minute or two...
start "" /wait "%PY_EXE%" /quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1 InstallLauncherAllUsers=0 Include_test=0
set "RC=%errorlevel%"
del "%PY_EXE%" >nul 2>&1
if not "%RC%"=="0" if not "%RC%"=="3010" (
  echo The Python installer stopped with error %RC%.
  goto manual
)
set PY="%PY_HOME%\python.exe"
call :try
if errorlevel 1 (
  echo Python was installed but could not be started.
  goto manual
)
echo Python %PY_VER% installed.
echo.
goto found

:manual
echo.
echo Please install Python yourself from https://www.python.org/downloads/
echo IMPORTANT: on the first screen, tick "Add python.exe to PATH".
if not "%~2"=="" echo Then double-click %~2 again.
echo.
exit /b 1

:found
endlocal & set PY=%PY%
exit /b 0

:try
REM Succeeds only for a real Python 3.10+ (not the Microsoft Store shortcut).
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
exit /b
