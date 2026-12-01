[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$directory = Join-Path $root 'data\preferences'
$path = Join-Path $directory 'tushare-token.dpapi'
$secret = Read-Host 'Tushare Pro Token (hidden)' -AsSecureString
try {
    if (-not $secret -or $secret.Length -eq 0) { throw 'Token cannot be empty.' }
    $encrypted = ConvertFrom-SecureString -SecureString $secret
    [void][IO.Directory]::CreateDirectory($directory)
    $tempPath = Join-Path $directory ([guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [IO.File]::WriteAllText($tempPath, $encrypted)
        Move-Item -LiteralPath $tempPath -Destination $path -Force
    } finally {
        if (Test-Path -LiteralPath $tempPath) { Remove-Item -LiteralPath $tempPath }
    }
    Write-Output 'Token saved for this Windows user. Restart the research workspace.'
} finally {
    if ($secret) { $secret.Dispose() }
}
