@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "LNK=%STARTUP%\AutoVideo_Biblico_Piloto.lnk"
powershell -NoProfile -Command "$ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut('%LNK%'); $s.TargetPath = '%~dp0PILOTO_AUTOMATICO.bat'; $s.WorkingDirectory = '%~dp0'; $s.WindowStyle = 7; $s.Save()"
echo ============================================================
echo   Piloto Automatico instalado na inicializacao do Windows!
echo   Ele iniciara minimizado toda vez que voce ligar o PC.
echo   Para desativar depois, execute REMOVER_INICIO_WINDOWS.bat
echo ============================================================
pause
