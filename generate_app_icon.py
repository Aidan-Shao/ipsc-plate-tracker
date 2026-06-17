from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

SIZE = 1024
OUTPUT_PNG = Path("assets/app_icon.png")
ICONSET_DIR = Path("assets/icon.iconset")
OUTPUT_ICNS = Path("assets/app_icon.icns")


def rounded_gradient_background(size: int) -> Image.Image:
    base = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(base)

    for i in range(size):
        t = i / (size - 1)
        r = int(255 - 18 * t)
        g = int(242 - 35 * t)
        b = int(250 - 8 * t)
        draw.line((0, i, size, i), fill=(r, g, b, 255))

    mask = Image.new("L", (size, size), 0)
    mask_draw = ImageDraw.Draw(mask)
    radius = 230
    mask_draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    base.putalpha(mask)
    return base


def draw_neutrophil(size: int) -> Image.Image:
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    cell_bbox = (145, 155, 885, 890)
    draw.ellipse(cell_bbox, fill=(233, 221, 248, 255), outline=(199, 162, 237, 255), width=22)

    # Soft inner glow
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow)
    glow_draw.ellipse((185, 190, 840, 840), fill=(247, 238, 255, 110))
    glow = glow.filter(ImageFilter.GaussianBlur(18))
    layer.alpha_composite(glow)

    nucleus_color = (123, 34, 211, 255)
    nucleus_shadow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    shadow_draw = ImageDraw.Draw(nucleus_shadow)

    lobes = [
        ((255, 280, 470, 640), 18),
        ((430, 160, 770, 430), -14),
        ((505, 520, 790, 805), 12),
    ]
    for bbox, _rotation in lobes:
        shadow_draw.ellipse(bbox, fill=(69, 13, 127, 90))
    nucleus_shadow = nucleus_shadow.filter(ImageFilter.GaussianBlur(22))
    layer.alpha_composite(nucleus_shadow)

    for bbox, _rotation in lobes:
        draw.ellipse(bbox, fill=nucleus_color, outline=(88, 24, 150, 255), width=14)

    # Connectors between nucleus lobes
    connector_points = [
        (430, 355),
        (520, 310),
        (610, 315),
        (650, 355),
        (625, 445),
        (560, 520),
        (575, 610),
        (655, 660),
        (700, 620),
        (630, 520),
        (560, 465),
        (455, 435),
    ]
    draw.polygon(connector_points, fill=nucleus_color, outline=(88, 24, 150, 255))

    # Highlights
    highlight = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    highlight_draw = ImageDraw.Draw(highlight)
    highlight_draw.arc((215, 200, 545, 500), start=205, end=260, fill=(255, 255, 255, 150), width=12)
    highlight_draw.arc((560, 560, 780, 780), start=210, end=260, fill=(255, 255, 255, 120), width=10)
    highlight_draw.arc((620, 205, 760, 335), start=170, end=235, fill=(255, 255, 255, 120), width=8)
    highlight = highlight.filter(ImageFilter.GaussianBlur(1))
    layer.alpha_composite(highlight)

    # Small granules
    for bbox in [(270, 690, 305, 725), (750, 405, 780, 435), (340, 230, 367, 257)]:
        draw.ellipse(bbox, fill=(243, 199, 245, 200))

    return layer


def build_icon_png() -> None:
    OUTPUT_PNG.parent.mkdir(parents=True, exist_ok=True)
    shadow = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    shadow_draw = ImageDraw.Draw(shadow)
    shadow_draw.rounded_rectangle((80, 96, SIZE - 80, SIZE - 70), radius=220, fill=(84, 30, 120, 45))
    shadow = shadow.filter(ImageFilter.GaussianBlur(28))
    icon = Image.alpha_composite(shadow, rounded_gradient_background(SIZE))
    icon = Image.alpha_composite(icon, draw_neutrophil(SIZE))
    icon.save(OUTPUT_PNG)


def build_iconset() -> None:
    if ICONSET_DIR.exists():
        for file_path in ICONSET_DIR.iterdir():
            file_path.unlink()
    else:
        ICONSET_DIR.mkdir(parents=True)

    sizes = {
        "icon_16x16.png": 16,
        "icon_16x16@2x.png": 32,
        "icon_32x32.png": 32,
        "icon_32x32@2x.png": 64,
        "icon_128x128.png": 128,
        "icon_128x128@2x.png": 256,
        "icon_256x256.png": 256,
        "icon_256x256@2x.png": 512,
        "icon_512x512.png": 512,
        "icon_512x512@2x.png": 1024,
    }

    source = Image.open(OUTPUT_PNG).convert("RGBA")
    for filename, icon_size in sizes.items():
        resized = source.resize((icon_size, icon_size), Image.Resampling.LANCZOS)
        resized.save(ICONSET_DIR / filename)


def build_icns() -> None:
    import subprocess

    subprocess.run(["iconutil", "-c", "icns", str(ICONSET_DIR), "-o", str(OUTPUT_ICNS)], check=True)


def main() -> None:
    build_icon_png()
    build_iconset()
    build_icns()


if __name__ == "__main__":
    main()
