param(
    [string]$CondaEnv = "agno-assist",
    [string]$PythonExecutable = "",
    [string]$FastGsPython = "",
    [string]$HostAddress = "127.0.0.1",
    [int]$ApiPort = 8080,
    [int]$McpPort = 8090,
    [int]$FrontendPort = 5173,
    [switch]$SkipInstall,
    [switch]$SkipViewerBuild,
    [switch]$CheckOnly
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path

function Assert-Command {
    param([string]$Name)

    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        throw "Command '$Name' was not found. Please install it or add it to PATH."
    }
}

function Invoke-Step {
    param(
        [string]$Title,
        [string]$WorkingDirectory,
        [scriptblock]$Script
    )

    Write-Host ""
    Write-Host "==> $Title" -ForegroundColor Cyan
    Push-Location $WorkingDirectory
    try {
        & $Script
        if ($LASTEXITCODE -ne 0) {
            throw "$Title failed (exit code $LASTEXITCODE)."
        }
    }
    finally {
        Pop-Location
    }
}

function ConvertTo-SingleQuotedPowerShell {
    param([string]$Value)

    return "'" + $Value.Replace("'", "''") + "'"
}

function Resolve-CondaPython {
    param(
        [string]$EnvironmentName,
        [string]$ExplicitPath
    )

    if ($ExplicitPath) {
        if (-not (Test-Path -LiteralPath $ExplicitPath -PathType Leaf)) {
            throw "Python executable was not found: $ExplicitPath"
        }
        return (Resolve-Path -LiteralPath $ExplicitPath).Path
    }

    $candidates = @()
    if ($env:CONDA_PREFIX -and (Split-Path -Leaf $env:CONDA_PREFIX) -eq $EnvironmentName) {
        $candidates += (Join-Path $env:CONDA_PREFIX "python.exe")
    }
    if ($env:USERPROFILE) {
        $candidates += (Join-Path $env:USERPROFILE ".conda\envs\$EnvironmentName\python.exe")
        $candidates += (Join-Path $env:USERPROFILE "miniforge3\envs\$EnvironmentName\python.exe")
        $candidates += (Join-Path $env:USERPROFILE "miniconda3\envs\$EnvironmentName\python.exe")
        $candidates += (Join-Path $env:USERPROFILE "anaconda3\envs\$EnvironmentName\python.exe")
    }
    $anacondaRoot = if ($env:ANACONDA_ROOT) { $env:ANACONDA_ROOT } else { "D:\wyfzzz\Anaconda" }
    $candidates += (Join-Path $anacondaRoot "envs\$EnvironmentName\python.exe")

    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }

    throw "Conda environment '$EnvironmentName' was not found. Pass -PythonExecutable with its python.exe path."
}

function Resolve-FastGsPython {
    param([string]$ExplicitPath)

    if ($ExplicitPath) {
        if (-not (Test-Path -LiteralPath $ExplicitPath -PathType Leaf)) {
            throw "FastGS Python was not found: $ExplicitPath"
        }
        return (Resolve-Path -LiteralPath $ExplicitPath).Path
    }
    $anacondaRoot = if ($env:ANACONDA_ROOT) { $env:ANACONDA_ROOT } else { "D:\wyfzzz\Anaconda" }
    $candidates = @(
        $env:FASTGS_PYTHON,
        [Environment]::GetEnvironmentVariable("FASTGS_PYTHON", "User"),
        (Join-Path $anacondaRoot "envs\fastgs-env\python.exe")
    )
    if ($env:USERPROFILE) {
        $candidates += (Join-Path $env:USERPROFILE "fastgs-env\python.exe")
        $candidates += (Join-Path $env:USERPROFILE "miniconda3\envs\fastgs\python.exe")
    }
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }
    throw "FastGS Python was not found. Pass -FastGsPython or set FASTGS_PYTHON."
}

function Start-ServiceWindow {
    param(
        [string]$Title,
        [string]$WorkingDirectory,
        [string]$Command
    )

    $quotedTitle = ConvertTo-SingleQuotedPowerShell $Title
    $quotedDirectory = ConvertTo-SingleQuotedPowerShell $WorkingDirectory
    $quotedCommand = ConvertTo-SingleQuotedPowerShell $Command

    $windowScript = @"
`$Host.UI.RawUI.WindowTitle = $quotedTitle
Set-Location -LiteralPath $quotedDirectory
Write-Host ""
Write-Host $quotedTitle -ForegroundColor Cyan
Write-Host $quotedCommand
Write-Host ""
$Command
"@

    Start-Process `
        -FilePath "powershell.exe" `
        -ArgumentList @("-NoExit", "-ExecutionPolicy", "Bypass", "-Command", $windowScript) `
        -WorkingDirectory $WorkingDirectory
}

$FrontendDir = Join-Path $Root "frontend"
$ViewerDir = Join-Path $Root "services\three_dgs_mcp\viewer"

Assert-Command "npm"
$PythonExecutable = Resolve-CondaPython $CondaEnv $PythonExecutable
$FastGsPython = Resolve-FastGsPython $FastGsPython

Invoke-Step "Checking Conda environment '$CondaEnv'" $Root {
    & $PythonExecutable --version
}

Invoke-Step "Checking FastGS environment" $Root {
    & $FastGsPython --version
}

if ($CheckOnly) {
    Write-Host "Agent Python: $PythonExecutable"
    Write-Host "FastGS Python: $FastGsPython"
    return
}

if (-not $SkipInstall) {
    if (-not (Test-Path (Join-Path $FrontendDir "node_modules"))) {
        Invoke-Step "Installing frontend dependencies" $FrontendDir {
            npm install
        }
    }

    if (-not (Test-Path (Join-Path $ViewerDir "node_modules"))) {
        Invoke-Step "Installing 3DGS viewer dependencies" $ViewerDir {
            npm install
        }
    }
}

if (-not $SkipViewerBuild) {
    Invoke-Step "Building 3DGS MCP viewer" $ViewerDir {
        npm run build
    }
}

$quotedPython = ConvertTo-SingleQuotedPowerShell $PythonExecutable
$quotedFastGsPython = ConvertTo-SingleQuotedPowerShell $FastGsPython
$McpCommand = "& $quotedPython -m uvicorn services.three_dgs_mcp.server:app --host $HostAddress --port $McpPort"
$ApiCommand = "`$env:FASTGS_PYTHON = $quotedFastGsPython`r`n& $quotedPython -m uvicorn api.main:app --host $HostAddress --port $ApiPort"
$FrontendCommand = ".\node_modules\.bin\vite.cmd --host=$HostAddress --port=$FrontendPort"

Start-ServiceWindow "Agent Material - 3DGS MCP :$McpPort" $Root $McpCommand
Start-Sleep -Seconds 2
Start-ServiceWindow "Agent Material - API :$ApiPort" $Root $ApiCommand
Start-Sleep -Seconds 2
Start-ServiceWindow "Agent Material - Frontend :$FrontendPort" $FrontendDir $FrontendCommand

Write-Host ""
Write-Host "Started development services:" -ForegroundColor Green
Write-Host "  Frontend: http://$HostAddress`:$FrontendPort"
Write-Host "  API:      http://$HostAddress`:$ApiPort/health"
Write-Host "  3DGS MCP: http://$HostAddress`:$McpPort/health"
Write-Host ""
Write-Host "Close the opened PowerShell windows, or press Ctrl+C inside them, to stop the services."
