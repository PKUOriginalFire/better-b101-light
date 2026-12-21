@echo off
setlocal
title B101 Light Bakery
cd /d "%~dp0"

rem Prefer pythonw so the helper window stays out of the way.
rem The Python installer provides pythonw.exe on PATH when 'Add python.exe to PATH' is ticked.
set "PY="
where pythonw >nul 2>nul && set "PY=pythonw"
if not defined PY where pyw >nul 2>nul && set "PY=pyw"
if not defined PY goto nopython

start "" "%PY%" "%~dp0bake_gui.py"
endlocal & exit /b 0

:nopython
echo.
echo   [!] Python was not found.
echo.
echo   Please install Python 3.10 or newer from https://www.python.org/downloads/
echo   and tick "Add python.exe to PATH" during setup, then double-click this file again.
echo.
pause
endlocal & exit /b 1
