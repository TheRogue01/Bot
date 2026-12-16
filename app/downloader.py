"""yt-dlp wrapper: platform detection, video/audio download, music search."""
import asyncio
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from urllib.parse import urlparse

import yt_dlp

from .config import config

URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)

PLATFORMS = {
    "tiktok": ("tiktok.com",),
    "instagram": ("instagram.com", "instagr.am"),
    "youtube": ("youtube.com", "youtu.be"),
    "x": ("twitter.com", "x.com"),
    "pinterest": ("pinterest.com", "pin.it"),
    "facebook": ("facebook.com", "fb.watch", "fb.com"),
    "snapchat": ("snapchat.com",),
    "likee": ("likee.video", "l.likee.video"),
}

VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".m4v"}
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp"}
AUDIO_EXT = {".mp3", ".m4a", ".ogg", ".opus"}


class TooBig(Exception):
    pass


class DownloadFailed(Exception):
    pass


@dataclass
class MediaFile:
    path: str
    kind: str  # "video" | "photo" | "audio"
    width: int | None = None
    height: int | None = None
    duration: int | None = None


@dataclass
class Result:
    workdir: str
    title: str
    performer: str | None
    files: list[MediaFile] = field(default_factory=list)

    def cleanup(self) -> None:
        shutil.rmtree(self.workdir, ignore_errors=True)


@dataclass
class Track:
    video_id: str
    title: str
    uploader: str
    duration: int


_semaphore: asyncio.Semaphore | None = None


def _sem() -> asyncio.Semaphore:
    global _semaphore
    if _semaphore is None:
        _semaphore = asyncio.Semaphore(config.max_concurrent_downloads)
    return _semaphore


def find_url(text: str | None) -> str | None:
    if not text:
        return None
    m = URL_RE.search(text)
    return m.group(0).rstrip(").,!?") if m else None


def platform_of(url: str) -> str | None:
    host = (urlparse(url).hostname or "").lower()
    for name, domains in PLATFORMS.items():
        if any(host == d or host.endswith("." + d) for d in domains):
            return name
    return None


def normalize(url: str) -> str:
    """Strip tracking params so the same post hits the cache."""
    p = urlparse(url)
    host = (p.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    query = p.query
    if platform_of(url) == "youtube":
        keep = [kv for kv in query.split("&") if kv.startswith("v=")]
        query = "&".join(keep)
    else:
        query = ""
    return f"https://{host}{p.path.rstrip('/')}" + (f"?{query}" if query else "")


def _base_opts(workdir: str, platform: str | None) -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "outtmpl": os.path.join(workdir, "%(id)s_%(playlist_index|0)s.%(ext)s"),
        "max_filesize": config.max_file_mb * 1024 * 1024,
        "socket_timeout": 30,
        "retries": 3,
        "concurrent_fragment_downloads": 4,
        "writethumbnail": False,
    }
    if platform == "youtube":
        opts["noplaylist"] = True
        opts["playlistend"] = 1
    else:
        opts["playlistend"] = 10  # Instagram/X carousels
    if config.cookies_file and os.path.exists(config.cookies_file):
        opts["cookiefile"] = config.cookies_file
    return opts


def _video_opts(workdir: str, platform: str | None) -> dict:
    opts = _base_opts(workdir, platform)
    opts.update(
        {
            # Prefer H.264/AAC in MP4 so videos play inline on every Telegram client.
            "format": "bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b",
            "format_sort": ["vcodec:h264", "res:1080", "acodec:aac", "ext:mp4:m4a"],
            "merge_output_format": "mp4",
        }
    )
    return opts


def _audio_opts(workdir: str, platform: str | None) -> dict:
    opts = _base_opts(workdir, platform)
    opts["playlistend"] = 1
    opts.update(
        {
            "format": "bestaudio/best",
            "postprocessors": [
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"},
                {"key": "FFmpegMetadata"},
            ],
        }
    )
    return opts


def _collect(workdir: str, info: dict, audio: bool) -> list[MediaFile]:
    entries = info.get("entries") or [info]
    by_id = {str(e.get("id")): e for e in entries if e}
    files = []
    for name in sorted(os.listdir(workdir)):
        path = os.path.join(workdir, name)
        ext = os.path.splitext(name)[1].lower()
        if os.path.getsize(path) > config.max_file_mb * 1024 * 1024:
            raise TooBig()
        meta = by_id.get(name.rsplit("_", 1)[0], info)
        if audio and ext in AUDIO_EXT:
            kind = "audio"
        elif not audio and ext in VIDEO_EXT:
            kind = "video"
        elif not audio and ext in PHOTO_EXT:
            kind = "photo"
        else:
            continue
        files.append(
            MediaFile(
                path=path,
                kind=kind,
                width=meta.get("width"),
                height=meta.get("height"),
                duration=int(meta["duration"]) if meta.get("duration") else None,
            )
        )
    return files


def _download_sync(url: str, audio: bool) -> Result:
    platform = platform_of(url)
    os.makedirs(config.download_dir, exist_ok=True)
    workdir = tempfile.mkdtemp(dir=config.download_dir)
    opts = _audio_opts(workdir, platform) if audio else _video_opts(workdir, platform)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
        if info is None:
            raise DownloadFailed("no info")
        files = _collect(workdir, info, audio)
        if not files:
            # yt-dlp skips files over max_filesize silently.
            filesize = info.get("filesize") or info.get("filesize_approx") or 0
            if filesize > config.max_file_mb * 1024 * 1024:
                raise TooBig()
            raise DownloadFailed("no media files produced")
        title = (info.get("track") or info.get("title") or "").strip()[:200]
        performer = info.get("artist") or info.get("uploader") or info.get("channel")
        return Result(workdir=workdir, title=title, performer=performer, files=files)
    except TooBig:
        shutil.rmtree(workdir, ignore_errors=True)
        raise
    except DownloadFailed:
        shutil.rmtree(workdir, ignore_errors=True)
        raise
    except yt_dlp.utils.DownloadError as e:
        shutil.rmtree(workdir, ignore_errors=True)
        if "File is larger than max-filesize" in str(e):
            raise TooBig() from e
        raise DownloadFailed(str(e)) from e
    except Exception as e:  # noqa: BLE001
        shutil.rmtree(workdir, ignore_errors=True)
        raise DownloadFailed(repr(e)) from e


async def download(url: str, audio: bool = False) -> Result:
    async with _sem():
        return await asyncio.to_thread(_download_sync, url, audio)


def _search_sync(query: str, limit: int) -> list[Track]:
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{limit * 2}:{query}", download=False)
    tracks = []
    for e in info.get("entries") or []:
        dur = int(e.get("duration") or 0)
        # Skip long mixes and live streams; keep normal songs.
        if not e.get("id") or dur == 0 or dur > 15 * 60:
            continue
        tracks.append(Track(e["id"], e.get("title") or "?", e.get("channel") or e.get("uploader") or "", dur))
        if len(tracks) >= limit:
            break
    return tracks


async def search_music(query: str, limit: int = 8) -> list[Track]:
    return await asyncio.to_thread(_search_sync, query, limit)
