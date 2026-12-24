<#
.SYNOPSIS
Fast-forward the live StableNew checkout to an approved origin/main commit and relaunch the app (LAUNCH-UPDATE-1).

.DESCRIPTION
Started only by the running StableNew app (src/app/live_update.py), as a detached process, after its own preflight
passed and its queue finished the running job. The app then exits. This script:

1. Waits up to -ExitWaitSeconds for the old app process (-OldPid) to exit. It never stops or kills it; if the old app
   is still running, it reports old_app_did_not_exit and changes nothing.
2. Re-checks the checkout: branch main, upstream origin/main, no staged or modified tracked files, HEAD still -OldSha,
   origin/main still -TargetSha, and -OldSha an ancestor of -TargetSha.
3. Runs "git merge --ff-only <TargetSha>". Only tracked files that differ between the two commits change.
4. Starts scripts\launch_stablenew.ps1 minimized and waits up to -NewBuildHealthSeconds for the new app's started
   marker. If the launch exits first (for example exit 11, an environment the launcher refuses), or the marker is still
   missing at the deadline, it moves local main back with "git reset --keep <OldSha>" (owner decision D7; origin is
   never touched) and relaunches the old code.
5. Writes <StateDir>\result.json for the app to report.

At the deadline it looks at the marker once more and only then ends the copy it started itself: that launcher and the
"python -m src.main" that came from it, and nothing else. If they will not end, or a StableNew still holds the
single-instance lock, nothing more is changed and the result is rollback_failed. The old code, once relaunched, is never
ended: -HealthSeconds only decides whether its start is reported as confirmed.

Whenever the old app has exited, the app is relaunched, so a refusal does not leave the PC without StableNew. Nothing is
installed, fetched, pushed or deleted here. Git is called with argument lists only; both SHAs are validated first.
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$RepoRoot,
    [Parameter(Mandatory = $true)][string]$StateDir,
    [Parameter(Mandatory = $true)][int]$OldPid,
    [Parameter(Mandatory = $true)][string]$OldSha,
    [Parameter(Mandatory = $true)][string]$TargetSha,
    [int]$ExitWaitSeconds = 120,
    [int]$HealthSeconds = 180,
    # A slow start is not a hang: the slowest logged start of this app took 389 s, a typical one under 30 s.
    [int]$NewBuildHealthSeconds = 900,
    # The application's single-instance mutex (src/utils/instance_guard.py).
    [string]$InstanceLockName = "Local\StableNew.SingleInstance.47631"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ResultPath = Join-Path $StateDir "result.json"
$IntentPath = Join-Path $StateDir "intent.json"
$MarkerPath = Join-Path $StateDir "started.json"
$ProgressPath = Join-Path $StateDir "progress.json"
$Launcher = Join-Path $RepoRoot "scripts\launch_stablenew.ps1"
$Shell = (Get-Process -Id $PID).Path
$env:GIT_TERMINAL_PROMPT = "0"
# This updater itself runs outside the caller's job object where possible (src/utils/start_outside_job.py). The launcher
# must start the app as its own child, or Find-StartedApp below could not find a hung build.
$env:STABLENEW_START_DIRECT = "1"
# START-ROUTE-LOG: the app it starts says in its log that this tool started it.
$env:STABLENEW_STARTED_BY = "update"

$UpdateId = ""
try {
    $UpdateId = [string]((Get-Content -LiteralPath $IntentPath -Raw | ConvertFrom-Json).update_id)
} catch {
    $UpdateId = ""
}

$script:Phase = "starting"
$script:OldAppGone = $false
# Held until this process ends, however it ends: the app and the CLI see from it that this attempt's updater is running.
$UpdaterMutex = $null
if ($UpdateId) {
    $UpdaterMutex = New-Object System.Threading.Mutex($false, "Local\StableNew.LiveUpdate.$UpdateId")
}

function Write-Phase {
    # What this updater is doing now. The first one tells whoever started it that it runs.
    param([Parameter(Mandatory = $true)][string]$Name)

    $script:Phase = $Name
    $payload = [ordered]@{
        update_id = $UpdateId
        pid = $PID
        phase = $Name
        at = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    }
    try {
        $temporary = "$ProgressPath.tmp"
        $payload | ConvertTo-Json -Compress | Set-Content -LiteralPath $temporary -Encoding UTF8
        Move-Item -LiteralPath $temporary -Destination $ProgressPath -Force
    } catch {
        # a reader held the file: the previous phase stays, and the update goes on
    }
}

function Write-Result {
    param(
        [Parameter(Mandatory = $true)][string]$Status,
        [string]$Reason = "",
        [string]$NewSha = "",
        [string]$Detail = "",
        [string]$Health = ""
    )

    $payload = [ordered]@{
        update_id = $UpdateId
        status = $Status
        reason = $Reason
        old_sha = $OldSha
        new_sha = $NewSha
        health = $Health
        detail = $Detail
        finished_at = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    }
    $temporary = "$ResultPath.tmp"
    $payload | ConvertTo-Json -Compress | Set-Content -LiteralPath $temporary -Encoding UTF8
    Move-Item -LiteralPath $temporary -Destination $ResultPath -Force
}

