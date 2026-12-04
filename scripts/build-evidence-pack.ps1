param(
    [Parameter(Mandatory = $true, Position = 0)]
    [ValidateNotNullOrEmpty()]
    [string]$RunDir,

    [Parameter(Mandatory = $false)]
    [string]$Output,

    [Parameter(Mandatory = $false)]
    [int[]]$TargetPid
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$scriptRoot = Split-Path -Parent $PSScriptRoot
$src = Join-Path $scriptRoot 'src'
$runPath = (Resolve-Path -LiteralPath $RunDir -ErrorAction Stop).Path

if (-not $Output) {
    $Output = Join-Path $runPath 'evidence-pack'
}

$arguments = @('-m', 'qnx_trace_copilot.cli', 'evidence-pack', $runPath, '--output', $Output)
foreach ($targetPid in ($TargetPid | Where-Object { $_ -gt 0 })) {
    $arguments += @('--pid', [string]$targetPid)
}

$env:PYTHONPATH = $src
& python @arguments
if ($LASTEXITCODE -ne 0) {
    throw "qtc evidence-pack failed with exit code $LASTEXITCODE"
}

Write-Output "Evidence pack written to $Output"

