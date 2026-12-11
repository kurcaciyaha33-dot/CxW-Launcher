"""CxW Launcher (PyQt6 + minecraft-launcher-lib)."""
import html
import json
import os
import platform
import re
import shutil
import sys
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from PyQt6 import QtSvg  # noqa: F401  (agar plugin SVG ikut ter-bundle PyInstaller)
from PyQt6.QtCore import QEvent, QObject, QRunnable, QSize, Qt, QThread, QThreadPool, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices, QFont, QFontDatabase, QIcon, QImage, QIntValidator, QLinearGradient, QPainter, QPixmap
from PyQt6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog,
                             QFormLayout, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                             QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox,
                             QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy,
                             QSlider, QStackedWidget, QTabWidget, QTextBrowser, QToolButton,
                             QVBoxLayout, QWidget)

import config
import launcher_auth
import launcher_core
import modrinth_client
import sync_package
import update_service
import skin_viewer_3d
import ui_styles
from skin_viewer_3d import SkinPanel
from ui_styles import icon, instance_qicon


# =============================================================== async helpers
_ACTIVE = set()


class _Sig(QObject):
    done = pyqtSignal(object)
    error = pyqtSignal(str)

    def __init__(self, on_done, on_error):
        super().__init__()
        self._cb = (on_done, on_error)
        self.done.connect(self._on_done)
        self.error.connect(self._on_error)

    def _on_done(self, r):
        if self._cb[0]:
            self._cb[0](r)
        _ACTIVE.discard(self)

    def _on_error(self, m):
        if self._cb[1]:
            self._cb[1](m)
        _ACTIVE.discard(self)


class _Task(QRunnable):
    def __init__(self, sig, fn, args, kwargs):
        super().__init__()
        self.sig, self.fn, self.args, self.kwargs = sig, fn, args, kwargs

    def run(self):
        try:
            result = self.fn(*self.args, **self.kwargs)
        except Exception as e:  # noqa: BLE001
            self.sig.error.emit(str(e) or e.__class__.__name__)
            return
        self.sig.done.emit(result)


def run_async(fn, on_done=None, on_error=None, *args, **kwargs):
    """Jalankan fn di thread pool; callback dipanggil di thread UI."""
    sig = _Sig(on_done, on_error)
    _ACTIVE.add(sig)
    task = _Task(sig, fn, args, kwargs)
    QThreadPool.globalInstance().start(task)


def load_pixmap_async(url: str, callback):
    def done(data):
        pm = QPixmap()
        if pm.loadFromData(data):
            callback(pm)
    run_async(launcher_core.fetch_bytes, done, None, url)