function Invoke-Git {
    param([Parameter(Mandatory = $true)][string[]]$Arguments)

    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & git -C $RepoRoot @Arguments 2>&1 | ForEach-Object { "$_" }
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
    return [pscustomobject]@{ ExitCode = $code; Text = (@($output) -join "`n").Trim() }
}

function Test-Started {
    # True once the app launched at $Since has written the started marker for this update.
    param([Parameter(Mandatory = $true)][datetime]$Since)

    try {
        if (-not (Test-Path -LiteralPath $MarkerPath -PathType Leaf)) {
            return $false
        }
        if ((Get-Item -LiteralPath $MarkerPath).LastWriteTimeUtc -lt $Since.AddSeconds(-1)) {
            return $false
        }
        return [string]((Get-Content -LiteralPath $MarkerPath -Raw | ConvertFrom-Json).update_id) -eq $UpdateId
    } catch {
        return $false  # half written: the caller looks again
    }
}

function Find-StartedApp {
    # The "python -m src.main" processes that a process held here started. Found by parent id, then held, then checked
    # against the start times, so an id that Windows has given to another process is never taken for the app.
    param([Parameter(Mandatory = $true)][System.Diagnostics.Process]$Parent)

    [datetime]$parentStarted = $Parent.StartTime  # a time that cannot be read throws here, never compares as zero
    foreach ($row in @(Get-CimInstance Win32_Process -Filter "ParentProcessId=$($Parent.Id)")) {
        if ($row.CommandLine -notmatch '\s-m\s+src\.main(\s|$)') {
            continue
        }
        $child = Get-Process -Id $row.ProcessId -ErrorAction SilentlyContinue
        if ($null -eq $child) {
            continue
        }
        $null = $child.Handle  # while this is held, the id cannot be given to another process
        if ($child.HasExited) {
            continue  # it went with its parent
        }
        [datetime]$childStarted = $child.StartTime
        if ([math]::Abs(($childStarted - $row.CreationDate).TotalMilliseconds) -gt 10) {
            continue
        }
        if ($childStarted -ge $parentStarted) {
            $child
        }
    }
}

function Stop-LaunchedCopy {
    # The only place this script ends a process: the launcher it started and the app that came from it. True once all of
    # them are gone and no StableNew holds the single-instance lock.
    param([Parameter(Mandatory = $true)][System.Diagnostics.Process]$Launched)

    try {
        $held = @($Launched)
        while ($held.Count -gt 0) {
            $process = $held[0]
            try { $process.Kill() } catch { }  # already ending: the wait below decides
            if (-not $process.WaitForExit(60000)) {
                return $false
            }
            # Listed only once the parent is gone, so the parent can start nothing that is missed here.
            $held = @($held | Select-Object -Skip 1) + @(Find-StartedApp -Parent $process)
        }
        for ($look = 0; $look -lt 20; $look++) {
            $lock = $null
            if (-not [System.Threading.Mutex]::TryOpenExisting($InstanceLockName, [ref]$lock)) {
                return $true
            }
            $lock.Dispose()
            Start-Sleep -Milliseconds 500
        }
        return $false
    } catch {
        return $false
    }
}

function Start-App {
    # Launches the canonical launcher minimized; returns "confirmed", "exited:<code>" or "unconfirmed". With
    # -EndIfSilent (only the new build) a copy still silent after -Seconds is ended instead: "hung" once it is gone,
    # "stuck" when it would not end.
    param([int]$Seconds = $HealthSeconds, [switch]$EndIfSilent)

    $launchedAt = (Get-Date).ToUniversalTime()
    $process = Start-Process -FilePath $Shell -WindowStyle Minimized -PassThru -WorkingDirectory $RepoRoot `
        -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$Launcher`"")
    $null = $process.Handle  # keeps the exit code readable after the process ends
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-Started -Since $launchedAt) {
            return "confirmed"
        }
        if ($process.HasExited) {
            # A clean exit may still have written the marker just before it ended.
            Start-Sleep -Milliseconds 200
            if (Test-Started -Since $launchedAt) {
                return "confirmed"
            }
            return "exited:$($process.ExitCode)"
        }
        Start-Sleep -Milliseconds 500
    }
    # Without this update's id no marker could ever match, so silence would say nothing about the app.
    if (-not $EndIfSilent -or -not $UpdateId) {
        return "unconfirmed"
    }
    # Looked at once more right before anything is ended: a build that has reported by now keeps running.
    if (Test-Started -Since $launchedAt) {
        return "confirmed"
    }
    if (Stop-LaunchedCopy -Launched $process) {
        return "hung"
    }
    return "stuck"
}

function Stop-Refused {
    param([Parameter(Mandatory = $true)][string]$Reason, [string]$Detail = "")

    # The old app has exited: relaunch the unchanged checkout before reporting.
    $health = Start-App
    Write-Result -Status "refused" -Reason $Reason -NewSha $OldSha -Detail $Detail -Health $health
    exit 0
}

