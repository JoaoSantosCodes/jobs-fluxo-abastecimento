@echo off
setlocal enabledelayedexpansion
title DPSP - Jobs Fluxo Abastecimento People

cd /d "%~dp0"

set "PORTA=8041"
set "URL=http://127.0.0.1:%PORTA%"

echo.
echo  DPSP - JOBS FLUXO ABASTECIMENTO PEOPLE
echo  Porta: %PORTA%
echo.

:: Verifica Python
where python >nul 2>nul
if errorlevel 1 (
    echo [ERRO] Python nao encontrado no PATH.
    pause
    exit /b 1
)

:: Ja esta rodando?
netstat -ano | findstr /r /c:"127\.0\.0\.1:%PORTA% .*LISTENING" >nul 2>nul
if not errorlevel 1 (
    echo [OK] Servidor ja em execucao. Abrindo navegador...
    start "" "%URL%"
    timeout /t 2 >nul
    exit /b 0
)

:: Cria pasta de dados se nao existir
if not exist "%~dp0data\" mkdir "%~dp0data\"

:: Inicia servidor em janela separada minimizada
echo Iniciando servidor...
start "DPSP Jobs Servidor" /min cmd /c "cd /d "%~dp0" && python server.py --port %PORTA% --no-browser > data\server.log 2>&1"

:: Aguarda porta ficar disponivel (ate 15 segundos)
set /a N=0
:WAIT
set /a N+=1
if %N% gtr 15 (
    echo [AVISO] Servidor demorou. Verifique data\server.log
    goto OPEN
)
timeout /t 1 >nul
netstat -ano | findstr /r /c:"127\.0\.0\.1:%PORTA% .*LISTENING" >nul 2>nul
if errorlevel 1 goto WAIT

:OPEN
echo [OK] Servidor em %URL%
echo Para encerrar: Parar_Jobs_Abastecimento.bat
echo.
start "" "%URL%"

endlocal
exit /b 0
