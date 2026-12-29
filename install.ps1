# One-command installer for Talkdive on Windows:
#   irm https://raw.githubusercontent.com/GalaxyGamingFR/talkdive/main/install.ps1 | iex
# Or inside a cloned repo:
#   .\install.ps1
$ErrorActionPreference = 'Stop'

$RepoUrl = 'https://github.com/GalaxyGamingFR/talkdive.git'
$Root = if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot 'HeyClaude.py'))) {
    $PSScriptRoot
} elseif (Test-Path '.\HeyClaude.py') {
    (Get-Location).Path
} else {
    $dest = Join-Path (Get-Location).Path 'talkdive'
    if (-not (Test-Path $dest)) {
        Write-Host "Cloning Talkdive into $dest ..." -ForegroundColor Cyan
        git clone $RepoUrl $dest
    }
    $dest
}

Set-Location $Root

# Find Python 3.12+
$Py = $null
foreach ($cand in @('py -3.12', 'py -3', 'python')) {
    try {
        $parts = $cand.Split(' ')
        $ver = & $parts[0] @($parts[1..($parts.Length-1)] + @('-c', 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')) 2>$null
        if ($ver -and [version]$ver -ge [version]'3.12') {
            $Py = $parts
            Write-Host "Using Python $ver ($cand)" -ForegroundColor Green
            break
        }
    } catch {}
}

if (-not $Py) {
    Write-Host "Python 3.12+ is required. Install it with: winget install Python.Python.3.12" -ForegroundColor Red
    exit 1
}

if (-not (Test-Path 'venv\Scripts\python.exe')) {
    Write-Host "Creating virtual environment..." -ForegroundColor Cyan
    & $Py[0] @($Py[1..($Py.Length-1)] + @('-m', 'venv', 'venv'))
}

Write-Host "Installing Python dependencies..." -ForegroundColor Cyan
.\venv\Scripts\python.exe -m pip install --upgrade pip -q
.\venv\Scripts\pip.exe install -r requirements.txt

.\venv\Scripts\python.exe install.py @args
