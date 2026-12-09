"""Extract the Creeper sprite from supplied Claude.zip installer artwork."""
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QImage

root = Path(__file__).resolve().parent.parent
sheet = QImage(str(root / "assets" / "reference" / "2.webp"))
if sheet.isNull():
    raise SystemExit("Claude.zip installer artwork could not be read")
out = root / "assets" / "reference"
# Crop the Creeper shown in the supplied installer artwork.
sprite = sheet.copy(675, 56, 96, 128).scaled(192, 256, Qt.AspectRatioMode.IgnoreAspectRatio,
                                            Qt.TransformationMode.FastTransformation)
if not sprite.save(str(out / "creeper.png"), "PNG"):
    raise SystemExit("Could not write extracted creeper sprite")

# Preserve the block icon picker shown in the supplied installation screenshot.
sheet = QImage(str(out / "11.jpg"))
centers_x = [52, 95, 138, 181, 224, 267, 310, 353, 396, 439, 482]
centers_y = [113, 155, 198, 241, 284, 328]
for row, cy in enumerate(centers_y):
    for col, cx in enumerate(centers_x):
        tile = sheet.copy(cx - 16, cy - 16, 32, 32).scaled(96, 96, Qt.AspectRatioMode.IgnoreAspectRatio,
                                                          Qt.TransformationMode.FastTransformation)
        if not tile.save(str(root / "assets" / "instance_icons" / f"ref_{row * len(centers_x) + col + 1:02}.png"), "PNG"):
            raise SystemExit("Could not write instance sprite")

# Reference toolbar sprites: plus, search and dropdown from the installation screen;
# crafting table, chest and TNT from the supplied block icon sheet.
ui = QImage(str(out / "9.png"))
captures = {
    "plus": (ui, 12, 62, 17, 17), "search": (ui, 71, 63, 13, 14),
    "chevron-down": (ui, 263, 63, 13, 11),
    "edit": (sheet, 36, 136, 35, 35), "folder": (sheet, 293, 92, 35, 35),
    "trash": (sheet, 378, 312, 35, 35),
}
for name, (image, x, y, width, height) in captures.items():
    crop = image.copy(x, y, width, height).scaled(96, 96, Qt.AspectRatioMode.KeepAspectRatio,
                                                  Qt.TransformationMode.FastTransformation)
    if not crop.save(str(out / f"{name}.png"), "PNG"):
        raise SystemExit(f"Could not write {name} reference icon")
