import os
import pathlib
from PIL import Image

def generate_msix_assets():
    root = pathlib.Path(__file__).resolve().parents[1]
    repo_root = root.parent
    src_512 = repo_root / "img" / "favicon_Dark" / "android-chrome-512x512.png"
    
    if not src_512.exists():
        raise FileNotFoundError(f"Source icon not found at {src_512}")

    assets_dir = root / "src-tauri" / "msix-assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    img = Image.open(src_512).convert("RGBA")

    # 1. Square logos
    square_sizes = {
        "StoreLogo.png": (50, 50),
        "Square44x44Logo.png": (44, 44),
        "Square71x71Logo.png": (71, 71),
        "Square150x150Logo.png": (150, 150),
        "Square310x310Logo.png": (310, 310),
    }
    for filename, (w, h) in square_sizes.items():
        resized = img.resize((w, h), Image.Resampling.LANCZOS)
        resized.save(assets_dir / filename, format="PNG")

    # 2. Wide logo (310x150) with centered icon on dark background (#0f172a)
    wide_w, wide_h = 310, 150
    bg_color = (15, 23, 42, 255) # Slate-900 matching manifest BackgroundColor
    wide_canvas = Image.new("RGBA", (wide_w, wide_h), bg_color)
    
    # Scale icon down to height 120 (leaving 15px padding top/bottom)
    icon_h = 120
    icon_w = int(img.width * (icon_h / img.height))
    icon_scaled = img.resize((icon_w, icon_h), Image.Resampling.LANCZOS)
    
    offset_x = (wide_w - icon_w) // 2
    offset_y = (wide_h - icon_h) // 2
    wide_canvas.paste(icon_scaled, (offset_x, offset_y), icon_scaled)
    wide_canvas.save(assets_dir / "Wide310x150Logo.png", format="PNG")

    print(f"Generated brand MSIX assets in {assets_dir}")

if __name__ == "__main__":
    generate_msix_assets()
