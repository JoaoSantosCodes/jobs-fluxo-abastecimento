@echo off
setlocal
title DPSP - Parando Jobs Abastecimento

set "PORTA=8041"

echo.
echo  DPSP - ENCERRANDO JOBS FLUXO ABASTECIMENTO
echo  Porta: %PORTA%
echo.

:: Encerra pelo PID da porta
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /r /c:"127\.0\.0\.1:%PORTA% .*LISTENING"') do (
    echo Encerrando processo PID %%p...
    taskkill /PID %%p /F >nul 2>nul
    echo [OK] Encerrado.
)

:: Encerra a janela do servidor pelo titulo
taskkill /FI "WINDOWTITLE eq DPSP Jobs Servidor" /F >nul 2>nul

:: Confirma
timeout /t 1 >nul
netstat -ano | findstr /r /c:"127\.0\.0\.1:%PORTA% .*LISTENING" >nul 2>nul
if errorlevel 1 (
    echo [OK] Servidor encerrado com sucesso.
) else (
    echo [AVISO] Porta %PORTA% ainda em uso.
)

echo.
pause
endlocal
exit /b 0
