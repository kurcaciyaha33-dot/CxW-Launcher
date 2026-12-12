# Third-Party Licenses

CxW Launcher uses the following third-party components. Each one stays under
its own license.

| Component | License | Source |
|---|---|---|
| PyQt6 | GPL-3.0-only (or Riverbank commercial) | https://www.riverbankcomputing.com/software/pyqt/ |
| minecraft-launcher-lib | BSD-2-Clause | https://pypi.org/project/minecraft-launcher-lib/ |
| requests | Apache-2.0 | https://github.com/psf/requests |
| numpy | BSD-3-Clause (with bundled MIT, 0BSD, Zlib, CC0-1.0 parts) | https://github.com/numpy/numpy |
| Pillow (tools only, optional) | MIT-CMU (HPND) | https://github.com/python-pillow/Pillow |
| Amethyst-Android / PojavLauncher (Android app) | LGPL-3.0 | https://github.com/PojavLauncherTeam/PojavLauncher |
| ElyHorizon / Horizon (basis of CxW Rust System, bundled desktop binary) | LGPL-3.0 | https://github.com/kkerneldev/Elyhorizon |
| Qt 6 (bundled through PyQt6) | LGPL-3.0 / GPL | https://www.qt.io/licensing |

Notes:

- Because PyQt6 is distributed under GPL-3.0, distributed builds of CxW
  Launcher are licensed GPL-3.0-only.
- Binary releases (PyInstaller .exe, .app, .deb, APK) must include `LICENSE`,
  `COPYING.LESSER`, `NOTICE.md` and this file, and the matching source code
  must stay available (this GitHub repository satisfies that).
- Minecraft game files, assets and Java runtimes are downloaded at runtime from
  official sources and are not redistributed by this project.
