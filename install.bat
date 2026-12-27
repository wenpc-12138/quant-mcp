@echo off
setlocal
rem Quant MCP portable installer bootstrap (Windows).
rem Finds a Python 3 interpreter and runs install.py located next to this script.

set "PY="
py -3 -c "import sys" >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if not defined PY (
  python -c "import sys" >nul 2>nul
  if not errorlevel 1 set "PY=python"
)
if not defined PY (
  python3 -c "import sys" >nul 2>nul
  if not errorlevel 1 set "PY=python3"
)
if not defined PY (
  for /d %%D in ("%USERPROFILE%\.workbuddy\binaries\python\versions\*") do (
    if exist "%%~fD\python.exe" set "PY=%%~fD\python.exe"
  )
)
if not defined PY (
  echo [ERROR] Python 3 not found. Install Python 3.9+ and retry, or run: python install.py
  exit /b 1
)
if "%PY%"=="py -3" (
  py -3 "%~dp0install.py" %*
) else (
  "%PY%" "%~dp0install.py" %*
)
exit /b %ERRORLEVEL%
