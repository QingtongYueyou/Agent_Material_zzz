@echo off
REM Train all six scientific models with FastGS (Windows .bat version).
REM Edit ROOT and FASTGS_DIR if your paths differ.
REM
REM Usage:  train_all.bat  [dataset_root]
REM         default dataset_root = ..\datasets_3dgs_full3 (relative to FastGS\)

setlocal EnableDelayedExpansion

set "FASTGS_DIR=%~dp0..\FastGS"
if not "%~1"=="" set "DATA_ROOT=%~1"
if "%DATA_ROOT%"=="" set "DATA_ROOT=%~dp0..\datasets_3dgs_full3"

set "ITER=30000"
set "DEN_INT=500"

set "MODELS=ballstick_FPx ballstick_Mg32Zn49 ballstick_Al_984 phase_1 phase_2 phase_5"

cd /d "%FASTGS_DIR%"

for %%m in (%MODELS%) do (
    set "src=%DATA_ROOT%\%%m"
    if exist "!src!\transforms_train.json" (
        echo ============================================================
        echo [train] %%m  ^(data: !src!^)
        echo ============================================================
        set OAR_JOB_ID=%%m
        python train.py -s "!src!" --eval -w ^
            --densification_interval %DEN_INT% ^
            --optimizer_type default ^
            --iterations %ITER% ^
            --test_iterations %ITER% ^
            --save_iterations %ITER%
    ) else (
        echo [skip] %%m ^- transforms_train.json missing in !src!
    )
)

echo.
echo All done. Outputs are in %FASTGS_DIR%\output\<model_name>\
endlocal
