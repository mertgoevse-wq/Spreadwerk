@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv-ml\Scripts\python.exe" (
    py -3.12 -m venv --system-site-packages .venv-ml
    if errorlevel 1 goto failed
)
".venv-ml\Scripts\python.exe" -c "import torch; from packaging.version import Version; assert Version(torch.__version__.split('+')[0]) >= Version('2.8')"
if errorlevel 1 (
    ".venv-ml\Scripts\python.exe" -m pip install "torch>=2.8,<3" --index-url https://download.pytorch.org/whl/cpu
    if errorlevel 1 goto failed
)
".venv-ml\Scripts\python.exe" -m pip install -r requirements-ml.txt
if errorlevel 1 goto failed
echo Die CPU-Modellumgebung ist bereit. Starte Spreadwerk neu.
exit /b 0

:failed
echo Einrichtung fehlgeschlagen. Installiere gegebenenfalls zuerst Python 3.12.
pause
exit /b 1
