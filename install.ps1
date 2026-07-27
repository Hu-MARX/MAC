$ErrorActionPreference = "Stop"

$MacHome = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvPython = Join-Path $MacHome ".venv\Scripts\python.exe"
$BinDir = Join-Path $MacHome "bin"

if (-not (Test-Path $VenvPython)) {
    $Python = Get-Command py -ErrorAction SilentlyContinue
    if ($Python) {
        & $Python.Source -3 -m venv (Join-Path $MacHome ".venv")
    } else {
        $Python = Get-Command python -ErrorAction SilentlyContinue
        if (-not $Python) {
            throw "Python 3 was not found. Install it from https://www.python.org/downloads/."
        }
        & $Python.Source -m venv (Join-Path $MacHome ".venv")
    }
}

Write-Host "Installing Python dependencies..."
& $VenvPython -m pip install -r (Join-Path $MacHome "requirements.txt")

$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
$Entries = @($UserPath -split ";" | Where-Object { $_ })
if ($Entries -notcontains $BinDir) {
    $NewPath = (@($Entries) + $BinDir) -join ";"
    [Environment]::SetEnvironmentVariable("Path", $NewPath, "User")
    Write-Host "Added $BinDir to the user PATH."
}

Write-Host ""
Write-Host "MAC installation completed. Open a new terminal and run: mac"
Write-Host "You can also start it now with: $MacHome\run.bat"
