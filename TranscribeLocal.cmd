@echo off
cd /d "%~dp0"
rem deps\ and the bundled venvs are built for Python 3.11 at this exact path.
set "PY311=%LOCALAPPDATA%\Programs\Python\Python311"
if not exist "%PY311%\python.exe" (
  echo Python 3.11 not found at "%PY311%". Install Python 3.11.9 there first.
  pause
  exit /b 1
)
set "PATH=%PY311%;%PY311%\Scripts;%PATH%"
set "PYTHONUTF8=1"
set "PYTHONPATH=%CD%\deps;%CD%\search_deps"
if "%~1"=="" (
    echo List local MP4 files:
    python -m scripts.maintenance.transcribe_local --list
    echo.
    echo Example: TranscribeLocal.cmd --media "real_tests\YOUR_TASK\keyword\douyin-VIDEO_ID.mp4"
    pause
    exit /b %ERRORLEVEL%
)
python -m scripts.maintenance.transcribe_local %*
if errorlevel 1 pause
