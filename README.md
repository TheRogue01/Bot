# Telegram downloader bot

Send a link from TikTok, Instagram, YouTube, X, Pinterest, Facebook, Snapchat, Likee, VK, Reddit, Vimeo, Dailymotion,
SoundCloud, Rutube, OK.ru or a Twitch clip and get the file back. Texts are in Uzbek (Latin and Cyrillic), Russian and English.

## What it does

**Menu** (`/menu`)
- One picture card that changes in place: top songs, my music, settings, help, add to group, share.
- `/top` shows the most popular songs in Uzbekistan, Russia, Kazakhstan, Turkey, the USA and the world (from Shazam).
- `/my` lists the songs a person saved with **❤️ Save**.
- `/settings` changes the language and the usual YouTube quality, so the bot stops asking.

**Downloads**
- Paste up to 5 links in one message. They wait in a queue with a live progress bar.
- YouTube links show quality buttons (360p, 720p, 1080p, MP3) with file sizes.
- Under a video: **🎵 MP3**, **🔎 Find music** and **⭕ Round video** (the first minute).
- Under a song: **❤️ Save** and **🎛 Effects** (bass, 8D, slowed, sped up, voice message).
- Private, deleted and age-restricted posts get their own explanation. Other failures get a **🔄 Try again** button.
- A link that someone already downloaded is sent instantly from Telegram's cache.

**Music**
- Type a song name and pick a number from the list.
- Send a video, audio or voice message to get the full song in it.
- If YouTube refuses a song, the bot looks for the same song on SoundCloud.

**Groups and other chats**
- In a group, shared links turn into videos. Errors stay silent there.
- In any chat, type `@yourbot <link>` (inline mode).

**Forced subscription**
- Admins connect one or more channels in `/admin → 📡 Required channels`.
- Users must join all active channels before downloading. They see "Join" buttons and a "✅ Check" button,
  and the link they sent is downloaded right after they pass the check.
- Channels can be paused, resumed or removed at any time. Admins are never asked to join.
- If the bot loses admin rights in a channel, users aren't locked out and admins get an alert.

**Admin panel (`/admin`, only for IDs in `ADMIN_IDS`)**
- 📊 Statistics: users, new and active users, users who blocked the bot, downloads by platform.
- 📢 Broadcast any message (text, photo, video...) to all users, with a final delivery report.
- 🎨 Bot profile: sets the profile photo and the description in every language.
- 🚫 Ban and unban users (also `/ban ID` and `/unban ID`).
- Automatic alerts when a platform's downloads start failing, or on unexpected errors.

Built-in limits: one download at a time per user with up to 5 waiting, a short cooldown between searches, and at most
`MAX_CONCURRENT_DOWNLOADS` downloads at once. Files are deleted right after they're sent.

## Setup

### 1. Create the bot
1. In Telegram, open **@BotFather** and send `/newbot`. Copy the token.
2. Still in BotFather:
   - `/setinline` → choose your bot → type a placeholder like `Paste a link`
   - `/setinlinefeedback` → choose your bot → `Enabled`
   - `/setprivacy` → choose your bot → `Disable` (so it can see links in groups)
3. Get your own user ID from **@userinfobot**.

### 2. Optional: storage channel for inline mode
Create a private channel, add the bot as an admin, and put its ID (starts with `-100`) in `STORAGE_CHAT_ID`.
To find the ID, forward a post from that channel to @userinfobot. Without it, inline mode only sends people to the bot.

### 3. Run it on a server (recommended, files up to 2 GB)
You need a Linux server with Docker, for example a $5–10/month VPS.

On Ubuntu, `deploy/setup.sh` does all of the steps below: it installs Docker, asks for your settings and starts the bot.
Run it again to update.

1. Get `api_id` and `api_hash` at https://my.telegram.org → *API development tools*.
2. Copy the project to the server, then:
   ```bash
   cp .env.example .env      # fill in BOT_TOKEN, ADMIN_IDS, TELEGRAM_API_ID, TELEGRAM_API_HASH
   curl "https://api.telegram.org/bot<YOUR_TOKEN>/logOut"   # one time only: moves the bot to your own API server
   docker compose up -d --build
   docker compose logs -f bot
   ```
3. Open your bot in Telegram, send `/start`, then `/admin`.

### Or run it on a Windows PC (files up to 2 GB)
1. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) and open it. Wait for "Engine running".
2. Double-click `start-windows.bat`. The first time, it opens the settings file for you to fill in.
3. Send `/start` to your bot. Run the same file again to update.

The bot works while the PC is on and Docker Desktop is open. Never run two copies of the bot at the same time.

### Or run it without Docker (for testing, 50 MB limit)
Requires Python 3.11+ and ffmpeg.
```bash
pip install -r requirements.txt
cp .env.example .env        # fill in BOT_TOKEN and ADMIN_IDS; leave TELEGRAM_API_* empty
python -m app.main
```
If you already ran `logOut` for the local server, wait 10 minutes before using the bot with the normal API again.

### 4. Connect your channels
1. Add the bot as an **admin** to each channel (with the "Invite users" right for private channels).
2. In the bot: `/admin → 📡 Required channels → ➕ Add channel`, then send `@channelname`, the channel ID,
   or forward any post from it.

## Upkeep
- Sites change often. yt-dlp updates itself every time the container starts, so `docker compose restart bot`
  is usually the fix when a platform stops working. You'll get an alert in Telegram when that happens.
- If Instagram or YouTube block the server, export cookies from a logged-in browser (Netscape format)
  to `cookies/cookies.txt`. Use a spare account, not your personal one.
- Data (users, channels, saved songs, cache) is stored in the Docker volume `bot-data`. Back it up from time to time:
  `docker compose cp bot:/data ./backup` (the folder contains your users, so keep it private).

## Legal note
Downloading from YouTube, Instagram, TikTok and others is against their terms of service, and copyright
owners can file complaints that get a bot removed. Present the bot as a way to save content you're allowed to
save, act quickly on takedown requests, and keep a backup bot username ready.

## Project layout
```
app/
  main.py          start-up, error alerts, bot commands
  config.py        settings from .env
  db.py            SQLite: users, channels, cache, saved songs, stats
  downloader.py    yt-dlp wrapper, quality list and music search
  recognize.py     Shazam-style song recognition
  services.py      subscription check, sending, alerts, rate limits
  ui.py            the look: picture cards, coloured buttons, song lists, progress bar
  media.py         sound effects, voice messages and round videos (ffmpeg)
  charts.py        top songs from Shazam
  songs.py         SoundCloud backup when YouTube refuses a song
  i18n.py          texts; Cyrillic Uzbek is made from the Latin texts
  middlewares.py   user registration, language, bans
  handlers/        start, download, music, inline, admin
assets/            menu pictures and the profile photo
tests/             run with: pip install pytest && pytest
```
