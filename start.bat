@echo off
setlocal
cd /d "%~dp0"
if not exist .env (
  echo ERROR: Copy .env.example to .env and set DISCORD_TOKEN.
  pause
  exit /b 1
)
if not exist .venv (
  python -m venv .venv
  if errorlevel 1 (echo ERROR: Could not create virtual environment.& pause& exit /b 1)
)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
if errorlevel 1 (echo ERROR: pip update failed.& pause& exit /b 1)
python -m pip install -r requirements.txt
if errorlevel 1 (echo ERROR: Dependency installation failed.& pause& exit /b 1)
python bot.py
if errorlevel 1 (
  echo ActiveBot stopped with an error. Read the message above.
  pause
)
endlocal
