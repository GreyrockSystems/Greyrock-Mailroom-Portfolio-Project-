@echo off
setlocal
cd /d "%~dp0"
title Greyrock Mailroom - Personal Gmail
where py >nul 2>&1
if errorlevel 1 (
  python mailroom.py
) else (
  py -3 mailroom.py
)
if errorlevel 1 echo If Python was not found, install Python 3.11 or newer with its launcher.
pause
