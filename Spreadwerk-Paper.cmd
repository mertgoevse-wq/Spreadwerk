@echo off
setlocal
cd /d "%~dp0"

rem One click: dashboard starten, danach lokalen Koordinator und Papier-Ticks.
call "%~dp0Spreadwerk.cmd"
if errorlevel 1 goto failed

set "SW_PYTHON=%CD%\.venv\Scripts\python.exe"
if not exist "%SW_PYTHON%" goto failed

if /i "%~1"=="--stop" (
    "%SW_PYTHON%" tools\paper_live_start.py --stop
    goto done
)

"%SW_PYTHON%" tools\paper_live_start.py
if errorlevel 1 goto failed

:done
echo.
echo Spreadwerk laeuft im PAPER_ONLY-Modus. Es werden keine echten Orders gesendet.
exit /b 0

:failed
echo.
echo Start fehlgeschlagen. Details stehen in data\desktop.log.
pause
exit /b 1
