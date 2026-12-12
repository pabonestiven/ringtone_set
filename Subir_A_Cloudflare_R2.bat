@echo off
title Subir Catalogo a Cloudflare R2
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" "Scripts\subir_r2.py" --menu
) else (
    python "Scripts\subir_r2.py" --menu
)
echo.
pause
