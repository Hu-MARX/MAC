@echo off
echo Stopping MAC server...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr "LISTENING" ^| findstr ":8420"') do taskkill /F /PID %%a >nul 2>&1
echo Done.
pause
