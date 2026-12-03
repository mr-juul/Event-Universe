@echo off
rem Sets PY to the full path of a Python 3.11+ interpreter, or leaves it empty. Used by INSTALLER.cmd and START.cmd.
set "PY="
call :try py -3.13
call :try py -3.12
call :try py -3.11
call :try py -3
call :try python
call :tryexe "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
call :tryexe "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
call :tryexe "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
exit /b 0

:try
rem A command on PATH (py launcher or python); asks it for its full path.
if defined PY exit /b 0
%* -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if errorlevel 1 exit /b 0
for /f "delims=" %%P in ('%* -c "import sys; print(sys.executable)"') do set "PY=%%P"
exit /b 0

:tryexe
rem A full path (may contain spaces).
if defined PY exit /b 0
if not exist "%~1" exit /b 0
"%~1" -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if errorlevel 1 exit /b 0
set "PY=%~1"
exit /b 0
