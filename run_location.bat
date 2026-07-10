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

".venv\Scripts\python.exe" -m streamlit run app.py
endlocal

