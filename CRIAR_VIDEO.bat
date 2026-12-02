@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   AutoVideo Biblico AI - Painel Completo (Criar / Agenda / Contas)
echo   Encerrando instancia antiga na porta 8765 (se houver)...
echo ============================================================
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8765 " ^| findstr "LISTENING"') do (
  taskkill /F /PID %%a >nul 2>&1
)
echo Abrindo no navegador: http://127.0.0.1:8765
".venv\Scripts\python.exe" web_app.py
pause
