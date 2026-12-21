<#
.SYNOPSIS
Run the synthetic baseline, automated regression, or reviewed quality scoring.
.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\evaluate.ps1
.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\evaluate.ps1 -Mode Regression -Browser
#>
[CmdletBinding()]
param(
    [ValidateSet('Baseline', 'Regression', 'Quality')]
    [string]$Mode = 'Baseline',
    [string]$PythonPath,
    [string]$Dataset,
    [string]$Report,
    [string]$Gold,
    [string]$Run,
    [string]$ExpectedGoldSha256,
    [switch]$ConfiguredModels,
    [switch]$Browser
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
if (-not $PythonPath) {
    $PythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
}
elseif (Test-Path -LiteralPath $PythonPath) {
    $PythonPath = (Resolve-Path -LiteralPath $PythonPath).Path
}
# Resolve operator-supplied paths against the caller's working directory.
foreach ($name in @('Dataset', 'Report', 'Gold', 'Run')) {
    $value = Get-Variable -Name $name -ValueOnly
    if ($value) {
        Set-Variable -Name $name -Value $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($value)
    }
}
if (-not $Report) {
    $reportName = "$($Mode.ToLowerInvariant()).json"
    $Report = Join-Path $projectRoot "evaluation\reports\$reportName"
}
if (-not $Dataset) {
    $Dataset = Join-Path $projectRoot 'evaluation\m2-synthetic.json'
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
    if (-not (Test-Path -LiteralPath $PythonPath)) {
        throw 'Python environment missing. Run scripts/start.ps1 -Install first.'
    }
    if ($Mode -eq 'Quality' -and -not $Gold) {
        throw 'Quality mode requires -Gold. Supply -Run to score reviewed results.'
    }
    if ($Mode -eq 'Regression') {
        $previousPluginSetting = $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD
        try {
            $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
            Invoke-Checked $PythonPath @('-m', 'pytest', '-q')
        }
        finally {
            $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = $previousPluginSetting
        }
        Invoke-Checked $PythonPath @('-m', 'ruff', 'check', '.')
        Invoke-Checked $PythonPath @('-m', 'ruff', 'format', '--check', '.')
        Invoke-Checked $PythonPath @('-m', 'pyright', '--pythonpath', $PythonPath)
        Invoke-Checked 'npm.cmd' @('run', 'test:unit')
        Invoke-Checked 'npm.cmd' @('run', 'lint')
        Invoke-Checked 'npm.cmd' @('run', 'build')
        if ($Browser) {
            Invoke-Checked 'npm.cmd' @('run', 'test:browser', '--', '--workers', '1')
        }
    }
    else {
        $null = New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Report)
        if ($Mode -eq 'Baseline') {
            $commandArgs = @('-m', 'healthassist.m2_evaluation', '--dataset', $Dataset, '--report', $Report)
            if ($ConfiguredModels) {
                $commandArgs += '--configured-models'
            }
        }
        else {
            $commandArgs = @('-m', 'healthassist.m5_quality', '--gold', $Gold, '--report', $Report)
            if ($Run) {
                $commandArgs += @('--run', $Run)
            }
            else {
                $commandArgs += '--check-gold'
            }
            if ($ExpectedGoldSha256) {
                $commandArgs += @('--expected-gold-sha256', $ExpectedGoldSha256)
            }
        }
        Write-Host "Evaluation report: $Report"
        Invoke-Checked $PythonPath $commandArgs
    }
}
catch {
    Write-Error $_ -ErrorAction Continue
    exit 2
}
finally {
    Pop-Location
}
