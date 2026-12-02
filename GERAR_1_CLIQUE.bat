@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   AutoVideo Biblico AI - Geracao 100%% Automatica (1 Clique)
echo   Sorteando historia inedita + 6 cenas (~72s) + Trilha Sonora
echo ============================================================
".venv\Scripts\python.exe" main.py --random --style ilustracao --open
echo.
pause
