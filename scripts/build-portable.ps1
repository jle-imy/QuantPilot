[CmdletBinding()]
param(
    [string] $OutputDir = '',
    [string] $PythonRuntimeDir = '',
    [string] $WheelhouseDir = ''
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$buildPython = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $buildPython -PathType Leaf)) {
    throw 'Create the project Python 3.11 virtual environment (.venv) with dev/build tools first.'
}

if (-not $OutputDir.Trim()) {
    $OutputDir = Join-Path $root 'dist\portable'
}
if (-not $PythonRuntimeDir.Trim()) {
    $defaultRuntime = Join-Path $root '.tools\cpython-3.11.18\python'
    if (Test-Path -LiteralPath (Join-Path $defaultRuntime 'python.exe') -PathType Leaf) {
        $PythonRuntimeDir = $defaultRuntime
    } else {
        throw 'Specify -PythonRuntimeDir pointing to a standalone 64-bit CPython 3.11 folder (not a venv).'
    }
}
$resolvedRuntime = (Resolve-Path -LiteralPath $PythonRuntimeDir).ProviderPath
$resolvedOut = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDir)

$uiLock = Join-Path $root 'requirements-ui.lock'
$resolvedWheelhouse = ''
if ($WheelhouseDir.Trim()) {
    $resolvedWheelhouse = (Resolve-Path -LiteralPath $WheelhouseDir).ProviderPath
    if (-not (Test-Path -LiteralPath $resolvedWheelhouse -PathType Container)) {
        throw 'WheelhouseDir must be a directory.'
    }
} else {
    $defaultWheels = Join-Path $root '.tools\m4-wheelhouse'
    if (Test-Path -LiteralPath $defaultWheels -PathType Container) {
        $resolvedWheelhouse = (Resolve-Path -LiteralPath $defaultWheels).ProviderPath
    }
}

