@echo off
chcp 65001 >nul
set "LNK=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\AutoVideo_Biblico_Piloto.lnk"
if exist "%LNK%" (
  del "%LNK%"
  echo Atalho removido da inicializacao do Windows com sucesso!
) else (
  echo O atalho nao estava instalado na inicializacao do Windows.
)
pause
