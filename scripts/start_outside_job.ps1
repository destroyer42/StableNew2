<#
.SYNOPSIS
Start a program that does not belong to the caller's Windows job object (APP-SURVIVES-CLAUDE-RESTART).

.DESCRIPTION
A desktop app may keep everything that was started from it in a job object. Windows ends every member when that job is
ended, for example when the app closes or is updated, without a clean shutdown. Children join the job by themselves,
and the job may forbid leaving it.

Start-OutsideJob asks Windows (WMI, Win32_Process.Create) to start the program instead: same user, same session, no
admin right, nothing installed or stored. The program gets this process's environment. It is created suspended, checked
to be in no job, and only then resumed; anything else ends it before it ran and throws, so the caller can say so.

Dot-source it for the functions (scripts/launch_stablenew.ps1), or run it with -CommandBase64 (UTF-8, base64) to start
one command line: it then prints the process id and exits 0, or prints the reason and exits 1
(src/utils/start_outside_job.py).
#>

param(
    [string]$CommandBase64 = "",
    [string]$CommandDirectory = "",
    [int]$CommandWindow = 0
)

function Import-JobApi {
    if (-not ("StableNew.JobApi" -as [type])) {
        Add-Type -Namespace StableNew -Name JobApi -MemberDefinition @'
[DllImport("kernel32.dll", SetLastError = true)]
public static extern bool IsProcessInJob(IntPtr process, IntPtr job, out bool result);
[DllImport("ntdll.dll")]
public static extern int NtResumeProcess(IntPtr process);
'@
    }
}

function Test-InJob {
    # True when the process belongs to any job object.
    param([Parameter(Mandatory = $true)][System.Diagnostics.Process]$Process)

    Import-JobApi
    $inside = $false
    if (-not [StableNew.JobApi]::IsProcessInJob($Process.Handle, [IntPtr]::Zero, [ref]$inside)) {
        throw "Windows did not say whether process $($Process.Id) is in a job object"
    }
    return $inside
}

function Test-StartedFromExplorer {
    # True for a double-click, a shortcut or a shell the user opened: only shells between this process and Explorer.
    $row = Get-CimInstance Win32_Process -Filter "ProcessId=$PID"
    for ($step = 0; $step -lt 8 -and $null -ne $row; $step++) {
        $parent = Get-CimInstance Win32_Process -Filter "ProcessId=$($row.ParentProcessId)"
        if ($null -eq $parent -or $parent.CreationDate -gt $row.CreationDate) {
            return $false  # the parent has ended; its id may belong to another process by now
        }
        if ($parent.Name -eq "explorer.exe") {
            return $true
        }
        if (@("cmd.exe", "powershell.exe", "pwsh.exe") -notcontains $parent.Name) {
            return $false
        }
        $row = $parent
    }
    return $false
}

function ConvertTo-NativeArgument {
    # One argument quoted by the rules of the C runtime (CommandLineToArgvW).
    param([Parameter(Mandatory = $true)][AllowEmptyString()][string]$Value)

    if ($Value -ne "" -and $Value -notmatch '[\s"]') {
        return $Value
    }
    return '"' + (($Value -replace '(\\*)"', '$1$1\"') -replace '(\\+)$', '$1$1') + '"'
}

function Start-OutsideJob {
    # Returns the running process, held by its handle so its exit code stays readable. Throws when it could not leave.
    param(
        [Parameter(Mandatory = $true)][string]$CommandLine,
        [Parameter(Mandatory = $true)][string]$Directory,
        [int]$Window = 7  # SW_SHOWMINNOACTIVE; 0 is hidden
    )

    Import-JobApi
    $environment = @(Get-ChildItem Env: | ForEach-Object { "$($_.Name)=$($_.Value)" })
    $startup = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{
        CreateFlags          = [uint32](0x4 -bor 0x10 -bor 0x400)  # suspended, new console, Unicode environment
        ShowWindow           = [uint16]$Window
        EnvironmentVariables = [string[]]$environment
    }
    $created = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -ErrorAction Stop -Arguments @{
        CommandLine               = $CommandLine
        CurrentDirectory          = $Directory
        ProcessStartupInformation = $startup
    }
    if ($created.ReturnValue -ne 0) {
        throw "Windows refused the start (Win32_Process.Create returned $($created.ReturnValue))"
    }
    $process = Get-Process -Id $created.ProcessId -ErrorAction Stop  # suspended, so it cannot have ended
    $resumed = $false
    try {
        $null = $process.Handle
        if (Test-InJob -Process $process) {
            throw "the process Windows started is in a job object too"
        }
        if ([StableNew.JobApi]::NtResumeProcess($process.Handle) -ne 0) {
            throw "the started process could not be resumed"
        }
        $resumed = $true
    } finally {
        if (-not $resumed) {
            $process.Kill()  # it never ran an instruction
        }
    }
    return $process
}

if ($CommandBase64) {
    $ErrorActionPreference = "Stop"
    try {
        $line = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($CommandBase64))
        $started = Start-OutsideJob -CommandLine $line -Directory $CommandDirectory -Window $CommandWindow
        Write-Output "pid=$($started.Id)"
        exit 0
    } catch {
        Write-Output "$($_.Exception.Message)"
        exit 1
    }
}
