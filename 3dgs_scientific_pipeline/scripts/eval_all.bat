@echo off
REM Render + evaluate every trained model under FastGS\output\.
REM Skips models that haven't been trained yet.

setlocal EnableDelayedExpansion

set "FASTGS_DIR=%~dp0..\FastGS"
cd /d "%FASTGS_DIR%"

if not exist "output" (
    echo No output\ directory found. Run train_all.bat first.
    exit /b 1
)

echo model,psnr,ssim,lpips,gaussians,train_time_s > metrics_summary.csv

for /d %%d in (output\*) do (
    set "name=%%~nxd"
    echo ============================================================
    echo [render] !name!
    echo ============================================================
    python render.py -m "%%d" --skip_train --quiet
    if errorlevel 1 (
        echo [fail] render !name!
    ) else (
        python metrics.py -m "%%d" --quiet
    )
)

echo.
echo Summary written to %FASTGS_DIR%\metrics_summary.csv
endlocal
