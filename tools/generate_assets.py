"""Menghasilkan semua aset: ikon UI SVG, ikon instance bergaya blok Minecraft, dan ikon aplikasi.
Jalankan:  python tools/generate_assets.py   (butuh Pillow)"""
import random
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
FG = "#E6E6E6"

# ------------------------------------------------------------------ ikon UI (24x24)
UI_ICONS = {
    "home": '<path d="M3 11l9-8 9 8"/><path d="M5 10v10h14V10"/>',
    "cube": '<path d="M12 2l9 5v10l-9 5-9-5V7z"/><path d="M12 12l9-5M12 12L3 7M12 12v10"/>',
    "windows": '<rect x="3" y="3" width="8" height="8"/><rect x="13" y="3" width="8" height="8"/>'
               '<rect x="3" y="13" width="8" height="8"/><rect x="13" y="13" width="8" height="8"/>',
    "settings": '<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/>'
                '<circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>',
    "log": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 9l3 3-3 3M13 15h4"/>',
    "news": '<rect x="4" y="4" width="16" height="16" rx="2"/><path d="M8 8h8M8 12h8M8 16h5"/>',
    "user": '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4.4 3.6-8 8-8s8 3.6 8 8"/>',
    "chevron-down": '<path d="M6 9l6 6 6-6"/>',
    "play": '<path d="M7 4l13 8-13 8z" fill="%s"/>' % FG,
    "folder": '<path d="M3 6a2 2 0 012-2h4l2 2h8a2 2 0 012 2v10a2 2 0 01-2 2H5a2 2 0 01-2-2z"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "trash": '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
    "edit": '<path d="M4 20h4L19 9l-4-4L4 16z"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/>',
    "download": '<path d="M12 4v12M7 11l5 5 5-5M5 20h14"/>',
    "refresh": '<path d="M20 12a8 8 0 11-3-6.2M20 4v5h-5"/>',
    "external": '<path d="M14 4h6v6M20 4l-9 9M18 14v6H4V6h6"/>',
    "check": '<path d="M5 12l5 5 9-10"/>',
    "skin": '<path d="M8 4l-5 4 3 4 2-1v9h8v-9l2 1 3-4-5-4c-1 2-5 2-6 0z"/>',
    "mods": '<path d="M10 4a2 2 0 114 0v2h4v4h-2a2 2 0 100 4h2v4h-4v-2a2 2 0 10-4 0v2H6v-4h2a2 2 0 100-4H6V6h4z"/>',
    "realm": '<path d="M7 18a4 4 0 010-8 5 5 0 019.6-1A4.5 4.5 0 0117 18z"/>',
    "addon": '<path d="M12 3l8 4v10l-8 4-8-4V7z"/><path d="M4 7l8 4 8-4M12 11v10"/>',
    "patch": '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4M9 12h6M9 16h6"/>',
    "close": '<path d="M6 6l12 12M18 6L6 18"/>',
}


def write_ui_icons():
    out = ASSETS / "icons"
    out.mkdir(parents=True, exist_ok=True)
    for name, body in UI_ICONS.items():
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24" '
               f'fill="none" stroke="{FG}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
               f'{body}</svg>')
        (out / f"{name}.svg").write_text(svg, encoding="utf-8")


# ------------------------------------------------------------------ ikon instance (pixel 16x16)
def hx(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def shade(c, f):
    r, g, b = hx(c) if isinstance(c, str) else c
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(v * f))) for v in (r, g, b))


def noise(base, seed, spread=0.14):
    rnd = random.Random(seed)
    return [[shade(base, 1 + rnd.uniform(-spread, spread)) for _ in range(16)] for _ in range(16)]


def spots(g, color, seed, n=7, size=2):
    rnd = random.Random(seed)
    for _ in range(n):
        x, y = rnd.randint(1, 13), rnd.randint(1, 13)
        for dx in range(size):
            for dy in range(size):
                if rnd.random() > 0.2:
                    g[y + dy][x + dx] = shade(color, 1 + rnd.uniform(-0.1, 0.1))
    return g


def rect(g, x, y, w, h, c):
    for j in range(y, min(y + h, 16)):
        for i in range(x, min(x + w, 16)):
            g[j][i] = c
    return g


