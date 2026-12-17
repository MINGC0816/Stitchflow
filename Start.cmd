@echo off
cd /d "%~dp0"
rem deps\ and the bundled venvs are built for Python 3.11.
set "PY311=%LOCALAPPDATA%\Python\pythoncore-3.11-64"
if not exist "%PY311%\python.exe" set "PY311=%LOCALAPPDATA%\Programs\Python\Python311"
if not exist "%PY311%\python.exe" (
  echo Python 3.11 not found. Install Python 3.11.9 first.
  pause
  exit /b 1
)
set "PATH=%PY311%;%PY311%\Scripts;%PATH%"
set "PYTHONUTF8=1"
set "FASHION_DATA_DIR=%CD%\data"
set "FASHION_HOST=0.0.0.0"
set "PYTHONPATH=%CD%\search_deps;%CD%\deps"
if exist "deps\qwen-embedding-env\Scripts\python.exe" if exist "models\qwen3-embedding-0.6b\model.safetensors" python -m scripts.maintenance.ensure_qwen_embedding
python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8788/api/cases', timeout=2).close()" >nul 2>nul
if not errorlevel 1 (
  start "" http://127.0.0.1:8788/
  exit /b 0
)
python server.py --open
pause
