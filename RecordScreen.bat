@echo off
setlocal
"%SystemRoot%\System32\chcp.com" 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0RecordScreen.ps1" %*
set "EXIT_CODE=%ERRORLEVEL%"

if not "%EXIT_CODE%"=="0" (
  echo.
  echo Program exited with error code %EXIT_CODE%.
  if "%~1"=="" pause
)

exit /b %EXIT_CODE%
