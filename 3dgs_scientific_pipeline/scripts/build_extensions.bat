@echo off
REM One-shot build of all 3 FastGS CUDA extensions.
REM MUST be run from an Administrator PowerShell or cmd.
REM Usage:  scripts\build_extensions.bat

setlocal EnableDelayedExpansion

set "DISTUTILS_USE_SDK=1"

echo === Loading MSVC + CUDA env ===
call "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat" >nul
if errorlevel 1 (
    echo [FAIL] vcvars64.bat failed
    exit /b 1
)
set "PATH=C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v12.4\bin;%PATH%"
set "CUDA_HOME=C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v12.4"

set "ROOT=%~dp0..\FastGS"
if not defined ANACONDA_ROOT set "ANACONDA_ROOT=D:\wyfzzz\Anaconda"
set "PYEXE=%FASTGS_PYTHON%"
if not exist "%PYEXE%" set "PYEXE=%ANACONDA_ROOT%\envs\fastgs-env\python.exe"
if not exist "%PYEXE%" (
    echo [FAIL] FastGS Python missing. Set FASTGS_PYTHON to its current path.
    exit /b 1
)

REM --- 1. simple-knn ---
echo.
echo === [1/3] simple-knn ===
cd /d "%ROOT%\submodules\simple-knn"
if exist build rmdir /s /q build
if exist simple_knn.egg-info rmdir /s /q simple_knn.egg-info
"%PYEXE%" setup.py install
if errorlevel 1 ( echo [FAIL] simple-knn & exit /b 1 )
echo [OK] simple-knn

REM --- 2. fused-ssim ---
echo.
echo === [2/3] fused-ssim ===
cd /d "%ROOT%\submodules\fused-ssim"
if exist build rmdir /s /q build
"%PYEXE%" setup.py install
if errorlevel 1 ( echo [FAIL] fused-ssim & exit /b 1 )
echo [OK] fused-ssim

REM --- 3. diff-gaussian-rasterization_fastgs ---
echo.
echo === [3/3] diff-gaussian-rasterization_fastgs ===
cd /d "%ROOT%\submodules\diff-gaussian-rasterization_fastgs"
if exist build rmdir /s /q build
"%PYEXE%" setup.py install
if errorlevel 1 ( echo [FAIL] diff-gaussian-rasterization_fastgs & exit /b 1 )
echo [OK] diff-gaussian-rasterization_fastgs

REM --- verify imports ---
echo.
echo === Verifying imports ===
"%PYEXE%" -c "import simple_knn; print('  simple_knn OK')"
"%PYEXE%" -c "import fused_ssim; print('  fused_ssim OK')"
"%PYEXE%" -c "import diff_gaussian_rasterization_fastgs; print('  diff_gaussian_rasterization_fastgs OK')"

echo.
echo === ALL DONE ===
echo Tell Claude Code "ok" and it will start training.
endlocal
