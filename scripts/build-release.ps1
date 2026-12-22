# NetPro AI Gateway - Tauri Desktop Installer Builder (Windows PowerShell)
# 1) Builds the Tauri desktop application (unless -SkipBuild): Next.js static
#    export + Python sidecar (PyInstaller) + Rust release binary.
# 2) Verifies the required Tauri release artifacts exist.
# 3) Stages a minimal audit copy and verifies it contains only the allowed
#    production files (no runtime data / secrets).
# 4) Compiles the Inno Setup installer via ISCC.exe and writes
#    dist/SHA256SUMS.txt for the resulting installer .exe.
#
# Usage:
#   .\scripts\build-release.ps1
#   .\scripts\build-release.ps1 -SkipBuild
#   .\scripts\build-release.ps1 -Version 3.0.0
#   .\scripts\build-release.ps1 -SkipBuild -Version 3.0.0 -IsccPath "C:\Program Files\Inno Setup 7\ISCC.exe"

[CmdletBinding()]
param (
    [string]$Version = "3.0.0",
    [switch]$SkipBuild,
    [string]$IsccPath = "",
    [switch]$KeepStage
)

$ErrorActionPreference = "Stop"

$Version = "$Version".Trim().TrimStart("v", "V")
if (-not $Version) { throw "Version must not be empty." }

$RootPath = (Resolve-Path "$PSScriptRoot\..").Path
$FrontendPath = Join-Path $RootPath "edge-frontend"
$TauriReleasePath = Join-Path $FrontendPath "src-tauri\target\release"
$TauriAppExe = Join-Path $TauriReleasePath "netpro-desktop.exe"
$TauriSidecarExe = Join-Path $TauriReleasePath "netpro-gateway.exe"
$DistPath = Join-Path $RootPath "dist"
$StageRoot = Join-Path $DistPath "stage"
$PackageName = "NetPro-AI-Gateway-$Version-win64"
$PackagePath = Join-Path $StageRoot $PackageName
$SetupPath = Join-Path $DistPath "$PackageName-setup.exe"
$SumsPath = Join-Path $DistPath "SHA256SUMS.txt"
$IssPath = Join-Path $RootPath "installer\NetPro-AI-Gateway.iss"

function Copy-Required {
    param ([string]$Source, [string]$Destination)
    if (-not (Test-Path -LiteralPath $Source)) {
        throw "Required path not found: $Source"
    }
    Copy-Item -LiteralPath $Source -Destination $Destination -Recurse -Force
}

function Resolve-Iscc {
    param ([string]$Explicit)
    if ($Explicit) {
        if (Test-Path -LiteralPath $Explicit) { return (Resolve-Path -LiteralPath $Explicit).Path }
        throw "ISCC.exe not found at: $Explicit"
    }
    if ($env:ISCC_PATH -and (Test-Path -LiteralPath $env:ISCC_PATH)) {
        return (Resolve-Path -LiteralPath $env:ISCC_PATH).Path
    }
    $cmd = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $programFiles = $env:ProgramFiles
    $programFilesX86 = [Environment]::GetEnvironmentVariable("ProgramFiles(x86)")
    $localPrograms = Join-Path $env:LOCALAPPDATA "Programs"
    $candidates = @(
        (Join-Path $programFiles "Inno Setup 7\ISCC.exe"),
        (Join-Path $programFilesX86 "Inno Setup 7\ISCC.exe"),
        (Join-Path $programFiles "Inno Setup 6\ISCC.exe"),
        (Join-Path $programFilesX86 "Inno Setup 6\ISCC.exe"),
        (Join-Path $localPrograms "Inno Setup 7\ISCC.exe"),
        (Join-Path $localPrograms "Inno Setup 6\ISCC.exe")
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate)) { return $candidate }
    }
    throw "ISCC.exe (Inno Setup 7/6) not found. Install Inno Setup or pass -IsccPath / set ISCC_PATH."
}

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  NetPro AI Gateway - Tauri Installer Builder v$Version" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

# --- [1/4] Build Tauri desktop app ---
if (-not $SkipBuild) {
    Write-Host "[1/4] Building Tauri desktop application (release)..." -ForegroundColor Yellow
    Push-Location $FrontendPath
    try {
        if (-not (Test-Path (Join-Path $FrontendPath "node_modules"))) {
            & npm ci
            if ($LASTEXITCODE -ne 0) { throw "npm ci failed" }
        }
        & python -c "import PyInstaller" 2>$null
        if ($LASTEXITCODE -ne 0) {
            throw "PyInstaller is required to build the gateway sidecar. Install it with: python -m pip install pyinstaller"
        }
        & npm run desktop:build
        if ($LASTEXITCODE -ne 0) { throw "npm run desktop:build failed" }
    } finally {
        Pop-Location
    }
} else {
    Write-Host "[1/4] Skipping Tauri build (-SkipBuild)." -ForegroundColor Yellow
}

