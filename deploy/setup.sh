#!/usr/bin/env bash
# Installs or updates the bot on an Ubuntu server. Run it again at any time to update.
#   curl -fsSLO https://raw.githubusercontent.com/TheRogue01/Bot/main/deploy/setup.sh && bash setup.sh
set -euo pipefail

REPO="https://github.com/TheRogue01/Bot.git"
DIR="${BOT_DIR:-$HOME/bot}"

ask() { # ask VARIABLE "question" [hidden]
  local value=""
  while [ -z "$value" ]; do
    if [ "${3:-}" = hidden ]; then read -rsp "$2: " value; echo; else read -rp "$2: " value; fi
    value="${value//[[:space:]]/}"
  done
  printf -v "$1" '%s' "$value"
}

echo "== Installing Docker"
sudo apt-get update -q
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q git curl docker.io docker-compose-v2 docker-buildx
sudo systemctl enable --now docker

echo "== Getting the code"
if [ -d "$DIR/.git" ]; then git -C "$DIR" pull --ff-only; else git clone "$REPO" "$DIR"; fi
cd "$DIR"

if [ ! -f .env ]; then
  echo "== Settings (they stay on this server, in $DIR/.env)"
  ask BOT_TOKEN "Bot token from @BotFather (hidden while you type)" hidden
  ask ADMIN_IDS "Your Telegram user ID from @userinfobot"
  ask API_ID "api_id from my.telegram.org"
  ask API_HASH "api_hash from my.telegram.org (hidden while you type)" hidden
  (
    umask 077
    sed -e "s|^BOT_TOKEN=.*|BOT_TOKEN=$BOT_TOKEN|" -e "s|^ADMIN_IDS=.*|ADMIN_IDS=$ADMIN_IDS|" \
        -e "s|^TELEGRAM_API_ID=.*|TELEGRAM_API_ID=$API_ID|" \
        -e "s|^TELEGRAM_API_HASH=.*|TELEGRAM_API_HASH=$API_HASH|" .env.example > .env
  )
  # Moves the bot from Telegram's own servers to the local one. Fails harmlessly if that was done before.
  printf 'url = "https://api.telegram.org/bot%s/logOut"\n' "$BOT_TOKEN" | curl -s -o /dev/null --config - || true
fi

echo "== Starting the bot"
sudo docker compose pull telegram-bot-api
sudo docker compose up -d --build
sleep 15
sudo docker compose ps
sudo docker compose logs --tail 20 bot
echo "Done. Look for 'Run polling' above, then send /start to your bot."
