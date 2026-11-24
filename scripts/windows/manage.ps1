# NetPro AI Gateway - Process Manager & Watchdog (Windows PowerShell)
# يدير تشغيل ومراقبة وإيقاف وإعادة تشغيل البوابة (Rust أو Python) وواجهة Next.js بنظافة

[CmdletBinding()]
param (
    [Parameter(Position = 0)]
    [ValidateSet("start", "stop", "restart", "status", "watch", "register-startup", "unregister-startup")]
    [string]$Action = "status",

    [ValidateSet("all", "gateway", "frontend")]
    [string]$Target = "all",

    [ValidateSet("rust", "python")]
    [string]$GatewayEngine = "rust",

    [ValidateSet("auto", "dev", "start")]
    [string]$FrontendMode = "auto",

    [int]$GatewayPort = 8787,
    [int]$FrontendPort = 3000,
    [int]$WatchInterval = 5,
    [int]$MaxRestarts = 5
)

$ErrorActionPreference = "Continue"
$RootPath = (Resolve-Path "$PSScriptRoot\..\..").Path
$LogsDir = Join-Path $RootPath "logs"
$RunDir = Join-Path $RootPath ".run"
$RustPath = Join-Path $RootPath "edge-gateway"
$FrontendPath = Join-Path $RootPath "edge-frontend"
$ConfigFile = Join-Path $RootPath "gateway-config.json"

# Unified ports source: gateway-config.json (port / frontendPort) with 8787 / 3000 fallbacks.
# Explicit CLI parameters (-GatewayPort / -FrontendPort) still take priority when provided.
$ConfigGatewayPort = 8787
$ConfigFrontendPort = 3000
if (Test-Path $ConfigFile) {
    try {
        $cfgJson = Get-Content $ConfigFile -Raw -ErrorAction SilentlyContinue | ConvertFrom-Json
        if ($cfgJson.port) { $ConfigGatewayPort = [int]$cfgJson.port }
        if ($cfgJson.frontendPort) { $ConfigFrontendPort = [int]$cfgJson.frontendPort }
    } catch {
        Write-Host "[!] Could not parse gateway-config.json; using default ports 8787 / 3000." -ForegroundColor Yellow
    }
}
if (-not $PSBoundParameters.ContainsKey("GatewayPort")) { $GatewayPort = $ConfigGatewayPort }
if (-not $PSBoundParameters.ContainsKey("FrontendPort")) { $FrontendPort = $ConfigFrontendPort }

if (-not (Test-Path $LogsDir)) { New-Item -ItemType Directory -Path $LogsDir -Force | Out-Null }
if (-not (Test-Path $RunDir)) { New-Item -ItemType Directory -Path $RunDir -Force | Out-Null }

$GatewayPidFile = Join-Path $RunDir "gateway.pid"
$FrontendPidFile = Join-Path $RunDir "frontend.pid"
$GatewayLogFile = Join-Path $LogsDir "gateway.log"
$FrontendLogFile = Join-Path $LogsDir "frontend.log"

function Get-PortProcessId {
    param ([int]$Port)
    try {
        $conns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
        if ($conns) {
            return $conns[0].OwningProcess
        }
    } catch {
        $lines = netstat -ano | Select-String ":$Port\s+.*LISTENING"
        if ($lines) {
            $parts = ($lines[0] -split '\s+') | Where-Object { $_ -ne "" }
            if ($parts.Count -gt 0) {
                return [int]$parts[-1]
            }
        }
    }
    return $null
}

function Is-ProcessRunning {
    param ([int]$PidNumber)
    if ($PidNumber -gt 0) {
        $p = Get-Process -Id $PidNumber -ErrorAction SilentlyContinue
        return ($p -ne $null)
    }
    return $false
}

function Stop-SpecificProcess {
    param (
        [string]$ServiceName,
        [string]$PidFilePath,
        [int]$Port
    )
    Write-Host "Stopping $ServiceName..." -NoNewline

    $killed = $false
    # 1. Stop by PID file
    if (Test-Path $PidFilePath) {
        $savedPid = Get-Content $PidFilePath -ErrorAction SilentlyContinue
        if ($savedPid -match '^\d+$') {
            $targetPid = [int]$savedPid
            if (Is-ProcessRunning $targetPid) {
                Stop-Process -Id $targetPid -Force -ErrorAction SilentlyContinue
                $killed = $true
            }
        }
        Remove-Item $PidFilePath -Force -ErrorAction SilentlyContinue
    }

    # 2. Stop by listening Port if still occupied
    $portPid = Get-PortProcessId -Port $Port
    if ($portPid) {
        Stop-Process -Id $portPid -Force -ErrorAction SilentlyContinue
        $killed = $true
    }

    if ($killed) {
        Write-Host " [STOPPED]" -ForegroundColor Green
    } else {
        Write-Host " [NOT RUNNING]" -ForegroundColor Gray
    }
}

