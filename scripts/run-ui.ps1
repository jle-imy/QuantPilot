[CmdletBinding()]
param(
    [ValidateRange(1024,65535)][int] $Port = 8501,
    [switch] $AutoPort,
    [switch] $OpenApp,
    [switch] $OpenBrowser
)

$ErrorActionPreference = 'Stop'
if ($OpenApp -and $OpenBrowser) {
    throw 'Specify at most one of -OpenApp or -OpenBrowser.'
}
$root = Split-Path -Parent $PSScriptRoot
$portablePython = Join-Path $root 'runtime\python.exe'
$venvPython = Join-Path $root '.venv\Scripts\python.exe'
if (Test-Path -LiteralPath $portablePython -PathType Leaf) {
    $python = $portablePython
    $isPortable = $true
} elseif (Test-Path -LiteralPath $venvPython -PathType Leaf) {
    $python = $venvPython
    $isPortable = $false
} else {
    throw 'Missing project .venv or portable runtime. Follow README installation steps for Python 3.11 and UI dependencies.'
}
$start = [Diagnostics.ProcessStartInfo]::new()
$start.FileName = $python
$start.UseShellExecute = $false
$start.WorkingDirectory = $root
$childEnv = $start.EnvironmentVariables
$publicSetting = [Environment]::GetEnvironmentVariable('QUANTPILOT_PUBLIC_DEMO')
$public = $null -ne $publicSetting -and $publicSetting.Trim() -notin @('0', 'false', 'no')
if ($public) {
    $childEnv.Remove('TUSHARE_TOKEN')
    $childEnv.Remove('QUANTPILOT_PROJECT_ROOT')
    $childEnv.Remove('QUANTPILOT_WATCHLIST_DIR')
    $childEnv['QUANTPILOT_PUBLIC_DEMO'] = '1'
} else {
    $childEnv['QUANTPILOT_PROJECT_ROOT'] = $root
    $tokenPath = Join-Path $root 'data\preferences\tushare-token.dpapi'
    if (-not $childEnv['TUSHARE_TOKEN'] -and (Test-Path -LiteralPath $tokenPath -PathType Leaf)) {
        try {
            $protected = ConvertTo-SecureString ([IO.File]::ReadAllText($tokenPath))
            try {
                $childEnv['TUSHARE_TOKEN'] = [Net.NetworkCredential]::new('', $protected).Password
            } finally {
                $protected.Dispose()
            }
        } catch {
            Write-Warning 'Cannot unlock the saved Tushare Token. Run scripts/set-tushare-token.ps1 again.'
        }
    }
    if (-not $childEnv['QUANTPILOT_WATCHLIST_DIR']) {
        $childEnv['QUANTPILOT_WATCHLIST_DIR'] = Join-Path $root 'data\preferences'
    }
}
if ($isPortable) {
    $childEnv.Remove('PYTHONHOME')
    $childEnv.Remove('PYTHONPATH')
    $childEnv['PYTHONNOUSERSITE'] = '1'
}
# All argument values here are fixed flags or a validated integer; paths use FileName.
$launcherArgs = @('-I', '-m', 'quantpilot.ui.launcher', '--port', "$Port")
if ($AutoPort) { $launcherArgs += '--auto-port' }
if ($OpenApp) { $launcherArgs += '--open-app' }
if ($OpenBrowser) { $launcherArgs += '--open-browser' }
$start.Arguments = $launcherArgs -join ' '
$process = [Diagnostics.Process]::Start($start)
try {
    $process.WaitForExit()
    exit $process.ExitCode
} finally {
    $process.Dispose()
}
