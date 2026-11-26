# install_deps.ps1 — one-shot VS BuildTools + CUDA Toolkit installer.
# MUST be run from an Administrator PowerShell. Run as:
#     powershell -ExecutionPolicy Bypass -File scripts\install_deps.ps1
#
# It installs, in order, with progress visible:
#   1. Microsoft Visual Studio 2022 Build Tools (C++ workload + Win SDK)
#   2. NVIDIA CUDA Toolkit 12.4
#
# Each step polls for the install to finish and reports the result.
# Estimated total time: 15-40 min depending on network.

$ErrorActionPreference = "Stop"

function Step($title, $scriptBlock) {
    Write-Host ""
    Write-Host "============================================================" -ForegroundColor Cyan
    Write-Host "  $title" -ForegroundColor Cyan
    Write-Host "============================================================" -ForegroundColor Cyan
    & $scriptBlock
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[FAIL] $title exited with code $LASTEXITCODE" -ForegroundColor Red
        throw "step failed"
    }
    Write-Host "[OK]   $title" -ForegroundColor Green
}

# --- sanity check ---
if (-not (New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
        ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "ERROR: this script must run in an Administrator PowerShell." -ForegroundColor Red
    Write-Host "Open one with:  Start-Process powershell -Verb RunAs" -ForegroundColor Yellow
    exit 1
}

# --- step 1: VS BuildTools ---
Step "VS BuildTools 2022 (C++ workload + Windows SDK)" {
    # Use the public, signed VS bootstrapper URL so we don't depend on winget.
    $installer = "$env:TEMP\vs_BuildTools.exe"
    if (-not (Test-Path $installer)) {
        Write-Host "Downloading vs_BuildTools.exe (~3 MB bootstrapper)..."
        Invoke-WebRequest -UseBasicParsing -Uri "https://aka.ms/vs/17/release/vs_BuildTools.exe" -OutFile $installer
    }
    Write-Host "Launching VS BuildTools install (~5 GB). This will take 10-30 min."
    $proc = Start-Process -FilePath $installer -ArgumentList @(
        "--quiet","--wait","--norestart","--nocache",
        "--add","Microsoft.VisualStudio.Workload.VCTools",
        "--includeRecommended"
    ) -PassThru -NoNewWindow
    # VS installer writes progress to %TEMP%\dd_*.log but does not stream to stdout.
    # Poll until the process exits.
    $proc.WaitForExit()
    Write-Host "VS BuildTools installer exited with code $($proc.ExitCode)"
    if ($proc.ExitCode -ne 0 -and $proc.ExitCode -ne 3010) {  # 3010 = reboot required, ignore
        throw "vs_buildtools exit=$($proc.ExitCode)"
    }
}

# --- step 2: CUDA Toolkit 12.4 ---
Step "NVIDIA CUDA Toolkit 12.4" {
    $installer = "$env:TEMP\cuda_12.4.exe"
    if (-not (Test-Path $installer)) {
        Write-Host "Downloading cuda_12.4.0_windows.exe (~3 GB network installer). This is large."
        Invoke-WebRequest -UseBasicParsing -Uri "https://developer.download.nvidia.com/compute/cuda/12.4.0/local_installers/cuda_12.4.0_551.61_windows.exe" -OutFile $installer
    }
    # Network installer syntax. We pick just the toolkit + driver-free components.
    Write-Host "Launching CUDA Toolkit install (~3 GB). This will take 5-15 min."
    $proc = Start-Process -FilePath $installer -ArgumentList @(
        "install","--silent","--no-drm","--no-manage-backup-redirect",
        "cuda_toolkit","cuda_nvcc"
    ) -PassThru -NoNewWindow
    $proc.WaitForExit()
    Write-Host "CUDA installer exited with code $($proc.ExitCode)"
    if ($proc.ExitCode -ne 0) { throw "cuda exit=$($proc.ExitCode)" }
}

# --- post: show what's installed ---
Write-Host ""
Write-Host "=== Post-install summary ===" -ForegroundColor Cyan
$vs = Get-ChildItem "C:\Program Files (x86)\Microsoft Visual Studio" -ErrorAction SilentlyContinue
$cuda = Get-ChildItem "C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA" -ErrorAction SilentlyContinue
Write-Host ("VS  : " + (if ($vs) { $vs.Name -join ', ' } else { 'NOT FOUND' }))
Write-Host ("CUDA: " + (if ($cuda) { $cuda.Name -join ', ' } else { 'NOT FOUND' }))
Write-Host ""
Write-Host "If both show up, tell Claude Code 'done' and it will proceed." -ForegroundColor Green