$toolsDir = Join-Path $root '.tools'
New-Item -ItemType Directory -Path $toolsDir -Force | Out-Null
if ((Get-Item -LiteralPath $toolsDir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'The project .tools directory must not be a reparse point.'
}
$stageRoot = Join-Path $toolsDir ('portable-stage-' + [guid]::NewGuid().ToString('N'))
$tempDir = Join-Path $stageRoot 'tmp'
$distStage = Join-Path $stageRoot 'dist'
$sourceStage = Join-Path $stageRoot 'source'
$bundleParent = Join-Path $stageRoot 'bundle'
$bundleDir = Join-Path $bundleParent 'portable'
$bundleRuntime = Join-Path $bundleDir 'runtime'
$bundleSitePackages = Join-Path $bundleRuntime 'Lib\site-packages'
$stageCreated = $false

$oldTemp = $env:TEMP
$oldTmp = $env:TMP
$oldTmpDir = $env:TMPDIR
$oldPipConfig = $env:PIP_CONFIG_FILE
Push-Location -LiteralPath $root
try {
    New-Item -ItemType Directory -Path $stageRoot | Out-Null
    $stageCreated = $true
    New-Item -ItemType Directory -Path $tempDir -Force | Out-Null
    New-Item -ItemType Directory -Path $distStage -Force | Out-Null
    New-Item -ItemType Directory -Path $bundleRuntime -Force | Out-Null
    $env:TEMP = $tempDir
    $env:TMP = $tempDir
    $env:TMPDIR = $tempDir
    $env:PIP_CONFIG_FILE = 'NUL'

    $bundleHelper = Join-Path $PSScriptRoot 'portable_bundle.py'
    & $buildPython -I $bundleHelper prepare $root $sourceStage $resolvedRuntime $bundleRuntime
    if ($LASTEXITCODE -ne 0) {
        throw 'Could not prepare isolated source and Windows runtime.'
    }
    $bundledPython = Join-Path $bundleRuntime 'python.exe'
    & $bundledPython -I -B -c "import sys, sysconfig; assert sys.implementation.name == 'cpython' and sys.version_info[:2] == (3, 11) and sysconfig.get_platform() == 'win-amd64'"
    if ($LASTEXITCODE -ne 0) {
        throw 'PythonRuntimeDir must be a relocatable 64-bit CPython 3.11 installation.'
    }

    & $buildPython -I -m build --wheel --no-isolation --outdir $distStage $sourceStage
    if ($LASTEXITCODE -ne 0) {
        throw 'Failed to build clean QuantPilot wheel.'
    }
    $wheels = @(Get-ChildItem -LiteralPath $distStage -Filter '*.whl' -File)
    if ($wheels.Count -eq 1 -and $wheels[0].Name -match '^quantpilot-([0-9][0-9A-Za-z.+!]*)-py3-none-any\.whl$') {
        $version = $Matches[1]
    } else {
        throw 'Expected exactly one pure-Python QuantPilot wheel with a valid version.'
    }
    $bundleName = "QuantPilot-$version-win64"

    $pipArgs = @(
        '-I', '-m', 'pip', '--isolated', '--disable-pip-version-check', '--no-cache-dir',
        'install', '--no-compile', '--only-binary=:all:', '--target', $bundleSitePackages
    )
    if ($resolvedWheelhouse) {
        $pipArgs += @('--no-index', '--find-links', $resolvedWheelhouse)
    }
    $pipArgs += @('--require-hashes', '-r', $uiLock)
    & $buildPython @pipArgs
    if ($LASTEXITCODE -ne 0) {
        throw 'Failed to install locked UI dependencies into portable runtime.'
    }

    & $buildPython -I -m pip --isolated --disable-pip-version-check --no-cache-dir install --no-compile --no-index --no-deps --find-links $distStage --target $bundleSitePackages "quantpilot==$version"
    if ($LASTEXITCODE -ne 0) {
        throw 'Failed to install QuantPilot wheel into portable runtime.'
    }

    $bundleScripts = Join-Path $bundleDir 'scripts'
    $repoScripts = Join-Path $root 'scripts'
    New-Item -ItemType Directory -Path $bundleScripts -Force | Out-Null
    Copy-Item -LiteralPath (Join-Path $root 'Start-QuantPilot.cmd') -Destination (Join-Path $bundleDir 'Start-QuantPilot.cmd')
    Copy-Item -LiteralPath (Join-Path $root 'LICENSE') -Destination (Join-Path $bundleDir 'LICENSE')
    Copy-Item -LiteralPath (Join-Path $root 'README.md') -Destination (Join-Path $bundleDir 'README.md')
    foreach ($scriptName in @('run-ui.ps1', 'set-tushare-token.ps1', 'create-shortcut.ps1')) {
        Copy-Item -LiteralPath (Join-Path $repoScripts $scriptName) -Destination (Join-Path $bundleScripts $scriptName)
    }

    @'
@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\create-shortcut.ps1"
if errorlevel 1 (
    pause
    exit /b 1
)
echo Desktop shortcut created successfully.
timeout /t 3 >nul
'@ | Set-Content -LiteralPath (Join-Path $bundleDir 'Create-Desktop-Shortcut.cmd') -Encoding ASCII

    @"
QuantPilot $version Windows x64 Portable Edition
================================================

1. Double-click Start-QuantPilot.cmd to launch the local research workbench
   in a standalone desktop app window (no Python installation required).
2. Optional: Double-click Create-Desktop-Shortcut.cmd to place a shortcut on
   your Windows Desktop.
3. Optional: To configure your personal Tushare Pro token (encrypted with your
   Windows account via DPAPI), run scripts\set-tushare-token.ps1 in PowerShell.

Privacy & Data Notice:
- No real market data or credentials are bundled in this archive.
- Any personal watchlist or optional local SQLite pool stays inside this
  folder's data\ directory on your own machine.
"@ | Set-Content -LiteralPath (Join-Path $bundleDir 'PORTABLE_README.txt') -Encoding UTF8

    $verifyScript = Join-Path $stageRoot 'verify_portable.py'
    @'
import importlib.metadata
from pathlib import Path
import sys

import quantpilot
import plotly
import streamlit
from quantpilot.backtest.rotation import run_rotation
from quantpilot.screener.synthetic_universe import synthetic_universe
from quantpilot.ui import app
from quantpilot.ui.launcher import streamlit_command

bundle_root = Path(sys.argv[1]).resolve()
site_packages = bundle_root / "runtime" / "Lib" / "site-packages"
for module in (quantpilot, app, streamlit, plotly):
    assert Path(module.__file__).resolve().is_relative_to(site_packages), module.__file__
assert all(Path(entry).resolve().is_relative_to(bundle_root) for entry in sys.path), sys.path
assert importlib.metadata.version("quantpilot") == quantpilot.__version__ == sys.argv[2]
cmd = streamlit_command(8501)
assert Path(cmd[0]).resolve() == Path(sys.executable).resolve(), cmd[0]
universe = synthetic_universe()
rotation = run_rotation(universe)
assert len(rotation.daily) == 200 and rotation.relative.two_sided_turnover > 0
'@ | Set-Content -LiteralPath $verifyScript -Encoding UTF8

    & $bundledPython -I -B $verifyScript $bundleDir $version
    if ($LASTEXITCODE -ne 0) {
        throw 'Portable bundle self-verification failed.'
    }

    & $buildPython -I $bundleHelper publish $bundleDir $bundleName $resolvedOut
    if ($LASTEXITCODE -ne 0) {
        throw 'Failed to create portable zip archive.'
    }
} finally {
    $env:TEMP = $oldTemp
    $env:TMP = $oldTmp
    $env:TMPDIR = $oldTmpDir
    $env:PIP_CONFIG_FILE = $oldPipConfig
    Pop-Location
    if ($stageCreated -and (Test-Path -LiteralPath $stageRoot)) {
        $stageItem = Get-Item -LiteralPath $stageRoot -Force
        $stageParent = Get-Item -LiteralPath $toolsDir -Force
        if ($stageItem.Parent.FullName -ne $toolsDir) {
            throw 'Unexpected portable stage path; refusing cleanup.'
        }
        if (($stageItem.Attributes -bor $stageParent.Attributes) -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Portable stage or its parent became a reparse point; refusing cleanup.'
        }
        Remove-Item -LiteralPath $stageRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
