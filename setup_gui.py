"""Custom Minecraft-launcher-style installer for the bundled Windows app."""
import os
import subprocess
import sys
import zipfile
from pathlib import Path

from PyQt6 import QtSvg  # ensure the SVG icon plugin is bundled
from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (QApplication, QCheckBox, QDialog, QFileDialog, QFrame,
                             QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox,
                             QProgressBar, QPushButton, QStackedWidget, QVBoxLayout, QWidget)


APP_TITLE = "CxW Launcher Setup"
WINDOW_SIZE = (807, 604)


def resource_path(relative):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, relative)


def launcher_payload():
    return Path(resource_path(os.path.join("payload", "CxWLauncherPayload.zip")))


def make_button(text, primary=False):
    button = QPushButton(text)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setObjectName("installPrimary" if primary else "installButton")
    button.setMinimumHeight(44)
    return button


class ArtworkPage(QWidget):
    def __init__(self):
        super().__init__()
        path = resource_path(os.path.join("assets", "reference", "2.webp"))
        self.art = QPixmap(path).copy(0, 55, 802, 476)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#252525"))
        art_height = min(480, self.height())
        art = self.art.scaled(self.width(), art_height, Qt.AspectRatioMode.KeepAspectRatio,
                              Qt.TransformationMode.SmoothTransformation)
        painter.drawPixmap((self.width() - art.width()) // 2, 0, art)
        painter.fillRect(0, 0, self.width(), art_height, QColor(0, 0, 0, 92))


class InstallWorker(QThread):
    progress = pyqtSignal(int, str)
    complete = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, destination, create_desktop_shortcut=True):
        super().__init__()
        self.destination = Path(destination)
        self.create_desktop_shortcut = create_desktop_shortcut

    def run(self):
        try:
            source = launcher_payload()
            if not source.is_file():
                raise RuntimeError("Launcher payload is missing from the setup package.")
            target_dir = self.destination
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / "CxWLauncher.exe"
            with zipfile.ZipFile(source) as archive:
                members = [m for m in archive.infolist() if not m.is_dir()]
                total = max(sum(m.file_size for m in members), 1)
                copied = 0
                for member in members:
                    relative = Path(member.filename)
                    if relative.is_absolute() or ".." in relative.parts:
                        raise RuntimeError("Invalid path in launcher payload.")
                    destination = (target_dir / relative).resolve()
                    if not destination.is_relative_to(target_dir.resolve()):
                        raise RuntimeError("Invalid path in launcher payload.")
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(member) as src, destination.open("wb") as dst:
                        while True:
                            if self.isInterruptionRequested():
                                return
                            block = src.read(1024 * 1024)
                            if not block:
                                break
                            dst.write(block)
                            copied += len(block)
                            percent = min(99, int(copied * 100 / total))
                            self.progress.emit(percent, "Installing launcher files...")
            if not target.is_file():
                raise RuntimeError("Launcher executable was not found after extraction.")
            self.progress.emit(100, "Creating shortcuts...")
            create_shortcut(target, "CxW Launcher", self.create_desktop_shortcut)
            self.complete.emit(str(target))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


def create_shortcut(executable: Path, title: str, desktop=True):
    if os.name != "nt":
        return
    start_menu = Path(os.environ.get("APPDATA", str(Path.home()))) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    start_menu.mkdir(parents=True, exist_ok=True)
    shortcut = start_menu / f"{title}.lnk"
    esc = lambda value: str(value).replace("'", "''")
    include_desktop = "$true" if desktop else "$false"
    script = ("$ErrorActionPreference='Stop';$shell=New-Object -ComObject WScript.Shell;"
              "$desktop=[Environment]::GetFolderPath('Desktop');"
              f"$targets=@('{esc(shortcut)}');"
              f"if ({include_desktop} -and $desktop) {{$targets += (Join-Path $desktop '{esc(title)}.lnk')}};"
              "foreach($path in $targets){$folder=Split-Path -Parent $path;"
              "New-Item -ItemType Directory -Force -Path $folder | Out-Null;"
              "$link=$shell.CreateShortcut($path);"
              f"$link.TargetPath='{esc(executable)}';"
              f"$link.WorkingDirectory='{esc(executable.parent)}';"
              f"$link.IconLocation='{esc(executable)},0';$link.Save()}}")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                   check=True, creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   timeout=30)


class QuitDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setFixedSize(600, 210)
        self.setObjectName("quitDialog")
        root = QVBoxLayout(self); root.setContentsMargins(28, 25, 28, 24); root.setSpacing(22)
        label = QLabel("Are you sure you want to quit?")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setStyleSheet("font-size:20px; background:transparent;")
        root.addWidget(label, 1)
        row = QHBoxLayout(); row.setSpacing(18)
        no = QPushButton("NO"); no.setObjectName("quitNo"); no.setMinimumHeight(50)
        yes = QPushButton("YES"); yes.setObjectName("quitYes"); yes.setMinimumHeight(50)
        no.clicked.connect(self.reject); yes.clicked.connect(self.accept)
        row.addWidget(no); row.addWidget(yes); root.addLayout(row)


class InstallerWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        QApplication.instance().setFont(QFont("Segoe UI", 10))
        self.setWindowTitle(APP_TITLE)
        self.setFixedSize(*WINDOW_SIZE)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setWindowIcon(QIcon(resource_path(os.path.join("assets", "icons", "setup-icon.png"))))
        self._drag_pos = None
        self._confirmed_exit = False
        self.destination = str(Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) /
                               "Programs" / "CxW Launcher")
        self.launch_after = True
        self._worker = None
        self._build()

    def _build(self):
        self.setStyleSheet("""
            QWidget { color:#F1F1F1; font-family:'Segoe UI'; font-size:14px; }
            QMainWindow { background:#151515; }
            QWidget#titleBar { background:#080808; }
            QLabel#windowTitle { font-size:12px; font-weight:600; color:#E6E6E6; }
            QPushButton#windowControl { background:transparent; border:0; border-radius:0; padding:0; font-size:17px; }
            QPushButton#windowControl:hover { background:#343434; }
            QPushButton#windowClose { background:transparent; border:0; border-radius:0; padding:0; font-size:20px; }
            QPushButton#windowClose:hover { background:#C42B1C; }
            QWidget#installerCard { background:rgba(17,17,17,242); border:1px solid #547344; }
            QLabel#installerTitle { font-family:'Segoe UI Black','Segoe UI'; font-size:22px; font-weight:900; }
            QLabel#installerSub { font-size:13px; color:#D0D0D0; }
            QLabel#installerSection { font-size:12px; font-weight:700; letter-spacing:1px; }
            QLabel#progressMessage { font-family:'Segoe UI Black','Segoe UI'; font-size:18px; font-weight:900; }
            QLineEdit { background:#151515; border:1px solid #484848; padding:9px; }
            QCheckBox { spacing:8px; }
            QCheckBox::indicator { width:16px; height:16px; border:1px solid #BDBDBD; background:#171717; }
            QCheckBox::indicator:checked { background:#1A8C42; border-color:#48C878; }
            QPushButton#installButton { background:#3A3A3A; border:1px solid #555; padding:8px 16px; }
            QPushButton#installButton:hover { background:#505050; }
            QPushButton#installPrimary { background:#176D37; border:1px solid #0B4925; padding:8px 24px;
                font-family:'Segoe UI Black','Segoe UI'; font-size:21px; font-weight:900; letter-spacing:2px; }
            QPushButton#installPrimary:hover { background:#218D49; }
            QProgressBar { background:#111; border:1px solid #595959; height:14px; text-align:center; }
            QProgressBar::chunk { background:#18A34A; }
            QDialog#quitDialog { background:#171717; border:1px solid #343434; }
            QPushButton#quitNo { background:#606060; border:0; font-family:'Segoe UI Black'; font-size:20px; }
            QPushButton#quitYes { background:#078A3E; border:0; font-family:'Segoe UI Black'; font-size:20px; }
        """)
        root = QWidget(); root_layout = QVBoxLayout(root); root_layout.setContentsMargins(0, 0, 0, 0); root_layout.setSpacing(0)
        title_bar = QWidget(); title_bar.setObjectName("titleBar"); title_bar.setFixedHeight(52)
        title_row = QHBoxLayout(title_bar); title_row.setContentsMargins(0, 0, 0, 0); title_row.setSpacing(0)
        brand_icon = QLabel(); brand_icon.setFixedWidth(104)
        brand_icon.setContentsMargins(14, 0, 0, 0)
        brand_icon.setPixmap(QIcon(resource_path(os.path.join("assets", "icons", "setup-icon.png"))).pixmap(28, 28))
        title_row.addWidget(brand_icon)
        title = QLabel("CxW Launcher Setup"); title.setObjectName("windowTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_row.addWidget(title, 1)
        minimize = QPushButton("−"); minimize.setObjectName("windowControl"); minimize.setFixedSize(52, 52)
        close = QPushButton("×"); close.setObjectName("windowControl"); close.setObjectName("windowClose"); close.setFixedSize(52, 52)
        minimize.clicked.connect(self.showMinimized); close.clicked.connect(self._ask_quit)
        title_row.addWidget(minimize); title_row.addWidget(close)
        self.pages = []
        self.welcome = ArtworkPage(); self.progress_page = ArtworkPage(); self.finish_page = ArtworkPage()
        self.pages = [self.welcome, self.progress_page, self.finish_page]
        self.page_host = QWidget(); host_layout = QVBoxLayout(self.page_host); host_layout.setContentsMargins(0,0,0,0)
        self.page_stack = QStackedWidget()
        for page in self.pages: self.page_stack.addWidget(page)
        host_layout.addWidget(self.page_stack)
        root_layout.addWidget(title_bar); root_layout.addWidget(self.page_host, 1)
        self.setCentralWidget(root)
        self._make_welcome(); self._make_progress(); self._make_finish()

    def _center_card(self, page, width, height):
        card = QFrame(page); card.setObjectName("installerCard"); card.setFixedSize(width, height)
        card.move((WINDOW_SIZE[0] - width)//2, WINDOW_SIZE[1] - 52 - height - 10)
        return card

    def _make_welcome(self):
        card = self._center_card(self.welcome, 760, 360)
        v = QVBoxLayout(card); v.setContentsMargins(20, 14, 20, 14); v.setSpacing(7)
        title = QLabel("WELCOME TO CXW LAUNCHER SETUP"); title.setObjectName("installerTitle")
        sub = QLabel("This wizard will install CxW Launcher on your computer.")
        sub.setObjectName("installerSub")
        v.addWidget(title); v.addWidget(sub)
        builds = QLabel(
            "<b>Builds for each platform</b><br>"
            "Windows x64 / ARM64: setup .exe or ZIP without the setup wizard<br>"
            "Linux amd64 / ARM64: Debian .deb or ZIP; macOS Intel / Apple Silicon: .pkg or ZIP with .app<br>"
            "Android: ABI-specific APKs or Universal APK<br>"
            "<a href='https://github.com/kurcaciyaha33-dot/CxW-Launcher/releases/latest'>"
            "View downloads, release notes, and SHA-256 checksums</a><br>"
            "ZIP builds run from their extracted folder. Launcher settings and game data stay in your OS user profile."
        )
        builds.setObjectName("installerSub")
        builds.setWordWrap(True)
        builds.setOpenExternalLinks(True)
        v.addWidget(builds)
        v.addWidget(self._separator())
        path_title = QLabel("INSTALLATION FOLDER"); path_title.setObjectName("installerSection")
        path_row = QHBoxLayout(); self.path_edit = QLineEdit(self.destination)
        browse = make_button("BROWSE", False); browse.setFixedWidth(110); browse.clicked.connect(self._browse)
        path_row.addWidget(self.path_edit, 1); path_row.addWidget(browse)
        v.addWidget(path_title); v.addLayout(path_row)
        v.addWidget(self._separator())
        shortcut_row = QHBoxLayout()
        shortcut_note = QLabel("A desktop shortcut and a Start Menu shortcut will be created automatically.")
        shortcut_note.setObjectName("installerSub")
        shortcut_row.addWidget(QLabel("✓")); shortcut_row.addWidget(shortcut_note, 1)
        footer = QHBoxLayout()
        self.install_btn = make_button("INSTALL", True)
        self.install_btn.clicked.connect(self._begin_install)
        cancel = make_button("CANCEL")
        cancel.clicked.connect(self._ask_quit)
        footer.addStretch(1); footer.addWidget(cancel); footer.addWidget(self.install_btn)
        v.addLayout(shortcut_row); v.addStretch(1); v.addLayout(footer)

    def _make_progress(self):
        card = self._center_card(self.progress_page, 700, 100)
        v = QVBoxLayout(card); v.setContentsMargins(22, 14, 22, 14); v.setSpacing(8)
        self.progress_message = QLabel("INSTALLING CXW LAUNCHER...")
        self.progress_message.setObjectName("progressMessage")
        self.progress_detail = QLabel("Preparing installation files..."); self.progress_detail.setObjectName("installerSub")
        self.progress_bar = QProgressBar(); self.progress_bar.setRange(0,100); self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        v.addWidget(self.progress_message); v.addWidget(self.progress_detail); v.addWidget(self.progress_bar)

    def _make_finish(self):
        card = self._center_card(self.finish_page, 760, 190)
        v = QVBoxLayout(card); v.setContentsMargins(22, 16, 22, 14); v.setSpacing(10)
        title = QLabel("INSTALLATION COMPLETE"); title.setObjectName("installerTitle")
        text = QLabel("CxW Launcher is ready. Start the launcher to sign in and play Minecraft.")
        text.setWordWrap(True); text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(title); v.addWidget(text, 1)
        self.start_check = QCheckBox("Launch CxW Launcher now"); self.start_check.setChecked(True)
        v.addWidget(self.start_check)
        row = QHBoxLayout(); row.addStretch(1)
        done = make_button("FINISH", True); done.clicked.connect(self._finish)
        row.addWidget(done); v.addLayout(row)

    @staticmethod
    def _separator():
        line = QFrame(); line.setFrameShape(QFrame.Shape.HLine); line.setStyleSheet("color:#777;background:#777;max-height:1px;")
        return line

    def _browse(self):
        chosen = QFileDialog.getExistingDirectory(self, "Choose installation folder", self.path_edit.text())
        if chosen:
            self.path_edit.setText(chosen)

    def _begin_install(self):
        target = self.path_edit.text().strip()
        if not target:
            QMessageBox.warning(self, "Install location", "Choose an installation folder first.")
            return
        self.destination = target
        self.install_btn.setEnabled(False)
        self.page_stack.setCurrentWidget(self.progress_page)
        self._worker = InstallWorker(target, True)
        self._worker.progress.connect(self._on_progress)
        self._worker.complete.connect(self._installed)
        self._worker.failed.connect(self._install_failed)
        self._worker.start()

    def _on_progress(self, value, text):
        self.progress_bar.setValue(value); self.progress_detail.setText(text)

    def _installed(self, executable):
        self.installed_exe = executable
        self.page_stack.setCurrentWidget(self.finish_page)

    def _install_failed(self, message):
        QMessageBox.critical(self, "Installation failed", message)
        self.install_btn.setEnabled(True)
        self.page_stack.setCurrentWidget(self.welcome)

    def _finish(self):
        if self.start_check.isChecked():
            subprocess.Popen([self.installed_exe], cwd=str(Path(self.installed_exe).parent),
                             creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
        self.close()

    def _ask_quit(self):
        dialog = QuitDialog(self)
        dialog.move(self.geometry().center() - dialog.rect().center())
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._confirmed_exit = True
            if self._worker and self._worker.isRunning():
                self._worker.requestInterruption()
                self._worker.wait(4000)
            self.close()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= 52:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self._drag_pos and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None

    def closeEvent(self, event):
        if self._confirmed_exit:
            event.accept()
            return
        if getattr(self, "installed_exe", None):
            event.accept()
            return
        if self.page_stack.currentWidget() is self.progress_page:
            event.ignore()
            return
        dialog = QuitDialog(self); dialog.move(self.geometry().center() - dialog.rect().center())
        if dialog.exec() == QDialog.DialogCode.Accepted:
            event.accept()
        else:
            event.ignore()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    app.setWindowIcon(QIcon(resource_path(os.path.join("assets", "icons", "setup-icon.png"))))
    window = InstallerWindow(); window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
