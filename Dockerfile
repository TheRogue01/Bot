FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /bot
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY assets ./assets

ENV PYTHONUNBUFFERED=1 DB_PATH=/data/bot.db DOWNLOAD_DIR=/tmp/downloads
# Sites change often, so yt-dlp is updated every time the container starts.
CMD ["sh", "-c", "pip install --no-cache-dir -q -U 'yt-dlp[default,curl-cffi,deno]' && python -m app.main"]
