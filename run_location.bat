@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Environnement Python absent. Lancez d'abord : py -m venv .venv
  echo Puis : .venv\Scripts\python.exe -m pip install -r requirements.txt
  pause
  exit /b 1
)

if not exist ".env" (
  echo Fichier .env absent. Copie de .env.example en cours...
  copy /Y ".env.example" ".env" >nul
  echo Verifiez ensuite les parametres MariaDB dans le fichier .env.
)

set "APP_PORT=8501"
for /f "usebackq tokens=1,* delims==" %%A in (".env") do (
  if /I "%%A"=="APP_PORT" set "APP_PORT=%%B"
)

".venv\Scripts\python.exe" -m streamlit run asgi_app.py --server.port "%APP_PORT%"
endlocal
