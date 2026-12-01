[CmdletBinding()]
param(
    [string] $DestinationDirectory = '',
    [string] $ShortcutName = 'QuantPilot.lnk',
    [string] $TargetRoot = ''
)

$ErrorActionPreference = 'Stop'
if (-not $DestinationDirectory.Trim()) {
    $DestinationDirectory = [Environment]::GetFolderPath('Desktop')
}
if (-not $DestinationDirectory.Trim()) {
    throw 'DestinationDirectory must not be empty.'
}
if (-not $TargetRoot.Trim()) {
    $TargetRoot = Split-Path -Parent $PSScriptRoot
}
if (-not $ShortcutName.Trim() -or $ShortcutName -in @('.', '..') -or
    $ShortcutName.IndexOfAny([IO.Path]::GetInvalidFileNameChars()) -ge 0 -or
    $ShortcutName -match '^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\.|$)') {
    throw 'ShortcutName must be one valid Windows file name.'
}
if (-not $ShortcutName.EndsWith('.lnk', [StringComparison]::OrdinalIgnoreCase)) {
    $ShortcutName = "$ShortcutName.lnk"
}
$resolvedRoot = (Resolve-Path -LiteralPath $TargetRoot).ProviderPath
$runScript = Join-Path $resolvedRoot 'scripts\run-ui.ps1'
if (-not (Test-Path -LiteralPath $runScript -PathType Leaf)) {
    throw "Missing scripts\run-ui.ps1 under TargetRoot: $resolvedRoot"
}

$resolvedDest = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($DestinationDirectory)
[IO.Directory]::CreateDirectory($resolvedDest) | Out-Null
$shortcutPath = Join-Path $resolvedDest $ShortcutName

if ([IO.File]::Exists($shortcutPath) -and
    ([IO.File]::GetAttributes($shortcutPath) -band [IO.FileAttributes]::ReparsePoint)) {
    throw 'Refusing to overwrite a linked shortcut.'
}
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$shortcut.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$runScript`" -AutoPort -OpenApp"
$shortcut.WorkingDirectory = $resolvedRoot
$shortcut.WindowStyle = 7  # WshMinimizedNoFocus: keep server console minimized on taskbar.
$shortcut.Description = 'QuantPilot Local A-Share Research Workbench'

$edge = @(
    if ($env:ProgramFiles) { Join-Path $env:ProgramFiles 'Microsoft\Edge\Application\msedge.exe' }
    if (${env:ProgramFiles(x86)}) { Join-Path ${env:ProgramFiles(x86)} 'Microsoft\Edge\Application\msedge.exe' }
) | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) } | Select-Object -First 1
if ($edge) {
    $shortcut.IconLocation = "$edge,0"
}
$shortcut.Save()
Write-Output $shortcutPath
