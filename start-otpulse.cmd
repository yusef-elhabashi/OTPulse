@echo off
rem Starts OTPulse and opens the dashboard. Options are passed on, for example: --port 8511
setlocal
title OTPulse
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo OTPulse is not installed yet. Run install.cmd first.
    if not defined OTPULSE_UNATTENDED pause
    exit /b 1
)

".venv\Scripts\python.exe" -m otpulse run %*
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" if not defined OTPULSE_UNATTENDED pause
exit /b %CODE%
