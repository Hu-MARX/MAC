$BinDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
$Entries = @($UserPath -split ";" | Where-Object { $_ })
if ($Entries -notcontains $BinDir) {
    [Environment]::SetEnvironmentVariable(
        "Path", ((@($Entries) + $BinDir) -join ";"), "User")
    Write-Output "added $BinDir"
} else {
    Write-Output "$BinDir already present"
}
