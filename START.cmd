@echo off
rem Event Universe - start. Opens the Control Center in the browser; close this window to stop.
setlocal
cd /d "%~dp0"
title Event Universe
call "%~dp0tools\find_python.cmd"
if not defined PY (
    echo  Python blev ikke fundet: dobbeltklik paa INSTALLER.cmd foerst.
    pause
    exit /b 1
)
"%PY%" "%~dp0tools\launch.py"
if errorlevel 1 pause
