<#
.SYNOPSIS
Run the CONT-3 screen (docs/work_packages/CONT-3_svi_identity_reference_screen.md) while StableNew is closed.

.DESCRIPTION
One command for the owner's approved run. It checks that the StableNew app is not running (the app shares the GPU and the
settings), then runs `python -m tools.qualification.cont3_svi_ref --run --plan-digest <digest>`, which refuses any digest
other than the plan's own, runs the stages on the headless eval runner, and writes its record under -WorkDir.

It never closes, kills or restarts anything. Close StableNew yourself first (a normal close with an empty queue; a close
while a job runs re-queues it). -RestartAppFrom <checkout> starts that checkout's scripts\launch_stablenew.ps1 again
afterwards, minimized, and nothing else.

Exit code: the harness's (0 ok, 1 refused, 2 device loss, 3 refused at preflight or the app is open, 4 a suite is not
queueable, 5 a stage was stopped by a runner rule).
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$PlanDigest,
    [string]$RepoRoot = "",
    [string]$Python = "",
    [string]$WorkDir = (Join-Path $env:USERPROFILE "qual\cont3\run"),
    [switch]$WithoutC,
    [string]$RestartAppFrom = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if (-not $RepoRoot) {
    $here = Split-Path -Parent $MyInvocation.MyCommand.Path
    $RepoRoot = (Resolve-Path (Join-Path $here "..\..\..")).Path
}
if (-not $Python) {
    $Python = Join-Path $RepoRoot ".venv\Scripts\python.exe"
}
if (-not (Test-Path -LiteralPath $Python)) {
    Write-Host "No interpreter at $Python; pass -Python <the StableNew venv's python.exe>." -ForegroundColor Red
    exit 1
}

# The single-instance port the app holds while it runs (src/utils/single_instance.py).
$open = $false
try {
    $client = New-Object System.Net.Sockets.TcpClient
    $client.Connect("127.0.0.1", 47631)
    $client.Close()
    $open = $true
} catch {
    $open = $false
}
if ($open) {
    Write-Host "StableNew is running. Close it (normal close, empty queue), then run this again." -ForegroundColor Red
    exit 3
}

$arguments = @(
    "-m", "tools.qualification.cont3_svi_ref", "--run",
    "--plan-digest", $PlanDigest, "--workdir", $WorkDir
)
if ($WithoutC) {
    $arguments += "--without-c"
}

$code = 1
Push-Location -LiteralPath $RepoRoot
try {
    & $Python @arguments
    $code = $LASTEXITCODE
} finally {
    Pop-Location
}

if ($RestartAppFrom) {
    $launcher = Join-Path $RestartAppFrom "scripts\launch_stablenew.ps1"
    if (Test-Path -LiteralPath $launcher) {
        Start-Process -FilePath (Get-Process -Id $PID).Path -WindowStyle Minimized -ArgumentList @(
            "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $launcher
        )
    } else {
        Write-Host "No launcher at $launcher; StableNew was not restarted." -ForegroundColor Yellow
    }
}
exit $code
