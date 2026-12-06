"""Crop the supplied block artwork into a 32×32 installation icon atlas."""
import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtCore import QRectF
from PyQt6.QtGui import QColor, QGuiApplication, QImage, QPainter
from PyQt6.QtSvg import QSvgRenderer


ROOT = Path(__file__).resolve().parent.parent
SPRITES = ROOT / "assets" / "sprites"
ICONS = ROOT / "assets" / "instance_icons"
GRID_SOURCE = SPRITES / "installation-icons-grid-source.png"
COLUMN_SOURCE = SPRITES / "installation-icons-column-source.png"
ICON_SIZE = 32
GAP = 4
GRID_COLUMNS = 10
GRID_TILE_WIDTH = 42


def remove_background(tile: QImage) -> QImage:
    """Make the connected charcoal canvas transparent without cutting dark pixels inside blocks."""
    tile = tile.convertToFormat(QImage.Format.Format_ARGB32)
    width, height = tile.width(), tile.height()
    seen = set()
    stack = []

    def is_background(x, y):
        c = tile.pixelColor(x, y)
        return max(c.red(), c.green(), c.blue()) <= 28 and max(c.red(), c.green(), c.blue()) - min(
            c.red(), c.green(), c.blue()
        ) <= 8

    for x in range(width):
        for y in (0, height - 1):
            if is_background(x, y):
                stack.append((x, y))
    for y in range(height):
        for x in (0, width - 1):
            if is_background(x, y):
                stack.append((x, y))

    while stack:
        x, y = stack.pop()
        if (x, y) in seen or not is_background(x, y):
            continue
        seen.add((x, y))
        tile.setPixelColor(x, y, QColor(0, 0, 0, 0))
        if x:
            stack.append((x - 1, y))
        if x + 1 < width:
            stack.append((x + 1, y))
        if y:
            stack.append((x, y - 1))
        if y + 1 < height:
            stack.append((x, y + 1))
    return tile


def square_crop(image: QImage, x: int, y: int, width: int, height: int) -> QImage:
    size = min(width, height)
    left = x + (width - size) // 2
    top = y + (height - size) // 2
    return remove_background(image.copy(left, top, size, size)).scaled(
        ICON_SIZE, ICON_SIZE, Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.FastTransformation,
    )


def svg_icon(path: Path) -> QImage:
    renderer = QSvgRenderer(str(path))
    image = QImage(ICON_SIZE, ICON_SIZE, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    renderer.render(painter, QRectF(1, 1, ICON_SIZE - 2, ICON_SIZE - 2))
    painter.end()
    return image


def main():
    app = QGuiApplication.instance() or QGuiApplication([])
    grid = QImage(str(GRID_SOURCE))
    column = QImage(str(COLUMN_SOURCE))
    if grid.isNull() or column.isNull():
        raise SystemExit("The supplied installation icon source images are missing.")
    ICONS.mkdir(parents=True, exist_ok=True)

    cropped = []
    for row in range(6):
        y0, y1 = round(row * grid.height() / 6), round((row + 1) * grid.height() / 6)
        for col in range(GRID_COLUMNS):
            x0 = col * GRID_TILE_WIDTH
            x1 = x0 + GRID_TILE_WIDTH
            sprite = square_crop(grid, x0, y0, x1 - x0, y1 - y0)
            if row == 0 and col == 7:
                # The supplied coal-dark cube is nearly identical to the black sheet background.
                # Use the bundled Minecraft obsidian block for a readable 32×32 sprite instead.
                sprite = svg_icon(ICONS / "obsidian.svg")
                cropped.append((sprite, "grid-fallback", row, col))
                continue
            if any(sprite.pixelColor(x, y).alpha() for x in range(ICON_SIZE) for y in range(ICON_SIZE)):
                cropped.append((sprite, "grid", row, col))
    for row in range(5):
        y0, y1 = round(row * column.height() / 5), round((row + 1) * column.height() / 5)
        cropped.append((square_crop(column, 0, y0, column.width(), y1 - y0), "column", row, 0))

    columns = GRID_COLUMNS
    rows = (len(cropped) + columns - 1) // columns
    sheet = QImage(columns * ICON_SIZE + (columns - 1) * GAP,
                   rows * ICON_SIZE + (rows - 1) * GAP,
                   QImage.Format.Format_ARGB32)
    sheet.fill(Qt.GlobalColor.transparent)
    painter = QPainter(sheet)
    manifest = []
    for index, (sprite, source, row, col) in enumerate(cropped, 1):
        name = f"block_{index:02}.png"
        if not sprite.save(str(ICONS / name), "PNG"):
            raise SystemExit(f"Could not write {name}")
        dest_row, dest_col = divmod(index - 1, columns)
        painter.drawImage(dest_col * (ICON_SIZE + GAP), dest_row * (ICON_SIZE + GAP), sprite)
        manifest.append({"name": name, "source": source, "source_row": row, "source_column": col,
                         "x": dest_col * (ICON_SIZE + GAP), "y": dest_row * (ICON_SIZE + GAP),
                         "width": ICON_SIZE, "height": ICON_SIZE})
    painter.end()
    sheet_path = SPRITES / "installation-icons-sprite-sheet.png"
    if not sheet.save(str(sheet_path), "PNG"):
        raise SystemExit("Could not write the installation sprite sheet.")
    (SPRITES / "installation-icons-sprite-sheet.json").write_text(
        json.dumps({"icon_size": ICON_SIZE, "columns": columns, "rows": rows, "icons": manifest},
                   indent=2), encoding="utf-8"
    )
    print(f"Wrote {len(cropped)} 32×32 icons and {sheet_path}")


if __name__ == "__main__":
    main()
