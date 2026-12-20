@echo off
setlocal
cd /d "%~dp0"
if not exist "..\runtime\pythonw.exe" (
    echo Folder FamilyTree must be inside the ClearRef folder.
    pause
    exit /b 2
)
start "" "..\runtime\pythonw.exe" "%~dp0server.py" %*
exit /b 0
