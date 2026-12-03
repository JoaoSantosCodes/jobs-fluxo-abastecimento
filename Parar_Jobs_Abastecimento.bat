@echo off
setlocal
chcp 65001 >nul
title DPSP - Parando Jobs Abastecimento

set "PORTA=8041"

echo.
echo  ============================================================
echo   DPSP - ENCERRANDO JOBS FLUXO ABASTECIMENTO
echo   Porta: %PORTA%
echo  ============================================================
echo.

:: Localiza o PID que esta ouvindo na porta e encerra
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /r /c:"127\.0\.0\.1:%PORTA% .*LISTENING"') do (
    echo  Encerrando processo PID %%p...
    taskkill /PID %%p /F >nul 2>nul
    if errorlevel 1 (
        echo  [AVISO] Nao foi possivel encerrar PID %%p - ja encerrado?
    ) else (
        echo  [OK] Processo encerrado.
    )
)

:: Encerra tambem a janela do servidor pelo titulo
taskkill /FI "WINDOWTITLE eq DPSP Jobs Abastecimento - Servidor" /F >nul 2>nul

:: Verifica se parou
timeout /t 1 >nul
netstat -ano | findstr /r /c:"127\.0\.0\.1:%PORTA% .*LISTENING" >nul 2>nul
if errorlevel 1 (
    echo.
    echo  [OK] Servidor encerrado com sucesso.
) else (
    echo.
    echo  [AVISO] Porta %PORTA% ainda em uso. Pode ser outro processo.
)

echo.
timeout /t 2 >nul
endlocal
exit /b 0
