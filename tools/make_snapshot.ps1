# ===============================================
#  StableNew - Clean Snapshot ZIP Builder
# -----------------------------------------------
#  Creates a pruned ZIP of the repo for ChatGPT:
#    - Excludes large/noisy folders (output, archive, models, venv, etc.)
#    - Adds version + timestamp to filename
#
#  Example output:
#    StableNew_v1.0.1_20251115_214500.zip
#
#  Usage (from PowerShell):
#    pwsh -File tools\make_snapshot.ps1
#
#  Version of this script: 1.1
# ===============================================

# ------------- USER CONFIG ---------------------

# Path to your StableNew repo
$RepoPath = "C:\\Users\\rober\\projects\\StableNew"

# Where to save the ZIPs (folder only)
$ZipOutputFolder = "C:\\Users\\rober\\Desktop"

# Base project name (used in ZIP filename)
$ProjectName = "StableNew"

# MAJOR.MINOR version file (edited by hand)
$VersionFilePath = Join-Path $RepoPath ".stableNew_version.txt"

# ------------- END USER CONFIG -----------------

Write-Host "=== StableNew Clean ZIP Builder ===" -ForegroundColor Cyan
Write-Host "Repo:   $RepoPath"
Write-Host "Output: $ZipOutputFolder"
Write-Host ""

# Try PATH first
$sevenZip = Get-Command "7z" -ErrorAction SilentlyContinue

# Fallback to default installation path
if (-not $sevenZip) {
    $default7z = "C:\Program Files\7-Zip\7z.exe"
    if (Test-Path $default7z) {
        $sevenZip = $default7z
    }
}

if (-not $sevenZip) {
    Write-Host "ERROR: 7-Zip is not installed or not in PATH." -ForegroundColor Red
    Write-Host "Expected at: C:\Program Files\7-Zip\7z.exe"
    exit 1
}

# ---------- Ensure Repo Exists ----------
if (-not (Test-Path $RepoPath)) {
    Write-Host "ERROR: Repo path does not exist: $RepoPath" -ForegroundColor Red
    exit 1
}

# ---------- Resolve Version (same rule as src/utils/app_version.py) ----------
# The version file holds MAJOR.MINOR and is never written here; the patch is the commit count since it last changed.
$baseVersion = (Get-Content $VersionFilePath -Raw -ErrorAction Stop).Trim()
$changed = git -C $RepoPath log -1 --format=%H -- .stableNew_version.txt
$patch = if ($changed) { git -C $RepoPath rev-list --count "$changed..HEAD" }
$currentVersion = if ($patch) { "$baseVersion.$patch" } else { "$baseVersion.0+unknown" }

# The zip has no .git, so stamp the version for the app to read.
$StampFilePath = Join-Path $RepoPath ".stableNew_build_version.txt"
[System.IO.File]::WriteAllText($StampFilePath, "$currentVersion`r`n", (New-Object System.Text.UTF8Encoding($false)))

Write-Host "Using version: v$currentVersion" -ForegroundColor Green

# ---------- Build Timestamped Filename ----------
$timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$zipFileName = "{0}_v{1}_{2}.zip" -f $ProjectName, $currentVersion, $timestamp
$ZipOutputPath = Join-Path $ZipOutputFolder $zipFileName

Write-Host "Final ZIP name: $zipFileName"
Write-Host ""

# ---------- Run 7-Zip with Exclusions ----------
Write-Host "Running 7-Zip with exclusions..." -ForegroundColor Yellow

& $sevenZip a `
    $ZipOutputPath `
    "$RepoPath\*" `
    "-tzip" `
    "-xr!output\*" `
    "-xr!archive\*" `
    "-xr!venv\*" `
    "-xr!__pycache__\*" `
    "-xr!.pytest_cache\*" `
    "-xr!models\*" `
    "-xr!.git\*" `
    "-xr!dist\*" `
    "-xr!build\*" `
    "-xr!*.log"
$zipExitCode = $LASTEXITCODE
Remove-Item $StampFilePath -ErrorAction SilentlyContinue

if ($zipExitCode -eq 0) {
    Write-Host ""
    Write-Host "✅ ZIP successfully created!" -ForegroundColor Green
    Write-Host "Location: $ZipOutputPath"
} else {
    Write-Host ""
    Write-Host "❌ ZIP creation failed (7-Zip returned exit code $zipExitCode)" -ForegroundColor Red
}
