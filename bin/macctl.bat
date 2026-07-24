@echo off
set "MAC_HOME=%~dp0.."
"%MAC_HOME%\.venv\Scripts\python.exe" -m mac.cli %*
