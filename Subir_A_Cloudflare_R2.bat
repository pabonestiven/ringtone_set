@echo off
chcp 65001 >nul
title Subir Catalogo a Cloudflare R2
cd /d "%~dp0"

set "PY_CMD="
if exist ".venv\Scripts\python.exe" (
    set "PY_CMD=.venv\Scripts\python.exe"
) else if exist "venv\Scripts\python.exe" (
    set "PY_CMD=venv\Scripts\python.exe"
) else (
    python --version >nul 2>nul
    if not errorlevel 1 (
        set "PY_CMD=python"
    ) else (
        py -3 --version >nul 2>nul
        if not errorlevel 1 (
            set "PY_CMD=py -3"
        )
    )
)

if "%PY_CMD%"=="" (
    echo [ERROR] No se encontro Python instalado en este PC.
    echo Instala Python 3 o ejecuta primero el entorno virtual.
    echo.
    pause
    exit /b 1
)

%PY_CMD% -c "import boto3" >nul 2>nul
if not %errorlevel%==0 (
    echo [!] Instalando dependencias necesarias ^(boto3, requests^)...
    %PY_CMD% -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] No se pudieron instalar las dependencias.
        echo.
        pause
        exit /b 1
    )
)

%PY_CMD% "Scripts\subir_r2.py" --menu
echo.
pause
