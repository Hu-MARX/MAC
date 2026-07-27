@echo off
cd /d %~dp0
echo Stopping MAC server...
powershell -NoProfile -Command "try { Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8420/api/system/shutdown' -ContentType 'application/json' -Body '{\"force\":false}' -TimeoutSec 5 | Out-Null; Write-Host 'Shutdown requested.' } catch { Write-Host ('Could not stop MAC safely: ' + $_.Exception.Message); exit 1 }"
