"""Tema gelap ala launcher resmi Minecraft + helper ikon."""
import os
from functools import lru_cache

from PyQt6.QtGui import QIcon

import config

BG = "#121212"
SIDEBAR = "#232120"
CARD = "#232323"
CARD_HOVER = "#2B2B2B"
TEXT = "#FFFFFF"
SUBTLE = "#A0A0A0"
GREEN = "#3C8527"
GREEN_LIGHT = "#52A535"
GREEN_DARK = "#1D4D13"
GOLD = "#D7A928"
GOLD_DARK = "#704B09"
BLUE = "#2C8FD6"
BLUE_DARK = "#124B78"
RED = config.MOJANG_RED


def play_button_style(accent: str = GREEN, edge: str = GREEN_DARK) -> str:
    hover = {GREEN: GREEN_LIGHT, GREEN_LIGHT: "#63B944", GOLD: "#E7BC40", BLUE: "#4DA4E8"}.get(accent, accent)
    return f"""
        QPushButton#playBtn {{ background:{accent}; color:#FFFFFF; border:1px solid {edge};
            border-radius:4px; font-size:16px; font-weight:800; padding:6px 18px; }}
        QPushButton#playBtn:hover {{ background:{hover}; border-color:{hover}; }}
        QPushButton#playBtn:pressed {{ background:{edge}; }}
        QPushButton#playBtn:disabled {{ background:#404044; color:#919196; border-color:#404044; }}
    """


@lru_cache(maxsize=None)
def icon(name: str) -> QIcon:
    reference_icons = {
        "windows": "6.jpg", "dungeons": "7.jpg", "legends": "8.png", "dungeons2": "20.png",
    }
    if name == "creeper":
        return QIcon(config.resource_path(os.path.join("assets", "icons", "launcher-creeper.png")))
    if name == "cube":
        return QIcon(config.resource_path(os.path.join("assets", "instance_icons", "grass_block.png")))
    if name in reference_icons:
        ref = config.resource_path(os.path.join("assets", "reference", reference_icons[name]))
        if os.path.isfile(ref):
            return QIcon(ref)
    return QIcon(config.resource_path(os.path.join("assets", "icons", f"{name}.svg")))


@lru_cache(maxsize=None)
def social_icon(name: str) -> QIcon:
    """Simple Icons (CC0) brand glyphs for the About page, brand colors baked into the SVG."""
    return QIcon(config.resource_path(os.path.join("assets", "icons", "social", f"{name}.svg")))


def instance_icon_dir() -> str:
    return config.resource_path(os.path.join("assets", "instance_icons"))


def list_instance_icons() -> list:
    d = instance_icon_dir()
    builtins = []
    if os.path.isdir(d):
        builtins = [os.path.splitext(f)[0] for f in os.listdir(d)
                    if f.lower().endswith(".png") and
                    (f.startswith("block_") or not f.startswith("ref_"))]
    custom = []
    if config.CUSTOM_ICONS_DIR.is_dir():
        custom = [str(path) for path in config.CUSTOM_ICONS_DIR.glob("*.png")]
    blocks = sorted((n for n in builtins if n.startswith("block_")), key=lambda n: int(n[6:]))
    other = sorted(n for n in builtins if not n.startswith("block_"))
    return blocks + other + sorted(custom, key=str.casefold)


@lru_cache(maxsize=None)
def instance_qicon(ref: str) -> QIcon:
    """ref = nama ikon bawaan ('grass_block') atau path file gambar kustom."""
    if ref and os.path.isfile(ref):
        return QIcon(ref)
    for ext in (".png", ".jpg"):
        path = os.path.join(instance_icon_dir(), f"{ref or 'grass_block'}{ext}")
        if os.path.isfile(path):
            return QIcon(path)
    return QIcon(config.resource_path(os.path.join("assets", "instance_icons", "grass_block.png")))


