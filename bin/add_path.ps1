$p = [Environment]::GetEnvironmentVariable('Path', 'User')
if ($p -notlike '*F:\MAC\bin*') {
    [Environment]::SetEnvironmentVariable('Path', ($p.TrimEnd(';') + ';F:\MAC\bin'), 'User')
    Write-Output 'added'
} else {
    Write-Output 'already present'
}
