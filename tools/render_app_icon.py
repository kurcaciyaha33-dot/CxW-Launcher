"""Build platform icons from the supplied launcher and setup artwork."""
import struct
from pathlib import Path

from PyQt6.QtCore import QBuffer, QIODevice, Qt
from PyQt6.QtGui import QImage

root = Path(__file__).resolve().parent.parent
assets = root / "assets"


def png_bytes(image: QImage, size: int) -> bytes:
    scaled = image.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                          Qt.TransformationMode.SmoothTransformation)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not scaled.save(buffer, "PNG"):
        raise SystemExit(f"Could not encode {size}px icon")
    return bytes(buffer.data())


def write_ico(source: Path, destination: Path):
    image = QImage(str(source))
    if image.isNull():
        raise SystemExit(f"Could not load icon source: {source}")
    sizes = (256, 128, 64, 48, 32, 16)
    payloads = [(size, png_bytes(image, size)) for size in sizes]
    offset = 6 + 16 * len(payloads)
    entries = []
    for size, payload in payloads:
        dimension = 0 if size == 256 else size
        entries.append(struct.pack("<BBBBHHII", dimension, dimension, 0, 0, 1, 32,
                                    len(payload), offset))
        offset += len(payload)
    destination.write_bytes(struct.pack("<HHH", 0, 1, len(payloads)) + b"".join(entries)
                            + b"".join(payload for _, payload in payloads))


def write_icns(source: Path, destination: Path):
    image = QImage(str(source))
    if image.isNull():
        raise SystemExit(f"Could not load icon source: {source}")
    chunks = []
    for size, kind in ((16, b"icp4"), (32, b"icp5"), (64, b"icp6"),
                       (128, b"ic07"), (256, b"ic08"), (512, b"ic09"), (1024, b"ic10")):
        payload = png_bytes(image, size)
        chunks.append(kind + struct.pack(">I", len(payload) + 8) + payload)
    body = b"".join(chunks)
    destination.write_bytes(b"icns" + struct.pack(">I", len(body) + 8) + body)


launcher_icon = assets / "icons" / "launcher-creeper.png"
setup_icon = assets / "icons" / "setup-icon.png"
if not QImage(str(launcher_icon)).isNull():
    image = QImage(str(launcher_icon))
    if not image.scaled(256, 256, Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation).save(str(assets / "app_icon.png"), "PNG"):
        raise SystemExit("Could not save launcher app icon")
    write_ico(launcher_icon, assets / "app_icon.ico")
    write_icns(launcher_icon, assets / "app_icon.icns")
else:
    raise SystemExit(f"Could not load launcher icon source: {launcher_icon}")

write_ico(setup_icon, assets / "setup_icon.ico")
