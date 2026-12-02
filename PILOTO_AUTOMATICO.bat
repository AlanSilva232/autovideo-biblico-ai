@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   AutoVideo Biblico AI - Piloto Automatico Diario
echo   Gerando e postando automaticamente nos horarios agendados
echo ============================================================
".venv\Scripts\python.exe" scheduler_daemon.py
pause
