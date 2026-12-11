# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['setup_gui.py'],
    pathex=[],
    binaries=[],
    datas=[('assets/reference', 'assets/reference'), ('assets/icons/setup-icon.png', 'assets/icons'), ('dist/CxWLauncherPayload.zip', 'payload'), ('LICENSE', '.'), ('COPYING.LESSER', '.'), ('NOTICE.md', '.'), ('THIRD_PARTY_LICENSES.md', '.')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='CxWLauncherSetup',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/setup_icon.ico'],
)
