# Runs register_face.py with the AWS settings from .env
# Usage:  C:\IOT-Server\web_backend\register_face.ps1 [--list | --reset]

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

foreach ($line in Get-Content (Join-Path $here ".env")) {
    $line = $line.Trim()
    if ($line -eq "" -or $line.StartsWith("#")) { continue }
    $name, $value = $line -split "=", 2
    $value = $value.Trim().Trim('"').Trim("'")
    if ($value -ne "") { Set-Item -Path "Env:$($name.Trim())" -Value $value }
}

& (Join-Path $here ".venv\Scripts\python.exe") register_face.py @args
