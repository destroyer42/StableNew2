<#
.SYNOPSIS
Run the CHAR-LIB CL-S1 identity screen (docs/work_packages/CHAR-LIB_character_library_design.md section 3.7) while StableNew is closed.

.DESCRIPTION
One command for the owner's approved run. It checks that the StableNew app is not running (the app shares the GPU and the
settings), then runs `python -m tools.qualification.char_lib_cls1 --run --plan-digest <digest>`. The harness itself refuses any
digest other than the plan's own, refuses while anything listens on the managed Forge's endpoint (an unowned Forge or the app's),
compiles every job offline first, and then runs the five arms one after the other, each on its own managed-Forge start, writing
its record under -WorkDir.

It never closes, kills or restarts anything. Close StableNew yourself first (a normal close with an empty queue; a close while a
job runs re-queues it). -RestartAppFrom <checkout> starts that checkout's scripts\launch_stablenew.ps1 again afterwards,
minimized, and nothing else.

Exit code: the harness's (0 ok, 1 refused, 2 stopped by device loss or a runtime that did not start, 3 refused at the guards or
the app is open, 4 a job does not compile to the plan, 5 finished with pictures not completed).
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$PlanDigest,
    [string]$IntentDigest = "",
    [string]$Arms = "",
    [string]$RepoRoot = "",
    [string]$Python = "",
    [string]$WorkDir = (Join-Path $env:USERPROFILE "qual\char_lib_cls1\run"),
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
    "-m", "tools.qualification.char_lib_cls1", "--run",
    "--plan-digest", $PlanDigest, "--workdir", $WorkDir
)
if ($IntentDigest) {
    $arguments += @("--intent-digest", $IntentDigest)
}
if ($Arms) {
    $arguments += @("--arms", $Arms)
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
