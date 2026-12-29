"""Build the logo, app icon, README banner and donation buttons.

The banner shows docs/screenshots/regions.png, so retake the screenshots first.
"""

from __future__ import annotations

import io
import struct
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
BRAND = ROOT / "docs" / "brand"
UI = ROOT / "cod_region_filter" / "ui"
FONTS = Path("C:/Windows/Fonts")

INK = (11, 18, 32)
TEAL_TOP = (94, 234, 212)
TEAL_BOTTOM = (20, 184, 166)
PAGE = (11, 14, 19)
LINE = (50, 60, 74)
TEXT = (233, 238, 245)
MUTED = (152, 164, 180)

ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def font(size: int, style: str = "Display Semibold") -> ImageFont.FreeTypeFont:
    try:
        face = ImageFont.truetype(str(FONTS / "SegUIVar.ttf"), size)
        face.set_variation_by_name(style)
        return face
    except (OSError, ValueError):
        return ImageFont.truetype(str(FONTS / "seguisb.ttf"), size)


def crown(size: int) -> list[list[tuple[float, float]]]:
    """Three signal bars that form a crown, on whole pixels for this size."""
    mid = size / 2
    gap = max(1, round(size * 0.04))
    inner = round(size * 0.115)
    near, far = inner + gap, round(size * 0.345)
    peak, shoulder, valley, base = (
        round(size * part) for part in (0.21, 0.335, 0.54, 0.775)
    )
    middle = [
        (mid - inner, base), (mid - inner, valley - round(size * 0.04)), (mid, peak),
        (mid + inner, valley - round(size * 0.04)), (mid + inner, base),
    ]
    left = [(mid - far, base), (mid - far, shoulder), (mid - near, valley), (mid - near, base)]
    right = [(size - x, y) for x, y in left]
    return [left, middle, right]


def gradient(width: int, height: int, top, bottom) -> Image.Image:
    strip = Image.new("RGB", (1, height))
    for y in range(height):
        mix = y / max(1, height - 1)
        strip.putpixel((0, y), tuple(round(a + (b - a) * mix) for a, b in zip(top, bottom)))
    return strip.resize((width, height))


def rounded_mask(width: int, height: int, radius: float, scale: int = 4) -> Image.Image:
    mask = Image.new("L", (width * scale, height * scale), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, width * scale - 1, height * scale - 1), radius=radius * scale, fill=255
    )
    return mask.resize((width, height), Image.LANCZOS)


def mark(size: int) -> Image.Image:
    scale = 8 if size <= 256 else 3
    image = gradient(size, size, TEAL_TOP, TEAL_BOTTOM).convert("RGBA")
    image.putalpha(rounded_mask(size, size, size * 0.225, scale))
    shape = Image.new("L", (size * scale, size * scale), 0)
    draw = ImageDraw.Draw(shape)
    soft = size * 0.014 if size >= 48 else 0
    for bar in crown(size):
        points = [(x * scale, y * scale) for x, y in inset(bar, soft)]
        if not soft:
            # Pillow fills the far edge as well, which would blur it by one step.
            right, base = max(x for x, _ in points), max(y for _, y in points)
            points = [(x - (x == right), y - (y == base)) for x, y in points]
        draw.polygon(points, fill=255)
        if soft:
            radius = soft * scale
            draw.line(points + points[:2], fill=255, width=round(radius * 2), joint="curve")
            for x, y in points:
                draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=255)
    shape = shape.resize((size, size), Image.BOX)
    image.paste(Image.new("RGBA", (size, size), INK + (255,)), (0, 0), shape)
    return image


def inset(points, distance: float):
    """Move every edge of a convex shape inwards by the same distance."""
    if not distance:
        return points
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1]))
    side = 1 if area > 0 else -1
    edges = []
    for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]):
        length = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
        nx, ny = -(y2 - y1) / length * side, (x2 - x1) / length * side
        edges.append((nx, ny, nx * x1 + ny * y1 + distance))
    out = []
    for (a, b, c), (d, e, f) in zip(edges[-1:] + edges[:-1], edges):
        det = a * e - b * d
        out.append(((c * e - b * f) / det, (a * f - c * d) / det))
    return out


def svg_paths() -> str:
    return "".join(
        "M" + " ".join(f"{x:g} {y:g}" for x, y in (
            (round(x, 1), round(y, 1)) for x, y in inset(bar, 512 * 0.014)
        )) + "z"
        for bar in crown(512)
    )


def build_svg() -> str:
    top, bottom, ink = ("#%02x%02x%02x" % colour for colour in (TEAL_TOP, TEAL_BOTTOM, INK))
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" role="img" aria-label="COD Ping King">\n'
        '  <linearGradient id="tile" x2="0" y2="1">'
        f'<stop stop-color="{top}"/><stop offset="1" stop-color="{bottom}"/></linearGradient>\n'
        '  <rect width="512" height="512" rx="115" fill="url(#tile)"/>\n'
        f'  <path d="{svg_paths()}" fill="{ink}" stroke="{ink}" stroke-width="{512 * 0.028:.1f}" stroke-linejoin="round"/>\n'
        "</svg>\n"
    )


