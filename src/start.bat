@echo off
rem FM27 Scout launcher (dev / source mode): opens the Liquid Glass workbench in an Edge app window
cd /d "%~dp0"
where pythonw >nul 2>nul
if %errorlevel%==0 (
  start "" pythonw "%~dp0run.py"
) else (
  echo pythonw not found, falling back to python...
  start "" python "%~dp0run.py"
)
exit /b 0
