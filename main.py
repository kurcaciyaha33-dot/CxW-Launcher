"""CxW Launcher (PyQt6 + minecraft-launcher-lib)."""
import html
import json
import os
import re
import shutil
import sys
import subprocess
import time
import zipfile
from datetime import datetime
from pathlib import Path

from PyQt6 import QtSvg  # noqa: F401  (agar plugin SVG ikut ter-bundle PyInstaller)
from PyQt6.QtCore import QObject, QRunnable, QSize, Qt, QThread, QThreadPool, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices, QFont, QIcon, QImage, QLinearGradient, QPainter, QPixmap
from PyQt6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog,
                             QFormLayout, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                             QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox,
                             QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy,
                             QSlider, QStackedWidget, QTabWidget, QTextBrowser, QToolButton,
                             QVBoxLayout, QWidget)

try:
    from PyQt6.QtWebEngineWidgets import QWebEngineView
except ImportError:  # source builds without the optional browser module can still open the trailer externally
    QWebEngineView = None

import config
import launcher_auth
import launcher_core
import modrinth_client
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


def _iter_strings(obj, key=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _iter_strings(v, str(k))
    elif isinstance(obj, list):
        for v in obj:
            yield from _iter_strings(v, key)
    elif isinstance(obj, str):
        yield key, obj


def find_hero(content: dict, edition: str):
    """Cari gambar hero dari games.json (struktur dibaca defensif), fallback ke gambar berita."""
    want = {"java": ("java",), "bedrock": ("bedrock", "windows"), "home": ("java",)}[edition]
    for g in entries_of(content.get("games")):
        if any(w in str(g).lower() for w in want):
            imgs = [(k, v) for k, v in _iter_strings(g)
                    if re.search(r"\.(png|jpe?g|webp)(\?|$)", v, re.I)]
            imgs.sort(key=lambda kv: 0 if re.search(r"hero|background|play|banner", kv[0], re.I) else 1)
            if imgs:
                return launcher_core.mojang_url(imgs[0][1])
    for e in filter_news(entries_of(content.get("news")), edition):
        if entry_image(e):
            return entry_image(e)
    return None


# =============================================================== context aplikasi
class LaunchWorker(QThread):
    status = pyqtSignal(str)
    progress = pyqtSignal(int, int)
    log = pyqtSignal(str)
    error = pyqtSignal(str)
    started_game = pyqtSignal()
    finished_game = pyqtSignal(int)

    def __init__(self, ctx, inst, account):
        super().__init__()
        self.ctx, self.inst, self.account = ctx, inst, account
        self.proc = None
        self._max = 1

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
                return launcher_core.resolve_java(major, s.get("auto_download_java"), self._java_progress)

            vid = launcher_core.prepare_instance(self.inst, mc_dir, java_for, cb, self.log.emit)
            java = java_for(launcher_core.required_java_major(vid, mc_dir, self.inst["version"]))
            extra = []
            if acc["type"] == "elyby":
                self.status.emit("Menyiapkan authlib-injector...")
                extra = launcher_auth.elyby_jvm_args()
            cmd = launcher_core.build_command(self.inst, acc, mc_dir, vid, java, extra)
            launcher_core.ensure_windowed_game(self.ctx.game_dir(self.inst))
            self.log.emit(f"Versi: {vid}")
            self.log.emit(f"Java: {java}")
            self.log.emit(f"Folder game: {self.ctx.game_dir(self.inst)}")
            self.status.emit("Menjalankan Minecraft...")
            self.progress.emit(0, 0)
            self.proc = launcher_core.start_process(cmd, self.ctx.game_dir(self.inst))
            self.started_game.emit()
            for line in self.proc.stdout:
                self.log.emit(re.sub(r"(?i)(Session ID is token:)[^\s]+", r"\1[REDACTED]", line.rstrip()))
            code = self.proc.wait()
            launcher_core.scrub_session_tokens(self.ctx.game_dir(self.inst))
            self.finished_game.emit(code)
        except Exception as e:  # noqa: BLE001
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
    game_started = pyqtSignal()
    game_finished = pyqtSignal(int)
    login_requested = pyqtSignal()
    error_occurred = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.settings = config.Settings()
        self.accounts = launcher_auth.AccountManager()
        self.instances = config.load_instances()
        self.content = {"news": [], "games": []}
        self.worker = None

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
        w = LaunchWorker(self, inst, acc)
        w.status.connect(self.launch_status)
        w.progress.connect(self.launch_progress)
        w.log.connect(self.log)
        w.error.connect(self._on_error)
        w.started_game.connect(lambda: self._on_started(inst))
        w.finished_game.connect(self._on_finished)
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


# =============================================================== widget bersama
class HeroBanner(QWidget):
    def __init__(self, title="MINECRAFT", height=340):
        super().__init__()
        self.pix, self.title = None, title
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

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


class FeaturedVideoCard(QFrame):
    """Clickable Minecraft-style trailer card with an in-launcher player and fallback."""
    DEFAULT_VIDEO_ID = "MmB9b5njVbA"

    def __init__(self, video_id=None, title="Minecraft Trailer", detail="Watch a preview before playing."):
        super().__init__()
        self.video_id = video_id or self.DEFAULT_VIDEO_ID
        self.video_url = f"https://www.youtube.com/watch?v={self.video_id}"
        thumbnail_url = f"https://img.youtube.com/vi/{self.video_id}/hqdefault.jpg"
        self.setObjectName("card")
        row = QHBoxLayout(self); row.setContentsMargins(12, 12, 18, 12); row.setSpacing(18)
        poster = QWidget(); poster.setFixedSize(360, 203)
        overlay = QGridLayout(poster); overlay.setContentsMargins(0, 0, 0, 0)
        self.image = QLabel(); self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setStyleSheet("background:#101010;border:1px solid #4A4B50;")
        overlay.addWidget(self.image, 0, 0)
        watch = QPushButton(); watch.setIcon(icon("play")); watch.setIconSize(QSize(30, 30)); watch.setFixedSize(64, 52)
        watch.setStyleSheet("QPushButton{background:rgba(0,0,0,190);border:2px solid white;"
                            "font-size:24px;font-weight:800;} QPushButton:hover{background:#3C8527;}")
        watch.clicked.connect(self._open)
        overlay.addWidget(watch, 0, 0, Qt.AlignmentFlag.AlignCenter)
        row.addWidget(poster)
        copy = QVBoxLayout(); copy.setSpacing(8)
        eyebrow = QLabel("FEATURED VIDEO"); eyebrow.setObjectName("pill")
        title_label = QLabel(title); title_label.setObjectName("h2")
        detail_label = QLabel(detail)
        detail_label.setObjectName("subtle"); detail_label.setWordWrap(True)
        play = QPushButton("▶  PLAY PREVIEW"); play.setObjectName("primary")
        play.setFixedWidth(190); play.clicked.connect(self._open)
        copy.addWidget(eyebrow, 0, Qt.AlignmentFlag.AlignLeft)
        copy.addWidget(title_label); copy.addWidget(detail_label); copy.addStretch(1)
        copy.addWidget(play, 0, Qt.AlignmentFlag.AlignLeft)
        row.addLayout(copy, 1)
        source = QPixmap(config.resource_path(os.path.join("assets", "banners", "home-reference.png")))
        fallback = source.copy(257, 158, 990, 547) if not source.isNull() else QPixmap()
        if not fallback.isNull():
            self.image.setPixmap(cover_pixmap(fallback, 360, 203))
        load_pixmap_async(thumbnail_url,
                          lambda pm: self.image.setPixmap(cover_pixmap(pm, 360, 203)))

    def _open(self):
        if QWebEngineView is None:
            QDesktopServices.openUrl(QUrl(self.video_url))
            return
        VideoDialog(self.window(), self.video_id).exec()


class VideoDialog(QDialog):
    def __init__(self, parent=None, video_id=FeaturedVideoCard.DEFAULT_VIDEO_ID):
        super().__init__(parent)
        self.setWindowTitle("Minecraft video preview")
        self.resize(1120, 700)
        root = QVBoxLayout(self); root.setContentsMargins(10, 10, 10, 10); root.setSpacing(8)
        row = QHBoxLayout()
        title = QLabel("MINECRAFT VIDEO PREVIEW"); title.setObjectName("h2")
        fallback = QPushButton("Open in browser  ↗")
        fallback.clicked.connect(lambda: QDesktopServices.openUrl(
            QUrl(f"https://www.youtube.com/watch?v={video_id}")))
        close = QPushButton("Close"); close.clicked.connect(self.accept)
        row.addWidget(title); row.addStretch(1); row.addWidget(fallback); row.addWidget(close)
        self.player = QWebEngineView()
        self.player.setMinimumSize(640, 360)
        self.player.setUrl(QUrl(f"https://www.youtube-nocookie.com/embed/{video_id}?autoplay=1&rel=0&playsinline=1"))
        self.finished.connect(lambda _result: self.player.setUrl(QUrl("about:blank")))
        root.addLayout(row); root.addWidget(self.player, 1)

    def closeEvent(self, event):
        self.player.setUrl(QUrl("about:blank"))
        super().closeEvent(event)


def scroll_wrap(widget) -> QScrollArea:
    sa = QScrollArea(); sa.setWidgetResizable(True); sa.setWidget(widget)
    sa.setFrameShape(QFrame.Shape.NoFrame)
    return sa


class EditionPage(QWidget):
    """Header 'MINECRAFT LAUNCHER' + baris tab + stack konten."""

    def __init__(self, title="MINECRAFT LAUNCHER", accent=ui_styles.GREEN_LIGHT):
        super().__init__()
        self.accent = accent
        self.setObjectName("content")
        self.tabs, self.buttons = {}, {}
        self.group = QButtonGroup(self); self.group.setExclusive(True)
        self.stack = QStackedWidget()
        root = QVBoxLayout(self); root.setContentsMargins(0, 0, 0, 0); root.setSpacing(0)
        head = QWidget(); hv = QVBoxLayout(head); hv.setContentsMargins(28, 15, 28, 0); hv.setSpacing(5)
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


# =============================================================== dialog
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
        self.setWindowTitle("Edit Installation" if inst else "New Installation")
        self.setMinimumWidth(520)
        form = QFormLayout(); form.setSpacing(10)
        self.name = QLineEdit((inst or {}).get("name", "")); self.name.setPlaceholderText("Nama instalasi")
        self.icon_btn = QPushButton(); self.icon_btn.setIconSize(QSize(40, 40)); self.icon_btn.setFixedSize(60, 60)
        self.icon_btn.clicked.connect(self._pick_icon); self._refresh_icon()
        top = QHBoxLayout(); top.addWidget(self.icon_btn); top.addWidget(self.name, 1)
        form.addRow("Ikon & nama", top)
        self.checks = {}
        crow = QHBoxLayout()
        for label, key in TYPE_FILTERS:
            c = QCheckBox(label); c.setChecked(key == "release"); c.toggled.connect(self._fill_versions)
            self.checks[key] = c; crow.addWidget(c)
        crow.addStretch(1)
        form.addRow("Tampilkan", crow)
        self.version = QComboBox(); form.addRow("Versi", self.version)
        self.loader = QComboBox(); self.loader.addItems(config.LOADERS)
        if inst:
            self.loader.setCurrentText(next((l for l in config.LOADERS if l.lower() == inst["loader"].lower()), "Vanilla"))
        form.addRow("Loader", self.loader)
        self.game_dir = QLineEdit((inst or {}).get("game_dir", ""))
        self.game_dir.setPlaceholderText("Kosong = folder otomatis per-instalasi")
        browse = QPushButton("Browse..."); browse.clicked.connect(self._browse)
        gd = QHBoxLayout(); gd.addWidget(self.game_dir, 1); gd.addWidget(browse)
        form.addRow("Folder game", gd)
        self.ram = QSlider(Qt.Orientation.Horizontal); self.ram.setRange(1024, 32768); self.ram.setSingleStep(512)
        self.ram.setPageStep(1024)
        self.ram.setValue(int((inst or {}).get("ram_mb", ctx.settings.get("default_ram_mb"))))
        self.ram_lbl = QLabel(); self.ram.valueChanged.connect(self._ram_changed); self._ram_changed()
        rr = QHBoxLayout(); rr.addWidget(self.ram, 1); rr.addWidget(self.ram_lbl)
        form.addRow("RAM (-Xmx)", rr)
        self.status = QLabel("Memuat daftar versi..."); self.status.setObjectName("subtle")
        self.save = QPushButton("Save" if inst else "Create"); self.save.setObjectName("primary")
        self.save.clicked.connect(self._save)
        cancel = QPushButton("Cancel"); cancel.clicked.connect(self.reject)
        btns = QHBoxLayout(); btns.addWidget(self.status, 1); btns.addWidget(cancel); btns.addWidget(self.save)
        v = QVBoxLayout(self); v.addLayout(form); v.addSpacing(8); v.addLayout(btns)
        if VERSION_CACHE["list"]:
            self._fill_versions()
        else:
            run_async(launcher_core.fetch_version_list, self._versions_loaded,
                      lambda m: self.status.setText(f"Gagal memuat versi: {m}"))

    def _versions_loaded(self, lst):
        VERSION_CACHE["list"] = lst
        self._fill_versions()

    def _fill_versions(self):
        lst = VERSION_CACHE["list"] or []
        allowed = {k for k, c in self.checks.items() if c.isChecked()}
        keep = self.version.currentText() or (self.edit or {}).get("version", "")
        self.version.clear()
        for v in lst:
            if v["type"] in allowed or v["id"] == (self.edit or {}).get("version"):
                self.version.addItem(v["id"])
        if keep:
            self.version.setCurrentText(keep)
        self.status.setText(f"{self.version.count()} versi tersedia" if lst else "Daftar versi kosong")

    def _ram_changed(self):
        self.ram_lbl.setText(f"{self.ram.value() / 1024:.1f} GB")

    def _refresh_icon(self):
        self.icon_btn.setIcon(instance_qicon(self.icon_ref))

    def _pick_icon(self):
        d = IconPicker(self)
        if d.exec() and d.choice:
            self.icon_ref = d.choice
            self._refresh_icon()

    def _browse(self):
        p = QFileDialog.getExistingDirectory(self, "Pilih folder game")
        if p:
            self.game_dir.setText(p)

    def _save(self):
        name, ver = self.name.text().strip(), self.version.currentText()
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
        self.result_instance = inst
        self.accept()


# =============================================================== aksi instance (dipakai beberapa tab)
def new_instance(ctx, parent):
    d = InstallationDialog(ctx, None, parent)
    if d.exec():
        ctx.add_instance(d.result_instance)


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

    def __init__(self, ctx, edition="java", extra_notice="", accent=ui_styles.GREEN_LIGHT,
                 accent_edge=ui_styles.GREEN_DARK):
        super().__init__()
        self.ctx, self.edition = ctx, edition
        inner = QWidget(); v = QVBoxLayout(inner); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(0)
        self.hero = HeroBanner("MINECRAFT", 500 if edition == "home" else 410)
        if edition == "home":
            source = QPixmap(config.resource_path(os.path.join("assets", "banners", "home-reference.png")))
            self.hero.set_pixmap(source.copy(257, 158, 990, 547))
        v.addWidget(self.hero)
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
        self.play = QPushButton("PLAY"); self.play.setObjectName("playBtn"); self.play.setFixedWidth(270)
        self.play.setMinimumHeight(58); self.play.setStyleSheet(ui_styles.play_button_style(accent, accent_edge))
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
        self.status = QLabel(""); self.status.setObjectName("subtle"); self.status.hide()
        self.bar = QProgressBar(); self.bar.setTextVisible(False); self.bar.setFixedHeight(8); self.bar.hide()
        bv.addWidget(self.status); bv.addWidget(self.bar)
        v.addWidget(bar)
        if extra_notice:
            n = QLabel(extra_notice); n.setObjectName("subtle"); n.setWordWrap(True)
            n.setContentsMargins(24, 12, 24, 0); v.addWidget(n)
        news_wrap = QWidget(); nv = QVBoxLayout(news_wrap); nv.setContentsMargins(24, 20, 24, 24)
        self.news = NewsFeed(); nv.addWidget(self.news)
        video_id = "MmB9b5njVbA"
        video_title = "Minecraft: Java Edition Trailer" if edition == "java" else "Minecraft Trailer"
        self.featured_video = FeaturedVideoCard(
            video_id, video_title, "Preview the world before you press Play.")
        nv.insertWidget(0, self.featured_video)
        v.addWidget(news_wrap); v.addStretch(1)
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.addWidget(scroll_wrap(inner))
        ctx.instances_changed.connect(self._rebuild)
        ctx.selected_changed.connect(self._rebuild)
        ctx.busy_changed.connect(self._busy)
        ctx.launch_status.connect(self.status.setText)
        ctx.launch_progress.connect(self._progress)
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

    def _combo_changed(self, i):
        iid = self.combo.itemData(i)
        if iid:
            self.ctx.select(iid)

    def _busy(self, busy):
        self.play.setEnabled(bool(self.ctx.instances) and not busy)
        self.status.setVisible(busy); self.bar.setVisible(busy)
        if busy:
            self.bar.setRange(0, 0)
            if not self.status.text():
                self.status.setText("Minecraft sedang dimulai. Peluncuran pertama dapat memerlukan waktu beberapa menit.")
        else:
            self.bar.setRange(0, 1); self.bar.setValue(0)

    def _progress(self, value, maximum):
        self.bar.setRange(0, maximum)
        self.bar.setValue(value)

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
        url = find_hero(content, self.edition)
        if url:
            load_pixmap_async(url, self.hero.set_pixmap)
        self.news.set_entries(filter_news(entries_of(content.get("news")), self.edition))


class BedrockPlayTab(QWidget):
    """Tab Play untuk Minecraft for Windows (Bedrock): meluncurkan lewat protokol minecraft://."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        inner = QWidget(); v = QVBoxLayout(inner); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(0)
        self.hero = HeroBanner("MINECRAFT")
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
        self.play = QPushButton("PLAY"); self.play.setObjectName("playBtn"); self.play.setFixedWidth(270)
        self.play.setMinimumHeight(58)
        self.play.setStyleSheet(ui_styles.play_button_style(ui_styles.GREEN_LIGHT, ui_styles.GREEN_DARK))
        self.play.setEnabled(os.name == "nt"); self.play.clicked.connect(self._play)
        right = QWidget(); right.setMinimumWidth(250)
        row.setColumnStretch(0, 1); row.setColumnStretch(2, 1)
        row.addWidget(left, 0, 0); row.addWidget(self.play, 0, 1, Qt.AlignmentFlag.AlignCenter)
        row.addWidget(right, 0, 2)
        v.addWidget(bar)
        nw = QWidget(); nv = QVBoxLayout(nw); nv.setContentsMargins(24, 20, 24, 24)
        self.news = NewsFeed(); nv.addWidget(self.news)
        nv.insertWidget(0, FeaturedVideoCard(
            "MmB9b5njVbA", "Minecraft for Windows Preview",
            "Watch a Minecraft preview, then launch the installed Bedrock game."))
        v.addWidget(nw); v.addStretch(1)
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.addWidget(scroll_wrap(inner))
        ctx.content_loaded.connect(self.refresh_content)
        self.refresh_content()

    def _play(self):
        try:
            launcher_core.launch_bedrock()
        except Exception as e:  # noqa: BLE001
            self.ctx.error_occurred.emit(str(e))

    def refresh_content(self):
        url = find_hero(self.ctx.content, "bedrock")
        if url:
            load_pixmap_async(url, self.hero.set_pixmap)
        self.news.set_entries(filter_news(entries_of(self.ctx.content.get("news")), "bedrock"))


# =============================================================== tab Installations
class InstallationsTab(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        v = QVBoxLayout(self); v.setContentsMargins(24, 18, 24, 18); v.setSpacing(12)
        top = QHBoxLayout()
        h = QLabel("Installations"); h.setObjectName("h2")
        add = QPushButton("+  New Installation"); add.setObjectName("primary")
        add.clicked.connect(lambda: new_instance(ctx, self.window()))
        top.addWidget(h); top.addStretch(1); top.addWidget(add)
        self.list = QListWidget(); self.list.setIconSize(QSize(44, 44))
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
        v.addLayout(top); v.addWidget(self.empty); v.addWidget(self.list, 1); v.addLayout(actions)
        ctx.instances_changed.connect(self.rebuild)
        ctx.busy_changed.connect(lambda _: self._sel())
        self.rebuild()

    def rebuild(self):
        self.list.clear()
        for i in self.ctx.instances:
            last = i.get("last_played", "")
            sub = describe(i) + (f"   \u00b7   terakhir main {fmt_date(last)}" if last else "")
            it = QListWidgetItem(instance_qicon(i.get("icon")), f"{i['name']}\n{sub}")
            it.setData(Qt.ItemDataRole.UserRole, i["id"])
            self.list.addItem(it)
        self.empty.setVisible(not self.ctx.instances); self.list.setVisible(bool(self.ctx.instances))
        self._sel()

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


class ModItem(QWidget):
    def __init__(self, hit, on_install, installed=False):
        super().__init__()
        h = QHBoxLayout(self); h.setContentsMargins(8, 8, 8, 8); h.setSpacing(12)
        self.icon = QLabel(); self.icon.setFixedSize(56, 56); self.icon.setStyleSheet("background:#151618;border-radius:6px;")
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

    def __init__(self, ctx):
        super().__init__()
        self.ctx, self.inst, self.dirty, self.offset, self.req = ctx, None, True, 0, 0
        self.cats_loaded, self.total = False, 0
        v = QVBoxLayout(self); v.setContentsMargins(24, 18, 24, 12); v.setSpacing(10)
        self.head = QLabel(""); self.head.setObjectName("h2")
        self.sub = QLabel(""); self.sub.setObjectName("subtle")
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
        self.prev = QPushButton("\u2190 Sebelumnya"); self.nxt = QPushButton("Berikutnya \u2192")
        self.prev.clicked.connect(lambda: self._page(-1)); self.nxt.clicked.connect(lambda: self._page(1))
        self.page_lbl = QLabel(""); self.page_lbl.setObjectName("subtle")
        folder = QPushButton("Folder mods"); folder.setIcon(icon("folder")); folder.clicked.connect(self._folder)
        pg.addWidget(self.prev); pg.addWidget(self.page_lbl); pg.addWidget(self.nxt); pg.addStretch(1); pg.addWidget(folder)
        self.status = QLabel(""); self.status.setObjectName("subtle"); self.status.setWordWrap(True)
        self.bar = QProgressBar(); self.bar.setTextVisible(False); self.bar.setFixedHeight(8); self.bar.hide()
        for w in (self.head, self.sub):
            v.addWidget(w)
        v.addLayout(row); v.addWidget(self.list, 1); v.addLayout(pg); v.addWidget(self.status); v.addWidget(self.bar)
        ctx.selected_changed.connect(lambda: self.set_instance(ctx.selected()))
        self.set_instance(ctx.selected())

    def set_instance(self, inst):
        if inst and self.inst and inst["id"] == self.inst["id"] and inst["version"] == self.inst["version"] \
                and inst["loader"] == self.inst["loader"]:
            self.inst = inst
            return
        self.inst, self.dirty, self.offset = inst, True, 0
        if inst:
            self.head.setText(f"Mods  -  {inst['name']}")
            self.sub.setText(f"Difilter otomatis: Minecraft {inst['version']}  \u00b7  loader {inst['loader']}")
        if self.isVisible():
            self.search()

    def showEvent(self, e):
        super().showEvent(e)
        if not self.cats_loaded:
            self.cats_loaded = True
            run_async(modrinth_client.get_mod_categories, self._cats, lambda m: self.status.setText(f"Kategori gagal dimuat: {m}"))
        if self.dirty:
            self.search()

    def _cats(self, cats):
        self.cat.blockSignals(True)
        for c in sorted(cats, key=lambda c: c["name"]):
            self.cat.addItem(c["name"].replace("-", " ").title(), c["name"])
        self.cat.blockSignals(False)

    def _page(self, d):
        self.offset = max(0, self.offset + d * self.PAGE)
        self._query()

    def search(self):
        self.offset = 0
        self._query()

    def _query(self):
        if not self.inst:
            return
        self.dirty = False
        self.req += 1
        rid = self.req
        self.status.setText("Mencari...")
        cats = [self.cat.currentData()] if self.cat.currentData() else []
        run_async(modrinth_client.search_mods, lambda r, rid=rid: self._results(r, rid),
                  lambda m: self.status.setText(f"Pencarian gagal: {m}"),
                  self.q.text().strip(), self.inst["version"], self.inst["loader"], cats,
                  self.sort.currentData(), self.offset, self.PAGE)

    def _results(self, res, rid):
        if rid != self.req:
            return
        self.list.clear()
        hits = res.get("hits", [])
        self.total = res.get("total_hits", 0)
        installed = self._installed_mods()
        for hit in hits:
            w = ModItem(hit, self._install, hit.get("project_id") in installed)
            it = QListWidgetItem(self.list); it.setSizeHint(w.sizeHint() + QSize(0, 6))
            self.list.setItemWidget(it, w)
        page = self.offset // self.PAGE + 1
        self.page_lbl.setText(f"Halaman {page} / {max(1, -(-self.total // self.PAGE))}  ({self.total} mod)")
        self.prev.setEnabled(self.offset > 0); self.nxt.setEnabled(self.offset + self.PAGE < self.total)
        self.status.setText("" if hits else "Tidak ada mod yang cocok dengan versi & loader ini.")

    def _mods_dir(self):
        return Path(self.ctx.game_dir(self.inst)) / "mods"

    def _manifest_path(self):
        return self._mods_dir() / ".cocoxwho-installed.json"

    def _installed_mods(self):
        try:
            data = json.loads(self._manifest_path().read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _folder(self):
        if self.inst:
            open_folder(self._mods_dir())

    def _install(self, hit, btn):
        btn.setEnabled(False)
        self.status.setText(f"Memeriksa versi kompatibel & dependency untuk '{hit['title']}'...")
        mc, loader = self.inst["version"], self.inst["loader"]

        def resolve():
            ver = modrinth_client.get_compatible_version(hit["project_id"], mc, loader)
            if not ver:
                return None
            return {"version": ver, "deps": modrinth_client.resolve_required_dependencies(ver, mc, loader)}

        def fail(m):
            btn.setEnabled(True)
            self.status.setText(f"Gagal: {m}")
        run_async(resolve, lambda r: self._resolved(hit, btn, r), fail)

    def _resolved(self, hit, btn, res):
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
        dest = self._mods_dir()
        todo = [entry for entry in plan if not (dest / entry["file"]["filename"]).exists()]
        if not todo:
            btn.setEnabled(True)
            installed.update({entry["project_id"]: {"title": entry["title"], "file": entry["file"]["filename"]}
                              for entry in plan})
            self._manifest_path().write_text(json.dumps(installed, indent=2, ensure_ascii=False), encoding="utf-8")
            btn.setText("Installed"); btn.setEnabled(False)
            self.status.setText("Mod dan dependency sudah terpasang.")
            return
        self.bar.show(); self.bar.setRange(0, 0)
        w = ModDownloadWorker([entry["file"] for entry in todo], dest)
        w.progress.connect(lambda d, t, l: (self.bar.setRange(0, max(t, 1)), self.bar.setValue(d), self.status.setText(f"Mengunduh {l}")))
        def installed_done(saved):
            manifest = self._installed_mods()
            manifest.update({entry["project_id"]: {"title": entry["title"], "file": entry["file"]["filename"]}
                             for entry in plan})
            self._manifest_path().write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
            self.bar.hide(); btn.setText("Installed"); btn.setEnabled(False)
            self.status.setText("Terpasang bersama dependency: " + ", ".join(entry["title"] for entry in plan))
            self.ctx.log.emit("[mods] terpasang: " + ", ".join(saved))
        w.done.connect(installed_done)
        w.failed.connect(lambda m: (self.bar.hide(), btn.setEnabled(True), self.status.setText(f"Gagal: {m}")))
        self._worker = w
        w.start()


# =============================================================== tab Patch Notes
class PatchNotesTab(QWidget):
    def __init__(self, json_name):
        super().__init__()
        self.json_name, self.loaded, self.entries = json_name, False, []
        h = QHBoxLayout(self); h.setContentsMargins(24, 18, 24, 18); h.setSpacing(14)
        self.list = QListWidget(); self.list.setFixedWidth(280)
        self.list.currentRowChanged.connect(self._show)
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
        right = QWidget(); rv = QVBoxLayout(right); rv.setContentsMargins(0, 0, 0, 0); rv.setSpacing(10)
        top = QHBoxLayout(); top.addWidget(self.meta, 1); top.addWidget(self.open_article)
        rv.addWidget(self.image); rv.addWidget(self.title); rv.addLayout(top); rv.addWidget(self.view, 1)
        h.addWidget(self.list); h.addWidget(right, 1)
        self.view.setHtml("<p style='color:#A0A0A5'>Memuat catatan pembaruan...</p>")
        self._image_token = 0

    def showEvent(self, e):
        super().showEvent(e)
        if not self.loaded:
            self.loaded = True
            run_async(launcher_core.fetch_mojang_content, self._loaded,
                      self._load_failed, self.json_name)

    def _load_failed(self, message):
        self.image.hide()
        self.loaded = False
        self.title.setText("Patch notes belum tersedia")
        self.view.setHtml(f"<p>{html.escape(message)}</p>")

    def _loaded(self, raw):
        self.entries = entries_of(raw)
        for e in self.entries:
            title = str(e.get("title") or e.get("version", "Update"))
            info = "  ·  ".join(str(part) for part in (e.get("version"), fmt_date(e.get("date", ""))) if part)
            item = QListWidgetItem(f"{title}\n{info or e.get('type', 'Minecraft update')}")
            item.setSizeHint(QSize(252, 58))
            self.list.addItem(item)
        if self.entries:
            self.list.setCurrentRow(0)
        else:
            self.title.setText("Tidak ada patch notes")
            self.view.setHtml("<p>Tidak ada data patch notes.</p>")

    def _show(self, row):
        if not 0 <= row < len(self.entries):
            return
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
            run_async(fetch, lambda b, r=row: self._render(title, b) if self.list.currentRow() == r else None,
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
class SettingsPage(QWidget):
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
        gv.addStretch(1)
        self.pages.addTab(general, "General")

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
        identity = QFrame(); identity.setObjectName("card")
        identity_row = QHBoxLayout(identity); identity_row.setContentsMargins(20, 18, 20, 18); identity_row.setSpacing(18)
        brand_icon = QLabel(); brand_icon.setPixmap(icon("creeper").pixmap(76, 76))
        identity_text = QVBoxLayout(); identity_text.setSpacing(5)
        about_title = QLabel(config.APP_NAME); about_title.setObjectName("h1")
        version = QLabel(f"Minecraft Launcher  ·  Version {config.APP_VERSION}"); version.setObjectName("subtle")
        identity_text.addWidget(about_title); identity_text.addWidget(version); identity_text.addStretch(1)
        identity_row.addWidget(brand_icon); identity_row.addLayout(identity_text, 1)
        bv.addWidget(identity)

        credits = QFrame(); credits.setObjectName("card")
        credit_form = QFormLayout(credits); credit_form.setContentsMargins(20, 16, 20, 16); credit_form.setSpacing(12)
        developer = QLabel("CoCo X Who?"); developer.setObjectName("h2")
        media = QLabel('<a style="color:#83D45F" href="https://www.tiktok.com/@cocoxwho">TikTok</a>  ·  '
                       '<a style="color:#83D45F" href="https://www.youtube.com/@cocoxwho">YouTube</a>  '
                       '<span style="color:#A0A0A5">@cocoxwho</span>')
        media.setOpenExternalLinks(True)
        email = QLabel('<a style="color:#83D45F" href="mailto:cocoxwho@gmail.com">cocoxwho@gmail.com</a>')
        email.setOpenExternalLinks(True)
        credit_form.addRow("Developer", developer)
        credit_form.addRow("Media", media)
        credit_form.addRow("Email", email)
        bv.addWidget(credits)
        data = QLabel(f"Launcher data folder: {config.BASE_DIR}"); data.setObjectName("subtle")
        bv.addWidget(data); bv.addStretch(1)
        self.pages.addTab(about, "About")
        ctx.account_changed.connect(self._refresh_accounts)
        self._refresh_accounts()
        save = QPushButton("Simpan pengaturan"); save.setObjectName("primary"); save.clicked.connect(self._save)
        self.msg = QLabel(""); self.msg.setObjectName("subtle")
        row = QHBoxLayout(); row.addWidget(save); row.addWidget(self.msg); row.addStretch(1)
        v.addLayout(row)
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
    """Launcher-style landing page for the standalone Minecraft titles."""
    def __init__(self, title, banner, store_url, steam_app=None, description="",
                 accent=ui_styles.GOLD, accent_edge=ui_styles.GOLD_DARK):
        super().__init__()
        inner = QWidget(); v = QVBoxLayout(inner); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(0)
        hero = HeroBanner(title.upper(), 430)
        path = config.resource_path(os.path.join("assets", "banners", banner))
        pm = QPixmap(path)
        if banner == "dungeons-reference.png":
            pm = pm.copy(125, 57, 1185, 423)
        elif banner == "legends-reference.png":
            pm = pm.copy(120, 57, 1170, 420)
        elif banner == "dungeons2-reference.png":
            pm = pm.copy(120, 58, 1165, 420)
        hero.set_pixmap(pm)
        v.addWidget(hero)
        bar = QWidget(); bar.setObjectName("playBar")
        row = QHBoxLayout(bar); row.setContentsMargins(24, 14, 24, 14); row.setSpacing(16)
        logo_name = {"dungeons2-reference.png": "dungeons2", "dungeons-reference.png": "dungeons",
                     "legends-reference.png": "legends"}.get(banner, "dungeons")
        logo = QLabel(); logo.setPixmap(icon(logo_name).pixmap(48, 48))
        name = QLabel(title); name.setObjectName("h2")
        play = QPushButton("PLAY"); play.setObjectName("playBtn"); play.setMinimumWidth(270)
        play.setMinimumHeight(58); play.setStyleSheet(ui_styles.play_button_style(accent, accent_edge))
        play.setEnabled(bool(steam_app))
        if steam_app:
            play.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(f"steam://run/{steam_app}")))
        store = QPushButton("Official page  \u2197"); store.setObjectName("ghost")
        store.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(store_url)))
        row.addWidget(logo); row.addWidget(name); row.addStretch(1); row.addWidget(play); row.addWidget(store)
        v.addWidget(bar)
        body = QWidget(); bv = QVBoxLayout(body); bv.setContentsMargins(28, 24, 28, 24)
        video_ids = {
            "dungeons2-reference.png": "nHW7oH_kZd4",
            "dungeons-reference.png": "KCbE47v1qVk",
            "legends-reference.png": "oh2pvWTSJp0",
        }
        bv.addWidget(FeaturedVideoCard(
            video_ids.get(banner, FeaturedVideoCard.DEFAULT_VIDEO_ID),
            f"{title} Preview", "Watch a preview before launching the game."))
        copy = QLabel(description); copy.setWordWrap(True); copy.setObjectName("subtle")
        bv.addWidget(copy); bv.addStretch(1); v.addWidget(body, 1)
        layout = QVBoxLayout(self); layout.setContentsMargins(0, 0, 0, 0); layout.addWidget(scroll_wrap(inner))


HORIZON_HOME = "https://playhorizon.dev"
HORIZON_DOWNLOADS = f"{HORIZON_HOME}/download"
HORIZON_MODS = f"{HORIZON_HOME}/mods"
HORIZON_RELEASES = f"{HORIZON_HOME}/releases"
HORIZON_SKIN_EDITOR = "https://www.minecraft.net/msaprofile/mygames/editskin"


def horizon_data_dir() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "horizon"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "horizon"
    return Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / "horizon"


def find_horizon_launcher():
    command = shutil.which("horizon-launcher") or shutil.which("horizon-launcher.exe")
    if command:
        return Path(command)
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
        roaming = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
        candidates = (
            local / "Programs" / "Horizon" / "horizon-launcher.exe",
            local / "Programs" / "Horizon" / "Horizon.exe",
            roaming / "Horizon" / "horizon-launcher.exe",
        )
    elif sys.platform == "darwin":
        candidates = (
            Path("/Applications/Horizon.app/Contents/MacOS/horizon-launcher"),
            Path.home() / "Applications/Horizon.app/Contents/MacOS/horizon-launcher",
        )
    else:
        candidates = (
            Path.home() / ".local" / "bin" / "horizon-launcher",
            Path.home() / ".local" / "share" / "horizon" / "horizon-launcher",
            Path.home() / "Applications" / "horizon-launcher.AppImage",
        )
    return next((path for path in candidates if path.is_file()), None)


class HorizonPlayTab(QWidget):
    """Play Horizon 26.3 through its official launcher and account flow."""
    def __init__(self):
        super().__init__()
        inner = QWidget(); v = QVBoxLayout(inner); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(0)
        hero = HeroBanner("MINECRAFT: RUST EDITION", 450)
        source = QPixmap(config.resource_path(os.path.join("assets", "banners", "home-reference.png")))
        if not source.isNull():
            hero.set_pixmap(source.copy(257, 158, 990, 547))
        v.addWidget(hero)

        bar = QWidget(); bar.setObjectName("playBar")
        row = QHBoxLayout(bar); row.setContentsMargins(24, 14, 24, 14); row.setSpacing(16)
        logo = QLabel(); logo.setPixmap(instance_qicon("grass_block").pixmap(52, 52))
        info = QVBoxLayout(); title = QLabel("Minecraft: Rust Edition"); title.setObjectName("h2")
        self.status = QLabel("Horizon · Rust · Java Edition 26.3")
        self.status.setObjectName("subtle")
        info.addWidget(title); info.addWidget(self.status)
        self.play = QPushButton("PLAY"); self.play.setObjectName("playBtn")
        self.play.setMinimumSize(270, 60)
        self.play.setStyleSheet(ui_styles.play_button_style(ui_styles.GREEN_LIGHT, ui_styles.GREEN_DARK))
        self.play.clicked.connect(self._play)
        row.addWidget(logo); row.addLayout(info, 1); row.addWidget(self.play)
        v.addWidget(bar)

        body = QWidget(); bv = QVBoxLayout(body); bv.setContentsMargins(24, 20, 24, 26); bv.setSpacing(14)
        bv.addWidget(FeaturedVideoCard(
            "tm_SUAYyyEo", "Horizon: Rust 26.3 Preview",
            "Community overview of Horizon. The project is unofficial and requires your own Java 26.3 files."))
        note = QLabel(
            "Horizon is a native Rust reimplementation of Minecraft: Java Edition 26.3. "
            "The official Horizon launcher installs and prepares the game from your own licensed Minecraft files. "
            "It uses its own Microsoft sign-in and data folder; it does not use CxW's Java installations or Java mods.")
        note.setObjectName("subtle"); note.setWordWrap(True)
        bv.addWidget(note)
        v.addWidget(body); v.addStretch(1)
        layout = QVBoxLayout(self); layout.setContentsMargins(0, 0, 0, 0); layout.addWidget(scroll_wrap(inner))

    def _play(self):
        launcher = find_horizon_launcher()
        if not launcher:
            QDesktopServices.openUrl(QUrl(HORIZON_DOWNLOADS))
            self.status.setText("Install Horizon, sign in with your Java account, then press Play here again.")
            return
        try:
            options = {"cwd": str(launcher.parent), "close_fds": True}
            if sys.platform == "win32":
                options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            else:
                options["start_new_session"] = True
            subprocess.Popen([str(launcher), "play"], **options)
            self.status.setText("Horizon is preparing or starting Minecraft 26.3 in its own launcher.")
        except OSError as exc:
            QMessageBox.warning(self, "Horizon Launcher", f"Tidak dapat membuka Horizon: {exc}")


class HorizonSkinsTab(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self); layout.setContentsMargins(32, 30, 32, 30); layout.setSpacing(12)
        title = QLabel("Skins"); title.setObjectName("h1")
        detail = QLabel(
            "Horizon uses the skin on your Minecraft Java profile. Sign in with the same Microsoft account "
            "in Horizon, edit the skin on the official profile page, then reopen the game.")
        detail.setObjectName("subtle"); detail.setWordWrap(True)
        open_profile = QPushButton("Edit Minecraft skin  ↗"); open_profile.setObjectName("primary")
        open_profile.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(HORIZON_SKIN_EDITOR)))
        layout.addWidget(title); layout.addWidget(detail); layout.addWidget(open_profile, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addStretch(1)


class HorizonModsTab(QWidget):
    """Manage Horizon .hmod packages in a selected Horizon game directory."""
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        root = QVBoxLayout(self); root.setContentsMargins(28, 24, 28, 24); root.setSpacing(12)
        heading = QHBoxLayout()
        title = QLabel("Horizon Mods"); title.setObjectName("h1")
        self.catalog = QPushButton("Official Horizon mod catalog  ↗"); self.catalog.setObjectName("ghost")
        self.catalog.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(HORIZON_MODS)))
        heading.addWidget(title); heading.addStretch(1); heading.addWidget(self.catalog)
        root.addLayout(heading)
        description = QLabel(
            "This page uses Horizon's own .hmod format. Java .jar mods and Java mod catalogs do not run here. "
            "Native Horizon mods can execute code with your user permissions, so install only sources you trust.")
        description.setObjectName("subtle"); description.setWordWrap(True)
        root.addWidget(description)

        folder_row = QHBoxLayout()
        self.folder = QLineEdit(str(ctx.settings.get("horizon_game_dir", "")))
        self.folder.setPlaceholderText("Choose the Horizon game folder containing options.txt")
        choose = QPushButton("Choose game folder…"); choose.clicked.connect(self._choose_folder)
        folder_row.addWidget(self.folder, 1); folder_row.addWidget(choose)
        root.addLayout(folder_row)

        self.mods = QListWidget(); root.addWidget(self.mods, 1)
        buttons = QHBoxLayout()
        add = QPushButton("Import .hmod…"); add.setObjectName("primary"); add.clicked.connect(self._import_mod)
        remove = QPushButton("Remove selected"); remove.clicked.connect(self._remove_selected)
        open_folder_btn = QPushButton("Open mods folder"); open_folder_btn.clicked.connect(self._open_folder)
        refresh = QPushButton("Refresh"); refresh.clicked.connect(self._refresh)
        buttons.addWidget(add); buttons.addWidget(remove); buttons.addWidget(open_folder_btn)
        buttons.addStretch(1); buttons.addWidget(refresh); root.addLayout(buttons)
        self.status = QLabel("Choose the folder Horizon uses for this instance; CxW never copies Java or game assets.")
        self.status.setObjectName("subtle"); self.status.setWordWrap(True); root.addWidget(self.status)
        self.folder.editingFinished.connect(self._save_folder)
        self.mods.itemChanged.connect(self._toggle_mod)
        self._refresh()

    def _game_dir(self):
        value = self.folder.text().strip()
        return Path(value).expanduser() if value else None

    def _save_folder(self):
        path = self._game_dir()
        self.ctx.settings.set("horizon_game_dir", str(path) if path else "")
        self.ctx.settings.save()
        self._refresh()

    def _choose_folder(self):
        initial = self._game_dir() or horizon_data_dir()
        path = QFileDialog.getExistingDirectory(self, "Select Horizon game folder", str(initial))
        if path:
            self.folder.setText(path)
            self._save_folder()

    def _mods_dir(self):
        game_dir = self._game_dir()
        if not game_dir or not (game_dir / "options.txt").is_file():
            return None
        return game_dir / "horizon-mods"

    @staticmethod
    def _manifest(path):
        with zipfile.ZipFile(path) as archive:
            raw = archive.read("horizon-mod.toml").decode("utf-8")
        mod_id = re.search(r'(?m)^\s*id\s*=\s*["\']([a-z0-9_]{1,64})["\']', raw)
        mod_name = re.search(r'(?m)^\s*name\s*=\s*["\']([^"\']{1,100})["\']', raw)
        if not mod_id:
            raise ValueError("Manifest .hmod harus memiliki id yang terdiri dari a-z, 0-9, atau underscore.")
        return mod_id.group(1), mod_name.group(1) if mod_name else mod_id.group(1)

    def _enabled_path(self):
        game_dir = self._game_dir()
        return game_dir / "horizon-mods.txt" if game_dir else None

    def _enabled_ids(self):
        path = self._enabled_path()
        if not path or not path.is_file():
            return set()
        return {m.group(1) for line in path.read_text(encoding="utf-8", errors="replace").splitlines()
                if (m := re.match(r"^mod\.([a-z0-9_]+):true$", line.strip()))}

    def _write_enabled(self, ids):
        path = self._enabled_path()
        if not path:
            return
        try:
            other = [line for line in path.read_text(encoding="utf-8").splitlines()
                     if not re.match(r"^\s*mod\.[a-z0-9_]+:", line)]
        except OSError:
            other = []
        other.extend(f"mod.{mod_id}:true" for mod_id in sorted(ids))
        path.write_text("\n".join(other) + ("\n" if other else ""), encoding="utf-8")

    def _refresh(self):
        self.mods.blockSignals(True); self.mods.clear()
        folder = self._mods_dir()
        if not folder:
            self.mods.addItem("Choose the Horizon game folder that contains options.txt.")
            self.mods.blockSignals(False)
            return
        folder.mkdir(parents=True, exist_ok=True)
        enabled = self._enabled_ids()
        found = False
        for package in sorted(folder.glob("*.hmod"), key=lambda p: p.name.casefold()):
            try:
                mod_id, name = self._manifest(package)
            except Exception:
                mod_id, name = package.stem, package.name
            item = QListWidgetItem(f"{name}  ·  {package.name}")
            item.setData(Qt.ItemDataRole.UserRole, (mod_id, str(package)))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if mod_id in enabled else Qt.CheckState.Unchecked)
            self.mods.addItem(item); found = True
        if not found:
            self.mods.addItem("No .hmod packages installed in this Horizon instance yet.")
        self.mods.blockSignals(False)
        self.status.setText(f"Mod folder: {folder} · Installed mods are enabled from this list.")

    def _import_mod(self):
        folder = self._mods_dir()
        if not folder:
            QMessageBox.information(self, "Choose game folder", "Choose the Horizon instance folder containing options.txt first.")
            return
        source, _ = QFileDialog.getOpenFileName(self, "Import Horizon mod", str(Path.home()), "Horizon mod (*.hmod)")
        if not source:
            return
        try:
            mod_id, _name = self._manifest(source)
            destination = folder / f"{mod_id}.hmod"
            shutil.copy2(source, destination)
            enabled = self._enabled_ids(); enabled.add(mod_id); self._write_enabled(enabled)
            self.status.setText(f"Installed {destination.name}. Restart Horizon to load it.")
            self._refresh()
        except Exception as exc:
            QMessageBox.warning(self, "Horizon mod", f"Could not install this .hmod: {exc}")

    def _toggle_mod(self, item):
        data = item.data(Qt.ItemDataRole.UserRole)
        if not data:
            return
        mod_id, _path = data
        enabled = self._enabled_ids()
        if item.checkState() == Qt.CheckState.Checked:
            enabled.add(mod_id)
        else:
            enabled.discard(mod_id)
        self._write_enabled(enabled)

    def _remove_selected(self):
        item = self.mods.currentItem()
        data = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not data:
            return
        mod_id, path = data
        answer = QMessageBox.question(self, "Remove Horizon mod", f"Remove {Path(path).name} from this instance?")
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            Path(path).unlink(missing_ok=True)
            enabled = self._enabled_ids(); enabled.discard(mod_id); self._write_enabled(enabled)
            self._refresh()
        except OSError as exc:
            QMessageBox.warning(self, "Horizon mod", f"Could not remove the mod: {exc}")

    def _open_folder(self):
        folder = self._mods_dir()
        if folder:
            folder.mkdir(parents=True, exist_ok=True)
            open_folder(folder)


class HorizonPatchTab(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self); layout.setContentsMargins(12, 12, 12, 12)
        if QWebEngineView is not None:
            view = QWebEngineView(); view.setUrl(QUrl(HORIZON_RELEASES)); layout.addWidget(view, 1)
        else:
            title = QLabel("Horizon Patch Notes"); title.setObjectName("h1")
            detail = QLabel("Open the official Horizon release notes to see game and mod updates.")
            detail.setObjectName("subtle")
            open_notes = QPushButton("Open patch notes  ↗"); open_notes.setObjectName("primary")
            open_notes.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(HORIZON_RELEASES)))
            layout.addWidget(title); layout.addWidget(detail); layout.addWidget(open_notes, 0, Qt.AlignmentFlag.AlignLeft)
            layout.addStretch(1)


# =============================================================== splash
class SplashScreen(QWidget):
    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.SplashScreen)
        self.setObjectName("splash")
        self.setFixedSize(640, 360)
        self.setStyleSheet(f"QWidget#splash{{background:{config.MOJANG_RED};}} QLabel{{color:white;background:transparent;}}")
        v = QVBoxLayout(self); v.setContentsMargins(48, 40, 48, 36)
        v.addStretch(3)
        title = QLabel(config.APP_NAME); title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size:58px;font-weight:900;")
        sub = QLabel(config.APP_SUBTITLE); sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setStyleSheet("font-size:15px;font-weight:600;letter-spacing:7px;")
        v.addWidget(title); v.addSpacing(6); v.addWidget(sub)
        v.addStretch(3)
        self.msg = QLabel(""); self.msg.setStyleSheet("font-size:12px;color:rgba(255,255,255,200);")
        self.bar = QProgressBar(); self.bar.setRange(0, 100); self.bar.setTextVisible(False); self.bar.setFixedHeight(6)
        self.bar.setStyleSheet("QProgressBar{background:rgba(255,255,255,70);border:none;border-radius:3px;}"
                               "QProgressBar::chunk{background:white;border-radius:3px;}")
        v.addWidget(self.msg); v.addSpacing(6); v.addWidget(self.bar)
        scr = QApplication.primaryScreen().availableGeometry()
        self.move(scr.center().x() - 320, scr.center().y() - 180)

    def progress(self, value, text):
        self.bar.setValue(value)
        self.msg.setText(text)
        QApplication.processEvents()


# =============================================================== jendela utama
class MainWindow(QMainWindow):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle(config.APP_NAME)
        self.resize(1440, 900)
        self.setMinimumSize(940, 620)
        self.setWindowIcon(icon("creeper"))
        central = QWidget(); central.setObjectName("content")
        root = QHBoxLayout(central); root.setContentsMargins(0, 0, 0, 0); root.setSpacing(0)
        self.setCentralWidget(central)

        # ---- halaman
        self.stack = QStackedWidget()
        self.home = EditionPage(accent=ui_styles.GREEN_LIGHT)
        self.home.add_tab("Home", PlayTab(ctx, "home", accent=ui_styles.GREEN_LIGHT))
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
        self.rust.add_tab("Play", HorizonPlayTab())
        self.rust.add_tab("Skins", HorizonSkinsTab())
        self.rust.add_tab("Mods", HorizonModsTab(ctx))
        self.rust.add_tab("Patch", HorizonPatchTab())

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
            "https://www.minecraft.net/en-us/about-dungeons-ii", "1912410",
            "Opens the Steam edition when installed. The official Minecraft page handles the Microsoft Store and game installation.",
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
            "https://www.minecraft.net/en-us/about-dungeons", "1672970",
            "Launches the Steam edition when it is installed. Store and account access are managed by the official platform.",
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
            "https://www.minecraft.net/en-us/about-legends", "1928870",
            "Launches the Steam edition when it is installed. Store and account access are managed by the official platform.",
            ui_styles.BLUE, ui_styles.BLUE_DARK))
        self.legends.add_tab("FAQ", InfoTab(
            "Frequently Asked Questions", "Visit the official Minecraft Legends page for help and game details.",
            [("Open Minecraft Legends", lambda: QDesktopServices.openUrl(QUrl("https://www.minecraft.net/en-us/about-legends")))]))
        self.legends.add_tab("Installation", InfoTab(
            "Installation", "Minecraft Legends installation is managed by the official store.",
            [("Official game page", lambda: QDesktopServices.openUrl(QUrl("https://www.minecraft.net/en-us/about-legends")))]))
        self.legends.add_tab("Patch Notes", InfoTab("Patch Notes", "See the official Minecraft Legends news and updates."))

        self.settings_page = SettingsPage(ctx)
        self.log_page = LogPage(ctx)
        self.news_page = WhatsNewPage(ctx)
        for page in (self.home, self.java, self.bedrock, self.dungeons2, self.dungeons, self.legends,
                     self.settings_page, self.log_page, self.news_page, self.rust):
            self.stack.addWidget(page)

        # ---- sidebar
        sidebar = QWidget(); sidebar.setObjectName("sidebar"); sidebar.setFixedWidth(226)
        sv = QVBoxLayout(sidebar); sv.setContentsMargins(0, 0, 0, 0); sv.setSpacing(0)
        brand_bar = QWidget(); brand_bar.setObjectName("sidebarBrand")
        brand_row = QHBoxLayout(brand_bar); brand_row.setContentsMargins(14, 14, 10, 14); brand_row.setSpacing(10)
        self.brand_icon = QLabel(); self.brand_icon.setFixedSize(40, 40)
        self.brand_icon.setPixmap(icon("creeper").pixmap(40, 40))
        brand_copy = QVBoxLayout(); brand_copy.setSpacing(2)
        self.brand_title = QLabel("CxW Launcher"); self.brand_title.setObjectName("brandTitle")
        self.brand_caption = QLabel("MINECRAFT GAME HUB"); self.brand_caption.setObjectName("brandCaption")
        brand_copy.addWidget(self.brand_title); brand_copy.addWidget(self.brand_caption)
        brand_row.addWidget(self.brand_icon); brand_row.addLayout(brand_copy, 1)
        sv.addWidget(brand_bar)
        self.profile = QPushButton(); self.profile.setObjectName("profileBtn")
        self.profile.setIconSize(QSize(38, 38)); self.profile.setIcon(icon("user"))
        self.profile.setCursor(Qt.CursorShape.PointingHandCursor)
        self.profile.clicked.connect(self._profile_menu)
        sv.addWidget(self.profile); sv.addSpacing(8)
        self.nav = QButtonGroup(self); self.nav.setExclusive(True)
        self.nav_buttons = []

        def nav_btn(text, ic, idx, checked=False):
            b = QPushButton("  " + text); b.setObjectName("sideBtn"); b.setCheckable(True)
            if ic in {"home", "cube", "windows", "dungeons", "dungeons2", "legends", "news", "settings", "log"}:
                b.setIcon(icon(ic))
            else:
                b.setIcon(instance_qicon(ic))
            b.setIconSize(QSize(30, 30)); b.setMinimumHeight(56)
            b.setToolTip(text.replace("\n", " "))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setChecked(checked); self.nav.addButton(b)
            b.clicked.connect(lambda _=False, i=idx: self.stack.setCurrentIndex(i))
            sv.addWidget(b)
            self.nav_buttons.append((b, text))
        nav_btn("Home", "home", 0, True)
        nav_btn("MINECRAFT:\nJava Edition", "grass_block", 1)
        nav_btn("Minecraft: Rust Edition", "grass_block", 9)
        nav_btn("Minecraft for Windows", "dirt", 2)
        nav_btn("Minecraft Dungeons II", "dungeons2", 3)
        nav_btn("Minecraft Dungeons", "dungeons", 4)
        nav_btn("Minecraft Legends", "legends", 5)
        sv.addStretch(1)
        nav_btn("What's New", "news", 8)
        nav_btn("Settings", "settings", 6)
        nav_btn("Game Log", "log", 7)
        ver = QLabel(f"v{config.APP_VERSION}"); ver.setObjectName("version"); sv.addWidget(ver)
        self.sidebar = sidebar
        self._sidebar_compact = None
        root.addWidget(sidebar); root.addWidget(self.stack, 1)
        self.stack.currentChanged.connect(self._apply_accent)
        self._apply_accent(self.stack.currentIndex())

        # ---- sinyal
        ctx.account_changed.connect(self._account_changed)
        ctx.selected_changed.connect(self._gate_mods)
        ctx.instances_changed.connect(self._gate_mods)
        ctx.error_occurred.connect(lambda m: QMessageBox.critical(self, "Terjadi kesalahan", m))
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

    def _set_sidebar_compact(self, compact):
        if compact == self._sidebar_compact:
            return
        self._sidebar_compact = compact
        self.sidebar.setFixedWidth(74 if compact else 226)
        self.brand_title.setVisible(not compact)
        self.brand_caption.setVisible(not compact)
        self.profile.setText("" if compact else getattr(self, "_profile_label", "  Belum masuk\n  Klik untuk login"))
        self.profile.setToolTip(getattr(self, "_profile_label", "Akun"))
        for button, label in self.nav_buttons:
            button.setText("" if compact else "  " + label)
            button.setStyleSheet("text-align:center;padding-left:0;padding-right:0;" if compact else "")

    def _gate_mods(self):
        inst = self.ctx.selected()
        ok = bool(inst) and inst["loader"].lower() in config.MOD_LOADERS
        tip = "" if ok else "Tab Mods aktif jika instalasi yang dipilih memakai Fabric, Quilt, Forge, atau NeoForge."
        self.java.set_tab_enabled("Mods", ok, tip)

    def _apply_accent(self, page_index):
        accents = {
            0: ui_styles.GREEN_LIGHT, 1: ui_styles.GREEN_LIGHT, 2: ui_styles.GREEN_LIGHT,
            3: ui_styles.GOLD, 4: ui_styles.GOLD, 5: ui_styles.BLUE,
            6: ui_styles.GREEN_LIGHT, 7: ui_styles.GREEN_LIGHT, 8: ui_styles.GREEN_LIGHT,
        }
        accent = accents.get(page_index, ui_styles.GREEN_LIGHT)
        self.sidebar.setStyleSheet(
            f"QPushButton#sideBtn:checked{{border-left:4px solid {accent};font-weight:700;}}"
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
            if not state["ctx"].accounts.accounts:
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