def cover_pixmap(pm: QPixmap, w: int, h: int) -> QPixmap:
    scaled = pm.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                       Qt.TransformationMode.SmoothTransformation)
    return scaled.copy((scaled.width() - w) // 2, (scaled.height() - h) // 2, w, h)


# =============================================================== konten Mojang
def fmt_date(s: str) -> str:
    try:
        return datetime.fromisoformat(str(s)[:10]).strftime("%B %d, %Y").replace(" 0", " ")
    except ValueError:
        return str(s or "")


def entries_of(raw) -> list:
    if isinstance(raw, dict):
        return raw.get("entries") or []
    return raw if isinstance(raw, list) else []


def _text_of(e: dict) -> str:
    nt = e.get("newsType")
    return (str(e.get("category", "")) + " " + (" ".join(map(str, nt)) if isinstance(nt, list) else str(nt or ""))
            + " " + str(e.get("title", ""))).lower()


def entry_edition(e: dict) -> str:
    t = _text_of(e)
    if any(k in t for k in ("dungeons", "legends", "education")):
        return "other"
    if "java" in t:
        return "java"
    if "bedrock" in t or "windows" in t:
        return "bedrock"
    return "general"


def filter_news(entries: list, edition: str) -> list:
    out = []
    for e in entries:
        ed = entry_edition(e)
        if ed == "other":
            continue
        if edition == "home" or ed in (edition, "general"):
            out.append(e)
    return out


def entry_image(e: dict):
    for key in ("playPageImage", "newsPageImage", "image"):
        img = e.get(key)
        if isinstance(img, dict) and img.get("url"):
            return launcher_core.mojang_url(img["url"])
    return None


# =============================================================== context aplikasi
class LaunchWorker(QThread):
    status = pyqtSignal(str)
    progress = pyqtSignal(int, int)
    log = pyqtSignal(str)
    error = pyqtSignal(str)
    cancelled = pyqtSignal()
    started_game = pyqtSignal()
    finished_game = pyqtSignal(int)

    def __init__(self, ctx, inst, account):
        super().__init__()
        self.ctx, self.inst, self.account = ctx, inst, account
        self.proc = None
        self._max = 1
        self.cancel_event = threading.Event()

    def request_cancel(self):
        self.cancel_event.set()
        self.stop()

    def _cleanup_new_versions(self, mc_dir, before_ids):
        """Hapus folder versi yang dibuat percobaan ini (file setengah jadi)."""
        try:
            new_ids = launcher_core.installed_ids(mc_dir) - before_ids
        except Exception:  # noqa: BLE001 - pembersihan best-effort
            return
        for vid in new_ids:
            shutil.rmtree(Path(mc_dir) / "versions" / vid, ignore_errors=True)
            if new_ids:
                self.log.emit(f"[install] membersihkan versi setengah jadi: {vid}")

    def _set_max(self, m):
        self._max = max(int(m), 1)

    def _java_progress(self, done, total, text):
        self.status.emit(text)
        if total:
            self.progress.emit(done, total)

    def run(self):
        s = self.ctx.settings
        try:
            self.status.emit("Memeriksa sesi akun...")
            acc = self.ctx.accounts.ensure_valid(self.account, config.AZURE_CLIENT_ID)
            mc_dir = s.minecraft_dir
            cb = {"setStatus": self.status.emit, "setMax": self._set_max,
                  "setProgress": lambda v: self.progress.emit(int(v), self._max)}

            def java_for(major):
                custom = (self.inst.get("java_path") or "").strip()
                if custom:
                    self.log.emit(f"Java kustom dari installation (MORE OPTIONS): {custom}")
                    return custom
                return launcher_core.resolve_java(major, s.get("auto_download_java"),
                                                  self._java_progress, self.cancel_event)

            before_ids = launcher_core.installed_ids(mc_dir)
            try:
                vid = launcher_core.prepare_instance(self.inst, mc_dir, java_for, cb, self.log.emit,
                                                     self.cancel_event)
            except BaseException:
                self._cleanup_new_versions(mc_dir, before_ids)
                raise
            if self.cancel_event.is_set():
                self._cleanup_new_versions(mc_dir, before_ids)
                self.cancelled.emit()
                return
            required_java = launcher_core.required_java_major(vid, mc_dir, self.inst["version"])
            java = java_for(required_java)
            extra = []
            if acc["type"] == "elyby":
                self.status.emit("Menyiapkan authlib-injector...")
                extra = launcher_auth.elyby_jvm_args()
            cmd = launcher_core.build_command(self.inst, acc, mc_dir, vid, java, extra)
            launcher_core.ensure_windowed_game(self.ctx.game_dir(self.inst))
            self.log.emit(f"Versi: {vid}")
            self.log.emit(f"Runtime yang diwajibkan metadata: Java {required_java}")
            self.log.emit(f"Java: {java}")
            self.log.emit(f"Folder game: {self.ctx.game_dir(self.inst)}")
            self.status.emit("Menjalankan Minecraft...")
            self.progress.emit(0, 0)
            self.proc = launcher_core.start_process(cmd, self.ctx.game_dir(self.inst))
            if self.proc.poll() is not None:
                output = self.proc.stdout.read() if self.proc.stdout else ""
                if output.strip():
                    for line in output.splitlines():
                        self.log.emit(re.sub(r"(?i)(Session ID is token:)[^\s]+", r"\1[REDACTED]", line))
                raise RuntimeError(
                    f"Proses Java berhenti saat startup (kode {self.proc.returncode}). "
                    "Periksa log peluncuran untuk pesan error Minecraft."
                )
            self.started_game.emit()
            for line in self.proc.stdout:
                self.log.emit(re.sub(r"(?i)(Session ID is token:)[^\s]+", r"\1[REDACTED]", line.rstrip()))
            code = self.proc.wait()
            launcher_core.scrub_session_tokens(self.ctx.game_dir(self.inst))
            self.finished_game.emit(code)
        except launcher_core.JavaDownloadCancelled:
            self.cancelled.emit()
        except Exception as e:  # noqa: BLE001
            if self.cancel_event.is_set():
                self.cancelled.emit()
            else:
                self.error.emit(str(e) or e.__class__.__name__)

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


class Ctx(QObject):
    account_changed = pyqtSignal()
    instances_changed = pyqtSignal()
    selected_changed = pyqtSignal()
    content_loaded = pyqtSignal()
    log = pyqtSignal(str)
    busy_changed = pyqtSignal(bool)
    launch_status = pyqtSignal(str)
    launch_progress = pyqtSignal(int, int)
    task_activity = pyqtSignal(str, str, str, int, int, bool)
    game_started = pyqtSignal()
    game_finished = pyqtSignal(int)
    install_failed = pyqtSignal(str)
    install_cancelled = pyqtSignal()
    login_requested = pyqtSignal()
    error_occurred = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.settings = config.Settings()
        self.accounts = launcher_auth.AccountManager()
        self.instances = config.load_instances()
        self.content = {"news": [], "games": []}
        self.worker = None
        self.launch_target = None

    # ---- instance
    @property
    def busy(self):
        return self.worker is not None and self.worker.isRunning()

    def game_dir(self, inst):
        return inst.get("game_dir") or str(config.INSTANCES_DIR / inst["id"])

    def selected(self):
        sid = self.settings.get("last_instance")
        for i in self.instances:
            if i["id"] == sid:
                return i
        return self.instances[0] if self.instances else None

    def select(self, iid):
        self.settings.set("last_instance", iid)
        self.settings.save()
        self.selected_changed.emit()

    def save_instances(self):
        config.save_instances(self.instances)
        self.instances_changed.emit()

    def add_instance(self, inst):
        self.instances.append(inst)
        self.settings.set("last_instance", inst["id"])
        self.save_instances()
        self.selected_changed.emit()

    def delete_instance(self, iid):
        self.instances = [i for i in self.instances if i["id"] != iid]
        self.save_instances()
        self.selected_changed.emit()

    def report_activity(self, task_id, title, detail, done=-1, total=-1):
        self.task_activity.emit(str(task_id), str(title), str(detail), int(done), int(total), True)

    def finish_activity(self, task_id, detail=""):
        self.task_activity.emit(str(task_id), "", str(detail), -1, -1, False)

    # ---- konten
    def load_content(self):
        def fetch():
            out = {}
            for key, name in (("news", "news.json"), ("games", "games.json")):
                try:
                    out[key] = launcher_core.fetch_mojang_content(name)
                except Exception as e:  # noqa: BLE001
                    out[key] = {}
                    self.log.emit(f"[konten] gagal memuat {name}: {e}")
            return out

        def done(res):
            self.content = res
            self.content_loaded.emit()
        run_async(fetch, done)

    # ---- peluncuran
    def launch(self, inst):
        if self.busy:
            self.error_occurred.emit("Masih ada proses instalasi/peluncuran yang berjalan.")
            return
        acc = self.accounts.active
        if not acc:
            self.login_requested.emit()
            return
        self.launch_target = inst
        w = LaunchWorker(self, inst, acc)
        w.status.connect(self.launch_status)
        w.progress.connect(self.launch_progress)
        w.status.connect(lambda text: self.report_activity("java-launch", "Minecraft Java", text))
        w.progress.connect(lambda done, total: self.report_activity(
            "java-launch", "Minecraft Java", "Mengunduh dan menyiapkan file versi game...", done, total))
        w.log.connect(self.log)
        w.cancelled.connect(lambda: (self.finish_activity("java-launch", "Instalasi dibatalkan."),
                                     self.log.emit("[install] dibatalkan pengguna; file setengah jadi dibersihkan."),
                                     self.install_cancelled.emit()))
        w.error.connect(lambda message: (self.finish_activity("java-launch", f"Gagal: {message}"),
                                         self.install_failed.emit(message), self._on_error(message)))
        w.started_game.connect(lambda: (self.finish_activity("java-launch", "Minecraft sedang berjalan."), self._on_started(inst)))
        w.finished_game.connect(lambda code: (self.finish_activity("java-launch", f"Minecraft berhenti (kode {code})."), self._on_finished(code)))
        w.finished.connect(lambda: self.busy_changed.emit(False))
        self.worker = w
        self.busy_changed.emit(True)
        self.log.emit(f"=== Meluncurkan '{inst['name']}' ({inst['version']} / {inst['loader']}) ===")
        w.start()

    def _on_started(self, inst):
        inst["last_played"] = datetime.now().isoformat(timespec="seconds")
        self.save_instances()
        self.game_started.emit()

    def _on_finished(self, code):
        self.log.emit(f"=== Minecraft berhenti (kode {code}) ===")
        self.game_finished.emit(code)

    def _on_error(self, msg):
        self.log.emit(f"[ERROR] {msg}")
        self.error_occurred.emit(msg)

    def stop_game(self):
        if self.worker:
            self.worker.stop()

    def cancel_install(self):
        if self.worker:
            self.worker.request_cancel()


# =============================================================== widget bersama
HOME_BANNER_SLIDES = [
    ("Minecraft: Java Edition", "wallp/java.png",
     "Create an installation, choose a version, and jump back into your worlds."),
    ("Minecraft: Rust Edition", "wallp/rust.png",
     "Minecraft 26.3 rewritten in Rust — download the native build and play."),
    ("Minecraft for Windows", "wallp/bedrock.png",
     "Launched through the official app when it is installed."),
    ("Minecraft Dungeons II", "wallp/dungeons2.png",
     "Install and update through its official store client."),
    ("Minecraft Dungeons", "wallp/dungeons.png",
     "Install and update through its official store client."),
    ("Minecraft Legends", "wallp/legends.png",
     "Install and update through its official store client."),
]
EDITION_BANNERS = {"java": "wallp/java.png", "bedrock": "wallp/bedrock.png",
                    "rust": "wallp/rust.png", "dungeons2": "wallp/dungeons2.png",
                   "dungeons": "wallp/dungeons.png", "legends": "wallp/legends.png"}


class HeroBanner(QWidget):
    def __init__(self, title="MINECRAFT", height=340, slides=None):
        super().__init__()
        self.pix, self.title = None, title
        self.slides = [(slide[0], QPixmap(config.resource_path(slide[1])),
                        slide[2] if len(slide) > 2 else "") for slide in (slides or [])]
        self.slide_index = 0
        self._rail_buttons = []
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        if self.slides:
            # Home carousel, modelled on the official launcher: an info card at
            # the bottom-left of the banner and a thumbnail rail on the right.
            controls = QGridLayout(self); controls.setContentsMargins(18, 14, 18, 14)
            self.caption = QLabel(title); self.caption.setObjectName("bannerTitle")
            self.caption.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom)
            self.caption.setWordWrap(True); self.caption.setMaximumWidth(430)
            self.caption.setStyleSheet("QLabel#bannerTitle{background:rgba(10,10,10,205);"
                                       "border:1px solid #000000;padding:12px 16px;}")
            self.previous = QToolButton(); self.previous.setIcon(icon("arrow-left")); self.previous.setToolTip("Banner sebelumnya")
            self.next = QToolButton(); self.next.setIcon(icon("arrow-right")); self.next.setToolTip("Banner berikutnya")
            for button in (self.previous, self.next):
                button.setFixedSize(44, 44); button.setCursor(Qt.CursorShape.PointingHandCursor)
                button.setStyleSheet("QToolButton{background:rgba(18,18,18,210);border:1px solid rgba(255,255,255,150);border-radius:4px;padding:10px;}"
                                     "QToolButton:hover{background:#3C8527;}")
            self.previous.clicked.connect(lambda: self._step(-1))
            self.next.clicked.connect(lambda: self._step(1))
            rail = QWidget(); rail.setStyleSheet("background:transparent")
            rail_lay = QVBoxLayout(rail); rail_lay.setContentsMargins(0, 0, 0, 0); rail_lay.setSpacing(8)
            for i, (label, pix, _desc) in enumerate(self.slides):
                thumb_button = QToolButton(); thumb_button.setFixedSize(76, 46)
                thumb_button.setCursor(Qt.CursorShape.PointingHandCursor)
                thumb_button.setToolTip(label)
                thumb_button.setIcon(QIcon(self._thumb(pix))); thumb_button.setIconSize(QSize(76, 46))
                thumb_button.clicked.connect(lambda _=False, n=i: self._goto_slide(n))
                rail_lay.addWidget(thumb_button); self._rail_buttons.append(thumb_button)
            rail_lay.addStretch(1)
            controls.addWidget(rail, 0, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
            arrows = QWidget(); arrows.setStyleSheet("background:transparent")
            arrows_lay = QHBoxLayout(arrows); arrows_lay.setContentsMargins(0, 0, 0, 0); arrows_lay.setSpacing(8)
            arrows_lay.addWidget(self.previous); arrows_lay.addWidget(self.next)
            controls.addWidget(arrows, 0, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
            controls.addWidget(self.caption, 0, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom)
            self._show_slide()

    @staticmethod
    def _thumb(pix, width=76, height=46):
        if pix.isNull():
            return pix
        scaled = pix.scaled(width, height, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                            Qt.TransformationMode.SmoothTransformation)
        return scaled.copy((scaled.width() - width) // 2, (scaled.height() - height) // 2, width, height)

    def _goto_slide(self, index):
        if self.slides:
            self.slide_index = index
            self._show_slide()

    def _show_slide(self):
        if self.slides:
            self.title, self.pix, desc = self.slides[self.slide_index]
            text = f"<b>{html.escape(self.title)}</b>"
            if desc:
                text += f"<br><span style='font-size:12px;color:#CFCFCF'>{html.escape(desc)}</span>"
            self.caption.setText(text)
            for i, button in enumerate(self._rail_buttons):
                active = i == self.slide_index
                button.setStyleSheet(
                    "QToolButton{background:#3C8527;border:2px solid #FFFFFF;padding:0;}" if active
                    else "QToolButton{background:rgba(18,18,18,170);border:2px solid rgba(0,0,0,170);padding:0;}"
                         "QToolButton:hover{border-color:#3C8527;}")
            self.update()

    def _step(self, direction):
        if self.slides:
            self.slide_index = (self.slide_index + direction) % len(self.slides)
            self._show_slide()

    def set_pixmap(self, pm):
        self.pix = pm
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        r = self.rect()
        g = QLinearGradient(0, 0, r.width(), r.height())
        g.setColorAt(0, QColor("#16331f")); g.setColorAt(0.55, QColor("#2f6b3a")); g.setColorAt(1, QColor("#6b4423"))
        p.fillRect(r, g)
        if self.pix:
            p.drawPixmap(0, 0, cover_pixmap(self.pix, r.width(), r.height()))
            shade = QLinearGradient(0, r.height() * 0.48, 0, r.height())
            shade.setColorAt(0, QColor(0, 0, 0, 0)); shade.setColorAt(1, QColor(0, 0, 0, 190))
            p.fillRect(r, shade)
        else:
            f = QFont(self.font()); f.setPixelSize(56); f.setBold(True); f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 6)
            p.setFont(f); p.setPen(QColor(255, 255, 255, 230))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.title)


class NewsFeed(QWidget):
    def __init__(self):
        super().__init__()
        self.lay = QGridLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setHorizontalSpacing(14)
        self.lay.setVerticalSpacing(14)
        self._entries = []
        self._limit = 12

    def set_entries(self, entries, limit=12):
        self._entries, self._limit = list(entries or []), limit
        while self.lay.count():
            w = self.lay.takeAt(0).widget()
            if w:
                w.deleteLater()
        if not self._entries:
            lbl = QLabel("Berita belum dimuat (periksa koneksi internet).")
            lbl.setObjectName("subtle")
            self.lay.addWidget(lbl, 0, 0)
            return
        width = self.width() if self.width() >= 600 else 1200
        columns = max(2, min(4, width // 340))
        for i, e in enumerate(self._entries[:limit]):
            self.lay.addWidget(self._card(e), i // columns, i % columns)

    def _card(self, e):
        card = QFrame(); card.setObjectName("card")
        v = QVBoxLayout(card); v.setContentsMargins(10, 10, 10, 12); v.setSpacing(8)
        image_width = 240
        image_height = int(image_width * 9 / 16)
        img = QLabel(); img.setFixedSize(image_width, image_height); img.setAlignment(Qt.AlignmentFlag.AlignCenter)
        img.setStyleSheet("background:#111111;border:1px solid #3B3B3B;border-radius:0;")
        url = entry_image(e)
        if url:
            load_pixmap_async(url, lambda pm, l=img, w=image_width, h=image_height: l.setPixmap(cover_pixmap(pm, w, h)))
        v.addWidget(img)
        title = QLabel(str(e.get("title", ""))); title.setObjectName("newsTitle"); title.setWordWrap(True)
        title.setMaximumHeight(52)
        meta = QHBoxLayout()
        if e.get("category"):
            pill = QLabel(str(e["category"])); pill.setObjectName("pill"); meta.addWidget(pill)
        d = QLabel(fmt_date(e.get("date", ""))); d.setObjectName("subtle"); meta.addWidget(d); meta.addStretch(1)
        text = QLabel(html.unescape(re.sub(r"<[^>]+>", "", str(e.get("text", ""))))); text.setWordWrap(True)
        text.setMaximumHeight(56)
        v.addWidget(title); v.addLayout(meta); v.addWidget(text); v.addStretch(1)
        link = e.get("readMoreLink")
        if link:
            btn = QPushButton("Read more  \u2192"); btn.setObjectName("ghost")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, u=link: QDesktopServices.openUrl(QUrl(u)))
            v.addWidget(btn, 0, Qt.AlignmentFlag.AlignLeft)
        return card


def scroll_wrap(widget) -> QScrollArea:
    sa = QScrollArea(); sa.setWidgetResizable(True); sa.setWidget(widget)
    sa.setFrameShape(QFrame.Shape.NoFrame)
    return sa


def launcher_hero_height():
    app = QApplication.instance()
    screen = app.primaryScreen() if app else None
    if not screen:
        return 520
    geometry = screen.availableGeometry()
    height = int(geometry.height() * 0.60)
    width = int((geometry.width() - 250) / 2.2)
    return max(420, min(640, height, width))


class EditionPage(QWidget):
    """CxW Launcher heading, edition tabs, and content stack."""

    def __init__(self, title=config.APP_NAME.upper(), accent=ui_styles.GREEN_LIGHT):
        super().__init__()
        self.accent = accent
        self.setObjectName("content")
        self.tabs, self.buttons = {}, {}
        self.group = QButtonGroup(self); self.group.setExclusive(True)
        self.stack = QStackedWidget()
        root = QVBoxLayout(self); root.setContentsMargins(0, 0, 0, 0); root.setSpacing(0)
        head = QWidget(); hv = QVBoxLayout(head); hv.setContentsMargins(20, 15, 20, 0); hv.setSpacing(5)
        brand = QLabel(title); brand.setObjectName("brand")
        brand.setStyleSheet(f"color:{accent};")
        self.tabbar = QHBoxLayout(); self.tabbar.setSpacing(6)
        head.setStyleSheet(f"QPushButton#tab:checked{{border-bottom:3px solid {accent};}}")
        hv.addWidget(brand); hv.addLayout(self.tabbar)
        self.tabbar.addStretch(1)
        root.addWidget(head); root.addWidget(self.stack, 1)

    def add_tab(self, name, widget):
        btn = QPushButton(name); btn.setObjectName("tab"); btn.setCheckable(True)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.group.addButton(btn)
        self.tabbar.insertWidget(self.tabbar.count() - 1, btn)
        idx = self.stack.addWidget(widget)
        btn.clicked.connect(lambda _=False, i=idx: self.stack.setCurrentIndex(i))
        self.tabs[name], self.buttons[name] = idx, btn
        if len(self.tabs) == 1:
            btn.setChecked(True)

    def show_tab(self, name):
        self.buttons[name].setChecked(True)
        self.stack.setCurrentIndex(self.tabs[name])

    def set_tab_enabled(self, name, enabled, tip=""):
        self.buttons[name].setEnabled(enabled)
        self.buttons[name].setToolTip(tip)
        if not enabled and self.stack.currentIndex() == self.tabs[name]:
            self.show_tab(next(iter(self.tabs)))


class InfoTab(QWidget):
    def __init__(self, title, text, actions=()):
        super().__init__()
        v = QVBoxLayout(self); v.setContentsMargins(24, 24, 24, 24)
        card = QFrame(); card.setObjectName("card")
        cv = QVBoxLayout(card); cv.setContentsMargins(24, 22, 24, 22); cv.setSpacing(12)
        t = QLabel(title); t.setObjectName("h2")
        body = QLabel(text); body.setWordWrap(True); body.setObjectName("subtle")
        cv.addWidget(t); cv.addWidget(body)
        row = QHBoxLayout()
        for label, fn in actions:
            b = QPushButton(label); b.clicked.connect(fn); row.addWidget(b)
        row.addStretch(1); cv.addLayout(row)
        v.addWidget(card); v.addStretch(1)


def open_folder(path):
    Path(path).mkdir(parents=True, exist_ok=True)
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


# =============================================================== About helpers
LICENSE_FILES = ["LICENSE", "COPYING.LESSER", "NOTICE.md", "THIRD_PARTY_LICENSES.md"]


def app_build_date() -> str:
    """Build date: executable mtime when frozen (PyInstaller), main.py mtime from source."""
    stamp_path = Path(sys.executable) if getattr(sys, "frozen", False) else Path(__file__)
    try:
        return datetime.fromtimestamp(stamp_path.stat().st_mtime).strftime("%B %d, %Y").replace(" 0", " ")
    except OSError:
        return "-"


def os_arch_label() -> str:
    system = {"win32": "Windows", "darwin": "macOS", "linux": "Linux"}.get(sys.platform, sys.platform)
    return f"{system} · {platform.machine() or 'unknown'}"


def load_license_text(name: str) -> str:
    """License text from the PyInstaller bundle (sys._MEIPASS) or the repo root when run from source."""
    for candidate in (config.resource_path(name), str(Path(__file__).parent / name)):
        try:
            with open(candidate, encoding="utf-8", errors="replace") as stream:
                return stream.read()
        except OSError:
            continue
    return f"({name} tidak ditemukan dalam paket ini.)"


def monospace_font(size=12) -> QFont:
    families = {name.lower(): name for name in QFontDatabase.families()}
    for wanted in ("consolas", "menlo", "dejavu sans mono", "liberation mono", "courier new", "monospace"):
        if wanted in families:
            return QFont(families[wanted], size)
    return QFont("Monospace", size)


def about_link_button(icon_name, text, url):
    """Uniform social/contact row button for the About page (24px brand icon, opens browser/app)."""
    btn = QPushButton(text)
    btn.setObjectName("socialBtn")
    btn.setIcon(ui_styles.social_icon(icon_name))
    btn.setIconSize(QSize(24, 24))
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setToolTip(url)
    btn.setMinimumHeight(42)
    btn.clicked.connect(lambda _=False, u=url: QDesktopServices.openUrl(QUrl(u)))
    return btn


# =============================================================== dialog
class InstallProgressDialog(QDialog):
    """Layar instalasi: tahap per langkah + progress total, kecepatan/sisa,
    Batal yang benar-benar menghentikan (termasuk unduhan Java), dan pada
    error: pesan jelas + Coba Lagi + Lihat Log.

    Audit layar lama: progress hanya di status bar 168px tanpa tahap, tanpa
    kecepatan/sisa ukuran, tanpa tombol batal selama instalasi, dan error
    hanya QMessageBox generik tanpa jalan keluar.
    """

    STAGES = (("Versi", ("versi", "version", ".json")),
              ("Library", ("librar",)),
              ("Assets", ("asset",)),
              ("Loader", ("fabric", "forge", "quilt", "neoforge", "optifine", "loader")),
              ("Java", ("java", "jre", "jdk", "temurin", "adoptium")))

    def __init__(self, ctx, on_open_log, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._on_open_log = on_open_log
        self._state = "running"
        self._last_done, self._last_total, self._last_at, self._speed = 0, 0, 0.0, None
        self.setWindowTitle("Menginstal — CxW Launcher")
        self.setModal(True)
        self.setMinimumWidth(540)
        v = QVBoxLayout(self); v.setContentsMargins(24, 20, 24, 20); v.setSpacing(12)
        self.stage_title = QLabel("Menginstal Minecraft…"); self.stage_title.setObjectName("h2")
        v.addWidget(self.stage_title)
        stages_row = QHBoxLayout(); stages_row.setSpacing(6)
        self._stage_labels = {}
        for name, _keys in self.STAGES:
            lbl = QLabel(name); lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet("QLabel{background:#232323;border:1px solid #3B3B3B;border-radius:4px;padding:4px 10px;color:#A0A0A0;}")
            self._stage_labels[name] = lbl
            stages_row.addWidget(lbl)
        stages_row.addStretch(1)
        v.addLayout(stages_row)
        self.status_label = QLabel("Memeriksa sesi akun…"); self.status_label.setWordWrap(True)
        self.status_label.setObjectName("subtle"); v.addWidget(self.status_label)
        self.stats_label = QLabel(""); self.stats_label.setObjectName("subtle"); v.addWidget(self.stats_label)
        self.bar = QProgressBar(); self.bar.setFixedHeight(18); v.addWidget(self.bar)
        row = QHBoxLayout()
        self.cancel_btn = QPushButton("Batal"); self.cancel_btn.clicked.connect(self._cancel)
        self.retry_btn = QPushButton("Coba Lagi"); self.retry_btn.setObjectName("primary"); self.retry_btn.hide()
        self.retry_btn.clicked.connect(self._retry)
        self.log_btn = QPushButton("Lihat Log"); self.log_btn.hide(); self.log_btn.clicked.connect(self._open_log)
        self.close_btn = QPushButton("Tutup"); self.close_btn.hide(); self.close_btn.clicked.connect(self.reject)
        row.addWidget(self.cancel_btn); row.addWidget(self.retry_btn); row.addWidget(self.log_btn)
        row.addStretch(1); row.addWidget(self.close_btn)
        v.addLayout(row)
        ctx.launch_status.connect(self._on_status)
        ctx.launch_progress.connect(self._on_progress)
        ctx.install_failed.connect(self._on_failed)
        ctx.install_cancelled.connect(self._on_cancelled)
        ctx.game_started.connect(self._on_game_started)

    def reset(self):
        self._state = "running"
        self._last_done, self._last_total, self._last_at, self._speed = 0, 0, 0.0, None
        self.stage_title.setText("Menginstal Minecraft…")
        self.status_label.setText("Memeriksa sesi akun…")
        self.stats_label.setText("")
        self.bar.setRange(0, 0); self.bar.setValue(0)
        self.cancel_btn.show(); self.cancel_btn.setEnabled(True)
        self.retry_btn.hide(); self.log_btn.hide(); self.close_btn.hide()
        self._set_stage("Versi")

    def _set_stage(self, name):
        for stage, lbl in self._stage_labels.items():
            active = stage == name
            lbl.setStyleSheet(
                "QLabel{background:#3C8527;border:1px solid #1D4D13;border-radius:4px;padding:4px 10px;color:#FFFFFF;font-weight:700;}"
                if active else
                "QLabel{background:#232323;border:1px solid #3B3B3B;border-radius:4px;padding:4px 10px;color:#A0A0A0;}")

    @staticmethod
    def _fmt_bytes(value):
        return f"{value / (1024 * 1024):.1f} MB" if value >= 1024 * 1024 else f"{value / 1024:.0f} KB"

    def _on_status(self, text):
        if self._state != "running":
            return
        self.status_label.setText(text)
        low = text.lower()
        stage = "Versi"
        for name, keys in self.STAGES:
            if any(k in low for k in keys):
                stage = name
                break
        self._set_stage(stage)
        self.stage_title.setText(f"Menginstal — {stage}")

    def _on_progress(self, done, total):
        if self._state != "running":
            return
        now = time.monotonic()
        if total > 0:
            self.bar.setRange(0, total); self.bar.setValue(done)
        else:
            self.bar.setRange(0, 0)
        if total > 10000:  # byte mode (unduhan Java/file besar)
            if done > self._last_done and self._last_at:
                dt = now - self._last_at
                if dt > 0:
                    inst = (done - self._last_done) / dt
                    self._speed = inst if self._speed is None else 0.7 * self._speed + 0.3 * inst
            self._last_done, self._last_total, self._last_at = done, total, now
            stats = f"{self._fmt_bytes(done)} / {self._fmt_bytes(total)}"
            if self._speed:
                eta = int((total - done) / self._speed) if total > done else 0
                stats += f" · {self._fmt_bytes(self._speed)}/dtk · sisa ~{eta} dtk"
            self.stats_label.setText(stats)
        elif total > 0:
            self.stats_label.setText(f"{done} / {total} item")

    def _show_end_buttons(self, retry):
        self.cancel_btn.hide(); self.close_btn.show(); self.log_btn.show()
        if retry:
            self.retry_btn.show()
        self.bar.setRange(0, 100); self.bar.setValue(100 if self._state == "started" else 0)

    def _on_failed(self, message):
        self._state = "error"
        self.stage_title.setText("Instalasi gagal")
        self.status_label.setText(message)
        self.stats_label.setText("Periksa koneksi internet, lalu coba lagi. Detail lengkap ada di log.")
        self._show_end_buttons(retry=True)

    def _on_cancelled(self):
        if self._state in ("error", "started"):
            return
        self._state = "cancelled"
        self.stage_title.setText("Instalasi dibatalkan")
        self.status_label.setText("Proses dihentikan. Folder versi setengah jadi sudah dibersihkan; "
                                  "unduhan Java yang terputus bisa dilanjutkan (resume) nanti.")
        self._show_end_buttons(retry=True)

    def _on_game_started(self):
        self._state = "started"
        self.stage_title.setText("Minecraft berjalan…")
        self.status_label.setText("Selamat bermain!")
        self.hide()

    def on_worker_finished(self):
        if self._state == "running":
            self.hide()

    def _cancel(self):
        self.cancel_btn.setEnabled(False)
        self.status_label.setText("Membatalkan… (tahap unduhan yang sedang berjalan diselesaikan lebih dulu)")
        self.ctx.cancel_install()

    def _retry(self):
        target = self.ctx.launch_target
        if target is not None:
            self.reset()
            self.ctx.launch(target)

    def _open_log(self):
        self.hide()
        self._on_open_log()


class LoginDialog(QDialog):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx, self.account = ctx, None
        self.setWindowTitle("Tambah akun")
        self.setMinimumWidth(460)
        v = QVBoxLayout(self)
        self.tabs = QTabWidget(); v.addWidget(self.tabs)
        # Microsoft
        ms = QWidget(); mv = QVBoxLayout(ms)
        info_text = ("Login ke akun Microsoft melalui browser dengan aplikasi CxW Launcher."
                     if config.AZURE_CLIENT_ID else
                     "Login Microsoft belum diatur pada build ini. Akun Ely.by dan Offline tetap bisa dipakai.")
        info = QLabel(info_text)
        info.setWordWrap(True); info.setObjectName("subtle")
        self.ms_btn = QPushButton("Login dengan Microsoft"); self.ms_btn.setObjectName("primary")
        self.ms_btn.setEnabled(bool(config.AZURE_CLIENT_ID))
        self.ms_btn.clicked.connect(self._ms)
        mv.addWidget(info); mv.addWidget(self.ms_btn); mv.addStretch(1)
        self.tabs.addTab(ms, "Microsoft")
        # Ely.by
        ely = QWidget(); ev = QVBoxLayout(ely)
        self.ely_user = QLineEdit(); self.ely_user.setPlaceholderText("Username atau email Ely.by")
        self.ely_pass = QLineEdit(); self.ely_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self.ely_pass.setPlaceholderText("Password (2FA: password:token)")
        self.ely_btn = QPushButton("Login Ely.by"); self.ely_btn.setObjectName("primary")
        self.ely_btn.clicked.connect(self._ely)
        for w in (self.ely_user, self.ely_pass, self.ely_btn):
            ev.addWidget(w)
        ev.addStretch(1)
        self.tabs.addTab(ely, "Ely.by")
        # Offline
        off = QWidget(); ov = QVBoxLayout(off)
        self.off_user = QLineEdit(); self.off_user.setPlaceholderText("Username (3-16 karakter)")
        self.off_btn = QPushButton("Buat akun offline"); self.off_btn.setObjectName("primary")
        self.off_btn.clicked.connect(self._offline)
        ov.addWidget(self.off_user); ov.addWidget(self.off_btn); ov.addStretch(1)
        self.tabs.addTab(off, "Offline")
        self.status = QLabel(""); self.status.setWordWrap(True); self.status.setObjectName("subtle")
        v.addWidget(self.status)

    def _finish(self, account):
        self.account = account
        self.accept()

    def _fail(self, msg, *buttons):
        self.status.setText(msg)
        for b in buttons:
            b.setEnabled(True)

    def _ms(self):
        self.ms_btn.setEnabled(False)
        self.status.setText("Menunggu login di browser...")
        run_async(launcher_auth.microsoft_login, self._finish, lambda m: self._fail(m, self.ms_btn),
                  config.AZURE_CLIENT_ID)

    def _ely(self):
        self.ely_btn.setEnabled(False)
        self.status.setText("Menghubungi authserver.ely.by...")
        run_async(launcher_auth.elyby_login, self._finish, lambda m: self._fail(m, self.ely_btn),
                  self.ely_user.text().strip(), self.ely_pass.text())

    def _offline(self):
        try:
            self._finish(launcher_auth.offline_login(self.off_user.text()))
        except launcher_auth.AuthError as e:
            self.status.setText(str(e))


class IconPicker(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Choose installation icon")
        self.setMinimumSize(590, 520)
        self.choice = None
        v = QVBoxLayout(self)
        heading = QLabel("INSTALLATION ICONS  ·  32 × 32")
        heading.setObjectName("h2")
        v.addWidget(heading)
        v.addWidget(QLabel("Pick a block from the sprite sheet, or add your own image."))
        grid = QGridLayout(); grid.setSpacing(8); grid.setContentsMargins(0, 0, 0, 0)
        add = QToolButton(); add.setText("+"); add.setFixedSize(54, 54)
        add.setToolTip("Add a custom icon (saved as 32 × 32 PNG)")
        add.setStyleSheet("QToolButton{background:#3C8527;border:2px solid #1D4D13;font-size:30px;font-weight:700;}"
                          "QToolButton:hover{background:#52A535;}")
        add.clicked.connect(self._custom)
        grid.addWidget(add, 0, 0)
        for i, name in enumerate(ui_styles.list_instance_icons()):
            label = os.path.basename(name).replace("_", " ").replace(".png", "").title()
            b = QToolButton(); b.setIcon(instance_qicon(name)); b.setIconSize(QSize(32, 32))
            b.setFixedSize(54, 54)
            b.setToolTip(label)
            b.clicked.connect(lambda _=False, n=name: self._pick(n))
            grid.addWidget(b, (i + 1) // 9, (i + 1) % 9)
        grid_widget = QWidget(); grid_widget.setLayout(grid)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(grid_widget)
        v.addWidget(scroll, 1)

    def _pick(self, name):
        self.choice = name
        self.accept()

    def _custom(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Add a custom icon", "", "Images (*.png *.jpg *.jpeg *.bmp *.webp *.ico)"
        )
        if path:
            image = QImage(path)
            if image.isNull():
                QMessageBox.warning(self, "Invalid image", "This image could not be opened.")
                return
            fitted = image.scaled(32, 32, Qt.AspectRatioMode.KeepAspectRatio,
                                  Qt.TransformationMode.FastTransformation)
            canvas = QImage(32, 32, QImage.Format.Format_ARGB32)
            canvas.fill(Qt.GlobalColor.transparent)
            painter = QPainter(canvas)
            painter.drawImage((32 - fitted.width()) // 2, (32 - fitted.height()) // 2, fitted)
            painter.end()
            config.ensure_dirs()
            stem = re.sub(r"[^A-Za-z0-9_-]+", "-", Path(path).stem).strip("-")[:32] or "icon"
            destination = config.CUSTOM_ICONS_DIR / f"{stem}-{os.urandom(4).hex()}.png"
            if not canvas.save(str(destination), "PNG"):
                QMessageBox.warning(self, "Could not save", "The 32 × 32 icon could not be saved.")
                return
            self._pick(str(destination))


VERSION_CACHE = {"list": None}
TYPE_FILTERS = [("Releases", "release"), ("Snapshots", "snapshot"), ("Beta", "old_beta"), ("Alpha", "old_alpha")]


class InstallationDialog(QDialog):
    def __init__(self, ctx, inst=None, parent=None):
        super().__init__(parent)
        self.ctx, self.edit = ctx, inst
        self.icon_ref = (inst or {}).get("icon", "grass_block")
        self.setWindowTitle("Edit installation" if inst else "Create new installation")
        self.setMinimumWidth(560)
        content = QWidget()
        v = QVBoxLayout(content); v.setContentsMargins(28, 22, 28, 22); v.setSpacing(10)

        def field_label(text):
            lbl = QLabel(text)
            lbl.setStyleSheet("font-size:10px;font-weight:800;letter-spacing:1px;color:#A0A0A5;")
            return lbl

        # Layout modelled on the official "Create new installation" page:
        # centred icon, then NAME / VERSION / GAME DIRECTORY fields stacked
        # in one column, with MORE OPTIONS collapsed at the bottom.
        heading = QLabel("Edit installation" if inst else "Create new installation")
        heading.setObjectName("h2"); heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(heading)
        self.name = QLineEdit((inst or {}).get("name", ""))
        self.name.setPlaceholderText("Unnamed installation" if not inst else "Nama instalasi")
        self.icon_btn = QPushButton(); self.icon_btn.setIconSize(QSize(40, 40)); self.icon_btn.setFixedSize(60, 60)
        self.icon_btn.setToolTip("Choose installation icon")
        self.icon_btn.clicked.connect(self._toggle_icon_grid); self._refresh_icon()
        icon_row = QHBoxLayout(); icon_row.addStretch(1); icon_row.addWidget(self.icon_btn); icon_row.addStretch(1)
        v.addLayout(icon_row)
        # Inline icon grid, expanded under the icon button like the
        # official dialog, instead of a separate picker window.
        self.icon_grid = self._build_icon_grid()
        self.icon_grid.setVisible(False)
        v.addWidget(self.icon_grid)
        v.addWidget(field_label("NAME")); v.addWidget(self.name)
        version_label_row = QHBoxLayout()
        server_btn = QPushButton("SERVER  ↗"); server_btn.setObjectName("ghost")
        server_btn.setToolTip("Unduh Minecraft Java server resmi")
        server_btn.clicked.connect(lambda: QDesktopServices.openUrl(
            QUrl("https://www.minecraft.net/en-us/download/server")))
        version_label_row.addWidget(field_label("VERSION")); version_label_row.addStretch(1); version_label_row.addWidget(server_btn)
        v.addLayout(version_label_row)
        self.version_search = QLineEdit(); self.version_search.setPlaceholderText("Cari versi… (mis. 1.20)")
        self.version_search.setClearButtonEnabled(True)
        self.version_search.textChanged.connect(self._fill_versions)
        v.addWidget(self.version_search)
        self.version = QComboBox(); self.version.setMaxVisibleItems(12); v.addWidget(self.version)
        # Version-type filters (default Release only; choices persist in settings).
        self._type_toggles = {}
        toggle_row = QHBoxLayout(); toggle_row.setSpacing(14)
        for key, label in (("show_snapshot_versions", "Tampilkan Snapshot"),
                           ("show_beta_versions", "Tampilkan Beta"),
                           ("show_alpha_versions", "Tampilkan Alpha")):
            check = QCheckBox(label)
            check.setChecked(bool(ctx.settings.get(key, False)))
            check.toggled.connect(lambda checked, k=key: self._toggle_version_type(k, checked))
            self._type_toggles[key] = check
            toggle_row.addWidget(check)
        toggle_row.addStretch(1)
        v.addLayout(toggle_row)
        v.addWidget(field_label("LOADER"))
        self.loader = QComboBox(); self.loader.addItems(config.LOADERS)
        if inst:
            self.loader.setCurrentText(next((l for l in config.LOADERS if l.lower() == inst["loader"].lower()), "Vanilla"))
        v.addWidget(self.loader)
        v.addWidget(field_label("GAME DIRECTORY"))
        self.game_dir = QLineEdit((inst or {}).get("game_dir", ""))
        self.game_dir.setPlaceholderText("<Use default directory> — kosong = otomatis per-instalasi")
        browse = QPushButton("BROWSE"); browse.clicked.connect(self._browse)
        gd = QHBoxLayout(); gd.addWidget(self.game_dir, 1); gd.addWidget(browse)
        v.addLayout(gd)
        v.addWidget(field_label("RESOLUTION"))
        self.res_width = QLineEdit(str((inst or {}).get("width") or ""))
        self.res_width.setPlaceholderText("<854>"); self.res_width.setValidator(QIntValidator(320, 7680))
        self.res_height = QLineEdit(str((inst or {}).get("height") or ""))
        self.res_height.setPlaceholderText("<480>"); self.res_height.setValidator(QIntValidator(240, 4320))
        self.res_preset = QComboBox()
        self.res_preset.addItems(["Custom", "854 × 480", "1280 × 720", "1920 × 1080", "800 × 600"])
        self.res_preset.currentIndexChanged.connect(self._apply_res_preset)
        res_row = QHBoxLayout(); res_row.setSpacing(8)
        res_row.addWidget(self.res_preset)
        res_row.addWidget(self.res_width, 1); res_row.addWidget(QLabel("×")); res_row.addWidget(self.res_height, 1)
        res_row.addStretch(1)
        v.addLayout(res_row)
        self._init_res_preset(inst)
        # MORE OPTIONS (official wording/behaviour): Java executable, JVM
        # arguments, and CxW's RAM slider live in the collapsible section.
        more_box = QWidget(); more_lay = QVBoxLayout(more_box); more_lay.setContentsMargins(0, 0, 0, 0); more_lay.setSpacing(8)
        more_lay.addWidget(field_label("JAVA EXECUTABLE"))
        self.java_path = QLineEdit((inst or {}).get("java_path", ""))
        self.java_path.setPlaceholderText("<Use auto-downloaded Java runtime>")
        java_browse = QPushButton("BROWSE"); java_browse.clicked.connect(self._browse_java)
        java_row = QHBoxLayout(); java_row.addWidget(self.java_path, 1); java_row.addWidget(java_browse)
        more_lay.addLayout(java_row)
        more_lay.addWidget(field_label("JVM ARGUMENTS"))
        self.jvm_args = QLineEdit((inst or {}).get("jvm_args", ""))
        self.jvm_args.setPlaceholderText("<Use default JVM arguments>")
        self.jvm_args.setToolTip("Contoh: -XX:+UseCompactObjectHeaders (hanya Java 25/26). Argument kosong memakai default launcher.")
        more_lay.addWidget(self.jvm_args)
        self.ram = QSlider(Qt.Orientation.Horizontal); self.ram.setRange(1024, 32768); self.ram.setSingleStep(512)
        self.ram.setPageStep(1024)
        self.ram.setValue(int((inst or {}).get("ram_mb", ctx.settings.get("default_ram_mb"))))
        self.ram_lbl = QLabel(); self.ram.valueChanged.connect(self._ram_changed); self._ram_changed()
        rr = QHBoxLayout(); rr.addWidget(self.ram, 1); rr.addWidget(self.ram_lbl)
        more_lay.addWidget(field_label("RAM (-Xmx)")); more_lay.addLayout(rr)
        self.more_btn = QPushButton("LESS OPTIONS  ∧" if inst else "MORE OPTIONS  ▾")
        self.more_btn.setObjectName("ghost"); self.more_btn.setCheckable(True); self.more_btn.setChecked(bool(inst))
        self.more_btn.setToolTip("Be careful, changing these options may cause the installation to malfunction")
        self.more_btn.toggled.connect(self._toggle_more_options)
        more_box.setVisible(bool(inst))
        self.more_box = more_box
        more_row = QHBoxLayout(); more_row.addStretch(1); more_row.addWidget(self.more_btn)
        v.addLayout(more_row); v.addWidget(more_box)
        self.status = QLabel("Memuat daftar versi..."); self.status.setObjectName("subtle"); self.status.setWordWrap(True)
        self.save = QPushButton("Save" if inst else "Install"); self.save.setObjectName("primary")
        self.save.clicked.connect(self._save)
        cancel = QPushButton("Cancel"); cancel.clicked.connect(self.reject)
        btns = QHBoxLayout(); btns.addWidget(self.status, 1); btns.addWidget(cancel); btns.addWidget(self.save)
        v.addLayout(btns)
        self.launch_after_chk = QCheckBox("Launch after install")
        self.launch_after_chk.setChecked(True); self.launch_after_chk.setVisible(not inst)
        launch_row = QHBoxLayout(); launch_row.addStretch(1); launch_row.addWidget(self.launch_after_chk)
        v.addLayout(launch_row)
        # Scrollable content so expanding the icon grid + MORE OPTIONS
        # cannot push the buttons off small screens.
        dialog_scroll = QScrollArea(); dialog_scroll.setWidgetResizable(True)
        dialog_scroll.setFrameShape(QFrame.Shape.NoFrame)
        dialog_scroll.setWidget(content)
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(dialog_scroll)
        if VERSION_CACHE["list"]:
            self._fill_versions()
        else:
            run_async(launcher_core.fetch_version_list, self._versions_loaded,
                      lambda m: self.status.setText(f"Gagal memuat versi: {m}"))

    def _versions_loaded(self, lst):
        VERSION_CACHE["list"] = lst
        self._fill_versions()

    def _toggle_version_type(self, key, checked):
        self.ctx.settings.set(key, bool(checked))
        self.ctx.settings.save()
        self._fill_versions()

    def _fill_versions(self):
        # Default: Release only. Snapshot/Beta/Alpha appear when their toggle
        # is on (persisted in settings); the search box filters by version id.
        # Items carry a friendly type label (Release/Snapshot/Beta/Alpha).
        lst = VERSION_CACHE["list"] or []
        show = {"release": True,
                "snapshot": self._type_toggles["show_snapshot_versions"].isChecked(),
                "old_beta": self._type_toggles["show_beta_versions"].isChecked(),
                "old_alpha": self._type_toggles["show_alpha_versions"].isChecked()}
        labels = {"release": "Release", "snapshot": "Snapshot", "old_beta": "Beta", "old_alpha": "Alpha"}
        query = self.version_search.text().strip().lower()
        # Hanya versi milik instalasi yang sedang diedit yang dipaksa tetap
        # terlihat; pilihan sementara ikut filter (search/toggle).
        keep = (self.edit or {}).get("version", "")
        self.version.clear()
        added = set()
        latest_release = next((v["id"] for v in lst if v["type"] == "release"), None)
        latest_snapshot = next((v["id"] for v in lst if v["type"] == "snapshot"), None)
        if latest_release and not query:
            self.version.addItem(f"Latest release ({latest_release})", latest_release); added.add(latest_release)
        if latest_snapshot and show["snapshot"] and not query:
            self.version.addItem(f"Latest snapshot ({latest_snapshot})", latest_snapshot); added.add(latest_snapshot)
        for v in lst:
            if not show.get(v["type"], False):
                continue
            if query and query not in v["id"].lower():
                continue
            if v["id"] in added:
                continue
            self.version.addItem(f"{labels.get(v['type'], v['type'])} · {v['id']}", v["id"])
            added.add(v["id"])
        # Versi yang sedang diedit tetap terlihat walau tipenya terfilter.
        if keep and keep not in added and (not query or query in keep.lower()):
            entry = next((v for v in lst if v["id"] == keep), None)
            label = labels.get(entry["type"], entry["type"]) if entry else "Terpilih"
            self.version.insertItem(0, f"{label} · {keep}", keep)
        idx = self.version.findData(keep) if keep else -1
        self.version.setCurrentIndex(idx if idx >= 0 else 0)
        self.status.setText(f"{self.version.count()} versi ditampilkan" if lst else "Daftar versi kosong")

    def _toggle_more_options(self, checked):
        self.more_box.setVisible(checked)
        self.more_btn.setText("LESS OPTIONS  ∧" if checked else "MORE OPTIONS  ▾")

    def _init_res_preset(self, inst):
        width = str((inst or {}).get("width") or "")
        height = str((inst or {}).get("height") or "")
        label = f"{width} × {height}" if width and height else ""
        idx = self.res_preset.findText(label) if label else -1
        self.res_preset.setCurrentIndex(idx if idx >= 0 else 0)

    def _apply_res_preset(self, index):
        if index <= 0:
            return
        match = re.match(r"(\d+)\s*×\s*(\d+)", self.res_preset.itemText(index))
        if not match:
            return
        self.res_width.blockSignals(True); self.res_height.blockSignals(True)
        self.res_width.setText(match.group(1)); self.res_height.setText(match.group(2))
        self.res_width.blockSignals(False); self.res_height.blockSignals(False)

    def _browse_java(self):
        filters = "Windows executable (*.exe);;All files (*)" if os.name == "nt" else "All files (*)"
        p, _ = QFileDialog.getOpenFileName(self, "Pilih Java executable", self.java_path.text(), filters)
        if p:
            self.java_path.setText(p)

    def _build_icon_grid(self):
        host = QWidget(); grid = QGridLayout(host)
        grid.setContentsMargins(6, 6, 6, 6); grid.setSpacing(5)
        add = QToolButton(); add.setText("+"); add.setFixedSize(44, 44)
        add.setToolTip("Add a custom icon (saved as 32 × 32 PNG)")
        add.setStyleSheet("QToolButton{background:#3C8527;border:2px solid #1D4D13;font-size:30px;font-weight:700;}"
                          "QToolButton:hover{background:#52A535;}")
        add.clicked.connect(self._custom_icon)
        grid.addWidget(add, 0, 0)
        for i, name in enumerate(ui_styles.list_instance_icons()):
            label = os.path.basename(name).replace("_", " ").replace(".png", "").title()
            b = QToolButton(); b.setIcon(instance_qicon(name)); b.setIconSize(QSize(32, 32))
            b.setFixedSize(44, 44); b.setToolTip(label)
            b.clicked.connect(lambda _=False, n=name: self._pick_icon_from_grid(n))
            grid.addWidget(b, (i + 1) // 10, (i + 1) % 10)
        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        scroll.setFixedHeight(300)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(host)
        return scroll

    def _toggle_icon_grid(self):
        self.icon_grid.setVisible(not self.icon_grid.isVisible())

    def _pick_icon_from_grid(self, name):
        self.icon_ref = name
        self._refresh_icon()
        self.icon_grid.hide()

    def _custom_icon(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Add a custom icon", "", "Images (*.png *.jpg *.jpeg *.bmp *.webp *.ico)")
        if not path:
            return
        image = QImage(path)
        if image.isNull():
            QMessageBox.warning(self, "Invalid image", "This image could not be opened.")
            return
        fitted = image.scaled(32, 32, Qt.AspectRatioMode.KeepAspectRatio,
                              Qt.TransformationMode.FastTransformation)
        canvas = QImage(32, 32, QImage.Format.Format_ARGB32)
        canvas.fill(Qt.GlobalColor.transparent)
        painter = QPainter(canvas)
        painter.drawImage((32 - fitted.width()) // 2, (32 - fitted.height()) // 2, fitted)
        painter.end()
        config.ensure_dirs()
        stem = re.sub(r"[^A-Za-z0-9_-]+", "-", Path(path).stem).strip("-")[:32] or "icon"
        destination = config.CUSTOM_ICONS_DIR / f"{stem}-{os.urandom(4).hex()}.png"
        if not canvas.save(str(destination), "PNG"):
            QMessageBox.warning(self, "Could not save", "The 32 × 32 icon could not be saved.")
            return
        self._pick_icon_from_grid(str(destination))

    def _ram_changed(self):
        self.ram_lbl.setText(f"{self.ram.value() / 1024:.1f} GB")

    def _refresh_icon(self):
        self.icon_btn.setIcon(instance_qicon(self.icon_ref))

    def _browse(self):
        p = QFileDialog.getExistingDirectory(self, "Pilih folder game")
        if p:
            self.game_dir.setText(p)

    def _save(self):
        name = self.name.text().strip()
        ver = self.version.currentData() or self.version.currentText().strip()
        if ver and not self.version.currentData():
            # Fallback for typed/friendly labels: "Latest release (26.4)" / "release 26.4".
            if "(" in ver:
                ver = ver[ver.rindex("(") + 1:].rstrip(")")
            elif " " in ver:
                ver = ver.rsplit(" ", 1)[-1]
        if not ver:
            self.status.setText("Pilih versi Minecraft dulu.")
            return
        name = name or f"Minecraft ({ver})"
        self.name.setText(name)
        loader = self.loader.currentText().lower()
        inst = dict(self.edit) if self.edit else {"id": os.urandom(6).hex(), "created": datetime.now().isoformat(timespec="seconds")}
        if self.edit and (self.edit["version"] != ver or self.edit["loader"].lower() != loader):
            inst.pop("installed_id", None)       # versi/loader berubah -> pasang ulang saat Play
        inst.update(name=name, icon=self.icon_ref, version=ver, loader=loader,
                    game_dir=self.game_dir.text().strip(), ram_mb=self.ram.value())
        try:
            width, height = int(self.res_width.text()), int(self.res_height.text())
        except ValueError:
            width = height = None
        if width and height:
            inst.update(width=width, height=height)
        else:
            inst.pop("width", None); inst.pop("height", None)
        java_path = self.java_path.text().strip()
        if java_path:
            inst["java_path"] = java_path
        else:
            inst.pop("java_path", None)
        jvm_args = self.jvm_args.text().strip()
        if jvm_args:
            inst["jvm_args"] = jvm_args
        else:
            inst.pop("jvm_args", None)
        self.result_instance = inst
        self.accept()


# =============================================================== aksi instance (dipakai beberapa tab)
def new_instance(ctx, parent):
    d = InstallationDialog(ctx, None, parent)
    if d.exec():
        ctx.add_instance(d.result_instance)
        if d.launch_after_chk.isChecked():
            ctx.launch(d.result_instance)


def edit_instance(ctx, inst, parent):
    d = InstallationDialog(ctx, inst, parent)
    if d.exec():
        idx = next(i for i, x in enumerate(ctx.instances) if x["id"] == inst["id"])
        ctx.instances[idx] = d.result_instance
        ctx.save_instances()
        ctx.selected_changed.emit()


def delete_instance(ctx, inst, parent):
    box = QMessageBox(parent)
    box.setWindowTitle("Hapus instalasi")
    box.setText(f"Hapus instalasi '{inst['name']}'?")
    box.setInformativeText("Folder game (dunia, mod, pengaturan) TIDAK ikut dihapus.")
    box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
    if box.exec() == QMessageBox.StandardButton.Yes:
        ctx.delete_instance(inst["id"])


def describe(inst):
    return f"{inst['version']}  \u00b7  {inst['loader'].capitalize() if inst['loader'] != 'neoforge' else 'NeoForge'}  \u00b7  {inst.get('ram_mb', 4096) / 1024:.1f} GB"


# =============================================================== tab Play
class PlayTab(QWidget):
    """Hero banner + bar Play + berita. edition: 'java' | 'home'."""

    def __init__(self, ctx, edition="java", extra_notice="", accent=ui_styles.GREEN,
                 accent_edge=ui_styles.GREEN_DARK):
        super().__init__()
        self.ctx, self.edition = ctx, edition
        self.promo = None
        inner = QWidget(); v = QVBoxLayout(inner); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(0)
        if edition == "home":
            self.hero = HeroBanner("MINECRAFT", launcher_hero_height(), HOME_BANNER_SLIDES)
        else:
            self.hero = HeroBanner("MINECRAFT", launcher_hero_height())
            banner = EDITION_BANNERS.get(edition, EDITION_BANNERS["java"])
            self.hero.set_pixmap(QPixmap(config.resource_path(banner)))
        # Full-width hero like the official launcher; the promo card floats
        # over its top-right corner instead of shrinking the banner.
        showcase = QWidget(); showcase_lay = QGridLayout(showcase)
        showcase_lay.setContentsMargins(0, 0, 0, 0); showcase_lay.setSpacing(0)
        showcase_lay.addWidget(self.hero, 0, 0)
        if edition == "java":
            promo = QFrame(); promo.setObjectName("heroPromo"); promo.setFixedWidth(300)
            promo.setFrameShape(QFrame.Shape.StyledPanel)
            promo.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            pv = QVBoxLayout(promo); pv.setContentsMargins(22, 20, 22, 18); pv.setSpacing(10)
            label = QLabel("MINECRAFT: JAVA EDITION"); label.setObjectName("promoEyebrow")
            title = QLabel("Your next world awaits"); title.setObjectName("h2"); title.setWordWrap(True)
            detail = QLabel("Create an installation, choose a version, and jump back into your worlds.")
            detail.setObjectName("subtle"); detail.setWordWrap(True)
            create = QPushButton("NEW INSTALLATION"); create.setObjectName("primary")
            create.clicked.connect(lambda: new_instance(ctx, self.window()))
            pv.addWidget(label); pv.addWidget(title); pv.addWidget(detail); pv.addWidget(create)
            self.promo = promo
            # NOTE: do not setStyleSheet("background:transparent") on the
            # overlay — a widget-local sheet cascades to children and would
            # erase the promo card/button backgrounds. The app-wide
            # QWidget rule already leaves it transparent.
            overlay = QWidget()
            overlay_lay = QHBoxLayout(overlay); overlay_lay.setContentsMargins(16, 16, 16, 0); overlay_lay.setSpacing(0)
            overlay_lay.addStretch(1); overlay_lay.addWidget(promo)
            showcase_lay.addWidget(overlay, 0, 0, Qt.AlignmentFlag.AlignTop)
        v.addWidget(showcase)
        bar = QWidget(); bar.setObjectName("playBar")
        bv = QVBoxLayout(bar); bv.setContentsMargins(24, 12, 24, 12); bv.setSpacing(6)
        row = QGridLayout(); row.setHorizontalSpacing(12); row.setContentsMargins(0, 0, 0, 0)
        self.icon_lbl = QLabel(); self.icon_lbl.setFixedSize(52, 52)
        self.combo = QComboBox(); self.combo.setMinimumWidth(220); self.combo.setIconSize(QSize(32, 32))
        self.combo.currentIndexChanged.connect(self._combo_changed)
        self.new_btn = QPushButton("+  New Installation"); self.new_btn.clicked.connect(lambda: new_instance(ctx, self.window()))
        left = QWidget(); left_row = QHBoxLayout(left); left_row.setContentsMargins(0, 0, 0, 0); left_row.setSpacing(10)
        left_row.addWidget(self.icon_lbl); left_row.addWidget(self.combo, 1); left_row.addWidget(self.new_btn)
        left.setMinimumWidth(250)
        self.play = QPushButton("Play"); self.play.setObjectName("playBtn"); self.play.setFixedSize(260, 48)
        self.play.setStyleSheet(ui_styles.play_button_style(accent, accent_edge))
        self.play.setIcon(QIcon()); self.play.setIconSize(QSize(1, 1))
        self.play.setCursor(Qt.CursorShape.PointingHandCursor); self.play.clicked.connect(self._play)
        self.more = QToolButton(); self.more.setIcon(icon("chevron-down")); self.more.setFixedSize(48, 48)
        self.more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more.setStyleSheet("QToolButton{border:1px solid #8A8B90;border-radius:3px;} QToolButton::menu-indicator{image:none;}")
        menu = QMenu(self.more)
        menu.addAction(icon("edit"), "Edit installation", self._edit)
        menu.addAction(icon("folder"), "Buka folder game", self._open)
        menu.addSeparator()
        menu.addAction(icon("trash"), "Hapus installation", self._delete)
        self.more.setMenu(menu)
        right = QWidget(); right_row = QHBoxLayout(right); right_row.setContentsMargins(0, 0, 0, 0)
        right_row.addStretch(1); right_row.addWidget(self.more)
        right.setMinimumWidth(250)
        row.setColumnStretch(0, 1); row.setColumnStretch(2, 1)
        row.addWidget(left, 0, 0); row.addWidget(self.play, 0, 1, Qt.AlignmentFlag.AlignCenter)
        row.addWidget(right, 0, 2)
        bv.addLayout(row)
        v.addWidget(bar)
        if edition == "java":
            # Platform / edition info strip below the hero, as on the
            # official Java Edition Play page.
            info = QWidget(); il = QHBoxLayout(info); il.setContentsMargins(24, 18, 24, 4); il.setSpacing(24)
            platforms = QLabel("Windows PC\nmacOS (Java Edition only)\nLinux (Java Edition only)\n\n"
                               "Java Edition installs with its version-specific libraries and Java runtime — "
                               "plus Modrinth mods, modpacks, resource packs, data packs, and shaders.")
            platforms.setObjectName("subtle"); platforms.setWordWrap(True)
            included = QFrame(); included.setObjectName("heroPromo"); included.setFixedWidth(320)
            included.setFrameShape(QFrame.Shape.StyledPanel)
            included.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            included.setStyleSheet("QFrame#heroPromo{border:1px solid #52A535;}")
            iv = QVBoxLayout(included); iv.setContentsMargins(16, 12, 16, 12); iv.setSpacing(6)
            inc_title = QLabel("CxW Launcher"); inc_title.setObjectName("newsTitle")
            inc_body = QLabel("What's included:\n• Minecraft: Java Edition installs\n"
                              "• Minecraft: Rust Edition — no JVM\n• Microsoft, Ely.by & offline accounts")
            inc_body.setObjectName("subtle"); inc_body.setWordWrap(True)
            iv.addWidget(inc_title); iv.addWidget(inc_body)
            il.addWidget(platforms, 1); il.addWidget(included, 0, Qt.AlignmentFlag.AlignTop)
            v.addWidget(info)
        if extra_notice:
            n = QLabel(extra_notice); n.setObjectName("subtle"); n.setWordWrap(True)
            n.setContentsMargins(24, 12, 24, 0); v.addWidget(n)
        news_wrap = QWidget(); nv = QVBoxLayout(news_wrap); nv.setContentsMargins(24, 20, 24, 24)
        self.news = NewsFeed(); nv.addWidget(self.news)
        v.addWidget(news_wrap); v.addStretch(1)
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(scroll_wrap(inner), 1)
        ctx.instances_changed.connect(self._rebuild)
        ctx.selected_changed.connect(self._rebuild)
        ctx.busy_changed.connect(self._busy)
        ctx.content_loaded.connect(self.refresh_content)
        self._rebuild()
        self.refresh_content()

    def _rebuild(self):
        c = self.ctx
        self.combo.blockSignals(True)
        self.combo.clear()
        sel = c.selected()
        for i in c.instances:
            self.combo.addItem(instance_qicon(i.get("icon")), f"{i['name']}   {describe(i)}", i["id"])
        if sel:
            self.combo.setCurrentIndex(max(0, self.combo.findData(sel["id"])))
            self.icon_lbl.setPixmap(instance_qicon(sel.get("icon")).pixmap(48, 48))
        else:
            self.icon_lbl.setPixmap(instance_qicon("grass_block").pixmap(48, 48))
        self.combo.blockSignals(False)
        has = bool(c.instances)
        self.combo.setVisible(has); self.new_btn.setVisible(not has); self.more.setVisible(has)
        self.play.setEnabled(has and not c.busy)
        # The "Your next world awaits" promo is only for first run: once an
        # installation exists it is removed from the banner automatically.
        if self.promo is not None:
            self.promo.setVisible(not has)

    def _combo_changed(self, i):
        iid = self.combo.itemData(i)
        if iid:
            self.ctx.select(iid)

    def _busy(self, busy):
        self.play.setEnabled(bool(self.ctx.instances) and not busy)

    def _play(self):
        inst = self.ctx.selected()
        if inst:
            self.ctx.launch(inst)

    def _edit(self):
        if self.ctx.selected():
            edit_instance(self.ctx, self.ctx.selected(), self.window())

    def _open(self):
        if self.ctx.selected():
            open_folder(self.ctx.game_dir(self.ctx.selected()))

    def _delete(self):
        if self.ctx.selected():
            delete_instance(self.ctx, self.ctx.selected(), self.window())

    def refresh_content(self):
        content = self.ctx.content
        self.news.set_entries(filter_news(entries_of(content.get("news")), self.edition))


class BedrockPlayTab(QWidget):
    """Tab Play untuk Minecraft for Windows (Bedrock): meluncurkan lewat protokol minecraft://."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        inner = QWidget(); v = QVBoxLayout(inner); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(0)
        self.hero = HeroBanner("MINECRAFT", launcher_hero_height())
        self.hero.set_pixmap(QPixmap(config.resource_path(EDITION_BANNERS["bedrock"])))
        v.addWidget(self.hero)
        bar = QWidget(); bar.setObjectName("playBar")
        row = QGridLayout(bar); row.setContentsMargins(24, 12, 24, 12); row.setHorizontalSpacing(14)
        left = QWidget(); info = QHBoxLayout(left); info.setContentsMargins(0, 0, 0, 0); info.setSpacing(14)
        ic = QLabel(); ic.setPixmap(instance_qicon("grass_block").pixmap(48, 48))
        txt = QVBoxLayout()
        t = QLabel("Minecraft for Windows"); t.setObjectName("h2")
        self.note = QLabel("Diluncurkan lewat aplikasi resmi (perlu terpasang dari Microsoft Store)."
                           if os.name == "nt" else "Hanya tersedia di Windows.")
        self.note.setObjectName("subtle")
        txt.addWidget(t); txt.addWidget(self.note); info.addWidget(ic); info.addLayout(txt)
        left.setMinimumWidth(250)
        self.play = QPushButton("Play"); self.play.setObjectName("playBtn"); self.play.setFixedSize(220, 48)
        self.play.setStyleSheet(ui_styles.play_button_style(ui_styles.GREEN, ui_styles.GREEN_DARK))
        self.play.setEnabled(False); self.play.clicked.connect(self._play)
        right = QWidget(); right.setMinimumWidth(250)
        row.setColumnStretch(0, 1); row.setColumnStretch(2, 1)
        row.addWidget(left, 0, 0); row.addWidget(self.play, 0, 1, Qt.AlignmentFlag.AlignCenter)
        row.addWidget(right, 0, 2)
        v.addWidget(bar)
        nw = QWidget(); nv = QVBoxLayout(nw); nv.setContentsMargins(24, 20, 24, 24)
        self.news = NewsFeed(); nv.addWidget(self.news)
        v.addWidget(nw); v.addStretch(1)
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(scroll_wrap(inner), 1)
        ctx.content_loaded.connect(self.refresh_content)
        self.ctx_status = QLabel("Memeriksa Minecraft for Windows..."); self.ctx_status.setObjectName("subtle")
        info.addWidget(self.ctx_status)
        self._status_checked = False
        self.refresh_content()

    def showEvent(self, event):
        super().showEvent(event)
        if self._status_checked:
            return
        self._status_checked = True
        run_async(launcher_core.bedrock_status, self._status_loaded,
                  lambda message: self.ctx_status.setText(f"Status tidak tersedia: {message}"))

    def _status_loaded(self, result):
        installed = bool(result.get("installed"))
        self.play.setEnabled(installed)
        self.play.setText("Play" if installed else "Not installed")
        self.ctx_status.setText(result.get("message", "Minecraft for Windows belum terpasang."))

    def _play(self):
        try:
            launcher_core.launch_bedrock()
        except Exception as e:  # noqa: BLE001
            self.ctx.error_occurred.emit(str(e))

    def refresh_content(self):
        self.news.set_entries(filter_news(entries_of(self.ctx.content.get("news")), "bedrock"))


# =============================================================== tab Installations
class InstallationsTab(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        v = QVBoxLayout(self); v.setContentsMargins(24, 18, 24, 18); v.setSpacing(12)
        # Header modelled on the official Installations page: SEARCH field,
        # SORT BY dropdown, and VERSIONS checkboxes on one row.
        def tiny_label(text):
            lbl = QLabel(text)
            lbl.setStyleSheet("font-size:10px;font-weight:800;letter-spacing:1px;color:#A0A0A5;")
            return lbl

        top = QHBoxLayout(); top.setSpacing(20)
        search_box = QVBoxLayout(); search_box.setSpacing(4)
        self.search = QLineEdit(); self.search.setPlaceholderText("Installation name"); self.search.setFixedWidth(340)
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.rebuild)
        search_box.addWidget(tiny_label("SEARCH")); search_box.addWidget(self.search)
        top.addLayout(search_box)
        sort_box = QVBoxLayout(); sort_box.setSpacing(4)
        self.sort_order = QComboBox()
        self.sort_order.addItem("Name", "name")
        self.sort_order.addItem("Last played", "last_played")
        self.sort_order.addItem("Recently added", "created")
        self.sort_order.currentIndexChanged.connect(self.rebuild)
        sort_box.addWidget(tiny_label("SORT BY")); sort_box.addWidget(self.sort_order)
        top.addLayout(sort_box)
        versions_box = QVBoxLayout(); versions_box.setSpacing(4)
        self.ver_checks = {}
        ver_row = QHBoxLayout(); ver_row.setSpacing(14)
        for label, key in (("Releases", "release"), ("Snapshots", "snapshot"), ("Modded", "modded")):
            check = QCheckBox(label); check.setChecked(True); check.toggled.connect(self.rebuild)
            self.ver_checks[key] = check; ver_row.addWidget(check)
        versions_box.addWidget(tiny_label("VERSIONS")); versions_box.addLayout(ver_row)
        top.addLayout(versions_box)
        top.addStretch(1)

        filter_row = QHBoxLayout(); filter_row.setSpacing(8)
        add = QPushButton("New installation"); add.setFixedWidth(190)
        add.setStyleSheet("QPushButton{background:#D9D9D9;color:#111111;border:1px solid #BFBFBF;border-radius:2px;padding:6px 14px;}"
                          "QPushButton:hover{background:#FFFFFF;} QPushButton:pressed{background:#C8C8C8;}")
        add.clicked.connect(lambda: new_instance(ctx, self.window()))
        filter_row.addWidget(add)
        filter_row.addStretch(1)
        self.count = QLabel(""); self.count.setObjectName("subtle"); filter_row.addWidget(self.count)

        self.list = QListWidget(); self.list.setObjectName("installationsList"); self.list.setIconSize(QSize(52, 52)); self.list.setSpacing(6)
        self.list.viewport().installEventFilter(self)
        self.list.itemSelectionChanged.connect(self._sel)
        self.list.itemDoubleClicked.connect(lambda *_: self._play())
        self.empty = QLabel("Belum ada instalasi. Klik 'New Installation' untuk membuat yang pertama.")
        self.empty.setObjectName("subtle"); self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        actions = QHBoxLayout()
        self.btns = {}
        for key, label, fn in (("play", "Play", self._play), ("edit", "Edit", self._edit),
                               ("folder", "Folder game", self._folder), ("delete", "Hapus", self._delete)):
            b = QPushButton(label); b.clicked.connect(fn); self.btns[key] = b; actions.addWidget(b)
        self.btns["play"].setObjectName("primary"); self.btns["delete"].setObjectName("danger")
        actions.addStretch(1)
        v.addLayout(top); v.addLayout(filter_row); v.addWidget(self.empty); v.addWidget(self.list, 1); v.addLayout(actions)
        ctx.instances_changed.connect(self.rebuild)
        # Rebuild rows on busy changes so Play buttons switch to the
        # official "Waiting for install" state while a download runs.
        ctx.busy_changed.connect(lambda _: self.rebuild())
        self.rebuild()

    def rebuild(self):
        self.list.clear()
        query = self.search.text().strip().casefold()
        show_release = self.ver_checks["release"].isChecked()
        show_snapshot = self.ver_checks["snapshot"].isChecked()
        show_modded = self.ver_checks["modded"].isChecked()
        instances = [item for item in self.ctx.instances
                     if (not query or query in item.get("name", "").casefold())
                     and self._matches_filter(item, show_release, show_snapshot, show_modded)]
        sort_key = self.sort_order.currentData() or "name"
        if sort_key == "name":
            instances.sort(key=lambda item: item.get("name", "").casefold())
        else:
            instances.sort(key=lambda item: item.get(sort_key, ""), reverse=True)
        self.count.setText(f"{len(instances)} of {len(self.ctx.instances)} installations")
        for i in instances:
            last = i.get("last_played", "")
            sub = describe(i) + (f"   \u00b7   terakhir main {fmt_date(last)}" if last else "")
            it = QListWidgetItem()
            it.setData(Qt.ItemDataRole.UserRole, i["id"])
            it.setSizeHint(QSize(640, 64))
            self.list.addItem(it)
            self.list.setItemWidget(it, self._row_widget(i, sub))
        self.empty.setText("Belum ada instalasi. Klik 'New installation' untuk membuat yang pertama."
                           if not self.ctx.instances else "Tidak ada instalasi untuk filter ini.")
        self.empty.setVisible(not instances); self.list.setVisible(bool(instances))
        self._sel()

    def _row_widget(self, inst, sub):
        """One installation row: icon, name/version, Play + icon buttons (official layout)."""
        row = QWidget(); lay = QHBoxLayout(row); lay.setContentsMargins(12, 6, 12, 6); lay.setSpacing(12)
        icon_lbl = QLabel(); icon_lbl.setPixmap(instance_qicon(inst.get("icon")).pixmap(40, 40))
        icon_lbl.setFixedSize(44, 44); icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        texts = QVBoxLayout(); texts.setSpacing(2)
        name_lbl = QLabel(inst["name"]); name_lbl.setStyleSheet("font-weight:800;")
        sub_lbl = QLabel(sub); sub_lbl.setObjectName("subtle")
        texts.addWidget(name_lbl); texts.addWidget(sub_lbl)
        play_btn = QPushButton("Play"); play_btn.setObjectName("primary"); play_btn.setFixedSize(92, 36)
        if self.ctx.busy:
            play_btn.setText("Waiting for install"); play_btn.setObjectName(""); play_btn.setEnabled(False)
            play_btn.setFixedWidth(150)
        play_btn.clicked.connect(lambda _=False, i=inst: self._play_instance(i))
        edit_btn = QToolButton(); edit_btn.setIcon(icon("edit")); edit_btn.setFixedSize(36, 36)
        edit_btn.setToolTip("Edit installation"); edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        edit_btn.clicked.connect(lambda _=False, i=inst: self._edit_instance(i))
        folder_btn = QToolButton(); folder_btn.setIcon(icon("folder")); folder_btn.setFixedSize(36, 36)
        folder_btn.setToolTip("Buka folder game"); folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        folder_btn.clicked.connect(lambda _=False, i=inst: self._folder_instance(i))
        lay.addWidget(icon_lbl); lay.addLayout(texts, 1)
        lay.addWidget(play_btn); lay.addWidget(edit_btn); lay.addWidget(folder_btn)
        # Clicks on a row's icon/text must select that row: item widgets do
        # not select their QListWidgetItem by themselves, which made the
        # bottom Edit/Folder/Delete buttons act on the wrong installation.
        for widget in (row, icon_lbl, name_lbl, sub_lbl):
            widget.setProperty("inst_id", inst["id"])
            widget.installEventFilter(self)
        return row

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.MouseButtonPress:
            inst_id = watched.property("inst_id")
            if inst_id:
                for index in range(self.list.count()):
                    item = self.list.item(index)
                    if item is not None and item.data(Qt.ItemDataRole.UserRole) == inst_id:
                        self.list.setCurrentItem(item)
                        break
            elif watched is self.list.viewport():
                item = self.list.itemAt(event.pos())
                if item is not None:
                    self.list.setCurrentItem(item)
        return super().eventFilter(watched, event)

    def _play_instance(self, inst):
        self.ctx.select(inst["id"]); self.ctx.launch(inst)

    def _edit_instance(self, inst):
        edit_instance(self.ctx, inst, self.window())

    def _folder_instance(self, inst):
        open_folder(self.ctx.game_dir(inst))

    @staticmethod
    def _matches_filter(inst, show_release=True, show_snapshot=True, show_modded=True):
        if show_modded and inst.get("loader", "vanilla").lower() != "vanilla":
            return True
        version = inst.get("version", "").lower()
        is_snapshot = any(token in version for token in ("w", "snapshot", "pre", "rc", "old_beta", "old_alpha"))
        return show_snapshot if is_snapshot else show_release

    def current(self):
        it = self.list.currentItem()
        if it:
            return next((i for i in self.ctx.instances if i["id"] == it.data(Qt.ItemDataRole.UserRole)), None)

    def _sel(self):
        inst = self.current()
        for k, b in self.btns.items():
            b.setEnabled(bool(inst) and not (k == "play" and self.ctx.busy))
        if inst:
            self.ctx.settings.set("last_instance", inst["id"])

    def _play(self):
        inst = self.current()
        if inst:
            self.ctx.select(inst["id"]); self.ctx.launch(inst)

    def _edit(self):
        if self.current():
            edit_instance(self.ctx, self.current(), self.window())

    def _folder(self):
        if self.current():
            open_folder(self.ctx.game_dir(self.current()))

    def _delete(self):
        if self.current():
            delete_instance(self.ctx, self.current(), self.window())


# =============================================================== tab Mods (Modrinth)
class ModDownloadWorker(QThread):
    progress = pyqtSignal(int, int, str)
    done = pyqtSignal(list)
    failed = pyqtSignal(str)

    def __init__(self, files, dest):
        super().__init__()
        self.files, self.dest = files, Path(dest)

    def run(self):
        saved = []
        try:
            for idx, f in enumerate(self.files):
                label = f"{f['filename']} ({idx + 1}/{len(self.files)})"
                modrinth_client.download_file(f, self.dest, lambda d, t, l=label: self.progress.emit(d, t, l))
                saved.append(f["filename"])
            self.done.emit(saved)
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))


class SyncWorker(QThread):
    """Jalankan operasi sync berat di background; UI tetap responsif, bisa dibatalkan."""
    progress = pyqtSignal(int, int, str)
    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn
        self.cancel_event = threading.Event()

    def run(self):
        def progress(done, total, text=""):
            self.progress.emit(int(done), int(total), str(text))
        try:
            result = self._fn(progress, self.cancel_event)
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e) or e.__class__.__name__)
            return
        self.done.emit(result)

    def request_cancel(self):
        self.cancel_event.set()


def java_major_availability() -> dict:
    """{major: 'managed'|'system'} untuk runtime yang benar-benar bisa dijalankan."""
    available = {major: "managed" for major in launcher_core.installed_runtimes()}
    for candidate in launcher_core._system_java_candidates():
        try:
            major = launcher_core.java_executable_major(candidate)
        except Exception:  # noqa: BLE001 - kandidat rusak/asing dilewati
            continue
        available.setdefault(major, "system")
    return available


def needs_java_setup(ctx) -> bool:
    """Tampilkan setup Java saat pertama dibuka bila belum ada runtime 8/17/21 sama sekali."""
    if ctx.settings.get("java_setup_done"):
        return False
    available = java_major_availability()
    return not any(available.get(m) for m in (8, 17, 21))


class JavaSetupWorker(QThread):
    progress = pyqtSignal(int, int, str)
    done = pyqtSignal(list)
    failed = pyqtSignal(str)

    def __init__(self, majors, parent=None):
        super().__init__(parent)
        self.majors = list(majors)
        self.cancel_event = threading.Event()

    def run(self):
        finished = []
        for idx, major in enumerate(self.majors):
            def prog(done, total, text, idx=idx, major=major):
                self.progress.emit(done, total, f"Java {major} ({idx + 1}/{len(self.majors)}): {text}")
            try:
                launcher_core.resolve_java(major, True, prog, self.cancel_event)
            except launcher_core.JavaDownloadCancelled:
                self.failed.emit("DIBATALKAN")
                return
            except Exception as e:  # noqa: BLE001
                self.failed.emit(str(e) or e.__class__.__name__)
                return
            finished.append(major)
        self.done.emit(finished)

    def request_cancel(self):
        self.cancel_event.set()


class JavaSetupDialog(QDialog):
    """Layar penyiapan Java saat pertama dibuka: unduh runtime yang belum ada."""

    ROWS = [(8, "Minecraft ≤ 1.16.5"), (17, "Minecraft 1.18 – 1.20.4"), (21, "Minecraft 1.20.5+")]

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._worker = None
        self.setWindowTitle("Penyiapan Java — CxW Launcher")
        self.setMinimumWidth(520)
        v = QVBoxLayout(self); v.setContentsMargins(24, 20, 24, 20); v.setSpacing(12)
        title = QLabel("CxW Launcher membutuhkan Java"); title.setObjectName("h2"); v.addWidget(title)
        intro = QLabel("Setiap versi Minecraft membutuhkan versi Java yang berbeda. "
                       "CxW Launcher dapat mengunduh Eclipse Temurin resmi ke folder data launcher "
                       "(dengan resume + verifikasi checksum). Runtime lain — termasuk Java 16 untuk "
                       "Minecraft 1.17 — diunduh otomatis saat instance dijalankan.")
        intro.setWordWrap(True); intro.setObjectName("subtle"); v.addWidget(intro)
        available = java_major_availability()
        self.checks = {}
        for major, label in self.ROWS:
            where = available.get(major)
            status = {"managed": "Terpasang", "system": "Java sistem ditemukan"}.get(where, "Belum ada")
            row = QHBoxLayout()
            check = QCheckBox(f"Java {major} — {label}")
            check.setChecked(where is None)
            check.setEnabled(where is None)
            self.checks[major] = check
            row.addWidget(check); row.addWidget(QLabel(f"({status})")); row.addStretch(1)
            v.addLayout(row)
        self.status = QLabel(""); self.status.setWordWrap(True); self.status.setObjectName("subtle")
        self.bar = QProgressBar(); self.bar.hide()
        v.addWidget(self.status); v.addWidget(self.bar)
        row = QHBoxLayout()
        self.download_btn = QPushButton("Unduh & pasang"); self.download_btn.setObjectName("primary")
        self.download_btn.clicked.connect(self._start)
        self.retry_btn = QPushButton("Coba Lagi"); self.retry_btn.setObjectName("primary"); self.retry_btn.hide()
        self.retry_btn.clicked.connect(self._start)
        self.cancel_btn = QPushButton("Batalkan unduhan"); self.cancel_btn.hide()
        self.cancel_btn.clicked.connect(lambda: self._worker and self._worker.request_cancel())
        self.skip_btn = QPushButton("Lewati, pakai Java sendiri")
        self.skip_btn.clicked.connect(self._skip)
        row.addWidget(self.download_btn); row.addWidget(self.retry_btn); row.addWidget(self.cancel_btn)
        row.addStretch(1); row.addWidget(self.skip_btn)
        v.addLayout(row)

    def _mark_done(self, disable_auto_download=False):
        self.ctx.settings.set("java_setup_done", True)
        if disable_auto_download:
            self.ctx.settings.set("auto_download_java", False)
        self.ctx.settings.save()

    def _skip(self):
        self._mark_done(disable_auto_download=True)
        self.ctx.log.emit("[java] pengguna melewati setup Java (pakai Java sendiri).")
        self.accept()

    def _start(self):
        majors = [m for m, check in self.checks.items() if check.isChecked() and check.isEnabled()]
        if not majors:
            self._mark_done()
            self.accept()
            return
        self.download_btn.setEnabled(False); self.retry_btn.hide(); self.skip_btn.setEnabled(False)
        self.cancel_btn.show(); self.bar.show(); self.bar.setRange(0, 0)
        self.status.setText("Mengunduh runtime yang dipilih…")
        self._worker = JavaSetupWorker(majors, self)
        self._worker.progress.connect(self._progress)
        self._worker.done.connect(self._finished)
        self._worker.failed.connect(self._failed)
        self._worker.start()

    def _progress(self, done, total, text):
        if total > 0:
            self.bar.setRange(0, total); self.bar.setValue(done)
        else:
            self.bar.setRange(0, 0)
        if text:
            self.status.setText(text)

    def _finished(self, majors):
        self._mark_done()
        self.ctx.log.emit(f"[java] setup selesai, runtime siap: {majors}")
        self.status.setText("Selesai. Runtime Java siap dipakai.")
        QMessageBox.information(self, "Penyiapan Java selesai", f"Java {', '.join(map(str, majors))} siap dipakai.")
        self.accept()

    def _failed(self, message):
        self.cancel_btn.hide(); self.bar.hide()
        self.skip_btn.setEnabled(True); self.download_btn.setEnabled(True)
        if message == "DIBATALKAN":
            self._mark_done()
            self.status.setText("Unduhan dibatalkan. Runtime yang terunduh sebagian akan dilanjutkan (resume) saat dibutuhkan.")
            self.ctx.log.emit("[java] setup Java dibatalkan pengguna; tidak ditampilkan lagi.")
        else:
            self.retry_btn.show()
            self.status.setText(f"Unduhan gagal: {message}. Periksa koneksi, lalu coba lagi — atau lewati dan pakai Java sendiri.")
            self.ctx.log.emit(f"[java] setup gagal: {message}")

    def closeEvent(self, event):
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_cancel()
            event.ignore()
            return
        super().closeEvent(event)


class ModItem(QWidget):
    def __init__(self, hit, on_install, installed=False, project_type="mod"):
        super().__init__()
        h = QHBoxLayout(self); h.setContentsMargins(8, 8, 8, 8); h.setSpacing(12)
        self.icon = QLabel(); self.icon.setFixedSize(56, 56); self.icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon.setStyleSheet("background:#151618;border:1px solid #3B3B3B;border-radius:4px;")
        fallback_name = {"mod": "mods", "modpack": "modpack", "resourcepack": "resourcepack",
                         "datapack": "datapack", "shader": "shader"}.get(project_type, "mods")
        self.icon.setPixmap(icon(fallback_name).pixmap(28, 28))
        if hit.get("icon_url"):
            load_pixmap_async(hit["icon_url"], lambda pm: self.icon.setPixmap(cover_pixmap(pm, 56, 56)))
        v = QVBoxLayout(); v.setSpacing(2)
        t = QLabel(f"<b>{html.escape(hit['title'])}</b>  <span style='color:#A0A0A5'>oleh {html.escape(hit.get('author', '?'))}"
                   f"  \u00b7  {hit.get('downloads', 0):,} unduhan</span>")
        d = QLabel(hit.get("description", "")); d.setWordWrap(True); d.setObjectName("subtle")
        v.addWidget(t); v.addWidget(d)
        self.btn = QPushButton("Installed" if installed else "Install"); self.btn.setObjectName("primary"); self.btn.setFixedWidth(100)
        self.btn.setEnabled(not installed)
        self.btn.clicked.connect(lambda: on_install(hit, self.btn))
        h.addWidget(self.icon); h.addLayout(v, 1); h.addWidget(self.btn)


class ModsTab(QWidget):
    PAGE = 15
    DIRECTORIES = {"mod": "mods", "modpack": "modpacks", "resourcepack": "resourcepacks",
                   "datapack": "datapacks", "shader": "shaderpacks"}

    def __init__(self, ctx):
        super().__init__()
        self.ctx, self.inst, self.dirty, self.offset, self.req = ctx, None, True, 0, 0
        self.categories_loaded, self.category_cache, self.total = set(), {}, 0
        self.project_type = "mod"
        v = QVBoxLayout(self); v.setContentsMargins(24, 18, 24, 12); v.setSpacing(10)
        self.head = QLabel(""); self.head.setObjectName("h2")
        self.sub = QLabel(""); self.sub.setObjectName("subtle")
        self.type_bar = QHBoxLayout(); self.type_bar.setSpacing(8)
        self.type_group = QButtonGroup(self); self.type_group.setExclusive(True)
        self.type_buttons = {}
        for label, value in modrinth_client.PROJECT_TYPES.items():
            button = QPushButton(label); button.setObjectName("libraryTab"); button.setCheckable(True)
            button.clicked.connect(lambda checked=False, kind=value: self._set_project_type(kind))
            self.type_group.addButton(button); self.type_buttons[value] = button
            self.type_bar.addWidget(button)
        self.type_buttons["mod"].setChecked(True)
        row = QHBoxLayout()
        self.q = QLineEdit(); self.q.setPlaceholderText("Cari mod di Modrinth...")
        self.q.returnPressed.connect(self.search)
        self.cat = QComboBox(); self.cat.addItem("Semua kategori", "")
        self.sort = QComboBox()
        for k, val in modrinth_client.SORT_OPTIONS.items():
            self.sort.addItem(k, val)
        go = QPushButton("Cari"); go.setIcon(icon("search")); go.clicked.connect(self.search)
        self.cat.currentIndexChanged.connect(lambda _: self.search())
        self.sort.currentIndexChanged.connect(lambda _: self.search())
        row.addWidget(self.q, 1); row.addWidget(self.cat); row.addWidget(self.sort); row.addWidget(go)
        self.list = QListWidget(); self.list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        pg = QHBoxLayout()
        self.prev = QPushButton("Sebelumnya"); self.prev.setIcon(icon("arrow-left"))
        self.nxt = QPushButton("Berikutnya"); self.nxt.setIcon(icon("arrow-right"))
        self.prev.clicked.connect(lambda: self._page(-1)); self.nxt.clicked.connect(lambda: self._page(1))
        self.page_lbl = QLabel(""); self.page_lbl.setObjectName("subtle")
        self.folder = QPushButton("Folder mods"); self.folder.setIcon(icon("folder")); self.folder.clicked.connect(self._folder)
        pg.addWidget(self.prev); pg.addWidget(self.page_lbl); pg.addWidget(self.nxt); pg.addStretch(1); pg.addWidget(self.folder)
        self.status = QLabel(""); self.status.setObjectName("subtle"); self.status.setWordWrap(True)
        for w in (self.head, self.sub):
            v.addWidget(w)
        v.addLayout(self.type_bar); v.addLayout(row); v.addWidget(self.list, 1); v.addLayout(pg); v.addWidget(self.status)
        ctx.selected_changed.connect(lambda: self.set_instance(ctx.selected()))
        self.set_instance(ctx.selected())

    def set_instance(self, inst):
        if inst and self.inst and inst["id"] == self.inst["id"] and inst["version"] == self.inst["version"] \
                and inst["loader"] == self.inst["loader"]:
            self.inst = inst
            return
        self.req += 1
        self.inst, self.dirty, self.offset = inst, True, 0
        if inst:
            self.head.setText(f"Mods  ·  {inst['name']}")
            self.sub.setText(f"Difilter otomatis: Minecraft {inst['version']}  \u00b7  loader {inst['loader']}")
        else:
            self.head.setText("Mods & Konten")
            self.sub.setText("Pilih installation Java untuk mencari konten yang cocok.")
        if self.isVisible():
            self.search()

    def showEvent(self, e):
        super().showEvent(e)
        self._load_categories(self.project_type)
        if self.dirty:
            self.search()

    def _set_project_type(self, project_type):
        if project_type == self.project_type:
            return
        self.project_type = project_type
        self.offset = 0
        self.dirty = True
        self.q.setPlaceholderText(f"Cari {self._label(project_type).lower()} di Modrinth...")
        folder_name = self.DIRECTORIES[project_type]
        self.folder.setText(f"Folder {folder_name}")
        self.cat.blockSignals(True); self.cat.clear(); self.cat.addItem("Semua kategori", "")
        self.cat.blockSignals(False)
        self._load_categories(project_type)
        if self.isVisible():
            self.search()

    @staticmethod
    def _label(project_type):
        return next((label for label, value in modrinth_client.PROJECT_TYPES.items() if value == project_type), "Konten")

    def _load_categories(self, project_type):
        if project_type in self.category_cache:
            self._cats(project_type, self.category_cache[project_type])
            return
        if project_type in self.categories_loaded:
            return
        self.categories_loaded.add(project_type)
        if project_type == "mod":
            self._cats(project_type, [{"name": slug, "display": name}
                                      for name, slug in modrinth_client.MOD_CATEGORIES])
            return
        run_async(modrinth_client.get_categories, lambda cats, kind=project_type: self._cats(kind, cats),
                  lambda message: self.status.setText(f"Kategori gagal dimuat: {message}"), project_type)

    def _cats(self, project_type, cats):
        self.category_cache[project_type] = cats
        if project_type != self.project_type:
            return
        self.cat.blockSignals(True)
        current = self.cat.currentData()
        for c in sorted(cats, key=lambda item: item["name"]):
            name = c.get("display") or c["name"].replace("-", " ").title()
            self.cat.addItem(name, c["name"])
        if current:
            self.cat.setCurrentIndex(max(0, self.cat.findData(current)))
        self.cat.blockSignals(False)

    def _page(self, d):
        self.offset = max(0, self.offset + d * self.PAGE)
        self._query()

    def search(self):
        self.offset = 0
        self.dirty = True
        self._query()

    def _query(self):
        if not self.inst:
            return
        if self.project_type == "mod" and self.inst["loader"].lower() not in config.MOD_LOADERS:
            self.list.clear()
            self.status.setText("Pilih Fabric, Quilt, Forge, atau NeoForge untuk mengunduh mods.")
            return
        self.dirty = False
        self.req += 1
        rid = self.req
        self.status.setText("Mencari...")
        cats = [self.cat.currentData()] if self.cat.currentData() else []
        kind = self.project_type
        run_async(modrinth_client.search_projects, lambda r, rid=rid, k=kind: self._results(r, rid, k),
                  lambda m: self.status.setText(f"Pencarian gagal: {m}"),
                  self.q.text().strip(), self.inst["version"], self.inst["loader"], kind, cats,
                  self.sort.currentData(), self.offset, self.PAGE)

    def _results(self, res, rid, project_type):
        if rid != self.req or project_type != self.project_type:
            return
        self.list.clear()
        hits = res.get("hits", [])
        self.total = res.get("total_hits", 0)
        installed = self._installed_mods()
        for hit in hits:
            w = ModItem(hit, self._install, hit.get("project_id") in installed, project_type)
            it = QListWidgetItem(self.list); it.setSizeHint(w.sizeHint() + QSize(0, 6))
            self.list.setItemWidget(it, w)
        page = self.offset // self.PAGE + 1
        self.page_lbl.setText(f"Halaman {page} / {max(1, -(-self.total // self.PAGE))}  ({self.total} proyek)")
        self.prev.setEnabled(self.offset > 0); self.nxt.setEnabled(self.offset + self.PAGE < self.total)
        self.status.setText("" if hits else f"Tidak ada {self._label(project_type).lower()} yang cocok dengan versi ini.")

    def _content_dir(self):
        return Path(self.ctx.game_dir(self.inst)) / self.DIRECTORIES[self.project_type]

    def _manifest_path(self):
        filename = ".cocoxwho-installed.json" if self.project_type == "mod" else ".cxw-installed.json"
        return self._content_dir() / filename

    def _installed_mods(self):
        try:
            data = json.loads(self._manifest_path().read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _folder(self):
        if self.inst:
            open_folder(self._content_dir())

    def _install(self, hit, btn):
        btn.setEnabled(False)
        self.status.setText(f"Memeriksa versi kompatibel untuk '{hit['title']}'...")
        mc, loader, project_type, instance_id = self.inst["version"], self.inst["loader"], self.project_type, self.inst["id"]

        def resolve():
            ver = modrinth_client.get_compatible_version(hit["project_id"], mc, loader, project_type)
            if not ver:
                return None
            deps = modrinth_client.resolve_required_dependencies(ver, mc, loader) if project_type == "mod" else []
            return {"version": ver, "deps": deps}

        def fail(m):
            if project_type != self.project_type or not self.inst or self.inst["id"] != instance_id:
                return
            btn.setEnabled(True)
            self.status.setText(f"Gagal: {m}")
        run_async(resolve, lambda r: self._resolved(hit, btn, r, project_type, instance_id), fail)

    def _resolved(self, hit, btn, res, project_type, instance_id):
        if project_type != self.project_type or not self.inst or self.inst["id"] != instance_id:
            btn.setEnabled(True)
            return
        if not res:
            btn.setEnabled(True)
            self.status.setText(f"'{hit['title']}' tidak punya versi untuk {self.inst['version']} / {self.inst['loader']}.")
            return
        installed = self._installed_mods()
        plan = [{"project_id": hit["project_id"], "title": hit["title"],
                 "file": modrinth_client.primary_file(res["version"])}]
        for dep in res["deps"]:
            project = dep.get("project", {})
            project_id = project.get("id") or (dep.get("version") or {}).get("project_id")
            if not project_id or project_id in installed:
                continue
            if not dep.get("file"):
                btn.setEnabled(True)
                self.status.setText(f"Dependency '{project.get('title', project_id)}' belum punya versi kompatibel.")
                return
            plan.append({"project_id": project_id, "title": project.get("title", project_id), "file": dep["file"]})
        dest = self._content_dir()
        manifest_path = self._manifest_path()
        todo = [entry for entry in plan if not (dest / entry["file"]["filename"]).exists()]
        if not todo:
            btn.setEnabled(True)
            installed.update({entry["project_id"]: {"title": entry["title"], "file": entry["file"]["filename"]}
                              for entry in plan})
            manifest_path.write_text(json.dumps(installed, indent=2, ensure_ascii=False), encoding="utf-8")
            btn.setText("Installed"); btn.setEnabled(False)
            self.status.setText(f"{self._label(project_type)} dan dependency sudah terpasang.")
            return
        w = ModDownloadWorker([entry["file"] for entry in todo], dest)
        task_id = f"modrinth:{instance_id}:{project_type}:{hit['project_id']}"
        self.ctx.report_activity(task_id, "Modrinth", "Menyiapkan unduhan...")
        w.progress.connect(lambda d, t, l: (
            self.ctx.report_activity(task_id, "Modrinth", f"Mengunduh {l}", d, t),
            self.status.setText(f"Mengunduh {l}")))
        def installed_done(saved):
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                manifest = {}
            manifest.update({entry["project_id"]: {"title": entry["title"], "file": entry["file"]["filename"]}
                             for entry in plan})
            manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
            self.ctx.finish_activity(task_id, "Unduhan Modrinth selesai.")
            btn.setText("Installed"); btn.setEnabled(False)
            self.status.setText("Terpasang: " + ", ".join(entry["title"] for entry in plan))
            self.ctx.log.emit("[mods] terpasang: " + ", ".join(saved))
        w.done.connect(installed_done)
        w.failed.connect(lambda m: (self.ctx.finish_activity(task_id, f"Unduhan gagal: {m}"),
                                    btn.setEnabled(True), self.status.setText(f"Gagal: {m}")))
        self._worker = w
        w.start()


# =============================================================== tab Patch Notes
class PatchNotesTab(QWidget):
    def __init__(self, json_name):
        super().__init__()
        self.json_name, self.loaded, self.entries = json_name, False, []
        self._current_index = -1
        root = QVBoxLayout(self); root.setContentsMargins(24, 18, 24, 18); root.setSpacing(12)
        heading_row = QHBoxLayout()
        heading = QLabel("Patch Notes"); heading.setObjectName("h2")
        self.count = QLabel(""); self.count.setObjectName("subtle")
        heading_row.addWidget(heading); heading_row.addStretch(1); heading_row.addWidget(self.count)
        more_url = ("https://www.minecraft.net/en-us/articles/bedrock-patch-notes"
                    if "bedrock" in json_name.lower() else
                    "https://www.minecraft.net/en-us/articles/java-patch-notes")
        more_btn = QPushButton("More patch notes  ↗"); more_btn.setObjectName("ghost")
        more_btn.clicked.connect(lambda _=False, u=more_url: QDesktopServices.openUrl(QUrl(u)))
        heading_row.addWidget(more_btn)
        root.addLayout(heading_row)
        self.grid_empty = QLabel("Memuat catatan pembaruan..."); self.grid_empty.setObjectName("subtle")
        self.grid_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self.grid_empty)
        # Thumbnail grid first (official launcher layout); clicking a card
        # opens the article below with a way back to the grid.
        self.grid_host = QWidget(); self.grid_lay = QGridLayout(self.grid_host)
        self.grid_lay.setContentsMargins(0, 0, 0, 0); self.grid_lay.setHorizontalSpacing(14); self.grid_lay.setVerticalSpacing(14)
        self.grid_scroll = scroll_wrap(self.grid_host); self.grid_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        root.addWidget(self.grid_scroll, 1)
        self.view = QTextBrowser(); self.view.setOpenExternalLinks(True)
        self.view.document().setDefaultStyleSheet(
            "body{color:#E6E6E6;font-size:14px;line-height:1.45} a{color:#83D45F} "
            "h1,h2,h3{color:#fff} li{margin:5px 0}"
        )
        self.image = QLabel(); self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setFixedHeight(220); self.image.setStyleSheet("background:#151618;border:1px solid #3B3B3B;")
        self.image.hide()
        self.title = QLabel("PATCH NOTES"); self.title.setObjectName("h1"); self.title.setWordWrap(True)
        self.meta = QLabel(""); self.meta.setObjectName("subtle")
        self.open_article = QPushButton("Open article  ↗"); self.open_article.setObjectName("ghost")
        self.open_article.hide()
        self.back_btn = QPushButton("←  All patch notes"); self.back_btn.setObjectName("ghost")
        self.back_btn.clicked.connect(self._show_grid)
        right = QWidget(); rv = QVBoxLayout(right); rv.setContentsMargins(0, 0, 0, 0); rv.setSpacing(10)
        back_row = QHBoxLayout(); back_row.addWidget(self.back_btn); back_row.addStretch(1)
        top = QHBoxLayout(); top.addWidget(self.meta, 1); top.addWidget(self.open_article)
        rv.addLayout(back_row); rv.addWidget(self.image); rv.addWidget(self.title); rv.addLayout(top); rv.addWidget(self.view, 1)
        self.detail = right; self.detail.hide()
        root.addWidget(right, 1)
        self.view.setHtml("<p style='color:#A0A0A5'>Memuat catatan pembaruan...</p>")
        self._image_token = 0

    def _show_grid(self):
        self.detail.hide(); self.grid_scroll.show()

    def _patch_card(self, entry, row):
        card = QToolButton(); card.setCursor(Qt.CursorShape.PointingHandCursor)
        card.setMinimumSize(262, 215)
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        card.setStyleSheet("QToolButton{background:#1D1D1D;border:1px solid #383838;border-radius:2px;text-align:left;padding:0;}"
                           "QToolButton:hover{background:#292929;border-color:#686868;}")
        cv = QVBoxLayout(card); cv.setContentsMargins(10, 10, 10, 12); cv.setSpacing(8)
        img = QLabel(); img.setFixedSize(240, 135); img.setAlignment(Qt.AlignmentFlag.AlignCenter)
        img.setStyleSheet("background:#111111;border:1px solid #3B3B3B;")
        img.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        url = entry_image(entry)
        if url:
            load_pixmap_async(url, lambda pm, l=img: l.setPixmap(cover_pixmap(pm, 240, 135)))
        card_title = QLabel(str(entry.get("title") or entry.get("version", "Update")))
        card_title.setWordWrap(True); card_title.setMaximumHeight(44); card_title.setStyleSheet("font-weight:800;")
        card_title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        info = "  ·  ".join(str(part) for part in (entry.get("version"), fmt_date(entry.get("date", ""))) if part)
        card_meta = QLabel(info or str(entry.get("type", "Minecraft update"))); card_meta.setObjectName("subtle")
        card_meta.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        cv.addWidget(img); cv.addWidget(card_title); cv.addWidget(card_meta); cv.addStretch(1)
        card.clicked.connect(lambda _=False, r=row: self._show(r))
        return card

    def showEvent(self, e):
        super().showEvent(e)
        if not self.loaded:
            self.loaded = True
            run_async(launcher_core.fetch_mojang_content, self._loaded,
                      self._load_failed, self.json_name)

    def _load_failed(self, message):
        self.loaded = False
        self._show_grid()
        self.grid_empty.setText(f"Patch notes belum tersedia: {message}")
        self.grid_empty.show()

    def _loaded(self, raw):
        self.entries = entries_of(raw)
        self.count.setText(f"{len(self.entries)} entries" if self.entries else "")
        columns = 4
        for i, entry in enumerate(self.entries):
            self.grid_lay.addWidget(self._patch_card(entry, i), i // columns, i % columns)
        self.grid_lay.setRowStretch((len(self.entries) + columns - 1) // columns, 1)
        if self.entries:
            self.grid_empty.hide()
        else:
            self.grid_empty.setText("Tidak ada data patch notes.")
            self.grid_empty.show()
        self._show_grid()

    def _show(self, row):
        if not 0 <= row < len(self.entries):
            return
        self._current_index = row
        self.grid_scroll.hide(); self.detail.show()
        e = self.entries[row]
        title = html.escape(str(e.get("title") or e.get("version", "")))
        body = e.get("body")
        self.title.setText(str(e.get("title") or e.get("version") or "Patch notes"))
        date = fmt_date(e.get("date", ""))
        kind = str(e.get("type") or e.get("newsType") or "Update")
        self.meta.setText("  ·  ".join(part for part in (kind, date) if part))
        article = e.get("readMoreLink")
        self.open_article.setVisible(bool(article))
        try:
            self.open_article.clicked.disconnect()
        except TypeError:
            pass
        if article:
            self.open_article.clicked.connect(lambda _=False, u=article: QDesktopServices.openUrl(QUrl(u)))
        self._image_token += 1
        token = self._image_token
        image_url = entry_image(e)
        if not image_url and body:
            match = re.search(r"<img\b[^>]*\bsrc\s*=\s*['\"]([^'\"]+)['\"]", str(body), re.I)
            if match:
                image_url = launcher_core.mojang_url(html.unescape(match.group(1)))
        if image_url:
            self.image.show()
            self.image.clear()
            load_pixmap_async(image_url, lambda pm, t=token: self._set_image(pm, t))
        else:
            self.image.hide()
        if body:
            self._render(title, body)
            return
        path = e.get("contentPath")
        if path:
            self.view.setHtml(f"<h2>{title}</h2><p>Memuat...</p>")

            def fetch():
                data = launcher_core.fetch_bytes(launcher_core.mojang_url(path)).decode("utf-8", "replace")
                try:
                    j = __import__("json").loads(data)
                    return j.get("body", data) if isinstance(j, dict) else data
                except ValueError:
                    return data
            run_async(fetch, lambda b, r=row: self._render(title, b) if self._current_index == r else None,
                      lambda m: self.view.setHtml(f"<p>Gagal memuat: {html.escape(m)}</p>"))
        else:
            self._render(title, "<p>Tidak ada isi untuk versi ini.</p>")

    def _set_image(self, pixmap, token):
        if token == self._image_token:
            self.image.setPixmap(cover_pixmap(pixmap, max(self.image.width(), 320), 220))

    def _render(self, title, body):
        if not self.image.isVisible():
            match = re.search(r"<img\b[^>]*\bsrc\s*=\s*['\"]([^'\"]+)['\"]", str(body), re.I)
            if match:
                self._image_token += 1
                token = self._image_token
                self.image.show()
                load_pixmap_async(launcher_core.mojang_url(html.unescape(match.group(1))),
                                  lambda pm, t=token: self._set_image(pm, t))
        body = re.sub(r"<img\b[^>]*>", "", str(body), flags=re.I)
        body = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", body, flags=re.I | re.S)
        body = re.sub(r"<(iframe|video)\b[^>]*>.*?</\1>", "", body, flags=re.I | re.S)
        self.view.setHtml(body)


# =============================================================== halaman lain
class JavaRuntimesWorker(QThread):
    """Prefetch every supported Java runtime (8/11/16/17/21/25/26) so the
    matching Temurin JRE is already on disk when a version needs it."""
    progress = pyqtSignal(int, int, str)
    done = pyqtSignal(str)
    failed = pyqtSignal(str)

    def run(self):
        # resolve_java() returns immediately for an already-correct runtime.
        # Keep going past a failing major so one bad download (e.g. a Temurin
        # gap for a single major) does not block the remaining runtimes.
        todo = sorted(set(config.JAVA_VERSIONS))
        total = len(todo)
        installed, failures = [], []
        for index, major in enumerate(todo, 1):
            self.progress.emit(index - 1, total, f"Menyiapkan Java {major} ({index}/{total})…")
            try:
                launcher_core.resolve_java(
                    major, True,
                    lambda done, tot, label, i=index: self.progress.emit(i - 1, total, label))
                installed.append(str(major))
            except Exception as exc:  # noqa: BLE001
                failures.append(f"Java {major}: {exc}")
        if failures:
            ready = ", ".join(installed) if installed else "tidak ada"
            self.failed.emit(f"Runtime siap: {ready}. Gagal: " + " | ".join(failures))
        else:
            self.done.emit(", ".join(installed))


class UpdateDownloadWorker(QThread):
    progress = pyqtSignal(int, int, str)
    done = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, asset):
        super().__init__()
        self.asset = asset

    def run(self):
        try:
            path = update_service.download_asset(
                self.asset, lambda done, total, label: self.progress.emit(done, total, label))
            self.done.emit(path)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class UpdatePage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.checked = False
        self.result = None
        layout = QVBoxLayout(self); layout.setContentsMargins(20, 18, 20, 18); layout.setSpacing(12)
        heading = QLabel("Update in App"); heading.setObjectName("h2")
        detail = QLabel("Membandingkan versi launcher dengan GitHub Releases yang ditandai untuk platform ini.")
        detail.setObjectName("subtle"); detail.setWordWrap(True)
        self.current = QLabel(f"Versi terpasang: {config.APP_VERSION}"); self.current.setObjectName("subtle")
        self.status = QLabel("Belum memeriksa update."); self.status.setWordWrap(True)
        self.assets = QComboBox(); self.assets.setMinimumWidth(300); self.assets.hide()
        actions = QHBoxLayout()
        self.check_button = QPushButton("Periksa update"); self.check_button.setObjectName("primary")
        self.check_button.clicked.connect(self.check)
        self.install_button = QPushButton("Unduh dan buka installer"); self.install_button.setObjectName("primary")
        self.install_button.clicked.connect(self.download); self.install_button.hide()
        actions.addWidget(self.check_button); actions.addWidget(self.assets); actions.addWidget(self.install_button)
        actions.addStretch(1)
        layout.addWidget(heading); layout.addWidget(detail); layout.addWidget(self.current)
        layout.addWidget(self.status); layout.addLayout(actions); layout.addStretch(1)

    def showEvent(self, event):
        super().showEvent(event)
        if not self.checked:
            self.check()

    def check(self):
        self.checked = True
        self.check_button.setEnabled(False)
        self.install_button.hide(); self.assets.hide()
        self.status.setText("Memeriksa GitHub Releases...")
        run_async(update_service.find_update, self._checked, self._check_failed, config.APP_VERSION)

    def _checked(self, result):
        self.check_button.setEnabled(True)
        self.result = result
        if not result.get("available"):
            self.status.setText(f"Launcher sudah menggunakan versi terbaru untuk {result.get('target', 'platform ini')}.")
            return
        self.assets.clear()
        for asset in result["assets"]:
            self.assets.addItem(asset["name"], asset)
        self.assets.show(); self.install_button.show()
        release = result.get("release", {})
        title = release.get("name") or f"CxW Launcher {result['version']}"
        published = release.get("published_at", "")[:10]
        suffix = f" · {published}" if published else ""
        self.status.setText(f"Update {result['version']} tersedia{suffix}: {title}")

    def _check_failed(self, message):
        self.check_button.setEnabled(True)
        self.status.setText(f"Pemeriksaan gagal: {message}")

    def download(self):
        asset = self.assets.currentData()
        if not asset:
            return
        self.install_button.setEnabled(False); self.check_button.setEnabled(False)
        self.status.setText(f"Mengunduh {asset['name']}...")
        self.ctx.report_activity("launcher-update", "Launcher update", f"Mengunduh {asset['name']}...")
        worker = UpdateDownloadWorker(asset)
        worker.progress.connect(self._download_progress)
        worker.done.connect(self._download_done)
        worker.failed.connect(self._download_failed)
        self._worker = worker
        worker.start()

    def _download_progress(self, done, total, label):
        self.status.setText(f"Mengunduh {label}...")
        self.ctx.report_activity("launcher-update", "Launcher update", f"Mengunduh {label}...", done, total)

    def _download_done(self, path):
        self.ctx.finish_activity("launcher-update", "Paket update selesai diunduh.")
        self.install_button.setEnabled(True); self.check_button.setEnabled(True)
        file_path = Path(path)
        self.status.setText(f"Unduhan selesai: {file_path.name}")
        if file_path.suffix.lower() == ".exe" and os.name == "nt":
            try:
                subprocess.Popen([str(file_path)], cwd=str(file_path.parent), close_fds=True, coco_show=True)
                self.status.setText("Installer dibuka. Launcher akan ditutup agar file dapat diperbarui.")
                QTimer.singleShot(250, QApplication.instance().quit)
            except OSError as exc:
                self.status.setText(f"Tidak dapat membuka installer: {exc}")
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(file_path)))
            self.status.setText("Paket update dibuka. Ikuti pemasang platform untuk menyelesaikan update.")

    def _download_failed(self, message):
        self.ctx.finish_activity("launcher-update", f"Unduhan update gagal: {message}")
        self.install_button.setEnabled(True); self.check_button.setEnabled(True)
        self.status.setText(f"Unduhan gagal: {message}")


class ExportSyncDialog(QDialog):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._worker = None
        self.setWindowTitle("Ekspor Sync")
        self.setMinimumSize(560, 420)
        v = QVBoxLayout(self); v.setContentsMargins(22, 18, 22, 18); v.setSpacing(12)
        intro = QLabel("Buat paket .zip untuk dipindahkan ke HP/perangkat lain. Akun hanya "
                       "menyimpan nama & tipe (offline dibuat ulang lokal; Ely.by/Microsoft "
                       "perlu login ulang di perangkat tujuan). Mod dari Modrinth disimpan "
                       "sebagai referensi + hash dan diunduh ulang saat impor.")
        intro.setWordWrap(True); intro.setObjectName("subtle"); v.addWidget(intro)
        v.addWidget(QLabel("Instalasi yang disertakan:"))
        self.list = QListWidget()
        for inst in ctx.instances:
            item = QListWidgetItem(f"{inst['name']}   {describe(inst)}")
            item.setData(Qt.ItemDataRole.UserRole, inst["id"])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.list.addItem(item)
        if not ctx.instances:
            lbl = QLabel("Belum ada instalasi. Buat instalasi dulu di tab Installations.")
            lbl.setObjectName("subtle"); v.addWidget(lbl)
        v.addWidget(self.list, 1)
        self.saves_chk = QCheckBox("Sertakan folder saves/ (dunia)")
        self.config_chk = QCheckBox("Sertakan folder config/")
        v.addWidget(self.saves_chk); v.addWidget(self.config_chk)
        self.status = QLabel(""); self.status.setWordWrap(True); self.status.setObjectName("subtle")
        self.bar = QProgressBar(); self.bar.hide()
        v.addWidget(self.status); v.addWidget(self.bar)
        row = QHBoxLayout()
        self.export_btn = QPushButton("Pilih tujuan & ekspor…"); self.export_btn.setObjectName("primary")
        self.export_btn.setEnabled(bool(ctx.instances))
        self.export_btn.clicked.connect(self._start)
        self.cancel_btn = QPushButton("Batalkan"); self.cancel_btn.hide()
        self.cancel_btn.clicked.connect(lambda: self._worker and self._worker.request_cancel())
        self.log_btn = QPushButton("Lihat Log"); self.log_btn.hide()
        self.log_btn.clicked.connect(self._open_log)
        close_btn = QPushButton("Tutup"); close_btn.clicked.connect(self.reject)
        row.addWidget(self.export_btn); row.addWidget(self.cancel_btn); row.addWidget(self.log_btn)
        row.addStretch(1); row.addWidget(close_btn)
        v.addLayout(row)

    def _selected(self):
        ids = {self.list.item(i).data(Qt.ItemDataRole.UserRole)
               for i in range(self.list.count())
               if self.list.item(i).checkState() == Qt.CheckState.Checked}
        return [i for i in self.ctx.instances if i["id"] in ids]

    def _start(self):
        selected = self._selected()
        if not selected:
            self.status.setText("Pilih minimal satu instalasi.")
            return
        default_name = f"CxW-Sync-{datetime.now():%Y%m%d}.zip"
        dest, _ = QFileDialog.getSaveFileName(self, "Simpan paket sync", default_name, "CxW Sync (*.zip)")
        if not dest:
            return
        ctx = self.ctx
        fn = lambda progress, cancel: sync_package.export_sync(  # noqa: E731
            dest, selected, ctx.settings.data, ctx.accounts.accounts, ctx.game_dir,
            self.saves_chk.isChecked(), self.config_chk.isChecked(), progress, cancel)
        self.export_btn.setEnabled(False); self.cancel_btn.show(); self.log_btn.hide(); self.bar.show()
        self.status.setText(f"Menulis {dest}…")
        self._worker = SyncWorker(fn, self)
        self._worker.progress.connect(self._progress)
        self._worker.done.connect(lambda p: self._finished(p, dest))
        self._worker.failed.connect(self._failed)
        self._worker.start()

    def _progress(self, done, total, text):
        if total > 0:
            self.bar.setRange(0, total); self.bar.setValue(done)
        else:
            self.bar.setRange(0, 0)
        if text:
            self.status.setText(text)

    def _finished(self, _result, dest):
        self.bar.setRange(0, 100); self.bar.setValue(100)
        self.cancel_btn.setEnabled(False)
        self.status.setText(f"Selesai: {dest}")
        self.ctx.log.emit(f"[sync] paket ekspor dibuat: {dest}")
        QMessageBox.information(self, "Ekspor Sync selesai", f"Paket sync tersimpan di:\n{dest}")

    def _failed(self, message):
        self.cancel_btn.setEnabled(False)
        self.bar.hide(); self.export_btn.setEnabled(True)
        self.status.setText(f"Ekspor gagal: {message}")
        self.log_btn.show()
        self.ctx.log.emit(f"[sync] ekspor gagal: {message}")

    def _open_log(self):
        self.hide()
        win = self.window()
        if hasattr(win, "stack"):
            win.stack.setCurrentIndex(7)


class ImportSyncDialog(QDialog):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._worker = None
        self._preview = None
        self._zip_path = None
        self._conflict_combos = {}
        self.setWindowTitle("Impor Sync")
        self.setMinimumSize(620, 480)
        v = QVBoxLayout(self); v.setContentsMargins(22, 18, 22, 18); v.setSpacing(12)
        intro = QLabel("Pilih paket .zip dari Ekspor Sync. Isi akan divalidasi dan ditampilkan "
                       "dulu sebelum dipasang. Nama instalasi yang bentrok bisa diganti nama, "
                       "ditimpakan, atau dilewati.")
        intro.setWordWrap(True); intro.setObjectName("subtle"); v.addWidget(intro)
        self.pick_btn = QPushButton("Pilih file .zip…"); self.pick_btn.setObjectName("primary")
        self.pick_btn.clicked.connect(self._pick)
        v.addWidget(self.pick_btn)
        self.preview_box = QVBoxLayout()
        self.preview_label = QLabel("Belum ada paket dipilih.")
        self.preview_label.setWordWrap(True); self.preview_label.setObjectName("subtle")
        self.preview_box.addWidget(self.preview_label)
        self.instance_list = QListWidget(); self.instance_list.setMinimumHeight(150)
        self.preview_box.addWidget(self.instance_list, 1)
        self.accounts_label = QLabel(""); self.accounts_label.setWordWrap(True)
        self.settings_label = QLabel(""); self.settings_label.setObjectName("subtle")
        self.preview_box.addWidget(self.accounts_label); self.preview_box.addWidget(self.settings_label)
        v.addLayout(self.preview_box, 1)
        self.status = QLabel(""); self.status.setWordWrap(True); self.status.setObjectName("subtle")
        self.bar = QProgressBar(); self.bar.hide()
        v.addWidget(self.status); v.addWidget(self.bar)
        row = QHBoxLayout()
        self.import_btn = QPushButton("Impor"); self.import_btn.setObjectName("primary")
        self.import_btn.setEnabled(False); self.import_btn.clicked.connect(self._start_import)
        self.cancel_btn = QPushButton("Batalkan"); self.cancel_btn.hide()
        self.cancel_btn.clicked.connect(lambda: self._worker and self._worker.request_cancel())
        self.log_btn = QPushButton("Lihat Log"); self.log_btn.hide()
        self.log_btn.clicked.connect(self._open_log)
        close_btn = QPushButton("Tutup"); close_btn.clicked.connect(self.reject)
        row.addWidget(self.import_btn); row.addWidget(self.cancel_btn); row.addWidget(self.log_btn)
        row.addStretch(1); row.addWidget(close_btn)
        v.addLayout(row)

    def _pick(self):
        path, _ = QFileDialog.getOpenFileName(self, "Pilih paket sync", "", "CxW Sync (*.zip)")
        if not path:
            return
        self._zip_path = path
        self.pick_btn.setEnabled(False); self.bar.show(); self.bar.setRange(0, 0)
        self.status.setText("Memvalidasi paket…")
        self._worker = SyncWorker(lambda p, c: sync_package.inspect_package(path), self)
        self._worker.progress.connect(lambda d, t, txt: self.status.setText(txt or "Memvalidasi paket…"))
        self._worker.done.connect(self._preview_loaded)
        self._worker.failed.connect(self._failed)
        self._worker.start()

    def _preview_loaded(self, preview):
        self._preview = preview
        self.bar.hide(); self.pick_btn.setEnabled(True)
        man = preview["manifest"]
        self.preview_label.setText(
            f"Paket oleh CxW {man.get('launcherVersion', '?')} · {man.get('platform', '?')} · "
            f"dibuat {str(man.get('createdAt', ''))[:19].replace('T', ' ')} · "
            f"{preview['entryCount']} file · {preview['totalBytes'] / (1024 * 1024):.1f} MB")
        self.instance_list.clear(); self._conflict_combos = {}
        existing = {i["name"].lower(): i for i in self.ctx.instances}
        for entry in preview["instances"]:
            data = entry["data"]
            counts = ", ".join(f"{len(data.get(k) or [])} {k}" for k in sync_package.CONTENT_KINDS
                               if data.get(k))
            text = f"{data.get('name')} — MC {data.get('mcVersion')} · {data.get('loader')}" + (f" · {counts}" if counts else "")
            row_widget = QWidget(); lay = QHBoxLayout(row_widget); lay.setContentsMargins(4, 2, 4, 2)
            lay.addWidget(QLabel(text), 1)
            combo = QComboBox()
            combo.addItem("Ganti nama otomatis", "rename")
            combo.addItem("Timpa yang lama", "overwrite")
            combo.addItem("Lewati", "skip")
            clashes = str(data.get("name", "")).lower() in existing
            combo.setEnabled(clashes)
            combo.setToolTip("Nama bentrok dengan instalasi yang sudah ada." if clashes else "Tidak ada bentrok nama.")
            lay.addWidget(combo)
            item = QListWidgetItem(); item.setSizeHint(QSize(0, 40))
            self.instance_list.addItem(item); self.instance_list.setItemWidget(item, row_widget)
            self._conflict_combos[str(data.get("name", ""))] = combo
        acc_lines = []
        for a in preview["accounts"]:
            note = "dibuat ulang lokal" if a["type"] == "offline" else "perlu login ulang di perangkat ini"
            acc_lines.append(f"• {a['username']} ({a['type']}) — {note}")
        self.accounts_label.setText("Akun dalam paket:\n" + "\n".join(acc_lines) if acc_lines else "Tidak ada akun dalam paket.")
        keys = ", ".join(sorted(preview["settings"].keys()))
        self.settings_label.setText(f"Setting yang akan diterapkan: {keys or 'tidak ada'}")
        self.import_btn.setEnabled(True)
        self.status.setText("Paket valid. Periksa isi, lalu klik Impor.")

    def _start_import(self):
        if not self._preview:
            return
        choices = {name: combo.currentData() for name, combo in self._conflict_combos.items()}
        existing = {i["name"].lower(): (i, Path(self.ctx.game_dir(i))) for i in self.ctx.instances}
        zip_path = self._zip_path
        fn = lambda progress, cancel: sync_package.import_sync(  # noqa: E731
            zip_path, config.INSTANCES_DIR, existing,
            lambda name: choices.get(name, "rename"), progress, cancel)
        self.import_btn.setEnabled(False); self.pick_btn.setEnabled(False)
        self.cancel_btn.show(); self.log_btn.hide(); self.bar.show(); self.bar.setRange(0, 0)
        self.status.setText("Mengimpor…")
        self._worker = SyncWorker(fn, self)
        self._worker.progress.connect(self._progress)
        self._worker.done.connect(self._import_finished)
        self._worker.failed.connect(self._failed)
        self._worker.start()

    def _progress(self, done, total, text):
        if total > 0:
            self.bar.setRange(0, total); self.bar.setValue(done)
        else:
            self.bar.setRange(0, 0)
        if text:
            self.status.setText(text)

    def _import_finished(self, result):
        self.bar.setRange(0, 100); self.bar.setValue(100)
        self.cancel_btn.setEnabled(False)
        ctx = self.ctx
        imported_names, relogin = [], []
        for action in result["actions"]:
            if action["action"] == "skip":
                continue
            if action["action"] == "overwrite" and action.get("replacedId"):
                ctx.instances = [i for i in ctx.instances if i["id"] != action["replacedId"]]
            ctx.instances.append(action["record"])
            imported_names.append(action["finalName"])
        if imported_names:
            ctx.save_instances()
            ctx.select(action_record_id(ctx, imported_names[0]))
        for key, value in result["settings"].items():
            ctx.settings.set(key, value)
        if result["settings"]:
            ctx.settings.save()
        for acc in result["accounts"]:
            if acc["type"] == "offline":
                exists = any(a["type"] == "offline" and a["username"] == acc["username"]
                             for a in ctx.accounts.accounts)
                if not exists:
                    try:
                        ctx.accounts.add(launcher_auth.offline_login(acc["username"]))
                    except launcher_auth.AuthError as exc:
                        relogin.append(f"{acc['username']}: {exc}")
            else:
                relogin.append(f"{acc['username']} ({acc['type']})")
        if result["accounts"]:
            ctx.account_changed.emit()
        summary = [f"Instalasi diimpor: {', '.join(imported_names) or 'tidak ada'}"]
        if relogin:
            summary.append("Akun yang perlu login ulang di perangkat ini: " + ", ".join(relogin))
        if result["errors"]:
            summary.append("Catatan:\n" + "\n".join(result["errors"][:8]))
            for err in result["errors"]:
                ctx.log.emit(f"[sync] {err}")
        self.status.setText("\n".join(summary))
        ctx.log.emit(f"[sync] impor selesai: {imported_names}")
        QMessageBox.information(self, "Impor Sync selesai", "\n".join(summary))

    def _failed(self, message):
        self.bar.hide(); self.pick_btn.setEnabled(True); self.import_btn.setEnabled(bool(self._preview))
        self.cancel_btn.setEnabled(False)
        self.status.setText(f"Gagal: {message}")
        self.log_btn.show()
        self.ctx.log.emit(f"[sync] impor gagal: {message}")

    def _open_log(self):
        self.hide()
        win = self.window()
        if hasattr(win, "stack"):
            win.stack.setCurrentIndex(7)


def action_record_id(ctx, final_name):
    inst = next((i for i in ctx.instances if i["name"] == final_name), None)
    return inst["id"] if inst else ""


class SettingsPage(QWidget):
    open_log_requested = pyqtSignal()

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.setObjectName("content")
        v = QVBoxLayout(self); v.setContentsMargins(32, 24, 32, 24); v.setSpacing(14)
        h = QLabel("Settings"); h.setObjectName("h1"); v.addWidget(h)
        self.pages = QTabWidget(); v.addWidget(self.pages, 1)
        general = QWidget(); gv = QVBoxLayout(general); gv.setContentsMargins(18, 18, 18, 18)
        form = QFormLayout(); form.setSpacing(12)
        s = ctx.settings
        self.mc_dir = QLineEdit(s.get("minecraft_dir", "")); self.mc_dir.setPlaceholderText(s.minecraft_dir)
        br = QPushButton("Browse..."); br.clicked.connect(self._browse)
        mr = QHBoxLayout(); mr.addWidget(self.mc_dir, 1); mr.addWidget(br)
        form.addRow("Folder .minecraft", mr)
        self.ram = QComboBox()
        for gb in (2, 3, 4, 6, 8, 12, 16):
            self.ram.addItem(f"{gb} GB", gb * 1024)
        self.ram.setCurrentIndex(max(0, self.ram.findData(int(s.get("default_ram_mb")))))
        form.addRow("RAM default", self.ram)
        self.keep = QCheckBox("Biarkan launcher terbuka saat game berjalan"); self.keep.setChecked(bool(s.get("keep_launcher_open")))
        self.auto_java = QCheckBox("Download Java otomatis saat diperlukan untuk menjalankan game")
        self.auto_java.setChecked(bool(s.get("auto_download_java")))
        form.addRow("", self.keep); form.addRow("", self.auto_java)
        gv.addLayout(form)
        self.java_fetch_btn = QPushButton("Unduh semua runtime Java (8 · 11 · 16 · 17 · 21 · 25 · 26)")
        self.java_fetch_btn.setObjectName("ghost"); self.java_fetch_btn.setFixedWidth(430)
        self.java_fetch_btn.setToolTip("Mengunduh Eclipse Temurin JRE untuk setiap versi Java yang didukung ke folder runtimes; runtime yang sudah sesuai dilewati.")
        self.java_fetch_btn.clicked.connect(self._download_all_runtimes)
        gv.addWidget(self.java_fetch_btn)
        sync_title = QLabel("SINKRONISASI HP ↔ PC"); sync_title.setObjectName("aboutSection")
        gv.addWidget(sync_title)
        sync_row = QHBoxLayout(); sync_row.setSpacing(8)
        self.sync_export_btn = QPushButton("Ekspor Sync…")
        self.sync_export_btn.setObjectName("ghost"); self.sync_export_btn.setFixedWidth(180)
        self.sync_export_btn.clicked.connect(self._export_sync)
        self.sync_import_btn = QPushButton("Impor Sync…")
        self.sync_import_btn.setObjectName("ghost"); self.sync_import_btn.setFixedWidth(180)
        self.sync_import_btn.clicked.connect(self._import_sync)
        sync_row.addWidget(self.sync_export_btn); sync_row.addWidget(self.sync_import_btn); sync_row.addStretch(1)
        gv.addLayout(sync_row)
        open_log = QPushButton("Open game output log")
        open_log.setObjectName("ghost")
        open_log.setFixedWidth(220)
        open_log.clicked.connect(self.open_log_requested.emit)
        gv.addWidget(open_log)
        gv.addStretch(1)
        self.pages.addTab(general, "General")

        self.pages.addTab(UpdatePage(ctx), "Updates")

        accounts = QWidget(); av = QVBoxLayout(accounts); av.setContentsMargins(18, 18, 18, 18); av.setSpacing(12)
        self.account_list = QListWidget(); self.account_list.setMinimumHeight(180); av.addWidget(self.account_list, 1)
        account_buttons = QHBoxLayout()
        add_account = QPushButton("Add account"); add_account.setObjectName("primary")
        remove_account = QPushButton("Remove selected"); remove_account.setObjectName("danger")
        add_account.clicked.connect(self._add_account); remove_account.clicked.connect(self._remove_account)
        account_buttons.addWidget(add_account); account_buttons.addWidget(remove_account); account_buttons.addStretch(1)
        av.addLayout(account_buttons)
        skin_head = QLabel("Offline profile skin (PNG 64×64 or 64×32)"); skin_head.setObjectName("h2")
        av.addWidget(skin_head)
        self.offline_skin = QLineEdit(s.get("offline_skin_path", "")); self.offline_skin.setPlaceholderText("Optional custom skin for offline accounts")
        skin_row = QHBoxLayout(); skin_row.addWidget(self.offline_skin, 1)
        skin_browse = QPushButton("Browse..."); skin_browse.clicked.connect(self._browse_skin); skin_row.addWidget(skin_browse)
        av.addLayout(skin_row)
        self.pages.addTab(accounts, "Accounts")

        about = QWidget(); bv = QVBoxLayout(about); bv.setContentsMargins(18, 18, 18, 18); bv.setSpacing(14)

        def about_card():
            card = QFrame(); card.setObjectName("card")
            layout = QVBoxLayout(card); layout.setContentsMargins(20, 16, 20, 16); layout.setSpacing(10)
            return card, layout

        def section_label(card_layout, text):
            lbl = QLabel(text); lbl.setObjectName("aboutSection"); card_layout.addWidget(lbl)
            return lbl

        # Header: app icon, name, version, build date, OS + architecture.
        identity = QFrame(); identity.setObjectName("card")
        identity_row = QHBoxLayout(identity); identity_row.setContentsMargins(20, 18, 20, 18); identity_row.setSpacing(18)
        brand_icon = QLabel(); brand_icon.setPixmap(icon("creeper").pixmap(76, 76))
        identity_text = QVBoxLayout(); identity_text.setSpacing(4)
        about_title = QLabel(config.APP_NAME); about_title.setObjectName("h1")
        version = QLabel(f"Version {config.APP_VERSION}"); version.setObjectName("subtle")
        build_info = QLabel(f"Build {app_build_date()}  ·  {os_arch_label()}"); build_info.setObjectName("subtle")
        identity_text.addWidget(about_title); identity_text.addWidget(version)
        identity_text.addWidget(build_info); identity_text.addStretch(1)
        identity_row.addWidget(brand_icon); identity_row.addLayout(identity_text, 1)
        bv.addWidget(identity)

        # Developer + social links (Simple Icons glyphs, brand colors).
        developer_card, dev_layout = about_card()
        section_label(dev_layout, "DEVELOPER")
        developer = QLabel("CoCo X Who?"); developer.setObjectName("h2"); dev_layout.addWidget(developer)
        dev_layout.addWidget(about_link_button("tiktok", "TikTok  ·  @cocoxwho", "https://tiktok.com/@cocoxwho"))
        dev_layout.addWidget(about_link_button("youtube", "YouTube  ·  @cocoxwho", "https://youtube.com/@cocoxwho"))
        bv.addWidget(developer_card)

        # Contact links.
        contact_card, contact_layout = about_card()
        section_label(contact_layout, "CONTACT")
        contact_layout.addWidget(about_link_button(
            "gmail", "Email  ·  cocoxwho@gmail.com", "mailto:cocoxwho@gmail.com"))
        contact_layout.addWidget(about_link_button(
            "whatsapp", "WhatsApp  ·  +62 887-7028-554", "https://wa.me/628877028554"))
        bv.addWidget(contact_card)

        # Licenses: tabbed scrollable viewer (monospace), read from the
        # PyInstaller bundle when frozen, from the repo root from source.
        licenses_card, lic_layout = about_card()
        section_label(lic_layout, "LICENSES")
        summary = QLabel("GPL-3.0-only • Android component LGPL-3.0"); summary.setObjectName("aboutSummary")
        lic_layout.addWidget(summary)
        attribution = QLabel(
            "Komponen Android berbasis PojavLauncher/Amethyst (LGPL-3.0); pemberitahuan "
            "copyright asli mereka tetap dipertahankan di COPYING.LESSER dan THIRD_PARTY_LICENSES.md.")
        attribution.setObjectName("subtle"); attribution.setWordWrap(True); lic_layout.addWidget(attribution)
        self.license_view = QPlainTextEdit(); self.license_view.setObjectName("licenseView")
        self.license_view.setReadOnly(True); self.license_view.setFont(monospace_font(12))
        self.license_view.setMinimumHeight(260); self.license_view.setPlainText(load_license_text("LICENSE"))
        lic_tabs = QHBoxLayout(); lic_tabs.setSpacing(8)
        self._license_group = QButtonGroup(self); self._license_group.setExclusive(True)
        for filename in LICENSE_FILES:
            tab = QPushButton(filename); tab.setObjectName("licenseTab"); tab.setCheckable(True)
            tab.setCursor(Qt.CursorShape.PointingHandCursor)
            tab.clicked.connect(lambda _=False, n=filename: self.license_view.setPlainText(load_license_text(n)))
            self._license_group.addButton(tab); lic_tabs.addWidget(tab)
        lic_tabs.addStretch(1)
        self._license_group.buttons()[0].setChecked(True)
        lic_layout.addLayout(lic_tabs); lic_layout.addWidget(self.license_view)
        bv.addWidget(licenses_card)

        disclaimer = QLabel(
            "CxW Launcher adalah proyek komunitas independen dan bukan produk resmi "
            "Minecraft/Mojang/Microsoft.")
        disclaimer.setObjectName("subtle"); disclaimer.setWordWrap(True); bv.addWidget(disclaimer)
        data = QLabel(f"Launcher data folder: {config.BASE_DIR}"); data.setObjectName("subtle")
        bv.addWidget(data); bv.addStretch(1)
        self.pages.addTab(scroll_wrap(about), "About")
        ctx.account_changed.connect(self._refresh_accounts)
        self._refresh_accounts()
        save = QPushButton("Simpan pengaturan"); save.setObjectName("primary"); save.clicked.connect(self._save)
        self.msg = QLabel(""); self.msg.setObjectName("subtle")
        row = QHBoxLayout(); row.addWidget(save); row.addWidget(self.msg); row.addStretch(1)
        v.addLayout(row)
    def _download_all_runtimes(self):
        if getattr(self, "_java_worker", None) is not None and self._java_worker.isRunning():
            return
        self.java_fetch_btn.setEnabled(False)
        self.ctx.report_activity("java-runtimes", "Java runtimes", "Menyiapkan semua runtime Java…")
        worker = JavaRuntimesWorker(self)
        worker.progress.connect(lambda d, t, label: self.ctx.report_activity("java-runtimes", "Java runtimes", label, d, t))
        worker.done.connect(lambda majors: (
            self.ctx.finish_activity("java-runtimes", f"Runtime Java siap: {majors}."),
            self.java_fetch_btn.setEnabled(True),
            self.ctx.log.emit(f"[java] semua runtime siap: {majors}")))
        worker.failed.connect(lambda m: (
            self.ctx.finish_activity("java-runtimes", f"Gagal: {m}"),
            self.java_fetch_btn.setEnabled(True),
            self.ctx.log.emit(f"[java] gagal menyiapkan runtime: {m}")))
        self._java_worker = worker
        worker.start()

    def _export_sync(self):
        self._sync_dialog = ExportSyncDialog(self.ctx, self.window())
        self._sync_dialog.exec()

    def _import_sync(self):
        self._sync_dialog = ImportSyncDialog(self.ctx, self.window())
        self._sync_dialog.exec()

    def _browse(self):
        p = QFileDialog.getExistingDirectory(self, "Pilih folder .minecraft")
        if p:
            self.mc_dir.setText(p)

    def _browse_skin(self):
        p, _ = QFileDialog.getOpenFileName(self, "Choose offline skin", self.offline_skin.text(), "PNG skin (*.png)")
        if p:
            image = QImage(p)
            if image.isNull() or (image.width(), image.height()) not in ((64, 64), (64, 32)):
                QMessageBox.warning(self, "Invalid skin", "Skin must be a PNG sized 64×64 or 64×32 pixels.")
                return
            self.offline_skin.setText(p)

    def _refresh_accounts(self):
        self.account_list.clear()
        for account in self.ctx.accounts.accounts:
            label = f"{account['username']}  ·  {launcher_auth.TYPE_LABELS.get(account['type'], account['type'])}"
            if account['id'] == self.ctx.accounts.active_id:
                label += "  ·  Active"
            item = QListWidgetItem(label); item.setData(Qt.ItemDataRole.UserRole, account['id'])
            self.account_list.addItem(item)

    def _add_account(self):
        dialog = LoginDialog(self.ctx, self)
        if dialog.exec() and dialog.account:
            self.ctx.accounts.add(dialog.account)
            self.ctx.account_changed.emit()

    def _remove_account(self):
        item = self.account_list.currentItem()
        if not item:
            return
        account_id = item.data(Qt.ItemDataRole.UserRole)
        account = next((a for a in self.ctx.accounts.accounts if a['id'] == account_id), None)
        if account and QMessageBox.question(self, "Remove account", f"Remove {account['username']} from this launcher?") == QMessageBox.StandardButton.Yes:
            self.ctx.accounts.remove(account_id)
            self.ctx.account_changed.emit()

    def _save(self):
        s = self.ctx.settings
        s.set("minecraft_dir", self.mc_dir.text().strip())
        s.set("default_ram_mb", self.ram.currentData()); s.set("keep_launcher_open", self.keep.isChecked())
        s.set("auto_download_java", self.auto_java.isChecked())
        s.set("offline_skin_path", self.offline_skin.text().strip())
        s.save()
        self.msg.setText("Tersimpan.")
        self.ctx.account_changed.emit()


class LogPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.setObjectName("content")
        self.ctx = ctx
        v = QVBoxLayout(self); v.setContentsMargins(24, 18, 24, 18); v.setSpacing(10)
        top = QHBoxLayout()
        h = QLabel("Game Output Log"); h.setObjectName("h1")
        stop = QPushButton("Stop game"); stop.setObjectName("danger"); stop.clicked.connect(ctx.stop_game)
        clear = QPushButton("Bersihkan"); copy = QPushButton("Salin"); save = QPushButton("Simpan...")
        top.addWidget(h); top.addStretch(1)
        for b in (stop, clear, copy, save):
            top.addWidget(b)
        self.text = QPlainTextEdit(); self.text.setObjectName("log"); self.text.setReadOnly(True)
        self.text.setMaximumBlockCount(8000); self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        clear.clicked.connect(self.text.clear)
        copy.clicked.connect(lambda: QApplication.clipboard().setText(self.text.toPlainText()))
        save.clicked.connect(self._save)
        v.addLayout(top); v.addWidget(self.text, 1)
        ctx.log.connect(self.append)

    def append(self, line):
        stamped = f"[{time.strftime('%H:%M:%S')}] {line}"
        self.text.appendPlainText(stamped)
        try:
            path = config.BASE_DIR / "logs" / "launcher.log"
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as stream:
                stream.write(stamped + "\n")
        except OSError:
            pass

    def _save(self):
        p, _ = QFileDialog.getSaveFileName(self, "Simpan log", "game-log.txt", "Teks (*.txt)")
        if p:
            Path(p).write_text(self.text.toPlainText(), encoding="utf-8")


class WhatsNewPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.setObjectName("content")
        self.ctx = ctx
        inner = QWidget(); v = QVBoxLayout(inner); v.setContentsMargins(32, 24, 32, 24)
        h = QLabel("What's New"); h.setObjectName("h1")
        sub = QLabel("Berita terbaru dari Mojang Studios"); sub.setObjectName("subtle")
        self.feed = NewsFeed()
        v.addWidget(h); v.addWidget(sub); v.addSpacing(10); v.addWidget(self.feed); v.addStretch(1)
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.addWidget(scroll_wrap(inner))
        ctx.content_loaded.connect(self.refresh)
        self.refresh()

    def refresh(self):
        self.feed.set_entries(filter_news(entries_of(self.ctx.content.get("news")), "home"), 20)


class ExternalEditionTab(QWidget):
    """Landing page for titles this launcher cannot execute."""
    def __init__(self, title, banner, store_url, description="",
                 accent=ui_styles.GOLD, accent_edge=ui_styles.GOLD_DARK):
        super().__init__()
        inner = QWidget(); v = QVBoxLayout(inner); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(0)
        hero = HeroBanner(title.upper(), launcher_hero_height())
        wallpaper = {"dungeons2-reference.png": "wallp/dungeons2.png",
                     "dungeons-reference.png": "wallp/dungeons.png",
                     "legends-reference.png": "wallp/legends.png"}.get(banner, "wallp/dungeons.png")
        hero.set_pixmap(QPixmap(config.resource_path(wallpaper)))
        v.addWidget(hero)

        bar = QWidget(); bar.setObjectName("playBar")
        row = QHBoxLayout(bar); row.setContentsMargins(24, 12, 24, 12); row.setSpacing(16)
        logo_name = {"dungeons2-reference.png": "dungeons2", "dungeons-reference.png": "dungeons",
                     "legends-reference.png": "legends"}.get(banner, "dungeons")
        logo = QLabel(); logo.setPixmap(icon(logo_name).pixmap(48, 48))
        name = QLabel(title); name.setObjectName("h2")
        unavailable = QPushButton("Not compatible with this Launcher")
        unavailable.setObjectName("playBtn"); unavailable.setFixedSize(300, 48)
        unavailable.setToolTip("This title cannot be launched by CxW Launcher.")
        unavailable.setEnabled(False)
        unavailable.setStyleSheet(
            ui_styles.play_button_style(accent, accent_edge)
            + f"\nQPushButton#playBtn:disabled{{background:{accent};color:#FFFFFF;border-color:{accent_edge};}}")
        store = QPushButton("Official page  ↗"); store.setObjectName("ghost")
        store.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(store_url)))
        row.addWidget(logo); row.addWidget(name); row.addStretch(1)
        row.addWidget(unavailable); row.addWidget(store)
        v.addWidget(bar)
        copy = QLabel(description); copy.setWordWrap(True); copy.setObjectName("subtle")
        copy.setContentsMargins(28, 24, 28, 24)
        v.addWidget(copy); v.addStretch(1)
        layout = QVBoxLayout(self); layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(scroll_wrap(inner), 1)


class HorizonWorker(QThread):
    """Download + prepare Minecraft: Rust Edition (Horizon) di background."""
    progress = pyqtSignal(int, int, str)
    log_line = pyqtSignal(str)
    done = pyqtSignal(object)
    failed = pyqtSignal(str)
    cancelled = pyqtSignal()

    def __init__(self, mc_dir, full_download, parent=None):
        super().__init__(parent)
        self.mc_dir = mc_dir
        self.full_download = full_download
        self.cancel_event = threading.Event()

    def run(self):
        def prog(done, total, text=""):
            self.progress.emit(int(done), int(total), str(text))
        try:
            info = {}
            if self.full_download:
                info = launcher_core.download_horizon(prog, self.cancel_event)
            launcher_core.ensure_horizon_prepared(self.mc_dir, prog, self.cancel_event, self.log_line.emit)
            self.done.emit(info)
        except launcher_core.JavaDownloadCancelled:
            self.cancelled.emit()
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e) or e.__class__.__name__)


class RustEditionTab(QWidget):
    """Minecraft: Rust Edition (Horizon) — download the official game archive
    from Horizon's GitHub releases, prepare it from the user's own Minecraft
    26.3 copy, and run horizon-client directly (no Horizon launcher, no JVM)."""
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._rust_process = None
        self._worker = None
        self._launch_after = False
        self._rust_branded = False
        self._rust_log_path = Path(config.BASE_DIR) / "rust-edition.log"
        self._rust_monitor = QTimer(self)
        self._rust_monitor.setInterval(300)
        self._rust_monitor.timeout.connect(self._check_rust_process)
        inner = QWidget(); v = QVBoxLayout(inner); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(0)
        hero = HeroBanner("MINECRAFT: RUST EDITION", launcher_hero_height())
        hero.set_pixmap(QPixmap(config.resource_path(EDITION_BANNERS["rust"])))
        showcase = QWidget(); showcase_lay = QGridLayout(showcase)
        showcase_lay.setContentsMargins(0, 0, 0, 0); showcase_lay.setSpacing(0)
        showcase_lay.addWidget(hero, 0, 0)
        promo = QFrame(); promo.setObjectName("heroPromo"); promo.setFixedWidth(300)
        promo.setFrameShape(QFrame.Shape.StyledPanel)
        promo.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        pv = QVBoxLayout(promo); pv.setContentsMargins(22, 20, 22, 18); pv.setSpacing(10)
        promo_label = QLabel("MINECRAFT: RUST EDITION"); promo_label.setObjectName("promoEyebrow")
        promo_title = QLabel("Rewritten in Rust"); promo_title.setObjectName("h2"); promo_title.setWordWrap(True)
        promo_detail = QLabel("Minecraft 26.3 rewritten in Rust — one native executable, no JVM.")
        promo_detail.setObjectName("subtle"); promo_detail.setWordWrap(True)
        pv.addWidget(promo_label); pv.addWidget(promo_title); pv.addWidget(promo_detail)
        overlay = QWidget()
        overlay_lay = QHBoxLayout(overlay); overlay_lay.setContentsMargins(16, 16, 16, 0); overlay_lay.setSpacing(0)
        overlay_lay.addStretch(1); overlay_lay.addWidget(promo)
        showcase_lay.addWidget(overlay, 0, 0, Qt.AlignmentFlag.AlignTop)
        v.addWidget(showcase)

        bar = QWidget(); bar.setObjectName("playBar")
        row = QGridLayout(bar); row.setContentsMargins(24, 12, 24, 12); row.setHorizontalSpacing(14)
        logo = QLabel(); logo.setPixmap(instance_qicon("grass_block").pixmap(48, 48))
        info = QVBoxLayout()
        title = QLabel(config.JAVA_RUST_REWRITE_NAME); title.setObjectName("h2"); title.setWordWrap(True)
        self.status = QLabel(""); self.status.setObjectName("subtle")
        self.status.setWordWrap(True); self.status.setMaximumWidth(420)
        info.addWidget(title); info.addWidget(self.status)
        left = QWidget(); left_row = QHBoxLayout(left); left_row.setContentsMargins(0, 0, 0, 0); left_row.setSpacing(12)
        left_row.addWidget(logo); left_row.addLayout(info, 1)
        self.play = QPushButton("Play"); self.play.setObjectName("playBtn"); self.play.setFixedSize(220, 48)
        self.play.setStyleSheet(ui_styles.play_button_style(ui_styles.GREEN, ui_styles.GREEN_DARK))
        self.play.clicked.connect(self._play)
        left.setMinimumWidth(250)
        right = QWidget(); right.setMinimumWidth(250)
        right_row = QHBoxLayout(right); right_row.setContentsMargins(0, 0, 0, 0); right_row.setSpacing(8)
        self.download_btn = QPushButton("Unduh Minecraft: Rust Edition…"); self.download_btn.setObjectName("ghost")
        self.download_btn.setToolTip("Unduh Minecraft: Rust Edition resmi dari GitHub, verifikasi SHA-256, lalu siapkan dari Minecraft 26.3 milikmu.")
        self.download_btn.clicked.connect(self._download_or_cancel)
        folder_btn = QPushButton("Buka folder"); folder_btn.setObjectName("ghost")
        folder_btn.setToolTip(str(launcher_core.HORIZON_DIR))
        folder_btn.clicked.connect(lambda: open_folder(launcher_core.HORIZON_DIR))
        choose = QPushButton("Pilih build lain…"); choose.setObjectName("ghost")
        choose.clicked.connect(self._choose)
        right_row.addStretch(1); right_row.addWidget(folder_btn); right_row.addWidget(choose); right_row.addWidget(self.download_btn)
        row.setColumnStretch(0, 1); row.setColumnStretch(2, 1)
        row.addWidget(left, 0, 0); row.addWidget(self.play, 0, 1, Qt.AlignmentFlag.AlignCenter)
        row.addWidget(right, 0, 2)
        v.addWidget(bar)

        note = QLabel("Minecraft: Rust Edition adalah Minecraft 26.3 yang ditulis ulang dalam Rust — satu executable native, tanpa JVM. CxW mengunduh build resminya dari GitHub Releases, memverifikasi SHA-256, lalu menyiapkan resource dari salinan Minecraft: Java Edition 26.3 milikmu sendiri (pernah dijalankan sekali; Java 25 diunduh otomatis bila belum ada). Akun aktif CxW (Ely.by/Microsoft/Offline) diteruskan ke game lewat session-file. Bukan produk resmi Mojang/Microsoft.")
        note.setObjectName("subtle"); note.setWordWrap(True); note.setContentsMargins(28, 24, 28, 24)
        v.addWidget(note); v.addStretch(1)
        layout = QVBoxLayout(self); layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(scroll_wrap(inner), 1)
        self._refresh_status()

    def _executable(self):
        # Manual override (settings file) wins; otherwise the downloaded Horizon client.
        configured = Path(self.ctx.settings.get("rust_edition_executable", "")).expanduser()
        if configured.is_file():
            return configured
        return launcher_core.horizon_executable()

    def _refresh_status(self):
        if getattr(self, "_worker", None) is not None and self._worker.isRunning():
            return
        try:
            executable = self._executable()
            runnable = executable is not None and (os.name == "nt" or os.access(executable, os.X_OK))
            status = launcher_core.horizon_status()
        except Exception:  # noqa: BLE001 - status pemeriksaan tidak boleh menggagalkan startup
            self.status.setText("Minecraft: Rust Edition belum siap diperiksa.")
            self.play.setEnabled(False)
            self.play.setText("Not available")
            return
        raw_version = str(status.get("version") or "")
        # Tag rilis bisa berawalan nama distribusi; tampilkan hanya nomor versinya.
        display_version = raw_version.removeprefix("elyhorizon-")
        version = f" {display_version}" if display_version else ""
        # Play is enabled when the client exists (Play then prepares if needed)
        # or when it does not (Play downloads first), except on unsupported platforms.
        supported = bool(launcher_core.horizon_asset_name())
        self.play.setEnabled(supported)
        if not supported:
            self.status.setText("Build Minecraft: Rust Edition belum tersedia untuk platform ini.")
            self.download_btn.setText("Buka GitHub Releases…")
        elif executable is None:
            self.status.setText("Minecraft: Rust Edition belum diunduh. Tekan Play atau Unduh untuk mengambil build resmi dari GitHub.")
            self.download_btn.setText("Unduh Minecraft: Rust Edition…")
        elif not status["prepared"]:
            self.status.setText(f"Terunduh{version} — tekan Play untuk menyiapkan dari Minecraft 26.3 milikmu (Java 25 otomatis).")
            self.download_btn.setText("Perbarui dari GitHub…")
        elif runnable:
            self.status.setText(f"Siap dijalankan{version} · Minecraft 26.3 ditulis ulang dalam Rust · tanpa JVM")
            self.download_btn.setText("Perbarui dari GitHub…")
        else:
            self.status.setText("Executable Minecraft: Rust Edition tidak ditandai dapat dijalankan.")
            self.download_btn.setText("Perbarui dari GitHub…")
        self.status.setToolTip(str(executable) if executable else "")
        self.play.setText("Play" if supported else "Not available")

    def _choose(self):
        path, _ = QFileDialog.getOpenFileName(
            self, f"Pilih executable {config.JAVA_RUST_REWRITE_NAME}", "",
            ("Windows executable (*.exe);;All files (*)" if os.name == "nt"
             else "Native executable (*);;All files (*)"))
        if path:
            self.ctx.settings.set("rust_edition_executable", path)
            self.ctx.settings.save()
            self._refresh_status()

    def _download_or_cancel(self):
        if getattr(self, "_worker", None) is not None and self._worker.isRunning():
            self._worker.cancel_event.set()
            self.status.setText("Membatalkan unduhan…")
            return
        if not launcher_core.horizon_asset_name():
            QDesktopServices.openUrl(QUrl(f"https://github.com/{launcher_core.ELYHORIZON_REPO}/releases"))
            return
        self._start_download(full=self._executable() is None, launch_after=True)

    def _start_download(self, full=True, launch_after=False):
        if getattr(self, "_worker", None) is not None and self._worker.isRunning():
            return
        self._launch_after = launch_after
        self.play.setEnabled(False)
        self.download_btn.setText("Batalkan unduhan")
        self.status.setText("Mengunduh Minecraft: Rust Edition…")
        self._worker = HorizonWorker(self.ctx.settings.minecraft_dir, full, self)
        self._worker.progress.connect(self._on_horizon_progress)
        self._worker.log_line.connect(self.ctx.log.emit)
        self._worker.done.connect(self._on_horizon_done)
        self._worker.failed.connect(self._on_horizon_failed)
        self._worker.cancelled.connect(self._on_horizon_cancelled)
        self._worker.start()

    def _on_horizon_progress(self, done, total, text):
        if text:
            self.status.setText(text)
        if total > 0:
            self.ctx.report_activity("horizon", config.JAVA_RUST_REWRITE_NAME, text, done, total)

    def _on_horizon_done(self, _info):
        self.ctx.finish_activity("horizon", "Minecraft: Rust Edition siap.")
        self._worker = None
        self._refresh_status()
        self.ctx.log.emit("[rust-edition] Horizon terunduh dan disiapkan.")
        if getattr(self, "_launch_after", False):
            self._launch_after = False
            self._play()

    def _on_horizon_failed(self, message):
        self.ctx.finish_activity("horizon", f"Gagal: {message}")
        self._worker = None
        self.status.setText(f"Gagal menyiapkan Minecraft: Rust Edition: {message}")
        self._refresh_status()
        QMessageBox.warning(self, config.JAVA_RUST_REWRITE_NAME, message)

    def _on_horizon_cancelled(self):
        self.ctx.finish_activity("horizon", "Dibatalkan.")
        self._worker = None
        self._launch_after = False
        self.status.setText("Unduhan/penyiapan dibatalkan.")
        self._refresh_status()

    def _play(self):
        if getattr(self, "_worker", None) is not None and self._worker.isRunning():
            return
        if self._rust_process is not None and self._rust_process.poll() is None:
            self.status.setText("Game Rust Edition sedang berjalan.")
            return
        executable = self._executable()
        resources = launcher_core.horizon_resources()
        configured_override = Path(self.ctx.settings.get("rust_edition_executable", "")).expanduser().is_file()
        if executable is None or (not configured_override and resources is None):
            # Belum terunduh / belum disiapkan: unduh Horizon lalu siapkan, lalu jalankan.
            if launcher_core.horizon_asset_name():
                self._start_download(full=executable is None, launch_after=True)
            else:
                self._refresh_status()
            return
        if os.name != "nt" and not os.access(executable, os.X_OK):
            self._refresh_status()
            return
        if configured_override:
            self._launch_client([str(executable)])
            return
        acc = self.ctx.accounts.active
        if acc and acc.get("type") in ("elyby", "microsoft"):
            # Validasi/refresh sesi dulu (background), lalu serahkan ke client
            # lewat --session-file (format Launch API Horizon; Ely.by didukung
            # oleh client Elyhorizon). Token tidak pernah lewat command line.
            self.play.setEnabled(False)
            self.status.setText("Memvalidasi sesi akun…")
            session_path = launcher_core.HORIZON_DIR / "horizon-session.json"

            def _make_session():
                self.ctx.accounts.ensure_valid(acc, config.AZURE_CLIENT_ID)
                return launcher_core.horizon_session_for_account(acc, session_path)

            run_async(_make_session,
                      lambda p: self._launch_client(
                          [str(executable), "--resources", str(resources), "--session-file", str(p)]),
                      self._on_session_failed)
            return
        command = [str(executable), "--resources", str(resources)]
        if acc and acc.get("type") == "offline":
            command += ["--name", acc["username"]]
        self._launch_client(command)

    def _on_session_failed(self, message):
        self.status.setText(f"Sesi akun gagal divalidasi: {message}")
        self.ctx.log.emit(f"[rust-edition] session failed: {message}")
        QMessageBox.warning(self, config.JAVA_RUST_REWRITE_NAME,
                            f"Sesi akun gagal divalidasi:\n{message}")
        self._refresh_status()

    def _launch_client(self, command):
        executable = Path(command[0])
        try:
            self._rust_log_path.parent.mkdir(parents=True, exist_ok=True)
            with self._rust_log_path.open("w", encoding="utf-8") as game_log:
                self._rust_process = subprocess.Popen(
                    command, cwd=str(executable.parent),
                    stdin=subprocess.DEVNULL, stdout=game_log, stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    close_fds=True,
                )
            self.status.setText("Starting Minecraft: Rust Edition…")
            self.ctx.log.emit(f"[rust-edition] started pid={self._rust_process.pid}: {executable}")
            self._rust_branded = False
            self._rust_monitor.start()
        except OSError as exc:
            self._rust_process = None
            self.status.setText("Native game could not be started.")
            QMessageBox.warning(self, config.JAVA_RUST_REWRITE_NAME, f"Tidak dapat membuka game: {exc}")
        finally:
            self.play.setEnabled(True)

    def _check_rust_process(self):
        process = self._rust_process
        if process is None:
            self._rust_monitor.stop()
            return
        exit_code = process.poll()
        if exit_code is None:
            if not self._rust_branded and launcher_core.brand_rust_window(process.pid):
                self._rust_branded = True
                self.ctx.log.emit("[rust-edition] jendela game diberi merek CxW Rust System")
            return

        self._rust_monitor.stop()
        self._rust_process = None
        self._refresh_status()
        if exit_code == 0:
            self.ctx.log.emit("[rust-edition] game closed normally")
            return

        try:
            output = self._rust_log_path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError as exc:
            output = f"Could not read the Rust game log: {exc}"
        detail = output[-3000:] if output else "The game exited without writing diagnostic output."
        self.status.setText(f"Native game exited with code {exit_code}. See the game output log.")
        self.ctx.log.emit(f"[rust-edition] exit={exit_code}; log={self._rust_log_path}")
        QMessageBox.warning(
            self, f"{config.JAVA_RUST_REWRITE_NAME} could not start",
            f"The native game exited with code {exit_code}.\n\n"
            f"Game log: {self._rust_log_path}\n\n{detail}",
        )

class SplashScreen(QWidget):
    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.SplashScreen)
        self.setObjectName("splash")
        self.setFixedSize(640, 360)
        self.setStyleSheet(f"QWidget#splash{{background:{config.MOJANG_RED};}} QLabel{{color:white;background:transparent;}}")
        font_path = config.resource_path(os.path.join("assets", "fonts", "minecraft_ten.ttf"))
        font_id = QFontDatabase.addApplicationFont(font_path)
        font_families = QFontDatabase.applicationFontFamilies(font_id) if font_id >= 0 else []
        minecraft_ten = font_families[0] if font_families else "Minecraft Ten"
        v = QVBoxLayout(self); v.setContentsMargins(48, 40, 48, 36)
        v.addStretch(3)
        title = QLabel(config.APP_NAME); title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setFont(QFont(minecraft_ten, 38))
        title.setStyleSheet(f'font-family:"{minecraft_ten}";font-size:58px;font-weight:900;')
        sub = QLabel(config.APP_SUBTITLE); sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setFont(QFont(minecraft_ten, 18))
        sub.setStyleSheet(f'font-family:"{minecraft_ten}";font-size:20px;font-weight:600;')
        v.addWidget(title); v.addSpacing(6); v.addWidget(sub)
        v.addStretch(3)
        self.msg = QLabel(""); self.msg.setFont(QFont(minecraft_ten, 11))
        self.msg.setStyleSheet(f'font-family:"{minecraft_ten}";font-size:12px;color:rgba(255,255,255,200);')
        self.bar = QProgressBar(); self.bar.setRange(0, 100); self.bar.setTextVisible(False); self.bar.setFixedHeight(8)
        self.bar.setFont(QFont(minecraft_ten, 10))
        self.bar.setStyleSheet(f'QProgressBar{{font-family:"{minecraft_ten}";background:rgba(255,255,255,70);border:1px solid rgba(255,255,255,150);border-radius:0;}}'
                               "QProgressBar::chunk{background:white;border-radius:0;}")
        v.addWidget(self.msg); v.addSpacing(6); v.addWidget(self.bar)
        scr = QApplication.primaryScreen().availableGeometry()
        self.move(scr.center().x() - 320, scr.center().y() - 180)

    def progress(self, value, text):
        self.bar.setValue(value)
        self.msg.setText(text)
        QApplication.processEvents()


# =============================================================== chrome jendela
class LauncherTitleBar(QFrame):
    """A compact title bar that keeps the launcher identity and window controls together."""

    def __init__(self, window):
        super().__init__(window)
        self.main_window = window
        self._drag_offset = None
        self.setObjectName("cxwTitleBar")
        self.setFixedHeight(40)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 0, 0, 0)
        row.setSpacing(9)
        self.app_icon = QLabel()
        self.app_icon.setPixmap(icon("creeper").pixmap(QSize(22, 22)))
        self.app_icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.app_name = QLabel(config.APP_NAME)
        self.app_name.setObjectName("windowTitle")
        self.app_name.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(self.app_icon)
        row.addWidget(self.app_name)
        row.addStretch(1)

        self.minimize_button = self._button("−", "windowMinimize", "Minimize")
        self.maximize_button = self._button("□", "windowMaximize", "Maximize")
        self.close_button = self._button("×", "windowClose", "Close")
        row.addWidget(self.minimize_button)
        row.addWidget(self.maximize_button)
        row.addWidget(self.close_button)
        self.minimize_button.clicked.connect(window.showMinimized)
        self.maximize_button.clicked.connect(window.toggle_maximized)
        self.close_button.clicked.connect(window.close)
        self.update_window_state()

    @staticmethod
    def _button(label, object_name, tooltip):
        button = QToolButton()
        button.setObjectName(object_name)
        button.setText(label)
        button.setToolTip(tooltip)
        button.setFixedSize(46, 39)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        return button

    def update_window_state(self):
        maximized = self.main_window.isMaximized()
        self.maximize_button.setText("❐" if maximized else "□")
        self.maximize_button.setToolTip("Restore" if maximized else "Maximize")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self.main_window.windowHandle()
            if not self.main_window.isMaximized() and handle and handle.startSystemMove():
                event.accept()
                return
            self._drag_offset = event.globalPosition().toPoint() - self.main_window.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if self.main_window.isMaximized():
                self._drag_offset = None
            else:
                self.main_window.move(event.globalPosition().toPoint() - self._drag_offset)
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.main_window.toggle_maximized()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


# =============================================================== jendela utama
class MainWindow(QMainWindow):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.FramelessWindowHint)
        self.setWindowTitle(config.APP_NAME)
        self.resize(1440, 900)
        self.setMinimumSize(940, 620)
        self.setWindowIcon(icon("creeper"))
        central = QWidget(); central.setObjectName("content")
        shell = QVBoxLayout(central); shell.setContentsMargins(0, 0, 0, 0); shell.setSpacing(0)
        self.title_bar = LauncherTitleBar(self)
        shell.addWidget(self.title_bar)
        body = QWidget()
        root = QHBoxLayout(body); root.setContentsMargins(0, 0, 0, 0); root.setSpacing(0)
        shell.addWidget(body, 1)
        self.setCentralWidget(central)

        # ---- halaman
        self.stack = QStackedWidget()
        self.home = EditionPage(accent=ui_styles.GREEN_LIGHT)
        self.home.add_tab("Home", PlayTab(ctx, "home", accent=ui_styles.GREEN))
        self.home.add_tab("News", WhatsNewPage(ctx))
        self.home.add_tab("Java Patch", PatchNotesTab("javaPatchNotes.json"))
        self.home.add_tab("Bedrock Patch", PatchNotesTab("bedrockPatchNotes.json"))

        self.java = EditionPage("MINECRAFT: JAVA EDITION", ui_styles.GREEN_LIGHT)
        self.java.add_tab("Play", PlayTab(ctx, "java"))
        self.java.add_tab("Installations", InstallationsTab(ctx))
        self.java.add_tab("Realms", InfoTab(
            "Realms", "Realms opens in the official Minecraft service.",
            [("Open Minecraft Realms", lambda: QDesktopServices.openUrl(QUrl("https://www.minecraft.net/en-us/realms")))]))
        self.java_skins = SkinPanel()
        self.java.add_tab("Skins", self.java_skins)
        self.java.add_tab("Patch Notes", PatchNotesTab("javaPatchNotes.json"))
        self.java.add_tab("Mods", ModsTab(ctx))

        self.rust = EditionPage("MINECRAFT: RUST EDITION", ui_styles.GREEN_LIGHT)
        self.rust.add_tab("Play", RustEditionTab(ctx))

        self.bedrock = EditionPage("MINECRAFT FOR WINDOWS", ui_styles.GREEN_LIGHT)
        self.bedrock.add_tab("Play", BedrockPlayTab(ctx))
        data_dir = launcher_core.bedrock_data_dir()
        self.bedrock.add_tab("Installations", InfoTab(
            "Minecraft for Windows",
            "Edisi Bedrock dikelola oleh Microsoft Store, jadi versi dan instalasinya tidak dikelola launcher ini. "
            "Dari sini kamu bisa membuka folder data game atau halaman Store-nya.",
            [("Buka folder data game", lambda: data_dir and open_folder(data_dir)),
             ("Halaman Microsoft Store", lambda: QDesktopServices.openUrl(QUrl(launcher_core.BEDROCK_STORE)))]))
        self.bedrock.add_tab("Realms", InfoTab(
            "Realms", "Realms memakai server Microsoft dan hanya bisa diakses dari klien resmi. "
            "Kelola langganan Realms di situs Minecraft.",
            [("Buka Realms", lambda: QDesktopServices.openUrl(QUrl("https://www.minecraft.net/en-us/realms")))]))
        self.bedrock_skins = SkinPanel()
        self.bedrock.add_tab("Skins", self.bedrock_skins)
        self.bedrock.add_tab("Add-On", InfoTab(
            "Add-On", "Pasang add-on (behavior pack & resource pack) dengan membuka file .mcaddon / .mcpack, "
            "atau salin ke folder pack di bawah.",
            [("Folder behavior_packs", lambda: data_dir and open_folder(data_dir / "behavior_packs")),
             ("Folder resource_packs", lambda: data_dir and open_folder(data_dir / "resource_packs")),
             ("CurseForge Bedrock", lambda: QDesktopServices.openUrl(QUrl("https://www.curseforge.com/minecraft-bedrock"))),
             ("MCPEDL", lambda: QDesktopServices.openUrl(QUrl("https://mcpedl.com")))]))
        self.bedrock.add_tab("Patch Notes", PatchNotesTab("bedrockPatchNotes.json"))

        self.dungeons2 = EditionPage("MINECRAFT DUNGEONS II", ui_styles.GOLD)
        self.dungeons2.add_tab("Play", ExternalEditionTab(
            "Minecraft Dungeons II", "dungeons2-reference.png",
            "https://www.minecraft.net/en-us/about-dungeons-ii",
            "Minecraft Dungeons II cannot be launched from CxW Launcher. Use its official store page to install and play the game.",
            ui_styles.GOLD, ui_styles.GOLD_DARK))
        self.dungeons2.add_tab("FAQ", InfoTab(
            "Frequently Asked Questions", "Find platform and gameplay details on the official Minecraft Dungeons II page.",
            [("Open Dungeons II FAQ", lambda: QDesktopServices.openUrl(QUrl("https://www.minecraft.net/en-us/about-dungeons-ii")))]))
        self.dungeons2.add_tab("Installation", InfoTab(
            "Installation", "Install and update Minecraft Dungeons II with the official Microsoft Store or Steam client.",
            [("Official game page", lambda: QDesktopServices.openUrl(QUrl("https://www.minecraft.net/en-us/about-dungeons-ii")))]))
        self.dungeons2.add_tab("Patch Notes", InfoTab("Patch Notes", "Patch notes will appear here when available."))

        self.dungeons = EditionPage("MINECRAFT DUNGEONS", ui_styles.GOLD)
        self.dungeons.add_tab("Play", ExternalEditionTab(
            "Minecraft Dungeons", "dungeons-reference.png",
            "https://www.minecraft.net/en-us/about-dungeons",
            "Minecraft Dungeons cannot be launched from CxW Launcher. Use its official store page to install and play the game.",
            ui_styles.GOLD, ui_styles.GOLD_DARK))
        self.dungeons.add_tab("DLC", InfoTab(
            "Downloadable content", "Manage Minecraft Dungeons DLC through the platform where the game was purchased."))
        self.dungeons.add_tab("FAQ", InfoTab(
            "Frequently Asked Questions", "Visit the official Minecraft Dungeons page for help and game details.",
            [("Open Minecraft Dungeons", lambda: QDesktopServices.openUrl(QUrl("https://www.minecraft.net/en-us/about-dungeons")))]))
        self.dungeons.add_tab("Installation", InfoTab(
            "Installation", "Minecraft Dungeons installation is managed by the official store.",
            [("Official game page", lambda: QDesktopServices.openUrl(QUrl("https://www.minecraft.net/en-us/about-dungeons")))]))
        self.dungeons.add_tab("Patch Notes", InfoTab("Patch Notes", "See the official Minecraft Dungeons news and updates."))

        self.legends = EditionPage("MINECRAFT LEGENDS", ui_styles.BLUE)
        self.legends.add_tab("Play", ExternalEditionTab(
            "Minecraft Legends", "legends-reference.png",
            "https://www.minecraft.net/en-us/about-legends",
            "Minecraft Legends cannot be launched from CxW Launcher. Use its official store page to install and play the game.",
            ui_styles.BLUE, ui_styles.BLUE_DARK))
        self.legends.add_tab("FAQ", InfoTab(
            "Frequently Asked Questions", "Visit the official Minecraft Legends page for help and game details.",
            [("Open Minecraft Legends", lambda: QDesktopServices.openUrl(QUrl("https://www.minecraft.net/en-us/about-legends")))]))
        self.legends.add_tab("Installation", InfoTab(
            "Installation", "Minecraft Legends installation is managed by the official store.",
            [("Official game page", lambda: QDesktopServices.openUrl(QUrl("https://www.minecraft.net/en-us/about-legends")))]))
        self.legends.add_tab("Patch Notes", InfoTab("Patch Notes", "See the official Minecraft Legends news and updates."))

        self.settings_page = SettingsPage(ctx)
        self.settings_page.open_log_requested.connect(lambda: self.stack.setCurrentIndex(7))
        self.log_page = LogPage(ctx)
        self.news_page = WhatsNewPage(ctx)
        for page in (self.home, self.java, self.bedrock, self.dungeons2, self.dungeons, self.legends,
                     self.settings_page, self.log_page, self.news_page, self.rust):
            self.stack.addWidget(page)

        # ---- sidebar
        sidebar = QWidget(); sidebar.setObjectName("sidebar"); sidebar.setFixedWidth(250)
        sv = QVBoxLayout(sidebar); sv.setContentsMargins(0, 0, 0, 0); sv.setSpacing(3)
        self.profile = QPushButton(); self.profile.setObjectName("profileBtn")
        self.profile.setFixedHeight(74)
        self.profile.setIconSize(QSize(30, 30)); self.profile.setIcon(icon("creeper"))
        self.profile.setCursor(Qt.CursorShape.PointingHandCursor)
        self.profile.clicked.connect(self._profile_menu)
        sv.addWidget(self.profile)
        self.nav = QButtonGroup(self); self.nav.setExclusive(True)
        self.nav_buttons = []

        def nav_btn(text, ic, idx, checked=False, tip=None):
            b = QPushButton("  " + text.upper()); b.setObjectName("sideBtn"); b.setCheckable(True)
            if ic in {"home", "cube", "windows", "dungeons", "dungeons2", "legends", "news", "settings", "log"}:
                b.setIcon(icon(ic))
            else:
                b.setIcon(instance_qicon(ic))
            b.setIconSize(QSize(24, 24)); b.setMinimumHeight(56)
            b.setToolTip(tip or text.replace("\n", " "))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setChecked(checked); self.nav.addButton(b)
            b.clicked.connect(lambda _=False, i=idx: self.stack.setCurrentIndex(i))
            sv.addWidget(b)
            self.nav_buttons.append((b, text))
        nav_btn("Home", "home", 0, True)
        nav_btn("MINECRAFT:\nJava Edition", "grass_block", 1)
        nav_btn("Minecraft:\nRust Edition", "grass_block", 9,
                tip=f"{config.JAVA_RUST_REWRITE_NAME} — Minecraft 26.3 rewritten in Rust, no JVM required")
        nav_btn("Minecraft for\nWindows", "dirt", 2)
        nav_btn("Minecraft\nDungeons II", "dungeons2", 3)
        nav_btn("Minecraft\nDungeons", "dungeons", 4)
        nav_btn("Minecraft\nLegends", "legends", 5)
        sv.addStretch(1)
        nav_btn("What's New", "news", 8)
        nav_btn("Settings", "settings", 6)
        version = QLabel(f"v{config.APP_VERSION}"); version.setObjectName("version")
        sv.addWidget(version)
        self.sidebar = sidebar
        self._sidebar_compact = None
        main_column = QWidget()
        main_layout = QVBoxLayout(main_column)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        main_layout.addWidget(self.stack, 1)
        root.addWidget(sidebar); root.addWidget(main_column, 1)
        self._activity_tasks = {}
        self._completed_activity = ""
        self._activity_label = QLabel("Siap.")
        self._activity_progress = QProgressBar()
        self._activity_progress.setObjectName("activityProgress")
        self._activity_progress.setFixedSize(168, 14)
        self._activity_progress.setTextVisible(False)
        self._activity_progress.hide()
        status_bar = self.statusBar()
        status_bar.setObjectName("activityStatus")
        status_bar.setSizeGripEnabled(False)
        status_bar.addWidget(self._activity_label, 1)
        status_bar.addPermanentWidget(self._activity_progress)
        self._activity_clear_timer = QTimer(self)
        self._activity_clear_timer.setSingleShot(True)
        self._activity_clear_timer.timeout.connect(self._clear_completed_activity)
        ctx.task_activity.connect(self._set_activity)
        app = QApplication.instance()
        if app:
            app.installEventFilter(self)
        self.stack.currentChanged.connect(self._apply_accent)
        self._apply_accent(self.stack.currentIndex())

        # ---- sinyal
        self._install_dialog = None
        ctx.account_changed.connect(self._account_changed)
        ctx.selected_changed.connect(self._gate_mods)
        ctx.instances_changed.connect(self._gate_mods)
        ctx.busy_changed.connect(self._on_busy_changed)
        ctx.error_occurred.connect(self._on_error_occurred)
        ctx.login_requested.connect(self._login_needed)
        ctx.game_started.connect(self._game_started)
        ctx.game_finished.connect(lambda _: self.show() if not self.isVisible() else None)
        self._account_changed()
        self._gate_mods()
        ctx.log.emit(f"{config.APP_NAME} v{config.APP_VERSION} siap. Data: {config.BASE_DIR}")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "sidebar"):
            self._set_sidebar_compact(self.width() < 1120)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "title_bar"):
            self.title_bar.update_window_state()

    def toggle_maximized(self):
        self.showNormal() if self.isMaximized() else self.showMaximized()
        self.title_bar.update_window_state()

    def eventFilter(self, watched, event):
        if (not isinstance(watched, QWidget) or watched.window() is not self
                or self.isMaximized() or event.type() != QEvent.Type.MouseButtonPress
                or event.button() != Qt.MouseButton.LeftButton):
            return super().eventFilter(watched, event)
        point = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        margin = 7
        left, right = point.x() <= margin, point.x() >= self.width() - margin
        top, bottom = point.y() <= margin, point.y() >= self.height() - margin
        edges = Qt.Edge(0)
        if left:
            edges |= Qt.Edge.LeftEdge
        elif right:
            edges |= Qt.Edge.RightEdge
        if top:
            edges |= Qt.Edge.TopEdge
        elif bottom:
            edges |= Qt.Edge.BottomEdge
        if not edges:
            return super().eventFilter(watched, event)
        handle = self.windowHandle()
        if handle and handle.startSystemResize(edges):
            return True
        return super().eventFilter(watched, event)

    def _set_activity(self, task_id, title, detail, done, total, active):
        self._activity_clear_timer.stop()
        if active:
            self._activity_tasks[task_id] = (title, detail, done, total)
            self._completed_activity = ""
        else:
            self._activity_tasks.pop(task_id, None)
            if detail and not self._activity_tasks:
                self._completed_activity = detail
                self._activity_clear_timer.start(4000)
        self._render_activity()

    _taskbar3 = None
    _taskbar3_failed = False

    def _set_taskbar_progress(self, done, total):
        """Mirror activity progress onto the Windows taskbar button.

        Uses ITaskbarList3 (SetProgressState/SetProgressValue). Any COM
        failure disables the feature silently; other platforms no-op
        (Linux/macOS grouping comes from the desktop file / app bundle).
        done < 0 means indeterminate; total == 0 clears the bar."""
        if sys.platform != "win32" or MainWindow._taskbar3_failed:
            return
        try:
            import ctypes
            import uuid

            if MainWindow._taskbar3 is None:
                ole32 = ctypes.windll.ole32
                ole32.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED (ignored if already initialized)
                clsid = ctypes.create_string_buffer(
                    uuid.UUID("56FDF344-FD6D-11D0-958A-006097C9A22B").bytes_le, 16)
                iid = ctypes.create_string_buffer(
                    uuid.UUID("EA1AFB91-9AE8-4BF4-96C6-46973572A767").bytes_le, 16)
                ppv = ctypes.c_void_p()
                hr = ole32.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(ppv))
                if hr != 0 or not ppv:
                    raise OSError(f"CoCreateInstance ITaskbarList3 gagal (0x{hr & 0xFFFFFFFF:08X})")
                vtable = ctypes.cast(ppv, ctypes.POINTER(ctypes.c_void_p))[0]
                fn = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p)
                # ITaskbarList3 vtable: HrInit=3, SetProgressState=12, SetProgressValue=13.
                init_addr = ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))[3]
                fn(init_addr)(ppv)
                MainWindow._taskbar3 = (ppv, vtable)
            ppv, vtable = MainWindow._taskbar3
            hwnd = ctypes.c_void_p(int(self.winId()))
            base = ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))
            state_fn = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int)(base[12])
            if total and total > 0:
                state_fn(ppv, hwnd, 2)  # TBPF_NORMAL
                value_fn = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, ctypes.c_void_p,
                                              ctypes.c_uint64, ctypes.c_uint64)(base[13])
                value_fn(ppv, hwnd, ctypes.c_uint64(max(0, min(int(done), int(total)))),
                         ctypes.c_uint64(int(total)))
            elif done < 0:
                state_fn(ppv, hwnd, 1)  # TBPF_INDETERMINATE
            else:
                state_fn(ppv, hwnd, 0)  # TBPF_NOPROGRESS
        except Exception:  # noqa: BLE001 - taskbar progress is cosmetic only
            MainWindow._taskbar3_failed = True

    def _render_activity(self):
        if self._activity_tasks:
            title, detail, done, total = list(self._activity_tasks.values())[-1]
            self._activity_label.setText(f"{title}: {detail}")
            if total > 0:
                self._activity_progress.setRange(0, total)
                self._activity_progress.setValue(max(0, min(done, total)))
                self._set_taskbar_progress(done, total)
            else:
                self._activity_progress.setRange(0, 0)
                self._set_taskbar_progress(-1, 0)
            self._activity_progress.show()
            return
        self._activity_label.setText(self._completed_activity or "Siap.")
        self._activity_progress.hide()
        self._activity_progress.setRange(0, 100)
        self._activity_progress.setValue(0)
        self._set_taskbar_progress(0, 0)

    def _clear_completed_activity(self):
        if not self._activity_tasks:
            self._completed_activity = ""
            self._render_activity()

    def _set_sidebar_compact(self, compact):
        if compact == self._sidebar_compact:
            return
        self._sidebar_compact = compact
        self.sidebar.setFixedWidth(64 if compact else 250)
        self.profile.setText("" if compact else getattr(self, "_profile_label", "  Belum masuk\n  Klik untuk login"))
        self.profile.setToolTip(getattr(self, "_profile_label", "Akun"))
        for button, label in self.nav_buttons:
            button.setText("" if compact else "  " + label.upper())
            button.setStyleSheet("text-align:center;padding-left:0;padding-right:0;" if compact else "")

    def _gate_mods(self):
        inst = self.ctx.selected()
        ok = bool(inst)
        tip = "" if ok else "Pilih installation Java untuk mencari atau mengunduh konten."
        self.java.set_tab_enabled("Mods", ok, tip)

    def _apply_accent(self, page_index):
        self.sidebar.setStyleSheet(
            f"QPushButton#sideBtn:checked{{border-left:4px solid {ui_styles.GREEN_LIGHT};font-weight:800;}}"
        )

    def _account_changed(self):
        acc = self.ctx.accounts.active
        if acc:
            self._profile_label = f"  {acc['username']}\n  {launcher_auth.TYPE_LABELS.get(acc['type'], acc['type'])}"
            self.profile.setText("" if self._sidebar_compact else self._profile_label)
            self.profile.setToolTip(self._profile_label.strip())
            token = getattr(self, "_profile_skin_token", 0) + 1
            self._profile_skin_token = token
            if acc.get("type") == "offline":
                path = self.ctx.settings.get("offline_skin_path", "")
                self._set_profile_skin((path, False), token)
            else:
                run_async(skin_viewer_3d.fetch_skin, lambda res, t=token: self._set_profile_skin(res, t),
                          lambda _m, t=token: self._set_profile_skin((None, False), t), acc)
        else:
            self._profile_label = "  Belum masuk\n  Klik untuk login"
            self.profile.setText("" if self._sidebar_compact else self._profile_label)
            self.profile.setToolTip("Belum masuk · klik untuk login")
            self.profile.setIcon(icon("user"))
        offline_skin = self.ctx.settings.get("offline_skin_path", "")
        self.java_skins.set_account(acc, offline_skin)
        self.bedrock_skins.set_account(acc, offline_skin)

    def _set_profile_skin(self, result, token):
        if token != getattr(self, "_profile_skin_token", -1):
            return
        png, _slim = result
        image = QImage()
        if isinstance(png, str):
            image.load(png)
        elif png:
            image.loadFromData(png)
        if image.isNull():
            self.profile.setIcon(icon("user"))
            return
        if image.height() == 32:
            image = skin_viewer_3d.normalize_skin(image)
        face = image.copy(8, 8, 8, 8)
        if image.height() >= 64:
            painter = QPainter(face)
            painter.drawImage(0, 0, image.copy(40, 8, 8, 8))
            painter.end()
        pixmap = QPixmap.fromImage(face).scaled(40, 40, Qt.AspectRatioMode.KeepAspectRatio,
                                                Qt.TransformationMode.FastTransformation)
        self.profile.setIcon(QIcon(pixmap))

    def _profile_menu(self):
        m = QMenu(self)
        accounts = self.ctx.accounts
        for a in accounts.accounts:
            act = m.addAction(f"{a['username']}  ({launcher_auth.TYPE_LABELS.get(a['type'], a['type'])})")
            act.setCheckable(True); act.setChecked(a["id"] == accounts.active_id)
            act.triggered.connect(lambda _=False, i=a["id"]: self._switch(i))
        if accounts.accounts:
            m.addSeparator()
        m.addAction(icon("plus"), "Tambah akun...", self.add_account)
        if accounts.active:
            m.addAction(icon("trash"), "Keluar dari akun ini", self._remove_account)
        from PyQt6.QtCore import QPoint
        m.exec(self.profile.mapToGlobal(QPoint(0, self.profile.height())))

    def _switch(self, account_id):
        self.ctx.accounts.set_active(account_id)
        self.ctx.account_changed.emit()

    def add_account(self):
        d = LoginDialog(self.ctx, self)
        if d.exec() and d.account:
            self.ctx.accounts.add(d.account)
            self.ctx.account_changed.emit()

    def _remove_account(self):
        acc = self.ctx.accounts.active
        if acc and QMessageBox.question(self, "Keluar", f"Hapus akun '{acc['username']}' dari launcher?") \
                == QMessageBox.StandardButton.Yes:
            self.ctx.accounts.remove(acc["id"])
            self.ctx.account_changed.emit()

    def _on_busy_changed(self, busy):
        if busy:
            if self._install_dialog is None:
                self._install_dialog = InstallProgressDialog(
                    self.ctx, lambda: self.stack.setCurrentIndex(7), self)
            self._install_dialog.reset()
            self._install_dialog.show()
        elif self._install_dialog is not None:
            self._install_dialog.on_worker_finished()

    def _on_error_occurred(self, msg):
        # Saat dialog instalasi terbuka, error ditampilkan di sana (dengan
        # Coba Lagi/Lihat Log); popup generik hanya untuk error lain.
        if self._install_dialog is not None and self._install_dialog.isVisible():
            return
        QMessageBox.critical(self, "Terjadi kesalahan", msg)

    def _login_needed(self):
        QMessageBox.information(self, "Belum masuk", "Masuk ke akun dulu (Microsoft, Ely.by, atau Offline).")
        self.add_account()

    def _game_started(self):
        if not self.ctx.settings.get("keep_launcher_open"):
            self.hide()


# =============================================================== entry point
def main():
    config.ensure_dirs()
    launcher_core.patch_subprocess()
    app = QApplication(sys.argv)
    app.setApplicationName(config.APP_NAME)
    app.setApplicationDisplayName(config.APP_NAME)
    if sys.platform.startswith("linux") and hasattr(app, "setDesktopFileName"):
        app.setDesktopFileName("cxwlauncher")
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("CoCoXWho.CxWLauncher")
        except (AttributeError, OSError):
            pass
    app.setFont(QFont("Inter", 10))
    app.setStyleSheet(ui_styles.STYLESHEET)
    app.setWindowIcon(icon("creeper"))
    splash = SplashScreen()
    splash.show()
    app.processEvents()
    state = {}

    def load_settings():
        state["ctx"] = Ctx()

    def load_icons():
        for n in ("home", "cube", "windows", "dungeons", "dungeons2", "legends", "settings", "log", "news", "user", "plus", "trash", "edit",
                  "folder", "search", "chevron-down"):
            icon(n)
        for n in ui_styles.list_instance_icons():
            instance_qicon(n)

    def build_ui():
        state["win"] = MainWindow(state["ctx"])

    def start_content():
        state["ctx"].load_content()

    steps = [(10, "Memuat pengaturan...", load_settings), (35, "Memuat ikon...", load_icons),
             (70, "Menyiapkan antarmuka...", build_ui), (90, "Menghubungi server Mojang...", start_content),
             (100, "Siap!", lambda: None)]

    def run_step(i=0):
        if i >= len(steps):
            win = state["win"]
            win.show()
            splash.close()
            ctx = state["ctx"]
            if needs_java_setup(ctx):
                def after_java_setup():
                    if not ctx.accounts.accounts:
                        win.add_account()
                QTimer.singleShot(250, lambda: (JavaSetupDialog(ctx, win).exec(), after_java_setup()))
            elif not ctx.accounts.accounts:
                QTimer.singleShot(300, win.add_account)
            return
        pct, text, fn = steps[i]
        splash.progress(pct, text)
        fn()
        QTimer.singleShot(180, lambda: run_step(i + 1))

    QTimer.singleShot(150, run_step)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
