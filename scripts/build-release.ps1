# NetPro AI Gateway - Production Release Builder (Windows PowerShell)
# Builds the Rust engine and Next.js dashboard (unless -SkipBuild), stages a
# clean secret-free package, compiles the Inno Setup installer via ISCC.exe,
# and writes dist/SHA256SUMS.txt for the resulting installer .exe.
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
$RustPath = Join-Path $RootPath "edge-gateway"
$FrontendPath = Join-Path $RootPath "edge-frontend"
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
Write-Host "  NetPro AI Gateway - Installer Builder v$Version" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

if (-not $SkipBuild) {
    Write-Host "[1/4] Building Rust engine (release)..." -ForegroundColor Yellow
    Push-Location $RustPath
    try {
        & cargo build --release --locked
        if ($LASTEXITCODE -ne 0) { throw "cargo build --release failed" }
    } finally {
        Pop-Location
    }

    Write-Host "[2/4] Building Next.js dashboard..." -ForegroundColor Yellow
    Push-Location $FrontendPath
    try {
        if (-not (Test-Path (Join-Path $FrontendPath "node_modules"))) {
            & npm ci
            if ($LASTEXITCODE -ne 0) { throw "npm ci failed" }
        }
        & npm run build
        if ($LASTEXITCODE -ne 0) { throw "npm run build failed" }
    } finally {
        Pop-Location
    }
} else {
    Write-Host "[1/4] Skipping build (-SkipBuild)." -ForegroundColor Yellow
    Write-Host "[2/4] Skipping build (-SkipBuild)." -ForegroundColor Yellow
}

Write-Host "[3/4] Staging clean production files..." -ForegroundColor Yellow

$RustBinary = Join-Path $RustPath "target\release\edge-gateway.exe"
if (-not (Test-Path -LiteralPath $RustBinary)) {
    throw "Rust release binary missing: $RustBinary (run without -SkipBuild first)"
}
if (-not (Test-Path (Join-Path $FrontendPath ".next"))) {
    throw "Next.js build output missing: edge-frontend/.next (run without -SkipBuild first)"
}

if (Test-Path -LiteralPath $StageRoot) { Remove-Item -LiteralPath $StageRoot -Recurse -Force }
if (-not (Test-Path -LiteralPath $DistPath)) { New-Item -ItemType Directory -Path $DistPath -Force | Out-Null }
New-Item -ItemType Directory -Path $PackagePath -Force | Out-Null

# --- Root runtime files ---
$rootFiles = @(
    "ai-gateway.py", "ai-api-proxy.py", "ai-api-tester.html",
    "start-gateway.bat", "start-gateway-silent.vbs", "stop-gateway.bat",
    "start.bat", "stop.bat",
    "start-stack.bat", "stop-stack.bat", "restart-stack.bat", "status-stack.bat", "watch-stack.bat",
    "verify-build.bat", "verify-build.ps1",
    "gateway-config.example.json",
    "README.md", "README.en.md", "RUNBOOK.md", "ARCHITECTURE.md", "CHANGELOG.md",
    "LICENSE", "NOTICE", "CONTRIBUTING.md", "SECURITY.md", "CODE_OF_CONDUCT.md",
    ".gitignore"
)
foreach ($f in $rootFiles) {
    Copy-Required (Join-Path $RootPath $f) (Join-Path $PackagePath $f)
}

# --- Launcher / release docs ---
New-Item -ItemType Directory -Path (Join-Path $PackagePath "scripts\windows") -Force | Out-Null
Copy-Required (Join-Path $RootPath "scripts\windows\manage.ps1") (Join-Path $PackagePath "scripts\windows\manage.ps1")
Copy-Required (Join-Path $RootPath "scripts\windows\manage.bat") (Join-Path $PackagePath "scripts\windows\manage.bat")

# --- Optional docs folder (releasing guide) ---
$docsTarget = Join-Path $PackagePath "docs"
New-Item -ItemType Directory -Path $docsTarget -Force | Out-Null
if (Test-Path -LiteralPath (Join-Path $RootPath "docs\RELEASING.md")) {
    Copy-Item -LiteralPath (Join-Path $RootPath "docs\RELEASING.md") -Destination (Join-Path $docsTarget "RELEASING.md") -Force
}