function Start-GatewayService {
    param ([string]$Engine)
    $portPid = Get-PortProcessId -Port $GatewayPort
    if ($portPid) {
        Write-Host "[!] Port $GatewayPort is already occupied by PID $portPid." -ForegroundColor Yellow
        return $portPid
    }

    Write-Host "Starting Gateway Service (Engine: $Engine, Port: $GatewayPort)..." -NoNewline

    $process = $null
    if ($Engine -eq "rust") {
        $releaseExe = Join-Path $RustPath "target\release\edge-gateway.exe"
        $debugExe = Join-Path $RustPath "target\debug\edge-gateway.exe"

        $exeToRun = ""
        $argsToRun = ""

        if (Test-Path $releaseExe) {
            $exeToRun = $releaseExe
        } elseif (Test-Path $debugExe) {
            $exeToRun = $debugExe
        } else {
            # Fallback to cargo run
            $exeToRun = "cargo"
            $argsToRun = "run --manifest-path `"$RustPath\Cargo.toml`""
        }

        $env:GATEWAY_PORT = $GatewayPort.ToString()
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $exeToRun
        $psi.Arguments = $argsToRun
        $psi.WorkingDirectory = $RootPath
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true

        $process = [System.Diagnostics.Process]::Start($psi)
    } else {
        # Python gateway
        $pyScript = Join-Path $RootPath "ai-gateway.py"
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = "python"
        $psi.Arguments = "`"$pyScript`" --port $GatewayPort"
        $psi.WorkingDirectory = $RootPath
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true

        $process = [System.Diagnostics.Process]::Start($psi)
    }

    if ($process -and -not $process.HasExited) {
        $process.Id | Set-Content $GatewayPidFile -Force
        Write-Host (" [STARTED PID {0}]" -f $process.Id) -ForegroundColor Green

        # Verify readiness
        Start-Sleep -Milliseconds 800
        $healthCheck = Get-GatewayHealth
        if ($healthCheck.Alive) {
            Write-Host "    ↳ Health check passed: $($healthCheck.Message)" -ForegroundColor Gray
        }
        return $process.Id
    } else {
        Write-Host " [FAILED TO START]" -ForegroundColor Red
        return $null
    }
}

function Start-FrontendService {
    $portPid = Get-PortProcessId -Port $FrontendPort
    if ($portPid) {
        Write-Host "[!] Port $FrontendPort is already occupied by PID $portPid." -ForegroundColor Yellow
        return $portPid
    }

    Write-Host "Starting Next.js Frontend (Port: $FrontendPort)..." -NoNewline

    $nextBuildDir = Join-Path $FrontendPath ".next"
    $scriptCommand = "dev"
    if ($FrontendMode -eq "start" -or ($FrontendMode -eq "auto" -and (Test-Path $nextBuildDir))) {
        $scriptCommand = "start"
    }

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = "cmd.exe"
    $psi.Arguments = "/c npx next $scriptCommand -p $FrontendPort"
    $psi.WorkingDirectory = $FrontendPath
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true

    $process = [System.Diagnostics.Process]::Start($psi)
    if ($process -and -not $process.HasExited) {
        $process.Id | Set-Content $FrontendPidFile -Force
        Write-Host (" [STARTED PID {0} ({1})]" -f $process.Id, $scriptCommand) -ForegroundColor Green
        return $process.Id
    } else {
        Write-Host " [FAILED TO START]" -ForegroundColor Red
        return $null
    }
}

function Get-GatewayHealth {
    try {
        $hUrl = "http://127.0.0.1:$GatewayPort/health"
        $r = Invoke-RestMethod -Uri $hUrl -Method Get -TimeoutSec 2 -ErrorAction Stop
        $eng = if ($r.engine) { $r.engine } else { $r.status }
        return @{ Alive = $true; Message = "HTTP 200 ($eng)" }
    } catch {
        return @{ Alive = $false; Message = $_.Exception.Message }
    }
}

function Show-Status {
    Write-Host "============================================================" -ForegroundColor Cyan
    Write-Host "           NetPro AI Gateway - Status Overview              " -ForegroundColor Cyan
    Write-Host "============================================================" -ForegroundColor Cyan

    # Gateway Status
    $gwPortPid = Get-PortProcessId -Port $GatewayPort
    $gwHealth = Get-GatewayHealth

    Write-Host "1. Gateway Engine (Port: $GatewayPort):" -ForegroundColor Magenta
    if ($gwPortPid) {
        Write-Host ("   - State:   RUNNING (PID: {0})" -f $gwPortPid) -ForegroundColor Green
        Write-Host ("   - Health:  {0}" -f $gwHealth.Message) -ForegroundColor $(if ($gwHealth.Alive) { "Green" } else { "Yellow" })
        Write-Host ("   - URL:     http://127.0.0.1:{0}/" -f $GatewayPort) -ForegroundColor Gray
    } else {
        Write-Host "   - State:   STOPPED" -ForegroundColor Red
    }
    Write-Host ""

    # Frontend Status
    $fePortPid = Get-PortProcessId -Port $FrontendPort
    Write-Host "2. Next.js Frontend (Port: $FrontendPort):" -ForegroundColor Magenta
    if ($fePortPid) {
        Write-Host ("   - State:   RUNNING (PID: {0})" -f $fePortPid) -ForegroundColor Green
        Write-Host ("   - URL:     http://localhost:{0}/" -f $FrontendPort) -ForegroundColor Gray
    } else {
        Write-Host "   - State:   STOPPED" -ForegroundColor Red
    }
    Write-Host "============================================================" -ForegroundColor Cyan
}

function Watch-Services {
    Write-Host ">> Entering Watchdog Supervisor mode (Interval: ${WatchInterval}s, Max Restarts: $MaxRestarts)..." -ForegroundColor Yellow
    Write-Host "   Press Ctrl+C to exit monitoring." -ForegroundColor Gray
    Write-Host ""

    $gwRestarts = 0
    $feRestarts = 0

    while ($true) {
        # Check Gateway
        if ($Target -in @("all", "gateway")) {
            $gwPortPid = Get-PortProcessId -Port $GatewayPort
            $gwHealth = Get-GatewayHealth
            if (-not $gwPortPid -or -not $gwHealth.Alive) {
                if ($gwRestarts -lt $MaxRestarts) {
                    $gwRestarts++
                    Write-Host ("[ALERT] Gateway is down (Attempt {0}/{1}). Restarting..." -f $gwRestarts, $MaxRestarts) -ForegroundColor Red
                    Stop-SpecificProcess -ServiceName "Gateway" -PidFilePath $GatewayPidFile -Port $GatewayPort
                    Start-GatewayService -Engine $GatewayEngine
                } else {
                    Write-Host "[FATAL] Gateway reached max restart limit. Giving up." -ForegroundColor Red
                }
            }
        }

        # Check Frontend
        if ($Target -in @("all", "frontend")) {
            $fePortPid = Get-PortProcessId -Port $FrontendPort
            if (-not $fePortPid) {
                if ($feRestarts -lt $MaxRestarts) {
                    $feRestarts++
                    Write-Host ("[ALERT] Frontend is down (Attempt {0}/{1}). Restarting..." -f $feRestarts, $MaxRestarts) -ForegroundColor Red
                    Stop-SpecificProcess -ServiceName "Frontend" -PidFilePath $FrontendPidFile -Port $FrontendPort
                    Start-FrontendService
                } else {
                    Write-Host "[FATAL] Frontend reached max restart limit. Giving up." -ForegroundColor Red
                }
            }
        }

        Start-Sleep -Seconds $WatchInterval
    }
}

function Register-StartupTask {
    Write-Host "Registering Windows Scheduled Task for current user..." -NoNewline
    $taskName = "NetProAIGateway"
    $scriptFile = Join-Path $PSScriptRoot "manage.ps1"
    $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-WindowStyle Hidden -ExecutionPolicy Bypass -File `"$scriptFile`" start -Target all"
    $trigger = New-ScheduledTaskTrigger -AtLogOn
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Days 365)

    try {
        Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Description "NetPro AI Gateway Automatic Startup" -Force | Out-Null
        Write-Host " [SUCCESS]" -ForegroundColor Green
        Write-Host "   (Task '$taskName' registered to launch at logon)" -ForegroundColor Gray
    } catch {
        Write-Host " [FAILED: $($_.Exception.Message)]" -ForegroundColor Red
    }
}

