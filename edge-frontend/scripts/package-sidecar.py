import pathlib
import subprocess
import sys

root = pathlib.Path(__file__).resolve().parents[1]
if sys.platform != "win32":
    raise SystemExit("Build the Windows sidecar on Windows.")
try:
    import PyInstaller
except ImportError:
    raise SystemExit("Install the packaging dependency first: python -m pip install pyinstaller")

version = subprocess.check_output(["rustc", "-vV"], text=True)
triple = next(line.split(": ", 1)[1] for line in version.splitlines() if line.startswith("host:"))
binaries = root / "src-tauri" / "binaries"
binaries.mkdir(parents=True, exist_ok=True)
subprocess.run([
    sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--console",
    "--name", f"netpro-gateway-{triple}",
    "--distpath", str(binaries),
    "--workpath", str(root / "src-tauri" / "sidecar-build"),
    "--specpath", str(root / "src-tauri" / "sidecar-build"),
    str(root.parent / "ai-gateway.py"),
], check=True, cwd=root)
print("Packaged self-contained Python gateway:", binaries)
