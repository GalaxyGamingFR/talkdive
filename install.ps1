# One-command installer for Talkdive on Windows (works in PowerShell 5.1 and PowerShell 7):
#   irm https://raw.githubusercontent.com/GalaxyGamingFR/talkdive/main/install.ps1 | iex
# Or inside a cloned repo:
#   .\install.ps1
param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'

$RepoUrl = 'https://github.com/GalaxyGamingFR/talkdive.git'
$Root = if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot 'HeyClaude.py'))) {
    $PSScriptRoot
} elseif (Test-Path '.\HeyClaude.py') {
    (Get-Location).Path
} else {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        Write-Host 'Git is required. Install it with: winget install Git.Git' -ForegroundColor Red
        return
    }
    $dest = Join-Path (Get-Location).Path 'talkdive'
    if (-not (Test-Path $dest)) {
        Write-Host "Cloning Talkdive into $dest ..." -ForegroundColor Cyan
        git clone $RepoUrl $dest
    }
    $dest
}

Set-Location $Root

# Find Python 3.12+ (compatible with Windows PowerShell 5.1 quoting rules)
$PyExe = $null
$PyArgs = @()
$candidates = @(
    @{ Exe = 'py'; Args = @('-3.12') },
    @{ Exe = 'py'; Args = @('-3') },
    @{ Exe = 'python'; Args = @() },
    @{ Exe = 'python3'; Args = @() }
)
foreach ($cand in $candidates) {
    if (-not (Get-Command $cand.Exe -ErrorAction SilentlyContinue)) { continue }
    try {
        $checkArgs = @() + $cand.Args + @('-c', 'import sys; print(sys.version_info[0], sys.version_info[1])')
        $ver = & $cand.Exe @checkArgs 2>$null
        if ($ver -match '^(\d+)\s+(\d+)$' -and ([int]$Matches[1] -gt 3 -or ([int]$Matches[1] -eq 3 -and [int]$Matches[2] -ge 12))) {
            $PyExe = $cand.Exe
            $PyArgs = $cand.Args
            $label = ($PyExe + ' ' + ($PyArgs -join ' ')).Trim()
            Write-Host "Using Python $($Matches[1]).$($Matches[2]) ($label)" -ForegroundColor Green
            break
        }
    } catch {}
}

if (-not $PyExe) {
    Write-Host 'Python 3.12+ is required. Install it with: winget install Python.Python.3.12' -ForegroundColor Red
    return
}

if ($CheckOnly) {
    Write-Host "PowerShell $($PSVersionTable.PSVersion) check ok" -ForegroundColor Green
    return
}

if (-not (Test-Path 'venv\Scripts\python.exe')) {
    Write-Host 'Creating virtual environment...' -ForegroundColor Cyan
    $venvArgs = @() + $PyArgs + @('-m', 'venv', 'venv')
    & $PyExe @venvArgs
}

Write-Host 'Installing Python dependencies...' -ForegroundColor Cyan
.\venv\Scripts\python.exe -m pip install --upgrade pip -q
.\venv\Scripts\pip.exe install -r requirements.txt

.\venv\Scripts\python.exe install.py @args
