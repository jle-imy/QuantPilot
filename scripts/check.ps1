[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
$scratch = Join-Path $root '.tools\tmp'

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Create the project Python 3.11 virtual environment at .venv before running checks.'
}

function Invoke-ProjectPython {
    & $python @args
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}

Push-Location -LiteralPath $root
$oldTemp = $env:TEMP
$oldTmp = $env:TMP
$oldTmpDir = $env:TMPDIR
$oldPytestAddopts = $env:PYTEST_ADDOPTS
try {
    # Keep temporary test files in the workspace, including in restricted shells.
    New-Item -ItemType Directory -Path $scratch -Force | Out-Null
    $env:TEMP = $scratch
    $env:TMP = $scratch
    $env:TMPDIR = $scratch
    Invoke-ProjectPython -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 11) else 1)'
    Invoke-ProjectPython -m ruff check .
    Invoke-ProjectPython -m ruff format --check .
    Invoke-ProjectPython -m mypy
    # Run the full suite even if the caller has set a pytest selection or collection option.
    $env:PYTEST_ADDOPTS = $null
    Invoke-ProjectPython -m pytest
    Invoke-ProjectPython -m pip check
} finally {
    $env:TEMP = $oldTemp
    $env:TMP = $oldTmp
    $env:TMPDIR = $oldTmpDir
    $env:PYTEST_ADDOPTS = $oldPytestAddopts
    Pop-Location
}
