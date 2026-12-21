@echo off
chcp 65001 >nul
title B101 Lighting Console
cd /d "%~dp0"

rem Use Node.js from PATH (Node.js 18 or newer is required).
set "NODE="
where node >nul 2>nul && set "NODE=node"
if not defined NODE goto nonode

echo.
echo   B101 Lighting Console starting ...
echo   The browser will open http://127.0.0.1:8801 automatically.
echo   Close this window to stop the server.
echo.
"%NODE%" server.js

set "RC=%errorlevel%"
if not "%RC%"=="0" (
  echo.
  echo   [!] Failed to start ^(exit code %RC%^). See the message above.
  echo       If the port is in use, close the program holding it,
  echo       or change server.port in config.json.
  pause
)
endlocal & exit /b %RC%

:nonode
echo.
echo   [!] Node.js not found.
echo.
echo   Please install Node.js LTS first: https://nodejs.org
echo   Then double-click this file again.
echo.
pause
exit /b 1
