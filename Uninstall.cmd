@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install.ps1" --uninstall %*
set "UNINSTALL_EXIT=%ERRORLEVEL%"
echo.
pause
exit /b %UNINSTALL_EXIT%
