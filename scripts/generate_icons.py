#!/usr/bin/env python3
"""Generate crisp PNG and multi-resolution ICO icons for Android Macro Creator."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw


def generate_icon(size: int = 512) -> Image.Image:
    """Render a clean rounded-square phone + tap reticle + play accent icon."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded dark slate background with subtle indigo border
    pad = int(size * 0.05)
    radius = int(size * 0.22)
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=radius,
        fill=(24, 30, 46, 255),
        outline=(79, 139, 255, 255),
        width=max(4, size // 36),
    )

    # Stylized phone frame centered in icon
    phone_w = int(size * 0.44)
    phone_h = int(size * 0.68)
    px1 = (size - phone_w) // 2 - int(size * 0.05)
    py1 = (size - phone_h) // 2
    px2 = px1 + phone_w
    py2 = py1 + phone_h
    draw.rounded_rectangle(
        [px1, py1, px2, py2],
        radius=int(size * 0.07),
        fill=(15, 19, 30, 255),
        outline=(148, 163, 184, 255),
        width=max(3, size // 48),
    )

    # Phone speaker notch
    nw = int(phone_w * 0.34)
    nh = max(4, size // 64)
    nx1 = (px1 + px2 - nw) // 2
    ny1 = py1 + int(size * 0.045)
    draw.rounded_rectangle([nx1, ny1, nx1 + nw, ny1 + nh], radius=nh // 2, fill=(100, 116, 139, 255))

    # Glowing tap target rings on phone screen
    cx = (px1 + px2) // 2
    cy = int(py1 + phone_h * 0.54)
    r_outer = int(size * 0.13)
    r_mid = int(size * 0.075)
    r_dot = int(size * 0.03)
    draw.ellipse([cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer], outline=(56, 189, 248, 220), width=max(3, size // 56))
    draw.ellipse([cx - r_mid, cy - r_mid, cx + r_mid, cy + r_mid], outline=(79, 139, 255, 255), width=max(4, size // 44))
    draw.ellipse([cx - r_dot, cy - r_dot, cx + r_dot, cy + r_dot], fill=(244, 63, 94, 255))

    # Emerald play badge overlapping bottom-right of phone (symbolizing macro automation)
    bx = px2 + int(size * 0.04)
    by = py2 - int(size * 0.16)
    br = int(size * 0.145)
    draw.ellipse(
        [bx - br, by - br, bx + br, by + br],
        fill=(34, 197, 94, 255),
        outline=(24, 30, 46, 255),
        width=max(4, size // 42),
    )
    tri = [
        (bx - int(br * 0.30), by - int(br * 0.44)),
        (bx - int(br * 0.30), by + int(br * 0.44)),
        (bx + int(br * 0.48), by),
    ]
    draw.polygon(tri, fill=(11, 13, 19, 255))
    return img


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    assets = root / "assets"
    assets.mkdir(parents=True, exist_ok=True)

    icon_512 = generate_icon(512)
    icon_256 = icon_512.resize((256, 256), Image.Resampling.LANCZOS)
    icon_256.save(assets / "icon.png", format="PNG")
    icon_512.save(
        assets / "icon.ico",
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(f"Generated {assets / 'icon.png'} and {assets / 'icon.ico'}")


if __name__ == "__main__":
    main()