# --- Rust engine binary ---
$engineDir = Join-Path $PackagePath "edge-gateway"
New-Item -ItemType Directory -Path $engineDir -Force | Out-Null
Copy-Item -LiteralPath $RustBinary -Destination (Join-Path $engineDir "edge-gateway.exe") -Force
Copy-Required (Join-Path $RustPath "Cargo.toml") (Join-Path $engineDir "Cargo.toml")
Copy-Required (Join-Path $RustPath "Cargo.lock") (Join-Path $engineDir "Cargo.lock")

# --- Next.js production dashboard ---
$feDir = Join-Path $PackagePath "edge-frontend"
New-Item -ItemType Directory -Path $feDir -Force | Out-Null
Copy-Required (Join-Path $FrontendPath ".next") (Join-Path $feDir ".next")
# Exclude Next.js build cache (large and machine-specific)
$nextCache = Join-Path $feDir ".next\cache"
if (Test-Path -LiteralPath $nextCache) { Remove-Item -LiteralPath $nextCache -Recurse -Force }
Copy-Required (Join-Path $FrontendPath "public") (Join-Path $feDir "public")
foreach ($f in @("package.json", "package-lock.json", "next.config.mjs", "postcss.config.js", "tailwind.config.js", "tsconfig.json", "next-env.d.ts")) {
    $src = Join-Path $FrontendPath $f
    if (Test-Path -LiteralPath $src) { Copy-Item -LiteralPath $src -Destination (Join-Path $feDir $f) -Force }
}
$feSrc = Join-Path $FrontendPath "src"
if (Test-Path -LiteralPath $feSrc) {
    $feSrcTarget = Join-Path $feDir "src"
    New-Item -ItemType Directory -Path $feSrcTarget -Force | Out-Null
    Copy-Item -Path (Join-Path $feSrc "*") -Destination $feSrcTarget -Recurse -Force -Exclude "*.map"
}

# --- Tests (optional, source-level verification) ---
$testsTarget = Join-Path $PackagePath "tests"
New-Item -ItemType Directory -Path $testsTarget -Force | Out-Null
Copy-Item -Path (Join-Path $RootPath "tests\*") -Destination $testsTarget -Recurse -Force

# --- Safety check: no real secrets or runtime data ---
$forbiddenNames = @(
    "gateway-config.json", "gateway-users.json", "gateway-usage.json",
    "gateway-requests.log", "gateway-memory.json", ".env",
    "gateway-chats.json", "gateway-projects.json"
)
foreach ($f in $forbiddenNames) {
    $hit = Get-ChildItem -LiteralPath $PackagePath -Recurse -File -Force -Filter $f -ErrorAction SilentlyContinue
    if ($hit) { throw "Refusing to package runtime/secret file: $($hit.FullName)" }
}
$forbiddenPatterns = @("gateway-chats-*.json", "gateway-projects-*.json")
foreach ($pattern in $forbiddenPatterns) {
    $hit = Get-ChildItem -LiteralPath $PackagePath -Recurse -File -Force -Filter $pattern -ErrorAction SilentlyContinue
    if ($hit) { throw "Refusing to package runtime/secret file: $($hit.FullName)" }
}
$forbiddenDirs = @("gateway-projects")
foreach ($d in $forbiddenDirs) {
    $hit = Get-ChildItem -LiteralPath $PackagePath -Recurse -Directory -Force -Filter $d -ErrorAction SilentlyContinue
    if ($hit) { throw "Refusing to package runtime data directory: $($hit.FullName)" }
}
Write-Host "      Safety check passed: no secret/runtime data in staged files." -ForegroundColor Gray

# --- Compile Inno Setup installer ---
Write-Host "[4/4] Compiling Inno Setup installer..." -ForegroundColor Yellow
$iscc = Resolve-Iscc -Explicit $IsccPath
if (-not (Test-Path -LiteralPath $IssPath)) { throw "Installer script not found: $IssPath" }
if (Test-Path -LiteralPath $SetupPath) { Remove-Item -LiteralPath $SetupPath -Force }

& $iscc "/DAppVersion=$Version" "/DStageDir=$PackagePath" $IssPath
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
