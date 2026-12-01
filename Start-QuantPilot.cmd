@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
title QuantPilot Local Workbench
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\run-ui.ps1" -AutoPort -OpenApp
if errorlevel 1 (
    echo.
    echo QuantPilot exited with an error. Press any key to close this window.
    pause >nul
    exit /b %errorlevel%
)
