@echo off
setlocal
cd /d "%~dp0"
if not exist "runtime\pythonw.exe" goto incomplete
if not exist "app\bootstrap.py" goto incomplete
if /i "%~1"=="--check-startup" (
    "runtime\python.exe" -u -X faulthandler "app\bootstrap.py" --check-startup
    exit /b
)
start "" "runtime\pythonw.exe" "app\bootstrap.py" %*
exit /b %ERRORLEVEL%
:incomplete
echo Extract the entire ZIP before starting ClearRef.
pause
exit /b 2
