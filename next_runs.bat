@echo off
rem Waits for the current tools\run_all.py to finish, then moves Rovick's seed 42-44 results aside
rem (they have no tripinfo.xml) and runs seeds 42-44 and 67-71 of the main sweep on this laptop.
cd /d "%~dp0"
echo Waiting for the current run_all.py to finish...
:wait
powershell -NoProfile -Command "if (Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*run_all.py*' }) { exit 1 } else { exit 0 }"
if errorlevel 1 (
    timeout /t 60 /nobreak >nul
    goto wait
)
echo Current run finished. Moving Rovick's seed 42-44 folders to results\_rovick_seed42-44\
if not exist "results\_rovick_seed42-44" mkdir "results\_rovick_seed42-44"
for /d %%D in (results\0700-1000\*_seed42 results\0700-1000\*_seed43 results\0700-1000\*_seed44) do move "%%D" "results\_rovick_seed42-44\" >nul
echo Starting seeds 42-44 and 67-71...
python tools\run_all.py --spacings 100 200 300 400 500 600 700 800 900 1000 --seeds 42 43 44 67 68 69 70 71 --jobs 4
echo.
echo ALL DONE.
pause
