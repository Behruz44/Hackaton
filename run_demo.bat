@echo off
rem MARKET COMMAND - rabochee mesto specialista, zapusk bez seti (Windows).
rem Nuzhen Python 3.12 ili 3.13 (python.org, galochka "Add python.exe to PATH"). Internet ne nuzhen.
rem Port: set PORT=8765 (po umolchaniyu). Proverka chisel pered zapuskom: set CHECK=1
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONDONTWRITEBYTECODE=1
set HERE=%~dp0
if "%PORT%"=="" set PORT=8765
if not exist "%HERE%.venv\Scripts\python.exe" (
  python -m venv "%HERE%.venv" || goto :fail
  "%HERE%.venv\Scripts\python.exe" -m pip install --quiet --no-index --find-links "%HERE%wheels" jsonschema==4.26.0 || goto :fail
)
cd /d "%HERE%market-command"
if "%CHECK%"=="1" (
  "%HERE%.venv\Scripts\python.exe" -m mc_demo.check --sample 12 || goto :fail
)
start "" http://127.0.0.1:%PORT%/
echo Server: http://127.0.0.1:%PORT%/  (ostanovit: Ctrl+C)
"%HERE%.venv\Scripts\python.exe" -m mc_demo.serve --port %PORT%
goto :eof
:fail
echo Ne udalos zapustit. Prover Python 3.12/3.13 v PATH i papku wheels.
pause
exit /b 1
