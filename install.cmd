@echo off
rem Installs OTPulse into the .venv folder next to this file. Nothing is installed globally.
setlocal
cd /d "%~dp0"

set "PY="
py -3.12 --version >nul 2>&1 && set "PY=py -3.12"
if not defined PY (
    python -c "import sys; sys.exit(sys.version_info[:2] != (3, 12))" >nul 2>&1 && set "PY=python"
)
if not defined PY (
    echo OTPulse needs Python 3.12. Install it from https://www.python.org/downloads/ and run this file again.
    goto :failed
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] Creating the virtual environment
    %PY% -m venv .venv || goto :failed
) else (
    echo [1/3] Using the existing virtual environment
)

echo [2/3] Installing the pinned packages. This takes a few minutes the first time.
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --quiet --require-hashes -r requirements\runtime.txt || goto :failed
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --quiet --no-deps -e . || goto :failed

echo [3/3] Preparing the database
".venv\Scripts\python.exe" -m otpulse init-db || goto :failed

echo.
echo OTPulse is installed. Start it with start-otpulse.cmd
if not defined OTPULSE_UNATTENDED pause
exit /b 0

:failed
echo.
echo The installation did not finish. The reason is shown above.
if not defined OTPULSE_UNATTENDED pause
exit /b 1
