@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul
title DPSP - Jobs Fluxo Abastecimento People

cd /d "%~dp0"

set "PORTA=8041"
set "URL=http://127.0.0.1:%PORTA%"
set "PID_FILE=%~dp0data\server.pid"

echo.
echo  ============================================================
echo   DPSP - JOBS FLUXO ABASTECIMENTO PEOPLE
echo   Porta: %PORTA%
echo  ============================================================
echo.

:: ── Verifica se Python existe ────────────────────────────────────────────────
where python >nul 2>nul
if errorlevel 1 (
    echo  [ERRO] Python nao encontrado no PATH.
    echo  Instale o Python 3.9+ e tente novamente.
    pause
    exit /b 1
)

:: ── Verifica se ja esta rodando nessa porta ───────────────────────────────────
netstat -ano | findstr /r /c:"127\.0\.0\.1:%PORTA% .*LISTENING" >nul 2>nul
if not errorlevel 1 (
    echo  [OK] Servidor ja esta em execucao em %URL%
    echo  Abrindo navegador...
    echo.
    start "" "%URL%"
    timeout /t 2 >nul
    exit /b 0
)

:: ── Cria pasta data se nao existir ────────────────────────────────────────────
if not exist "%~dp0data\" mkdir "%~dp0data\"

:: ── Inicia servidor em janela separada (background) ──────────────────────────
echo  Iniciando servidor Python em background...
start "DPSP Jobs Abastecimento - Servidor" /min cmd /c "cd /d "%~dp0" && python server.py --port %PORTA% --no-browser > data\server.log 2>&1"

:: ── Aguarda o servidor subir (tenta por ate 15 segundos) ─────────────────────
echo  Aguardando servidor iniciar...
set /a TENTATIVAS=0
:AGUARDA
set /a TENTATIVAS+=1
if %TENTATIVAS% gtr 15 (
    echo.
    echo  [AVISO] Servidor demorou mais que o esperado.
    echo  Verifique data\server.log para detalhes.
    echo  Tentando abrir o navegador mesmo assim...
    goto ABRIR
)
timeout /t 1 >nul
netstat -ano | findstr /r /c:"127\.0\.0\.1:%PORTA% .*LISTENING" >nul 2>nul
if errorlevel 1 goto AGUARDA

:ABRIR
echo.
echo  [OK] Servidor em execucao: %URL%
echo.
echo  Para encerrar: execute Parar_Jobs_Abastecimento.bat
echo  Logs: data\server.log
echo.

:: ── Abre o navegador ──────────────────────────────────────────────────────────
start "" "%URL%"

endlocal
exit /b 0
