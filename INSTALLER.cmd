@echo off
rem Event Universe - installation. Double-click this file. Safe to run again (repairs, updates the database
rem and can change the admin password); an existing database is never deleted.
setlocal
cd /d "%~dp0"
title Event Universe - installation
echo.
echo  ==================================================
echo   Event Universe - installation
echo  ==================================================
echo.

call "%~dp0tools\find_python.cmd"
if defined PY goto :have_python

echo  Python 3.11 eller nyere blev ikke fundet. Det installeres nu (kun for din bruger, ingen administrator).
echo.
where winget >nul 2>&1
if errorlevel 1 goto :download_python
winget install --id Python.Python.3.13 -e --scope user --silent --accept-package-agreements --accept-source-agreements
call "%~dp0tools\find_python.cmd"
if defined PY goto :have_python

:download_python
echo  Henter Python fra python.org ...
set "PY_SETUP=%TEMP%\python-3.13.11-amd64.exe"
curl.exe -L --fail -o "%PY_SETUP%" https://www.python.org/ftp/python/3.13.11/python-3.13.11-amd64.exe
if errorlevel 1 goto :no_python
"%PY_SETUP%" /quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1 Include_test=0
del /q "%PY_SETUP%" >nul 2>&1
call "%~dp0tools\find_python.cmd"
if defined PY goto :have_python

:no_python
echo.
echo  FEJL: Python kunne ikke installeres automatisk.
echo  Installer Python 3.13 fra https://www.python.org/downloads/ (saet flueben i "Add python.exe to PATH")
echo  og dobbeltklik derefter paa INSTALLER.cmd igen.
echo.
pause
exit /b 1

:have_python
echo  Python: %PY%
"%PY%" "%~dp0tools\install.py" %*
set "RESULT=%ERRORLEVEL%"
echo.
pause
exit /b %RESULT%
