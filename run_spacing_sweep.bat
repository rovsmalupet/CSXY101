@echo off
setlocal
cd /d "%~dp0"
python tools\run_spacing_sweep.py %*
if errorlevel 1 (
    echo.
    echo Spacing sweep failed. Check that Python and SUMO are installed and available on PATH.
    pause
    exit /b 1
)
echo.
echo Spacing sweep finished. See results\spacing_sweep\metrics.csv
pause
