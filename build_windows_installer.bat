@echo off
setlocal
cd /d "%~dp0"
call build_exe.bat || goto :err
for /f "delims=" %%V in ('python -c "import config; print(config.APP_VERSION)"') do set "APP_VERSION=%%V"
if not defined APP_VERSION goto :err
if exist "dist\CxWLauncherPayload.zip" del /q "dist\CxWLauncherPayload.zip"
python tools\zip_payload.py || goto :err
python -m PyInstaller --noconfirm --clean --onefile --windowed --icon assets\setup_icon.ico ^
  --add-data "assets\reference;assets\reference" ^
  --add-data "assets\icons\setup-icon.png;assets\icons" ^
  --add-data "dist\CxWLauncherPayload.zip;payload" ^
  --distpath dist\setup --workpath build\setup --name CxWLauncherSetup setup_gui.py || goto :err
copy /y "dist\setup\CxWLauncherSetup.exe" "dist\CxWLauncherSetup_%APP_VERSION%.exe" >nul || goto :err
echo Setup created: dist\CxWLauncherSetup_%APP_VERSION%.exe
exit /b 0
:err
echo Installer build failed.
exit /b 1
