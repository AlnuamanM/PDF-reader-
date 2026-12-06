"""Create every icon size the Microsoft Store package needs from one square image.

Usage:
    python make_assets.py icon.png build/package/Assets
If icon.png does not exist, a simple placeholder icon is drawn instead.
"""
import os
import sys

from PIL import Image, ImageDraw, ImageFont


def placeholder(size=1024):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = size // 10
    d.rounded_rectangle([pad, pad, size - pad, size - pad], radius=size // 7, fill=(200, 40, 40, 255))
    text = "PDF"
    try:
        font = ImageFont.truetype("arialbd.ttf", size // 4)
    except OSError:
        font = ImageFont.load_default()
    box = d.textbbox((0, 0), text, font=font)
    w, h = box[2] - box[0], box[3] - box[1]
    d.text(((size - w) / 2 - box[0], (size - h) / 2 - box[1]), text, fill="white", font=font)
    return img


def fit(src, w, h, scale=1.0):
    """Place the icon centred on a transparent w x h canvas."""
    side = int(min(w, h) * scale)
    icon = src.resize((side, side), Image.LANCZOS)
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    canvas.paste(icon, ((w - side) // 2, (h - side) // 2), icon)
    return canvas


def main():
    src_path = sys.argv[1] if len(sys.argv) > 1 else "icon.png"
    out = sys.argv[2] if len(sys.argv) > 2 else "Assets"
    os.makedirs(out, exist_ok=True)

    if os.path.exists(src_path):
        src = Image.open(src_path).convert("RGBA")
        if src.width != src.height:
            side = max(src.size)
            sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
            sq.paste(src, ((side - src.width) // 2, (side - src.height) // 2))
            src = sq
        print(f"Using {src_path}")
    else:
        src = placeholder()
        print(f"{src_path} not found - using a placeholder icon")

    targets = {
        "Square44x44Logo.png": (44, 44, 1.0),
        "Square44x44Logo.targetsize-44_altform-unplated.png": (44, 44, 1.0),
        "Square44x44Logo.targetsize-256_altform-unplated.png": (256, 256, 1.0),
        "Square150x150Logo.png": (150, 150, 0.7),
        "Wide310x150Logo.png": (310, 150, 0.7),
        "StoreLogo.png": (50, 50, 1.0),
        "StoreListing_300x300.png": (300, 300, 1.0),
    }
    for name, (w, h, s) in targets.items():
        fit(src, w, h, s).save(os.path.join(out, name))

    src.save(os.path.join(out, "app.ico"), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print(f"Icons written to {out}")


if __name__ == "__main__":
    main()
