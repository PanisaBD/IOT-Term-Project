# ==========================================================================
#  IoT Server - start everything on the PC
#
#  Usage:   C:\IOT-Server\start_pc.ps1        (or double-click start_pc.bat)
#  Stop:    C:\IOT-Server\stop_pc.ps1
#
#  Order:   Mosquitto + Grafana services -> InfluxDB -> MQTT->InfluxDB subscriber
#           -> FastAPI backend -> React frontend
#  Each long-running part opens in its own window. Anything already running
#  is skipped, so running this twice never starts duplicates.
#  Settings/secrets: C:\IOT-Server\web_backend\.env
# ==========================================================================

$ErrorActionPreference = "Stop"
$Root      = Split-Path -Parent $MyInvocation.MyCommand.Path
$Backend   = Join-Path $Root "web_backend"
$Frontend  = Join-Path $Root "web_frontend"
$EnvFile   = Join-Path $Backend ".env"
$RootPy    = Join-Path $Root ".venv\Scripts\python.exe"
$BackendPy = Join-Path $Backend ".venv\Scripts\python.exe"

function Write-Step($text) { Write-Host "`n== $text" -ForegroundColor Cyan }
function Write-Ok($text)   { Write-Host "   [OK]   $text" -ForegroundColor Green }
function Write-Skip($text) { Write-Host "   [SKIP] $text" -ForegroundColor DarkGray }
function Write-Warn($text) { Write-Host "   [WARN] $text" -ForegroundColor Yellow }

function Test-Port([int]$port) {
    [bool](Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
}

function Wait-Http([string]$url, [int]$seconds) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        try { Invoke-WebRequest $url -UseBasicParsing -TimeoutSec 3 | Out-Null; return $true } catch { }
        Start-Sleep -Milliseconds 700
    }
    return $false
}

function Find-Process([string]$pattern) {
    Get-CimInstance Win32_Process |
        Where-Object { $_.CommandLine -like $pattern -and $_.CommandLine -notlike "*Get-CimInstance*" }
}

# Opens a new PowerShell window that runs $command (inherits the env vars loaded below)
function Start-Window([string]$title, [string]$workdir, [string]$command) {
    $script = "`$host.UI.RawUI.WindowTitle = '$title'; Set-Location '$workdir'; $command"
    Start-Process powershell -WorkingDirectory $workdir -ArgumentList "-NoExit", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", $script | Out-Null
}

# ---------------------------------------------------------------- settings
Write-Step "Loading settings from $EnvFile"
if (-not (Test-Path $EnvFile)) {
    Write-Host "Missing $EnvFile - copy .env.example to .env and fill it in." -ForegroundColor Red
    exit 1
}
foreach ($line in Get-Content $EnvFile) {
    $line = $line.Trim()
    if ($line -eq "" -or $line.StartsWith("#")) { continue }
    $name, $value = $line -split "=", 2
    $value = $value.Trim().Trim('"').Trim("'")
    if ($value -ne "") { Set-Item -Path "Env:$($name.Trim())" -Value $value }
}
foreach ($required in "INFLUX_TOKEN", "MQTT_USER", "MQTT_PASSWORD") {
    if (-not (Test-Path "Env:$required")) { Write-Warn "$required is empty in .env (MQTT->InfluxDB subscriber needs it)" }
}
Write-Ok "settings loaded"

# ---------------------------------------------------------------- 1. services
Write-Step "1. Windows services (Mosquitto, Grafana)"
$toStart = @()
foreach ($svc in Get-Service mosquitto, Grafana -ErrorAction SilentlyContinue) {
    if ($svc.Status -eq "Running") { Write-Skip "$($svc.Name) already running" }
    else { $toStart += $svc.Name }
}
if ($toStart.Count) {
    try {
        Start-Service $toStart
        Write-Ok "started $($toStart -join ', ')"
    } catch {
        # Starting services needs Administrator: ask Windows for elevation just for this
        Write-Warn "needs Administrator - approve the Windows prompt"
        Start-Process powershell -Verb RunAs -Wait -ArgumentList "-NoProfile", "-Command", "Start-Service $($toStart -join ',')"
        Write-Ok "requested start of $($toStart -join ', ')"
    }
}

# ---------------------------------------------------------------- 2. InfluxDB
Write-Step "2. InfluxDB (port 8086)"
if (Test-Port 8086) {
    Write-Skip "already running"
} elseif ($env:INFLUXD_EXE -and (Test-Path $env:INFLUXD_EXE)) {
    Start-Window "InfluxDB" (Split-Path $env:INFLUXD_EXE) "& '$env:INFLUXD_EXE'"
    Write-Ok "starting $env:INFLUXD_EXE"
} else {
    Write-Warn "InfluxDB is not running. Start influxd.exe yourself, or set INFLUXD_EXE in .env"
}
if (Wait-Http "http://localhost:8086/health" 30) { Write-Ok "InfluxDB is ready" }
else { Write-Warn "InfluxDB did not answer on http://localhost:8086 - backend and subscriber will fail" }

# ---------------------------------------------------------------- 3. MQTT -> InfluxDB
Write-Step "3. MQTT -> InfluxDB subscriber (mqtt_to_influx.py)"
if (Find-Process "*python*mqtt_to_influx.py*") {
    Write-Skip "already running"
} else {
    Start-Window "MQTT -> InfluxDB" $Root "& '$RootPy' -u mqtt_to_influx.py"
    Write-Ok "started in a new window"
}

# ---------------------------------------------------------------- 4. backend
Write-Step "4. FastAPI backend (port 8000)"
if (Test-Port 8000) {
    Write-Skip "already running (run stop_pc.ps1 first to restart it)"
} else {
    Start-Window "Backend :8000" $Backend "& '$BackendPy' -m uvicorn main:app --host 0.0.0.0 --port 8000 --reload"
    Write-Ok "starting in a new window"
}
if (Wait-Http "http://localhost:8000/api/health" 40) {
    $status = Invoke-RestMethod "http://localhost:8000/api/images/status"
    Write-Ok "backend ready - uploads_enabled=$($status.uploads_enabled), cloud=$($status.cloud.enabled) ($($status.cloud.endpoint))"
    if (-not $status.uploads_enabled -or -not $status.cloud.enabled) {
        Write-Warn "an old backend without .env may be running - run stop_pc.ps1, then start_pc.ps1"
    }
} else {
    Write-Warn "backend did not answer on http://localhost:8000/api/health - check its window"
}

# ---------------------------------------------------------------- 5. frontend
Write-Step "5. React frontend (port 5173)"
if (Test-Port 5173) {
    Write-Skip "already running"
} else {
    Start-Window "Frontend :5173" $Frontend "npm run dev -- --host 0.0.0.0"
    Write-Ok "starting in a new window"
}

# ---------------------------------------------------------------- summary
$ip = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
       Where-Object { $_.IPAddress -like "10.*" -or $_.IPAddress -like "192.168.*" } |
       Select-Object -First 1).IPAddress

Write-Host ""
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host " PC is up. Now start the Raspberry Pi:  ./start_pi.sh"     -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host " Website:   http://localhost:5173"
Write-Host " API docs:  http://localhost:8000/docs"
Write-Host " Images:    http://localhost:8000/api/images/status"
Write-Host " Grafana:   http://localhost:3000"
if ($ip) { Write-Host " PC IP for the Pi (SERVER_HOST): $ip" }
Write-Host ""
