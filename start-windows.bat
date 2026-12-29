@echo off
rem Starts (or updates) the bot on Windows with Docker Desktop. Double-click to run.
setlocal
cd /d "%~dp0"

docker info >nul 2>&1
if errorlevel 1 (
  echo Docker is not running. Open Docker Desktop, wait until it says "Engine running", then run this again.
  goto end
)

if not exist .env (
  copy .env.example .env >nul
  echo Notepad will open your settings. Fill in BOT_TOKEN, ADMIN_IDS, TELEGRAM_API_ID and TELEGRAM_API_HASH,
  echo then save and close Notepad.
  notepad .env
)

set missing=
findstr /r /c:"^BOT_TOKEN=[0-9][0-9]*:[A-Za-z0-9_-]" .env >nul || set missing=%missing% BOT_TOKEN
findstr /c:"BOT_TOKEN=123456789:AA..." .env >nul && set missing=%missing% BOT_TOKEN
findstr /r /c:"^ADMIN_IDS=[0-9]" .env >nul || set missing=%missing% ADMIN_IDS
findstr /r /c:"^TELEGRAM_API_ID=[0-9]" .env >nul || set missing=%missing% TELEGRAM_API_ID
findstr /r /c:"^TELEGRAM_API_HASH=[0-9a-f]" .env >nul || set missing=%missing% TELEGRAM_API_HASH
if defined missing (
  echo These settings are still empty or wrong:%missing%
  echo Opening the file again. Save it, close Notepad, then run this file once more.
  notepad .env
  goto end
)

docker compose pull telegram-bot-api
docker compose up -d --build
if errorlevel 1 (
  echo Something went wrong. The message above says what.
  goto end
)
timeout /t 15 /nobreak >nul
docker compose logs --tail 20 bot
echo.
echo If you see "Run polling" above, the bot is running. Send /start to it in Telegram.

:end
pause
