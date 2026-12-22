import os
import pathlib
import shutil
from PIL import Image

def generate_icons():
    root = pathlib.Path(__file__).resolve().parents[1]
    repo_root = root.parent
    img_dark = repo_root / "img" / "favicon_Dark"
    src_512 = img_dark / "android-chrome-512x512.png"
    
    if not src_512.exists():
        raise FileNotFoundError(f"Source icon not found at {src_512}")

    icons_dir = root / "src-tauri" / "icons"
    icons_dir.mkdir(parents=True, exist_ok=True)
    public_dir = root / "public"
    public_dir.mkdir(parents=True, exist_ok=True)

    img = Image.open(src_512).convert("RGBA")

    # 1. Generate multi-resolution Windows ICO
    ico_path = icons_dir / "icon.ico"
    img.save(
        ico_path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    )
    print(f"Generated multi-res icon: {ico_path}")

    # 2. Standard Tauri PNG sizes
    sizes = {
        "32x32.png": (32, 32),
        "128x128.png": (128, 128),
        "128x128@2x.png": (256, 256),
        "icon.png": (512, 512),
        "Square30x30Logo.png": (30, 30),
        "Square44x44Logo.png": (44, 44),
        "Square71x71Logo.png": (71, 71),
        "Square89x89Logo.png": (89, 89),
        "Square107x107Logo.png": (107, 107),
        "Square142x142Logo.png": (142, 142),
        "Square150x150Logo.png": (150, 150),
        "Square284x284Logo.png": (284, 284),
        "Square310x310Logo.png": (310, 310),
        "StoreLogo.png": (50, 50),
    }
    for filename, (w, h) in sizes.items():
        resized = img.resize((w, h), Image.Resampling.LANCZOS)
        resized.save(icons_dir / filename, format="PNG")

    # 3. Copy web assets to public/
    shutil.copy2(ico_path, public_dir / "favicon.ico")
    shutil.copy2(src_512, public_dir / "logo-512.png")
    
    if (img_dark / "apple-touch-icon.png").exists():
        shutil.copy2(img_dark / "apple-touch-icon.png", public_dir / "apple-touch-icon.png")
    if (img_dark / "favicon-32x32.png").exists():
        shutil.copy2(img_dark / "favicon-32x32.png", public_dir / "favicon-32x32.png")
    if (img_dark / "favicon-16x16.png").exists():
        shutil.copy2(img_dark / "favicon-16x16.png", public_dir / "favicon-16x16.png")
    if (img_dark / "android-chrome-192x192.png").exists():
        shutil.copy2(img_dark / "android-chrome-192x192.png", public_dir / "android-chrome-192x192.png")

    # Brand navbar/banner image
    navbar_jpg = repo_root / "img" / "Navbar.jpg"
    if navbar_jpg.exists():
        shutil.copy2(navbar_jpg, public_dir / "navbar.jpg")

    print(f"Copied web favicon assets to {public_dir}")

if __name__ == "__main__":
    generate_icons()
