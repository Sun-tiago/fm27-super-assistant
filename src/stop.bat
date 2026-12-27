@echo off
rem Stop the running FM27 Scout instance and close its windows
cd /d "%~dp0"
where python >nul 2>nul
if %errorlevel%==0 (
  python "%~dp0run.py" --stop
) else (
  echo python not found. Close the FM27 Scout windows manually or reboot.
)
exit /b 0
