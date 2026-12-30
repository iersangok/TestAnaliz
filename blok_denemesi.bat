@echo off
rem Blok kontrolcu denemesi: ayni 3 blogu ozetle ve tam metinle denetletir. Kayitli sonuclara dokunmaz.
chcp 65001 >nul
cd /d "%~dp0"
set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY if exist "venv\Scripts\python.exe" set "PY=venv\Scripts\python.exe"
if not defined PY where py >nul 2>nul && set "PY=py"
if not defined PY set "PY=python"
"%PY%" -c "import sys, requests; sys.exit(sys.version_info < (3, 9))"
if errorlevel 1 (
    echo.
    echo Python 3.9 veya ustu ve requests kutuphanesi gerekli:  pip install -r requirements.txt
    pause
    exit /b 1
)
"%PY%" -X utf8 app\blok_denemesi.py %*
pause