def build_icon() -> bytes:
    """Pillow would scale one image to every size, which blurs the small ones."""
    images = []
    for size in ICON_SIZES:
        data = io.BytesIO()
        mark(size).save(data, "PNG")
        images.append((size, data.getvalue()))
    offset = 6 + 16 * len(images)
    header, body = struct.pack("<HHH", 0, 1, len(images)), b""
    for size, data in images:
        header += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset + len(body))
        body += data
    return header + body


def build_banner() -> Image.Image:
    width, height = 2560, 1280
    image = gradient(width, height, (17, 24, 36), PAGE)

    glow = Image.new("L", (width // 8, height // 8), 0)
    ImageDraw.Draw(glow).ellipse((150, 10, 330, 170), fill=70)
    glow = glow.filter(ImageFilter.GaussianBlur(32)).resize((width, height), Image.BICUBIC)
    image.paste(Image.new("RGB", (width, height), TEAL_BOTTOM), (0, 0), glow)

    shot = Image.open(ROOT / "docs" / "screenshots" / "regions.png").convert("RGB")
    shown = 1840
    shot = shot.resize((shown, round(shot.height * shown / shot.width)), Image.LANCZOS)
    x, y, radius = 1180, 170, 28
    shadow = Image.new("L", (width, height), 0)
    ImageDraw.Draw(shadow).rounded_rectangle(
        (x, y + 30, x + shot.width, y + 30 + shot.height), radius=radius, fill=190
    )
    image.paste(Image.new("RGB", (width, height), (0, 0, 0)), (0, 0), shadow.filter(ImageFilter.GaussianBlur(50)))
    frame = Image.new("RGB", (shot.width + 4, shot.height + 4), LINE)
    image.paste(frame, (x - 2, y - 2), rounded_mask(*frame.size, radius + 2, 2))
    image.paste(shot, (x, y), rounded_mask(*shot.size, radius, 2))

    draw = ImageDraw.Draw(image)
    logo = mark(144)
    image.paste(logo, (140, 170), logo)
    draw.text((320, 242), "COD Ping King", font=font(68), fill=TEXT, anchor="lm")
    draw.text((132, 620), "Play on the", font=font(148), fill=TEXT, anchor="ls")
    draw.text((132, 784), "servers you", font=font(148), fill=TEXT, anchor="ls")
    draw.text((132, 948), "choose", font=font(148), fill=TEAL_TOP, anchor="ls")
    draw.text((140, 1088), "Server filter for Call of Duty on Windows", font=font(44, "Display"), fill=MUTED, anchor="ls")
    return image


def heart(draw: ImageDraw.ImageDraw, x: float, y: float, size: float, colour) -> None:
    half = size / 2
    draw.ellipse((x - half, y - half, x + size * 0.04, y + size * 0.04), fill=colour)
    draw.ellipse((x - size * 0.04, y - half, x + half, y + size * 0.04), fill=colour)
    draw.polygon(
        [(x - size * 0.43, y - size * 0.06), (x, y - size * 0.3), (x + size * 0.43, y - size * 0.06), (x, y + half)],
        fill=colour,
    )


def cup(draw: ImageDraw.ImageDraw, x: float, y: float, size: float, colour) -> None:
    half = size / 2
    draw.arc((x + size * 0.12, y - size * 0.30, x + size * 0.62, y + size * 0.16), -100, 100, fill=colour, width=round(size * 0.11))
    draw.rounded_rectangle((x - half, y - size * 0.4, x + size * 0.34, y + size * 0.4), radius=size * 0.2, fill=colour)
    draw.rectangle((x - half, y - size * 0.4, x + size * 0.34, y), fill=colour)
    heart(draw, x - size * 0.08, y + size * 0.01, size * 0.42, (255, 94, 91))


def build_button(label: str, icon, colour) -> Image.Image:
    scale, height = 4, 156
    face = font(56 * scale)
    text = face.getlength(label) / scale
    width = round(56 + 64 + 28 + text + 56)
    image = Image.new("RGBA", (width * scale, height * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        (0, 0, width * scale - 1, height * scale - 1), radius=36 * scale,
        fill=(18, 22, 29, 255), outline=LINE + (255,), width=3 * scale,
    )
    icon(draw, 88 * scale, height / 2 * scale, 60 * scale, colour)
    draw.text((148 * scale, height / 2 * scale), label, font=face, fill=TEXT, anchor="lm")
    return image.resize((width, height), Image.LANCZOS)


def main() -> None:
    mark(1024).save(BRAND / "logo.png")
    mark(64).save(UI / "icon.png")
    (BRAND / "logo.svg").write_text(build_svg(), encoding="utf-8")
    (ROOT / "packaging" / "icon.ico").write_bytes(build_icon())
    build_banner().save(BRAND / "banner.png", optimize=True)
    build_button("Support on Patreon", heart, (255, 110, 92)).save(BRAND / "donate-patreon.png")
    build_button("Buy me a Ko-fi", cup, TEXT).save(BRAND / "donate-kofi.png")
    print("brand assets written")


if __name__ == "__main__":
    main()
