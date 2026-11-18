@echo off
setlocal
cd /d "%~dp0"
python -c "import sys; assert sys.version_info >= (3, 11)" >nul 2>&1
if errorlevel 1 (
    echo Spreadwerk braucht Python 3.11 oder neuer im PATH.
    pause
    exit /b 1
)
python -c "from websockets.sync.client import connect; import websockets; assert 15 <= int(websockets.__version__.split('.')[0]) < 18" >nul 2>&1
if not errorlevel 1 (
    python app.py --open %*
    if errorlevel 1 goto failed
    exit /b 0
)
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -c "from websockets.sync.client import connect; import websockets; assert 15 <= int(websockets.__version__.split('.')[0]) < 18" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" app.py --open %*
if errorlevel 1 goto failed
exit /b 0

:failed
echo.
echo Spreadwerk konnte nicht gestartet werden.
pause
exit /b 1
