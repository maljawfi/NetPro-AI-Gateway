import glob
import hashlib
import os
import pathlib
import shutil
import subprocess
import sys

def find_makeappx():
    candidates = glob.glob(r"C:\Program Files (x86)\Windows Kits\10\bin\*\x64\makeappx.exe")
    if not candidates:
        raise RuntimeError("MakeAppx.exe not found in Windows Kits directory.")
    # Pick the latest version
    candidates.sort(reverse=True)
    return candidates[0]

def create_manifest(path):
    manifest_content = """<?xml version="1.0" encoding="utf-8"?>
<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10"
         xmlns:uap="http://schemas.microsoft.com/appx/manifest/uap/windows10"
         xmlns:rescap="http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities"
         IgnorableNamespaces="uap rescap">

  <Identity Name="MohammedAljawfi.NetProAIGateway"
            ProcessorArchitecture="x64"
            Publisher="CN=913146C3-272A-4DE4-A8A8-98605F4A729C"
            Version="0.1.0.0" />

  <Properties>
    <DisplayName>NetPro AI Gateway</DisplayName>
    <PublisherDisplayName>skydevapp</PublisherDisplayName>
    <Logo>Assets\\StoreLogo.png</Logo>
    <Description>Personal AI Gateway and Desktop Supervisor for multi-provider routing, load balancing, and prompt engineering.</Description>
  </Properties>

  <Dependencies>
    <TargetDeviceFamily Name="Windows.Desktop" MinVersion="10.0.17763.0" MaxVersionTested="10.0.22621.0" />
  </Dependencies>

  <Resources>
    <Resource Language="ar" />
    <Resource Language="en-US" />
  </Resources>

  <Applications>
    <Application Id="App"
                 Executable="netpro-desktop.exe"
                 EntryPoint="Windows.FullTrustApplication">
      <uap:VisualElements DisplayName="NetPro AI Gateway"
                          Description="NetPro AI Gateway Desktop App"
                          BackgroundColor="#0f172a"
                          Square150x150Logo="Assets\\Square150x150Logo.png"
                          Square44x44Logo="Assets\\Square44x44Logo.png">
        <uap:DefaultTile Wide310x150Logo="Assets\\Wide310x150Logo.png"
                         Square310x310Logo="Assets\\Square150x150Logo.png"
                         Square71x71Logo="Assets\\Square44x44Logo.png">
          <uap:ShowNameOnTiles>
            <uap:ShowOn Tile="square150x150Logo" />
            <uap:ShowOn Tile="wide310x150Logo" />
          </uap:ShowNameOnTiles>
        </uap:DefaultTile>
      </uap:VisualElements>
    </Application>
  </Applications>

  <Capabilities>
    <rescap:Capability Name="runFullTrust" />
  </Capabilities>
</Package>
"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(manifest_content.strip())

def main():
    root = pathlib.Path(__file__).resolve().parents[1]
    src_tauri = root / "src-tauri"
    release_dir = src_tauri / "target" / "release"
    stage_dir = src_tauri / "target" / "msix-stage"
    bundle_dir = release_dir / "bundle" / "msix"
    
    makeappx = find_makeappx()
    print(f"Using MakeAppx: {makeappx}")

    # Ensure required binaries exist
    desktop_exe = release_dir / "netpro-desktop.exe"
    gateway_exe = release_dir / "netpro-gateway.exe"
    if not desktop_exe.exists() or not gateway_exe.exists():
        print("Binaries missing. Running build first...")
        subprocess.run(["npx", "tauri", "build", "--bundles", "nsis"], cwd=root, check=True, shell=True)

    # Clean stage directory
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)

    # Copy binaries
    shutil.copy2(desktop_exe, stage_dir / "netpro-desktop.exe")
    shutil.copy2(gateway_exe, stage_dir / "netpro-gateway.exe")

    # Generate assets and copy
    subprocess.run([sys.executable, str(root / "scripts" / "generate-msix-assets.py")], check=True)
    assets_src = src_tauri / "msix-assets"
    assets_dst = stage_dir / "Assets"
    assets_dst.mkdir(parents=True, exist_ok=True)
    for asset in assets_src.glob("*.png"):
        shutil.copy2(asset, assets_dst / asset.name)

    # Write Manifest
    create_manifest(stage_dir / "AppxManifest.xml")

    # Pack MSIX
    bundle_dir.mkdir(parents=True, exist_ok=True)
    output_msix = bundle_dir / "NetPro_Gateway_0.1.0_x64.msix"
    if output_msix.exists():
        output_msix.unlink()

    cmd = [makeappx, "pack", "/d", str(stage_dir), "/p", str(output_msix), "/nv"]
    print(f"Packing: {' '.join(cmd)}")
    subprocess.run(cmd, check=True)

    # Calculate Hash
    hasher = hashlib.sha256()
    with open(output_msix, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    sha256 = hasher.hexdigest().upper()

    size_mb = output_msix.stat().st_size / (1024 * 1024)
    print("\n================ MSIX PACKAGE READY ================")
    print(f"Package: {output_msix}")
    print(f"Size:    {size_mb:.2f} MiB")
    print(f"SHA256:  {sha256}")
    print("====================================================\n")

if __name__ == "__main__":
    main()
