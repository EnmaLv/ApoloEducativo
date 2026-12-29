@echo off
setlocal
set "ACCION=%~1"
if "%ACCION%"=="" set "ACCION=iniciar"
if /I "%ACCION%"=="hablar" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0hablar.ps1"
) else if /I "%ACCION%"=="chat" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0chat.ps1"
) else if /I "%ACCION%"=="live" (
    if exist "%~dp0..\.venv\Scripts\python.exe" (
        "%~dp0..\.venv\Scripts\python.exe" -m asistente --live
    ) else (
        python -m asistente --live
    )
) else (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0servicio.ps1" %ACCION%
)
