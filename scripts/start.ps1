<#
.SYNOPSIS
Build and run the isolated synthetic demo.
.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1 -Install
#>
[CmdletBinding()]
param(
    [ValidateRange(1, 65535)]
    [int]$Port = 8000,
    [string]$PythonPath,
    [switch]$Install,
    [switch]$SkipBuild
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
if (-not $PythonPath) {
    $PythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
}
elseif (Test-Path -LiteralPath $PythonPath) {
    $PythonPath = (Resolve-Path -LiteralPath $PythonPath).Path
}

function Invoke-Checked {
    param([string]$Executable, [string[]]$CommandArgs)
    & $Executable @CommandArgs
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}

Push-Location $projectRoot
try {
    if ($Install) {
        if (-not (Test-Path -LiteralPath $PythonPath)) {
            Invoke-Checked 'python' @('-m', 'venv', '.venv')
        }
        Invoke-Checked $PythonPath @('-m', 'pip', 'install', '-e', '.[dev]')
        Invoke-Checked 'npm.cmd' @('ci')
    }
    if (-not (Test-Path -LiteralPath $PythonPath)) {
        throw 'Python environment missing. Run with -Install or supply -PythonPath.'
    }
    if (-not $SkipBuild) {
        Invoke-Checked 'npm.cmd' @('run', 'build')
    }
    Write-Host "Starting synthetic demo at http://127.0.0.1:$Port/"
    Write-Host 'The server will print the temporary role-token file path. Press Ctrl+C to stop.'
    Invoke-Checked $PythonPath @('-m', 'examples.run_demo', '--port', "$Port")
}
catch {
    Write-Error $_ -ErrorAction Continue
    exit 2
}
finally {
    Pop-Location
}
