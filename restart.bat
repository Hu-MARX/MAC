@echo off
cd /d %~dp0
echo Restarting MAC server...
powershell -NoProfile -Command "try { Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8420/api/system/restart' -ContentType 'application/json' -Body '{\"force\":false}' -TimeoutSec 5 | Out-Null; Write-Host 'Restart requested. The page will reconnect automatically.' } catch { Write-Host ('Could not restart MAC safely: ' + $_.Exception.Message); exit 1 }"
