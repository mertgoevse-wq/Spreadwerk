@echo off
setlocal
cd /d "%~dp0"
set "SW_PYTHON=%CD%\.venv\Scripts\python.exe"
set "SW_PYTHONW=%CD%\.venv\Scripts\pythonw.exe"

if not exist "%SW_PYTHON%" (
    py -3.12 -m venv .venv 2>nul
    if errorlevel 1 (
        python -c "import sys; assert sys.version_info >= (3, 11)" >nul 2>&1
        if errorlevel 1 goto missing_python
        python -m venv .venv
        if errorlevel 1 goto failed
    )
)

if /i "%~1"=="--browser" goto browser
if /i "%~1"=="--open" goto browser
if /i "%~1"=="--help" goto browser

"%SW_PYTHON%" -c "from importlib.metadata import version; from websockets.sync.client import connect; import numpy, webview; assert 15 <= int(version('websockets').split('.')[0]) < 18; assert version('pywebview') == '6.2.1'" >nul 2>&1
if errorlevel 1 (
    echo Spreadwerk richtet einmalig die Desktop-Bibliotheken ein ...
    "%SW_PYTHON%" -m pip install -r requirements-desktop.txt
    if errorlevel 1 goto failed
)
if not exist "%SW_PYTHONW%" goto failed
start "" "%SW_PYTHONW%" "%CD%\desktop.py" %*
if errorlevel 1 goto failed
exit /b 0

:browser
"%SW_PYTHON%" -c "from importlib.metadata import version; from websockets.sync.client import connect; import numpy; assert 15 <= int(version('websockets').split('.')[0]) < 18" >nul 2>&1
if errorlevel 1 (
    "%SW_PYTHON%" -m pip install -r requirements.txt
    if errorlevel 1 goto failed
)
"%SW_PYTHON%" desktop.py %*
if errorlevel 1 goto failed
exit /b 0

:missing_python
echo Spreadwerk braucht Python 3.11 oder neuer.
goto failed

:failed
echo.
echo Spreadwerk konnte nicht gestartet werden.
pause
exit /b 1
