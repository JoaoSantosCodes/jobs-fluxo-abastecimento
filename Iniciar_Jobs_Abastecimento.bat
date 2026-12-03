@echo off
setlocal
chcp 65001 >nul
title DPSP - Jobs Fluxo Abastecimento People
cd /d "%~dp0"

set "PORTA=8041"
set "URL=http://127.0.0.1:%PORTA%"

netstat -ano | findstr /r /c:"127\.0\.0\.1:%PORTA% .*LISTENING" >nul
if not errorlevel 1 (
    echo Jobs Abastecimento ja esta em execucao em %URL%. Abrindo navegador...
    start "" "%URL%"
    timeout /t 2 >nul
    exit /b 0
)

where python >nul 2>nul
if errorlevel 1 (
    echo [ERRO] Python nao encontrado no PATH.
    pause
    exit /b 1
)

python server.py --port %PORTA%
if errorlevel 1 pause
endlocal
