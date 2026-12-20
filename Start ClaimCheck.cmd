@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>&1
if not errorlevel 1 (
  py -3 -B -m review_demo --port 0 --open
) else (
  python -B -m review_demo --port 0 --open
)
if errorlevel 1 (
  echo ClaimCheck requires Python 3.11 or later. Please check the message above.
  pause
)
