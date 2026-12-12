@echo off
setlocal
cd /d "%~dp0"
call build_exe.bat || goto :err
for /f "delims=" %%V in ('python -c "import config; print(config.APP_VERSION)"') do set "APP_VERSION=%%V"
if not defined APP_VERSION goto :err
set "BUILD_ARCH="
for /f "delims=" %%A in ('python -c "import platform; print(platform.machine().lower())"') do set "BUILD_MACHINE=%%A"
if /I "%BUILD_MACHINE%"=="arm64" set "BUILD_ARCH=arm64"
if /I "%BUILD_MACHINE%"=="aarch64" set "BUILD_ARCH=arm64"
if /I "%BUILD_MACHINE%"=="amd64" set "BUILD_ARCH=x64"
if /I "%BUILD_MACHINE%"=="x86_64" set "BUILD_ARCH=x64"
if not defined BUILD_ARCH goto :err
call build_rust_edition.bat || goto :err
if not exist "rust-edition\target\release\CxW-Rust-System.exe" goto :err
if not exist "rust-edition\target\release\CxW-Rust-System-Prepare.exe" goto :err
copy /y "rust-edition\target\release\CxW-Rust-System.exe" "dist\CxWLauncher\CxW-Rust-System.exe" >nul || goto :err
copy /y "rust-edition\target\release\CxW-Rust-System-Prepare.exe" "dist\CxWLauncher\CxW-Rust-System-Prepare.exe" >nul || goto :err
copy /y "rust-edition\research-lock.json" "dist\CxWLauncher\research-lock.json" >nul || goto :err
xcopy /e /i /q "rust-edition\mods" "dist\CxWLauncher\mods" >nul || goto :err
if exist "dist\CxWLauncherPayload.zip" del /q "dist\CxWLauncherPayload.zip"
python tools\zip_payload.py || goto :err
python -m PyInstaller --noconfirm --clean --onefile --windowed --icon assets\setup_icon.ico ^
  --add-data "assets\reference;assets\reference" ^
  --add-data "assets\icons\setup-icon.png;assets\icons" ^
  --add-data "dist\CxWLauncherPayload.zip;payload" ^
  --distpath dist\setup --workpath build\setup --name CxWLauncherSetup setup_gui.py || goto :err
copy /y "dist\setup\CxWLauncherSetup.exe" "dist\CxWLaunchersetup-%BUILD_ARCH%-%APP_VERSION%.exe" >nul || goto :err
if exist "dist\CxWLauncherPortable-windows-%BUILD_ARCH%-%APP_VERSION%.zip" del /q "dist\CxWLauncherPortable-windows-%BUILD_ARCH%-%APP_VERSION%.zip"
powershell -NoProfile -Command "Compress-Archive -LiteralPath 'dist\CxWLauncher' -DestinationPath 'dist\CxWLauncherPortable-windows-%BUILD_ARCH%-%APP_VERSION%.zip' -CompressionLevel NoCompression -Force" || goto :err
echo Setup created: dist\CxWLaunchersetup-%BUILD_ARCH%-%APP_VERSION%.exe
echo Portable package created: dist\CxWLauncherPortable-windows-%BUILD_ARCH%-%APP_VERSION%.zip
exit /b 0
:err
echo Installer build failed.
exit /b 1
