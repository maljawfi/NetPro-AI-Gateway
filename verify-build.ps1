# NetPro AI Gateway - Unified Build & Offline Verifier
# Run with: powershell -ExecutionPolicy Bypass -File .\verify-build.ps1 [-Offline] [-Vendor]

param (
    [switch]$Offline,
    [switch]$Vendor,
    [switch]$SkipRust,
    [switch]$SkipFrontend
)

$ErrorActionPreference = "Continue"
$RootPath = $PSScriptRoot
$RustPath = Join-Path $RootPath "edge-gateway"
$FrontendPath = Join-Path $RootPath "edge-frontend"

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "   NetPro AI Gateway - Unified Build & Offline Verifier     " -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

$PassedSteps = 0
$TotalSteps = 0
$Failures = [System.Collections.Generic.List[string]]::new()

function Run-Step {
    param (
        [string]$StepName,
        [scriptblock]$Action
    )
    $script:TotalSteps++
    Write-Host ("[{0}] {1}..." -f $script:TotalSteps, $StepName) -NoNewline
    try {
        $output = & $Action 2>&1
        $exitCode = $LASTEXITCODE
        if ($exitCode -eq 0 -or $exitCode -eq $null) {
            Write-Host " [OK]" -ForegroundColor Green
            $script:PassedSteps++
            return $true
        } else {
            Write-Host (" [FAILED] (Exit: {0})" -f $exitCode) -ForegroundColor Red
            $script:Failures.Add(("{0}: {1}" -f $StepName, $output))
            return $false
        }
    } catch {
        Write-Host (" [FAILED] ({0})" -f $_.Exception.Message) -ForegroundColor Red
        $script:Failures.Add(("{0}: {1}" -f $StepName, $_.Exception.Message))
        return $false
    }
}

# 1. Mode Determination
if ($Vendor) {
    Write-Host ">> Mode: Vendoring and Fetching Packages" -ForegroundColor Yellow
} elseif ($Offline) {
    Write-Host ">> Mode: Offline Build and Verification" -ForegroundColor Yellow
} else {
    Write-Host ">> Mode: Standard Self-Verification" -ForegroundColor Yellow
}
Write-Host ""

# 2. Rust Engine (edge-gateway)
if (-not $SkipRust) {
    Write-Host "--- 1. Rust Engine (edge-gateway) ---" -ForegroundColor Magenta
    
    if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
        Write-Host "[!] cargo is not available in PATH." -ForegroundColor Red
        $Failures.Add("Rust/Cargo not installed")
    } else {
        if ($Vendor) {
            Run-Step "Downloading Rust dependencies (cargo vendor)" {
                Set-Location -LiteralPath $RustPath
                cargo vendor vendor/
                if ($LASTEXITCODE -eq 0) {
                    $offlineCfg = Join-Path $RustPath ".cargo\config.offline.toml"
                    $activeCfg = Join-Path $RustPath ".cargo\config.toml"
                    if (Test-Path $offlineCfg) {
                        Copy-Item -Path $offlineCfg -Destination $activeCfg -Force
                        Write-Host "   (Activated .cargo/config.toml for vendor/)" -ForegroundColor Gray
                    }
                }
            }
        }

        $vendorDir = Join-Path $RustPath "vendor"
        $hasVendor = Test-Path $vendorDir

        if ($Offline -or $hasVendor) {
            Write-Host "   (Detected local vendor/ directory or offline flag)" -ForegroundColor Gray
            Run-Step "Rust code verification (cargo check --offline)" {
                Set-Location -LiteralPath $RustPath
                cargo check --offline
            }

            Run-Step "Rust unit tests (cargo test --offline)" {
                Set-Location -LiteralPath $RustPath
                cargo test --offline
            }
        } else {
            Run-Step "Rust syntax check (cargo check)" {
                Set-Location -LiteralPath $RustPath
                cargo check
            }
        }
    }
    Write-Host ""
}

# 3. Next.js Frontend (edge-frontend)
if (-not $SkipFrontend) {
    Write-Host "--- 2. Next.js Frontend (edge-frontend) ---" -ForegroundColor Magenta
    
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
        Write-Host "[!] node.js is not available in PATH." -ForegroundColor Red
        $Failures.Add("Node.js not installed")
    } else {
        $nodeModulesDir = Join-Path $FrontendPath "node_modules"
        $hasModules = Test-Path $nodeModulesDir

        if ($Vendor) {
            Run-Step "Installing npm packages (npm install)" {
                Set-Location -LiteralPath $FrontendPath
                npm install
            }
            $hasModules = Test-Path $nodeModulesDir
        }

        $res = Run-Step "Next.js configuration check (next.config.mjs syntax)" {
            Set-Location -LiteralPath $FrontendPath
            node -c next.config.mjs
        }

        if ($hasModules) {
            Run-Step "TypeScript check (npm run typecheck)" {
                Set-Location -LiteralPath $FrontendPath
                npm run typecheck
            }

            Run-Step "Next.js production build (npm run build)" {
                Set-Location -LiteralPath $FrontendPath
                npm run build
            }
        } else {
            Write-Host "   [i] node_modules not present. Run: .\verify-build.ps1 -Vendor to install." -ForegroundColor Yellow
        }
    }
    Write-Host ""
}

# 4. Summary & Exit Code
Set-Location -LiteralPath $RootPath

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "                      SUMMARY REPORT                        " -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ("  Passed steps: {0} / {1}" -f $PassedSteps, $TotalSteps) -ForegroundColor $(if ($Failures.Count -eq 0) { "Green" } else { "Yellow" })

if ($Failures.Count -gt 0) {
    Write-Host "  Failures / Warnings:" -ForegroundColor Red
    foreach ($f in $Failures) {
        Write-Host ("    - {0}" -f $f) -ForegroundColor Red
    }
    Write-Host ""
    Write-Host "Offline usage guide:" -ForegroundColor Cyan
    Write-Host "  1. When internet is available, prepare cache: .\verify-build.ps1 -Vendor"
    Write-Host "  2. Then verify completely offline anytime:   .\verify-build.ps1 -Offline"
    exit 1
} else {
    Write-Host "All checks completed successfully!" -ForegroundColor Green
    exit 0
}