function Unregister-StartupTask {
    Write-Host "Removing Windows Scheduled Task..." -NoNewline
    $taskName = "NetProAIGateway"
    try {
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction Stop
        Write-Host " [SUCCESS]" -ForegroundColor Green
    } catch {
        Write-Host " [NOT FOUND OR ALREADY REMOVED]" -ForegroundColor Gray
    }
}

# -------------------------------------------------------------
# Command Router
# -------------------------------------------------------------
switch ($Action.ToLower()) {
    "start" {
        if ($Target -in @("all", "gateway")) { Start-GatewayService -Engine $GatewayEngine }
        if ($Target -in @("all", "frontend")) { Start-FrontendService }
        Write-Host ""
        Show-Status
    }
    "stop" {
        if ($Target -in @("all", "gateway")) { Stop-SpecificProcess -ServiceName "Gateway" -PidFilePath $GatewayPidFile -Port $GatewayPort }
        if ($Target -in @("all", "frontend")) { Stop-SpecificProcess -ServiceName "Frontend" -PidFilePath $FrontendPidFile -Port $FrontendPort }
    }
    "restart" {
        if ($Target -in @("all", "gateway")) {
            Stop-SpecificProcess -ServiceName "Gateway" -PidFilePath $GatewayPidFile -Port $GatewayPort
            Start-GatewayService -Engine $GatewayEngine
        }
        if ($Target -in @("all", "frontend")) {
            Stop-SpecificProcess -ServiceName "Frontend" -PidFilePath $FrontendPidFile -Port $FrontendPort
            Start-FrontendService
        }
        Write-Host ""
        Show-Status
    }
    "status" {
        Show-Status
    }
    "watch" {
        Show-Status
        Watch-Services
    }
    "register-startup" {
        Register-StartupTask
    }
    "unregister-startup" {
        Unregister-StartupTask
    }
}