# Any error the script does not handle itself still ends in a result.
trap {
    $message = "$_"
    $headNow = ""
    try { $headNow = (Invoke-Git -Arguments @("rev-parse", "HEAD")).Text } catch { }  # no SHA is passed in
    if ($script:OldAppGone) {
        # Best effort: the launcher starts nothing when StableNew is already running.
        try {
            Start-Process -FilePath $Shell -WindowStyle Minimized -WorkingDirectory $RepoRoot `
                -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$Launcher`"")
        } catch { }
    }
    Write-Result -Status "refused" -Reason "updater_failed" -NewSha $headNow `
        -Detail "error while $($script:Phase): $message"
    exit 1
}

# 1. Wait for the old app to exit (never stop it). -OldPid 0: there is none to wait for (the CLI, app closed).
Write-Phase "waiting_for_exit"
$deadline = (Get-Date).AddSeconds($ExitWaitSeconds)
while ($OldPid -gt 0 -and (Get-Date) -lt $deadline) {
    if (-not (Get-Process -Id $OldPid -ErrorAction SilentlyContinue)) {
        break
    }
    Start-Sleep -Milliseconds 500
}
if ($OldPid -gt 0 -and (Get-Process -Id $OldPid -ErrorAction SilentlyContinue)) {
    Write-Result -Status "refused" -Reason "old_app_did_not_exit" -NewSha $OldSha `
        -Detail "process $OldPid was still running after $ExitWaitSeconds s; nothing was changed"
    exit 0
}

# 2. Re-check everything the preflight checked that can change between then and now.
$script:OldAppGone = $true
Write-Phase "checking"
$shaPattern = "^[0-9a-f]{40}$"
if (($OldSha -cnotmatch $shaPattern) -or ($TargetSha -cnotmatch $shaPattern)) {
    Stop-Refused -Reason "invalid_request" -Detail "both SHAs must be 40 lowercase hexadecimal characters"
}

$branch = Invoke-Git @("rev-parse", "--abbrev-ref", "HEAD")
if ($branch.ExitCode -ne 0 -or $branch.Text -ne "main") {
    Stop-Refused -Reason "checkout_changed" -Detail "branch is '$($branch.Text)', not main"
}
$upstream = Invoke-Git @("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
if ($upstream.ExitCode -ne 0 -or $upstream.Text -ne "origin/main") {
    Stop-Refused -Reason "checkout_changed" -Detail "upstream is '$($upstream.Text)', not origin/main"
}
$status = Invoke-Git @("status", "--porcelain", "--untracked-files=no")
if ($status.ExitCode -ne 0 -or $status.Text) {
    Stop-Refused -Reason "checkout_changed" -Detail "tracked files changed since the preflight"
}
$head = Invoke-Git @("rev-parse", "HEAD")
if ($head.ExitCode -ne 0 -or $head.Text -ne $OldSha) {
    Stop-Refused -Reason "checkout_changed" -Detail "HEAD is $($head.Text), not $OldSha"
}
$remote = Invoke-Git @("rev-parse", "refs/remotes/origin/main")
if ($remote.ExitCode -ne 0 -or $remote.Text -ne $TargetSha) {
    Stop-Refused -Reason "target_moved" -Detail "origin/main is $($remote.Text), not $TargetSha"
}
$ancestor = Invoke-Git @("merge-base", "--is-ancestor", $OldSha, $TargetSha)
if ($ancestor.ExitCode -ne 0) {
    Stop-Refused -Reason "not_fast_forward" -Detail "$OldSha is not an ancestor of $TargetSha"
}

# 3. Fast-forward only.
Write-Phase "fast_forwarding"
$merge = Invoke-Git @("merge", "--ff-only", $TargetSha)
if ($merge.ExitCode -ne 0) {
    Stop-Refused -Reason "merge_failed" -Detail $merge.Text
}

# 4. Start the new build; roll back locally if it does not come up or does not report in.
Write-Phase "starting_new_build"
$health = Start-App -Seconds $NewBuildHealthSeconds -EndIfSilent
$silent = "did not report healthy within $NewBuildHealthSeconds s"
if ($health -eq "stuck") {
    # Something may still be running from this checkout: move nothing and start nothing.
    Write-Result -Status "refused" -Reason "rollback_failed" -NewSha $TargetSha `
        -Detail "new build $TargetSha $silent; it would not end or StableNew is still running; nothing more was changed"
    exit 0
}
if ($health -eq "hung" -or $health -like "exited:*") {
    $failure = if ($health -eq "hung") { "$silent and was ended" } else { $health }
    Write-Phase "rolling_back"
    $reset = Invoke-Git @("reset", "--keep", $OldSha)
    if ($reset.ExitCode -ne 0) {
        Write-Result -Status "refused" -Reason "rollback_failed" -NewSha $TargetSha `
            -Detail "new build $failure; git reset --keep failed: $($reset.Text)"
        exit 0
    }
    $relaunch = Start-App
    Write-Result -Status "refused" -Reason "rolled_back" -NewSha $OldSha -Health $relaunch `
        -Detail "new build $TargetSha $failure; local main moved back to $OldSha"
    exit 0
}

Write-Result -Status "applied" -NewSha $TargetSha -Health $health
exit 0
