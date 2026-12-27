@echo off
chcp 65001 >nul
rem Rebuild FM超级助手.exe from D:\FM超级助手\src (single-file desktop workbench, 球探 page embedded)
setlocal
set "ROOT=%~dp0.."
set "OUT=%ROOT%\..\build"
cd /d "%ROOT%"
if not exist "%OUT%\dist" mkdir "%OUT%\dist"
python -m PyInstaller --noconfirm --clean --onefile --noconsole --name FM超级助手 ^
  --icon "%ROOT%\assets\fm27scout.ico" --paths "%ROOT%\vendor" --collect-all fmsave ^
  --add-data "%ROOT%\config;config" --add-data "%ROOT%\static;static" ^
  --add-data "%ROOT%\assets\ball_icons.bin;assets" ^
  --add-data "%ROOT%\data\names.sqlite;data" ^
  --exclude-module PIL --exclude-module numpy --exclude-module pandas --exclude-module matplotlib ^
  --distpath "%OUT%\dist" --workpath "%OUT%\work\pyinstaller_work" --specpath "%OUT%\work\pyinstaller_spec" ^
  "%ROOT%\run.py" || exit /b 1
echo Built: %OUT%\dist\FM超级助手.exe
copy /Y "%OUT%\dist\FM超级助手.exe" "%ROOT%\..\FM超级助手.exe" >nul 2>nul
if errorlevel 1 (
  echo NOTE: "%ROOT%\..\FM超级助手.exe" is in use - close the app and copy it manually from "%OUT%\dist"
) else (
  echo Installed: "%ROOT%\..\FM超级助手.exe"
)
exit /b 0