def b_grass():
    g = noise("#8B5A2B", 1)
    rnd = random.Random(2)
    for x in range(16):
        for y in range(4 + (rnd.random() < 0.5) + (rnd.random() < 0.3)):
            g[y][x] = shade("#5FA23A", 1 + rnd.uniform(-0.12, 0.12))
    return g


def b_stone(): return noise("#7F7F7F", 3, 0.1)


def b_cobble():
    g = noise("#808080", 4, 0.08)
    for (x, y, w, h) in ((0, 0, 7, 5), (8, 0, 8, 6), (0, 6, 5, 5), (6, 7, 6, 4), (12, 7, 4, 4), (0, 12, 8, 4), (9, 12, 7, 4)):
        rect(g, x, y, w, 1, "#555555"); rect(g, x, y, 1, h, "#555555")
        rect(g, x + 1, y + 1, max(w - 2, 1), max(h - 2, 1), shade("#9A9A9A", 0.95))
    return g


def b_planks():
    g = noise("#B8945F", 5, 0.05)
    for y in (3, 7, 11, 15):
        rect(g, 0, y, 16, 1, "#7A5C33")
    for x, y in ((4, 0), (11, 4), (6, 8), (13, 12)):
        rect(g, x, y, 1, 3, "#8E6F3F")
    return g


def ore(color, seed, n=6):
    return spots(b_stone(), color, seed, n, 2)


def b_tnt():
    g = noise("#C8281E", 8, 0.06)
    rect(g, 0, 5, 16, 6, "#E8E0D0")
    for x in (3, 4, 6, 9, 10, 12): rect(g, x, 7, 1, 2, "#2B2B2B")
    rect(g, 3, 6, 4, 1, "#2B2B2B"); rect(g, 9, 6, 4, 1, "#2B2B2B")
    return g


def b_crafting():
    g = noise("#A67C47", 9, 0.06)
    rect(g, 0, 0, 16, 4, "#6F4E2A")
    for x in (2, 6, 10): rect(g, x, 1, 2, 2, "#C9A36B")
    rect(g, 0, 5, 16, 1, "#5C3F20")
    for x in (0, 5, 10, 15): rect(g, x, 6, 1, 10, "#5C3F20")
    return g


def b_furnace():
    g = b_cobble()
    rect(g, 4, 5, 8, 7, "#2A2A2A"); rect(g, 5, 9, 6, 3, "#E8761C"); rect(g, 6, 10, 4, 2, "#FFD23F")
    return g


def b_bookshelf():
    g = noise("#B8945F", 11, 0.04)
    cols = ["#7A2F2F", "#2F4F7A", "#3E6B35", "#8A6A2A", "#5A3A7A"]
    for row in (2, 9):
        rect(g, 0, row, 16, 5, "#3A2A18")
        x = 0
        rnd = random.Random(row)
        while x < 16:
            w = rnd.choice((2, 3)); c = rnd.choice(cols)
            rect(g, x, row, min(w, 16 - x), 5, c); x += w
    return g


def b_pumpkin():
    g = noise("#D9791A", 12, 0.07)
    for x in (3, 8, 12): rect(g, x, 0, 1, 16, "#B0600F")
    rect(g, 3, 5, 3, 3, "#2A1805"); rect(g, 10, 5, 3, 3, "#2A1805")
    rect(g, 4, 10, 8, 2, "#2A1805"); rect(g, 6, 12, 4, 1, "#2A1805")
    return g


def b_creeper():
    g = noise("#4FAE3A", 13, 0.16)
    for (x, y, w, h) in ((3, 4, 3, 3), (10, 4, 3, 3), (7, 7, 2, 4), (5, 9, 2, 5), (9, 9, 2, 5)):
        rect(g, x, y, w, h, "#0E0E0E")
    return g


def b_netherrack(): return noise("#7A2A2A", 14, 0.18)
def b_obsidian(): return spots(noise("#1B1230", 15, 0.18), "#3B2A6A", 15, 5, 2)
def b_glowstone(): return spots(noise("#E8C060", 16, 0.12), "#FFF0A0", 16, 9, 2)
def b_sand(): return noise("#DCCB8A", 17, 0.06)
def b_dirt(): return noise("#8B5A2B", 18, 0.12)


