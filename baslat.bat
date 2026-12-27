@echo off
rem KartAI - Test Analiz Asistani: cift tiklayarak baslatma. Internet gerekmez.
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
"%PY%" -X utf8 app\server.py %*
if errorlevel 1 pause
