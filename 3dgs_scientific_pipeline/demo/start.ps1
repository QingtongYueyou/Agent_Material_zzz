param(
    [int]$Port = 8000,
    [string]$TrainingPython = ''
)
$ErrorActionPreference = 'Stop'
$demoRoot = $PSScriptRoot
$demoPython = Join-Path $demoRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $demoPython)) {
    throw '请先按 demo/README.md 创建 demo/.venv 并安装界面服务依赖。'
}
if ($TrainingPython -and -not (Test-Path -LiteralPath $TrainingPython -PathType Leaf)) {
    throw "Training Python was not found: $TrainingPython"
}
if (-not $TrainingPython) {
    $anacondaRoot = if ($env:ANACONDA_ROOT) { $env:ANACONDA_ROOT } else { 'D:\wyfzzz\Anaconda' }
    $candidates = @(
        $env:FASTGS_PYTHON,
        [Environment]::GetEnvironmentVariable('FASTGS_PYTHON', 'User'),
        (Join-Path $anacondaRoot 'envs/fastgs-env/python.exe'),
        (Join-Path $env:USERPROFILE 'miniconda3/envs/fastgs/python.exe')
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            $TrainingPython = $candidate
            break
        }
    }
}
if ($TrainingPython) { $env:FASTGS_PYTHON = $TrainingPython }
else { Remove-Item Env:FASTGS_PYTHON -ErrorAction SilentlyContinue }
& $demoPython (Join-Path $demoRoot 'run.py') --port $Port
exit $LASTEXITCODE
