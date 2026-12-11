@echo off
setlocal
cd /d "%~dp0"
python -m pip install -r requirements.txt pyinstaller || goto :err
python tools\prepare_build_config.py || goto :err
python tools\extract_reference_sprites.py || goto :err
python tools\build_installation_sprite_sheet.py || goto :err
python tools\render_app_icon.py || goto :err
pyinstaller --noconfirm --clean --onedir --windowed --icon assets\app_icon.ico --add-data "assets;assets" --add-data "wallp\java.png;wallp" --add-data "wallp\rust.png;wallp" --add-data "wallp\bedrock.png;wallp" --add-data "wallp\dungeons2.png;wallp" --add-data "wallp\dungeons.png;wallp" --add-data "wallp\legends.png;wallp" --add-data "LICENSE;." --add-data "COPYING.LESSER;." --add-data "NOTICE.md;." --add-data "THIRD_PARTY_LICENSES.md;." --name CxWLauncher main.py || goto :err
echo.
echo Selesai: dist\CxWLauncher\CxWLauncher.exe
exit /b 0
:err
echo Build gagal.
exit /b 1
