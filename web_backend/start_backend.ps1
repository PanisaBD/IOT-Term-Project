# Starts the FastAPI backend with settings from .env
# Usage (in PowerShell, from anywhere):  C:\IOT-Server\web_backend\start_backend.ps1

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

$envFile = Join-Path $here ".env"
if (-not (Test-Path $envFile)) {
    Write-Host "Missing .env - copy .env.example to .env and fill in your values." -ForegroundColor Red
    exit 1
}

foreach ($line in Get-Content $envFile) {
    $line = $line.Trim()
    if ($line -eq "" -or $line.StartsWith("#")) { continue }
    $name, $value = $line -split "=", 2
    $name = $name.Trim()
    $value = $value.Trim().Trim('"').Trim("'")
    # Empty values in .env don't override variables already set in Windows
    if ($value -ne "") { Set-Item -Path "Env:$name" -Value $value }
}

& (Join-Path $here ".venv\Scripts\python.exe") -m uvicorn main:app --host 0.0.0.0 --port 8000 --reload
