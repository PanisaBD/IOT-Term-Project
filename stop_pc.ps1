# ==========================================================================
#  IoT Server - stop the processes started by start_pc.ps1
#  (backend, frontend, MQTT->InfluxDB subscriber). Windows services
#  (Mosquitto, Grafana) and InfluxDB are left running.
#
#  Usage:  C:\IOT-Server\stop_pc.ps1
# ==========================================================================

function Stop-Tree([int]$processId, [string]$label) {
    # /T kills the whole process tree, including uvicorn's hidden reload workers
    taskkill /F /T /PID $processId 2>$null | Out-Null
    Write-Host "   stopped $label (PID $processId)" -ForegroundColor Green
}

Write-Host "`n== Stopping IoT server processes" -ForegroundColor Cyan

$all = Get-CimInstance Win32_Process
$patterns = @{
    "backend"                 = "*uvicorn main:app*"
    "MQTT->InfluxDB"          = "*python*mqtt_to_influx.py*"
    "frontend"                = "*web_frontend*vite*"
}

foreach ($label in $patterns.Keys) {
    $found = $all | Where-Object { $_.CommandLine -like $patterns[$label] }
    # Only stop the top of each tree (children die with it)
    $ids = $found.ProcessId
    foreach ($p in $found | Where-Object { $ids -notcontains $_.ParentProcessId }) {
        Stop-Tree $p.ProcessId $label
    }
}

# Anything still holding the ports (e.g. an orphaned uvicorn worker)
foreach ($port in 8000, 5173) {
    $owners = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
              Select-Object -ExpandProperty OwningProcess -Unique
    foreach ($owner in $owners) {
        if ($owner -and (Get-Process -Id $owner -ErrorAction SilentlyContinue)) {
            Stop-Tree $owner "leftover process on port $port"
        }
    }
}

# Close the PowerShell windows that hosted them
Get-CimInstance Win32_Process -Filter "Name = 'powershell.exe'" |
    Where-Object { $_.CommandLine -like "*WindowTitle = 'Backend :8000'*" -or
                   $_.CommandLine -like "*WindowTitle = 'Frontend :5173'*" -or
                   $_.CommandLine -like "*WindowTitle = 'MQTT -> InfluxDB'*" } |
    ForEach-Object { taskkill /F /T /PID $_.ProcessId 2>$null | Out-Null }

Start-Sleep -Milliseconds 500
foreach ($port in 8000, 5173) {
    if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
        Write-Host "   [WARN] port $port is still in use" -ForegroundColor Yellow
    }
}
Write-Host "Done.`n"