# --- [2/4] Verify Tauri release artifacts ---
Write-Host "[2/4] Verifying Tauri release artifacts..." -ForegroundColor Yellow
if (-not (Test-Path -LiteralPath $TauriAppExe)) {
    throw "Tauri desktop executable missing: $TauriAppExe (run without -SkipBuild first)"
}
if (-not (Test-Path -LiteralPath $TauriSidecarExe)) {
    throw "Gateway sidecar missing: $TauriSidecarExe (run without -SkipBuild first)"
}
Write-Host "      Found: netpro-desktop.exe + netpro-gateway.exe" -ForegroundColor Gray

# --- [3/4] Stage minimal audit copy + safety check ---
Write-Host "[3/4] Staging and verifying production file set..." -ForegroundColor Yellow
if (Test-Path -LiteralPath $StageRoot) { Remove-Item -LiteralPath $StageRoot -Recurse -Force }
if (-not (Test-Path -LiteralPath $DistPath)) { New-Item -ItemType Directory -Path $DistPath -Force | Out-Null }
New-Item -ItemType Directory -Path $PackagePath -Force | Out-Null

Copy-Item -LiteralPath $TauriAppExe -Destination (Join-Path $PackagePath "netpro-desktop.exe") -Force
Copy-Item -LiteralPath $TauriSidecarExe -Destination (Join-Path $PackagePath "netpro-gateway.exe") -Force
$docFiles = @("README.md", "README.en.md", "LICENSE", "NOTICE", "gateway-config.example.json")
foreach ($f in $docFiles) {
    Copy-Required (Join-Path $RootPath $f) (Join-Path $PackagePath $f)
}

# Strict allowlist: nothing outside this list may exist in the staged set.
$expectedFiles = @(
    "netpro-desktop.exe", "netpro-gateway.exe",
    "README.md", "README.en.md", "LICENSE", "NOTICE",
    "gateway-config.example.json"
) | Sort-Object
$actualFiles = Get-ChildItem -LiteralPath $PackagePath -Recurse -File -Force |
    ForEach-Object { $_.FullName.Substring($PackagePath.Length + 1).Replace('\', '/') } |
    Sort-Object
$unexpected = @($actualFiles | Where-Object { $_ -notin $expectedFiles })
$missing = @($expectedFiles | Where-Object { $_ -notin $actualFiles })
if ($unexpected.Count -gt 0) { throw "Unexpected files in installer staging: $($unexpected -join ', ')" }
if ($missing.Count -gt 0) { throw "Missing expected files in installer staging: $($missing -join ', ')" }

# Explicit forbidden checks (defense in depth): secrets, runtime data, debug symbols.
$forbiddenFilePattern = '^(gateway-(config|users|usage|requests\.log|memory|chats|projects)|\.env)'
$forbiddenCacheFiles = Get-ChildItem -LiteralPath $PackagePath -Recurse -File -Force |
    Where-Object { $_.Name -match $forbiddenFilePattern -and $_.Name -ne 'gateway-config.example.json' }
if ($forbiddenCacheFiles) { throw "Refusing to package runtime/secret file: $($forbiddenCacheFiles.FullName -join ', ')" }
$forbiddenExtensions = Get-ChildItem -LiteralPath $PackagePath -Recurse -File -Force |
    Where-Object { $_.Extension -in '.pdb', '.exp', '.lib', '.log', '.tmp', '.bak' }
if ($forbiddenExtensions) { throw "Refusing to package debug/runtime artifact: $($forbiddenExtensions.FullName -join ', ')" }
Write-Host "      Staging verified: exactly $($actualFiles.Count) allowed production files, no secrets/runtime data." -ForegroundColor Gray

# --- [4/4] Compile Inno Setup installer ---
Write-Host "[4/4] Compiling Inno Setup installer..." -ForegroundColor Yellow
$iscc = Resolve-Iscc -Explicit $IsccPath
if (-not (Test-Path -LiteralPath $IssPath)) { throw "Installer script not found: $IssPath" }
if (Test-Path -LiteralPath $SetupPath) { Remove-Item -LiteralPath $SetupPath -Force }

& $iscc "/DAppVersion=$Version" $IssPath
if ($LASTEXITCODE -ne 0) { throw "ISCC.exe failed with exit code $LASTEXITCODE" }
if (-not (Test-Path -LiteralPath $SetupPath)) { throw "Installer output missing: $SetupPath" }

# --- Checksum manifest for the installer executable ---
$hash = (Get-FileHash -LiteralPath $SetupPath -Algorithm SHA256).Hash.ToLower()
Set-Content -LiteralPath $SumsPath -Value "$hash  $(Split-Path -Leaf $SetupPath)" -Encoding ASCII

# --- Cleanup ---
if (-not $KeepStage) {
    Remove-Item -LiteralPath $StageRoot -Recurse -Force
}
$legacyZip = Join-Path $DistPath "$PackageName.zip"
if (Test-Path -LiteralPath $legacyZip) { Remove-Item -LiteralPath $legacyZip -Force }

Write-Host ""
Write-Host "[OK] Windows installer created:" -ForegroundColor Green
Write-Host "     $SetupPath" -ForegroundColor Green
Write-Host "     Size: $([math]::Round((Get-Item -LiteralPath $SetupPath).Length / 1MB, 2)) MB"
Write-Host "     SHA256SUMS: $SumsPath" -ForegroundColor Green
Write-Host "     SHA256: $hash" -ForegroundColor Gray