INSTANCE_ICONS = {
    "grass_block": b_grass, "dirt": b_dirt, "stone": b_stone, "cobblestone": b_cobble,
    "oak_planks": b_planks, "diamond_ore": lambda: ore("#4EE8D6", 20), "iron_ore": lambda: ore("#D9B8A0", 21),
    "gold_ore": lambda: ore("#F5D142", 22), "coal_ore": lambda: ore("#262626", 23, 8),
    "tnt": b_tnt, "crafting_table": b_crafting, "furnace": b_furnace, "bookshelf": b_bookshelf,
    "pumpkin": b_pumpkin, "creeper": b_creeper, "netherrack": b_netherrack, "obsidian": b_obsidian,
    "glowstone": b_glowstone, "sand": b_sand,
}


def grid_to_svg(g):
    rects = []
    for y, row in enumerate(g):
        x = 0
        while x < 16:
            run = 1
            while x + run < 16 and row[x + run] == row[x]:
                run += 1
            rects.append(f'<rect x="{x}" y="{y}" width="{run}" height="1" fill="{row[x]}"/>')
            x += run
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" width="64" height="64" '
            'shape-rendering="crispEdges">' + "".join(rects) + "</svg>")


def write_instance_icons():
    out = ASSETS / "instance_icons"
    out.mkdir(parents=True, exist_ok=True)
    for name, fn in INSTANCE_ICONS.items():
        (out / f"{name}.svg").write_text(grid_to_svg(fn()), encoding="utf-8")


# ------------------------------------------------------------------ ikon aplikasi
def make_app_icon(size=512) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, size - 1, size - 1), radius=size // 5, fill="#EF323D")
    rnd = random.Random(7)
    s = size / 512 * 0.78
    ox, oy = size / 2, size * 0.17

    def P(x, y): return (ox + x * s, oy + y * s)
    n = 8
    u, v = (170 / n, 98 / n), (-170 / n, 98 / n)
    for i in range(n):
        for j in range(n):
            o = (i * u[0] + j * v[0], i * u[1] + j * v[1])
            pts = [o, (o[0] + u[0], o[1] + u[1]), (o[0] + u[0] + v[0], o[1] + u[1] + v[1]), (o[0] + v[0], o[1] + v[1])]
            d.polygon([P(*p) for p in pts], fill=shade("#6DB544", 1 + rnd.uniform(-0.12, 0.12)))
    ey = (0, 198 / n)
    for (x_start, y_start), ex, light in (((-170, 98), (170 / n, 98 / n), 0.92),
                                          ((0, 196), (170 / n, -98 / n), 0.7)):
        for i in range(n):
            for j in range(n):
                x0, y0 = x_start + i * ex[0] + j * ey[0], y_start + i * ex[1] + j * ey[1]
                pts = [(x0, y0), (x0 + ex[0], y0 + ex[1]), (x0 + ex[0] + ey[0], y0 + ex[1] + ey[1]), (x0 + ey[0], y0 + ey[1])]
                col = "#5FA23A" if j < 2 or (j == 2 and rnd.random() < 0.45) else "#8B5A2B"
                d.polygon([P(*p) for p in pts], fill=shade(col, light * (1 + rnd.uniform(-0.1, 0.1))))
    return img


def write_app_icons():
    def load_square(path):
        source = Image.open(path).convert("RGBA")
        source.thumbnail((512, 512), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
        canvas.alpha_composite(source, ((512 - source.width) // 2, (512 - source.height) // 2))
        return canvas

    icon = load_square(ASSETS / "icons" / "launcher-creeper.png")
    icon.save(ASSETS / "app_icon.png")
    icon.save(ASSETS / "app_icon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    try:
        icon.save(ASSETS / "app_icon.icns")
    except Exception as e:
        print("icns dilewati:", e)
    setup_icon = load_square(ASSETS / "icons" / "setup-icon.png")
    setup_icon.save(ASSETS / "setup_icon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


if __name__ == "__main__":
    write_ui_icons()
    write_instance_icons()
    write_app_icons()
    print("Aset dibuat di", ASSETS)
