# organizer-ultra one-line installer for Windows (PowerShell 5.1+):
#   irm https://raw.githubusercontent.com/Paradox-ultra/organizer-ultra/main/install.ps1 | iex
$ErrorActionPreference = 'Stop'
$repo = 'https://github.com/Paradox-ultra/organizer-ultra.git'
$dir  = Join-Path $HOME '.organizer-ultra\src'

$py = $null
foreach ($c in @('python', 'py', 'python3')) {
    $cmd = Get-Command $c -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notlike '*WindowsApps*') { $py = $cmd.Source; break }
}
if (-not $py) { throw 'organizer-ultra needs Python 3.8+ (https://www.python.org/downloads/).' }
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { throw 'organizer-ultra needs git (https://git-scm.com/).' }

$src = $null
if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot 'install.py'))) {
    $src = $PSScriptRoot
} else {
    if (Test-Path $dir) { Remove-Item -Recurse -Force $dir }
    git clone --depth 1 --quiet $repo $dir
    if ($LASTEXITCODE -ne 0) { throw 'git clone failed' }
    $src = $dir
}
& $py (Join-Path $src 'install.py') @args
exit $LASTEXITCODE
