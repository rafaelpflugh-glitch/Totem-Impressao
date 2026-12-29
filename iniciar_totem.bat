@echo off
title Totem Print MVP - Bloco 3 (Dual Pix + 4G)
cd /d "%~dp0"

if not exist "certs" mkdir certs

if not exist "snmp_monitor.py" (
    copy /Y "..\bloco1_mx611\snmp_monitor.py" "." >nul
    copy /Y "..\bloco1_mx611\printer_io.py" "." >nul
)

if not exist "venv\Scripts\python.exe" (
    echo Criando ambiente virtual Python...
    python -m venv venv
)

echo Conferindo dependencias...
venv\Scripts\pip install -q -r requirements.txt

echo Iniciando Totem Print (Servidor + Tunel 4G)...
rem O supervisor reinicia o servidor se ele cair ou travar
venv\Scripts\python.exe supervisor.py --com-navegador
if errorlevel 3 if not errorlevel 4 goto ja_aberto
goto fim

:ja_aberto
echo O PrintFacil ja esta aberto neste computador.

:fim

echo.
pause