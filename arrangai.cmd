@echo off
where python >nul 2>nul
if %errorlevel% equ 0 goto use_python

where py >nul 2>nul
if %errorlevel% equ 0 goto use_launcher

set "ARRANGAI_BUNDLED_PYTHON=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%ARRANGAI_BUNDLED_PYTHON%" goto use_bundled

echo ArrangAI error: Python 3.11+ was not found. 1>&2
exit /b 2

:use_python
python -m arrangai %*
exit /b %errorlevel%

:use_launcher
py -3 -m arrangai %*
exit /b %errorlevel%

:use_bundled
"%ARRANGAI_BUNDLED_PYTHON%" -m arrangai %*
exit /b %errorlevel%