STYLESHEET = f"""
* {{ font-family: "Inter"; font-size: 14px; color: {TEXT}; }}
QMainWindow, QDialog, QWidget#content, QStackedWidget {{ background: {BG}; }}
QWidget {{ background: transparent; }}
QDialog, QMessageBox {{ background: {BG}; }}
QFrame#cxwTitleBar {{ background: #181818; border-bottom: 1px solid #303030; }}
QLabel#windowTitle {{ font-size: 13px; font-weight: 700; color: {TEXT}; }}
QToolButton#windowMinimize, QToolButton#windowMaximize, QToolButton#windowClose {{
    background: transparent; border: 0; border-radius: 0; padding: 0; font-size: 17px; color: {TEXT}; }}
QToolButton#windowMinimize:hover, QToolButton#windowMaximize:hover {{ background: #333333; }}
QToolButton#windowClose:hover {{ background: #C42B1C; }}

QWidget#sidebar {{ background: {SIDEBAR}; border-right: 1px solid #090909; }}
QPushButton#profileBtn {{ background: {SIDEBAR}; border: 1px solid #090909; border-bottom: 2px solid #090909; text-align: left; padding: 8px 10px;
    font-size: 13px; }}
QPushButton#profileBtn:hover {{ background: #35312E; }}
QPushButton#sideBtn {{ background: #292625; border: 1px solid #090909; border-left: 4px solid transparent;
    text-align: left; padding: 7px 7px; margin: 0; border-radius: 0; font-size: 12px; font-weight: 700; }}
QPushButton#sideBtn:hover {{ background: #35312E; }}
QPushButton#sideBtn:checked {{ background: #39402C; border-left: 4px solid {GREEN_LIGHT}; font-weight: 800; }}
QLabel#version {{ color: {SUBTLE}; background: {SIDEBAR}; padding: 3px 8px; font-size: 11px; border-top: 1px solid #090909; }}

QLabel#brand {{ font-size: 14px; font-weight: 800; letter-spacing: 0.5px; color: {TEXT}; }}
QLabel#h1 {{ font-size: 28px; font-weight: 800; }}
QLabel#h2 {{ font-size: 20px; font-weight: 700; }}
QLabel#bannerTitle {{ font-size: 23px; font-weight: 800; color: #FFFFFF; }}
QLabel#subtle {{ color: {SUBTLE}; }}
QLabel#pill {{ background: #3A3B3F; border-radius: 4px; padding: 3px 9px; color: {TEXT}; }}
QLabel#newsTitle {{ font-size: 14px; font-weight: 800; letter-spacing: 0.2px; }}

QPushButton#tab {{ background: transparent; border: none; border-bottom: 3px solid transparent;
    padding: 8px 14px; color: {SUBTLE}; font-size: 15px; }}
QPushButton#tab:hover {{ color: {TEXT}; }}
QPushButton#tab:checked {{ color: {TEXT}; font-weight: 700; border-bottom: 3px solid {GREEN_LIGHT}; }}
QPushButton#tab:disabled {{ color: #55565A; }}

QPushButton {{ background: #232323; border: 1px solid #505050; border-radius: 4px; padding: 8px 16px; }}
QPushButton:hover {{ background: #303030; }}
QPushButton:pressed {{ background: #2F3033; }}
QPushButton:disabled {{ color: #6A6B70; background: #2A2B2E; border-color: #333; }}
QPushButton:checked {{ background: #4A4B50; }}
QPushButton#primary {{ background: {GREEN}; border: 1px solid {GREEN}; border-radius: 4px; font-weight: 700; }}
QPushButton#primary:hover {{ background: {GREEN_LIGHT}; }}
QPushButton#danger {{ background: #8A2A2A; border-color: #5E1B1B; }}
QPushButton#danger:hover {{ background: #A33333; }}
QPushButton#playBtn {{ background: {GREEN}; border: 1px solid {GREEN_DARK}; border-radius: 4px;
    font-size: 16px; font-weight: 800; padding: 6px 18px; }}
QPushButton#playBtn:hover {{ background: {GREEN_LIGHT}; }}
QPushButton#playBtn:disabled {{ background: #404044; color: #919196; border-color: #404044; }}
QPushButton#ghost {{ background: transparent; border: 1px solid #8A8B90; padding: 7px 14px; }}
QPushButton#ghost:hover {{ background: #2F3033; }}

QWidget#playBar {{ background: #121212; border-top: 1px solid #353535; }}
QFrame#heroPromo {{ background: #171717; border: 1px solid #090909; }}
QLabel#promoEyebrow {{ color: {SUBTLE}; font-size: 11px; font-weight: 800; letter-spacing: 1px; }}
QWidget#card, QFrame#card {{ background: {CARD}; border: 1px solid #3B3B3B; border-radius: 4px; }}
QFrame#card:hover {{ background: {CARD_HOVER}; border-color: #686868; }}

QLineEdit, QSpinBox, QComboBox, QPlainTextEdit, QTextBrowser, QTextEdit {{
    background: #1B1B1B; border: 1px solid #464646; border-radius: 2px; padding: 6px 8px;
    selection-background-color: {GREEN}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border: 1px solid {GREEN_LIGHT}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox QAbstractItemView {{ background: #1E1F22; border: 1px solid #3A3B3F; selection-background-color: {GREEN}; }}
QPlainTextEdit#log {{ font-size: 12px; }}

QListWidget {{ background: #151618; border: 1px solid #2E2F33; border-radius: 4px; outline: none; }}
QListWidget::item {{ padding: 8px; border-radius: 4px; }}
QListWidget::item:selected {{ background: #2E3A2B; }}
QListWidget::item:hover {{ background: #26272B; }}
QListWidget#installationsList {{ background: transparent; border: none; }}
QListWidget#installationsList::item {{ background: #1D1D1D; border: 1px solid #383838; border-radius: 2px; padding: 12px 14px; }}
QListWidget#installationsList::item:selected {{ background: #253321; border: 1px solid {GREEN}; }}
QListWidget#installationsList::item:hover {{ background: #292929; }}

QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid #6A6B70; border-radius: 3px; background: #151618; }}
QCheckBox::indicator:checked {{ background: {GREEN}; border-color: {GREEN_LIGHT}; }}

QSlider::groove:horizontal {{ height: 4px; background: #3A3B3F; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {GREEN_LIGHT}; width: 14px; margin: -6px 0; border-radius: 7px; }}
QSlider::sub-page:horizontal {{ background: {GREEN}; border-radius: 2px; }}

QProgressBar {{ background: #245216; border: 1px solid #1D4D13; border-radius: 0; height: 22px; text-align: center; font-size: 15px; font-weight: 800; color: #FFFFFF; }}
QProgressBar::chunk {{ background: #65B83D; border: 0; border-radius: 0; }}
QProgressBar#activityProgress {{ background: #242424; border: 1px solid #3C3C3C; height: 12px; }}
QProgressBar#activityProgress::chunk {{ background: {GREEN_LIGHT}; }}

QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: #1B1B1B; width: 12px; margin: 0; border-left: 1px solid #303030; }}
QScrollBar::handle:vertical {{ background: #555555; border: 1px solid #777777; border-radius: 0; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {GREEN}; border-color: {GREEN_LIGHT}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; border: none; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QScrollBar:horizontal {{ background: #1B1B1B; height: 12px; margin: 0; border-top: 1px solid #303030; }}
QScrollBar::handle:horizontal {{ background: #555555; border: 1px solid #777777; border-radius: 0; min-width: 30px; }}
QScrollBar::handle:horizontal:hover {{ background: {GREEN}; border-color: {GREEN_LIGHT}; }}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; }}

QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; padding: 8px 18px; color: {SUBTLE}; border-bottom: 3px solid transparent; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 3px solid {GREEN_LIGHT}; }}

QLabel#aboutSection {{ font-size: 11px; font-weight: 800; letter-spacing: 1px; color: #A0A0A5; }}
QLabel#aboutSummary {{ color: {GREEN_LIGHT}; font-weight: 700; }}
QPushButton#socialBtn {{ background: #1B1B1B; border: 1px solid #464646; border-radius: 4px; padding: 8px 12px; font-size: 14px; text-align: left; }}
QPushButton#socialBtn:hover {{ background: {CARD}; border-color: #686868; }}
QPushButton#socialBtn:pressed {{ background: #2F3033; }}
QPushButton#licenseTab {{ background: transparent; border: 1px solid #3B3B3B; border-radius: 4px; padding: 6px 12px; color: {SUBTLE}; }}
QPushButton#licenseTab:hover {{ background: {CARD}; color: {TEXT}; }}
QPushButton#licenseTab:checked {{ background: {CARD}; border-color: {GREEN}; color: {TEXT}; font-weight: 700; }}
QPlainTextEdit#licenseView {{ font-size: 12px; }}
QPushButton#libraryTab {{ background: transparent; border: 1px solid transparent; padding: 8px 12px; }}
QPushButton#libraryTab:hover {{ background: #232323; }}
QPushButton#libraryTab:checked {{ background: #232323; border-color: {GREEN}; }}
QStatusBar#activityStatus {{ background: #181818; border-top: 1px solid #303030; color: {SUBTLE}; min-height: 26px; }}
QStatusBar#activityStatus::item {{ border: none; }}
QMenu {{ background: #1E1F22; border: 1px solid #3A3B3F; padding: 4px; }}
QMenu::item {{ padding: 8px 24px 8px 12px; border-radius: 3px; }}
QMenu::item:selected {{ background: {GREEN}; }}
QMenu::separator {{ height: 1px; background: #3A3B3F; margin: 4px 6px; }}
QToolTip {{ background: #1E1F22; color: {TEXT}; border: 1px solid #3A3B3F; padding: 4px; }}
"""
