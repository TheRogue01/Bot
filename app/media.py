"""Works on files that are already in Telegram: fetches them, adds sound effects, makes round videos."""
import asyncio
import os
import shutil
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

from aiogram import Bot

from .config import config
from .downloader import MediaFile, Result, TooBig

# Telegram's own servers only let bots fetch files up to 20 MB. A local Bot API server has no such limit.
CLOUD_FETCH_LIMIT_MB = 20
FETCH_TIMEOUT = 900
ROUND_SECONDS = 60  # Telegram's limit for round videos
ROUND_SIZE = 480

EFFECTS = {
    "bass": "bass=g=11:f=95:w=0.6,alimiter=limit=0.95",
    "8d": "aformat=channel_layouts=stereo,apulsator=hz=0.09:amount=0.9,aecho=0.8:0.7:40:0.2",
    "slow": "aresample=44100,asetrate=44100*0.85,aresample=44100,aecho=0.8:0.85:70:0.25",
    "fast": "aresample=44100,asetrate=44100*1.2,aresample=44100",
}
SPEED = {"slow": 0.85, "fast": 1.2}

_jobs = asyncio.Semaphore(2)  # ffmpeg is heavy, so only a couple at once


class ConvertFailed(Exception):
    pass


def fetch_limit_mb() -> int:
    return config.max_file_mb if config.bot_api_url else CLOUD_FETCH_LIMIT_MB


@asynccontextmanager
async def fetched(bot: Bot, media):
    """Download a Telegram file (audio, video, voice...) into a temporary folder and give its path."""
    if (media.file_size or 0) > fetch_limit_mb() * 1024 * 1024:
        raise TooBig()
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "in")
    try:
        file = await bot.get_file(media.file_id)
        await bot.download_file(file.file_path, destination=path, timeout=FETCH_TIMEOUT)
        if config.bot_api_url:
            # The local Bot API server keeps its own copy; remove it so the disk doesn't fill up.
            Path(file.file_path).unlink(missing_ok=True)
        yield path
    finally:
        shutil.rmtree(folder, ignore_errors=True)


async def _ffmpeg(*args: str) -> None:
    async with _jobs:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-y", "-v", "error", *args,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        _, err = await proc.communicate()
    if proc.returncode:
        raise ConvertFailed(err.decode(errors="replace")[-500:])


async def add_effect(path: str, effect: str) -> str:
    out = f"{path}.mp3"
    await _ffmpeg("-i", path, "-vn", "-af", EFFECTS[effect], "-c:a", "libmp3lame", "-b:a", "192k", "-compression_level", "9", out)
    return out


async def to_voice(path: str) -> str:
    out = f"{path}.ogg"
    await _ffmpeg("-i", path, "-vn", "-ac", "1", "-ar", "48000", "-c:a", "libopus", "-b:a", "64k", out)
    return out


async def to_round(path: str) -> str:
    """The first minute, cropped to a square."""
    out = f"{path}.mp4"
    await _ffmpeg(
        "-i", path, "-t", str(ROUND_SECONDS),
        "-vf", f"crop='min(iw,ih)':'min(iw,ih)',scale={ROUND_SIZE}:{ROUND_SIZE},setsar=1,format=yuv420p",
        "-r", "30", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-c:a", "aac", "-b:a", "96k",
        "-movflags", "+faststart", out,
    )
    return out


async def extract_song(bot: Bot, video, title: str) -> Result:
    """The sound of a video that is already in Telegram, so the site doesn't have to be asked again."""
    async with fetched(bot, video) as path:
        folder = tempfile.mkdtemp()
        out = os.path.join(folder, "audio.mp3")
        try:
            await _ffmpeg("-i", path, "-vn", "-c:a", "libmp3lame", "-b:a", "192k", "-compression_level", "9", out)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
    return Result(folder, title, None, [MediaFile(out, "audio", duration=video.duration)])
