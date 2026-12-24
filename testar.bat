@echo off
REM Menu local do imovel-bot (somente ASCII: acento quebra o cmd).
setlocal
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
set VENV_PY=%USERPROFILE%\venvs\imovel-bot\Scripts\python.exe
cd /d "%~dp0"

if not exist "%VENV_PY%" (
    echo [ERRO] Venv nao encontrado: %VENV_PY%
    echo Veja a instalacao no README.md
    pause
    exit /b 1
)

:menu
cls
echo   1. Buscar imoveis (mercado)
echo   2. Buscar leiloes
echo   3. Recalibrar precos de referencia
echo   4. Rodar os testes
echo   5. Sair
echo.
set opcao=
set /p opcao="Escolha uma opcao: "

if "%opcao%"=="1" "%VENV_PY%" main.py --tier 1
if "%opcao%"=="2" "%VENV_PY%" main.py --tier 3
if "%opcao%"=="3" "%VENV_PY%" -m calibragem.calibrar
if "%opcao%"=="4" "%VENV_PY%" -m pytest
if "%opcao%"=="5" exit /b 0
echo.
pause
goto menu
