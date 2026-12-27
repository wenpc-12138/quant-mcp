# Quant MCP portable installer bootstrap (Windows PowerShell 5.1+ / PowerShell 7+).
# Finds a working Python 3.9+ interpreter and forwards all arguments to install.py next to this script.
# You can force an interpreter with the QUANT_PYTHON environment variable.
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Rest
)

$ErrorActionPreference = 'Stop'

function Test-Python {
    param([string]$Exe, [string[]]$Pre = @())
    if (-not (Get-Command $Exe -ErrorAction SilentlyContinue)) { return $false }
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = & $Exe @Pre -c "import sys; print('PYOK', sys.version_info[0], sys.version_info[1], sys.executable)" 2>$null
        if ($LASTEXITCODE -ne 0) { return $false }
        return [bool](($out | Out-String) -match 'PYOK 3 (9|\d\d) ')
    } catch {
        return $false
    } finally {
        $ErrorActionPreference = $prev
    }
}

$install = Join-Path $PSScriptRoot 'install.py'
if (-not (Test-Path $install)) {
    Write-Host '[ERROR] install.py not found next to install.ps1' -ForegroundColor Red
    exit 1
}

$candidates = @()
if ($env:QUANT_PYTHON) { $candidates += ,@($env:QUANT_PYTHON, @()) }
$candidates += ,@('py', @('-3'))
$candidates += ,@('python', @())
$candidates += ,@('python3', @())

$verRoot = Join-Path $env:USERPROFILE '.workbuddy\binaries\python\versions'
if (Test-Path $verRoot) {
    $found = Get-ChildItem -Path $verRoot -Filter 'python.exe' -Recurse -ErrorAction SilentlyContinue |
        Where-Object { $_.DirectoryName -match '\\versions\\[^\\]+$' } |
        Sort-Object FullName -Descending
    foreach ($f in $found) { $candidates += ,@($f.FullName, @()) }
}

foreach ($c in $candidates) {
    $exe = [string]$c[0]
    $pre = [string[]]$c[1]
    if (Test-Python $exe $pre) {
        & $exe @pre $install @Rest
        exit $LASTEXITCODE
    }
}

Write-Host '[ERROR] No working Python 3.9+ found. Install Python, or set QUANT_PYTHON, or run: python install.py --python <path>' -ForegroundColor Red
exit 1
