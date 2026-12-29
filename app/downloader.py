"""yt-dlp wrapper: platform detection, video/audio/photo download, quality list, music search."""
import asyncio
import copy
import os
import re
import shutil
import tempfile
from collections.abc import Callable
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
    "vk": ("vk.com", "vk.ru", "vkvideo.ru"),
    "reddit": ("reddit.com", "redd.it"),
    "vimeo": ("vimeo.com",),
    "dailymotion": ("dailymotion.com", "dai.ly"),
    "soundcloud": ("soundcloud.com",),
    "rutube": ("rutube.ru",),
    "ok": ("ok.ru",),
    "twitch": ("twitch.tv",),  # clips only, see platform_of
}

# These have no video, so download() always returns audio.
AUDIO_ONLY = {"soundcloud"}

# Query parameters that say which post it is. Everything else is tracking and gets dropped.
ID_PARAMS = {
    "youtube": ("v",),
    "facebook": ("v", "story_fbid", "fbid", "id"),
    "vk": ("z",),
    "vimeo": ("h",),
    "rutube": ("p",),
}

ProgressCallback = Callable[[float], None]

VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".m4v"}
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp"}
AUDIO_EXT = {".mp3", ".m4a", ".ogg", ".opus"}

QUALITIES = (360, 720, 1080)
MP3_KBPS = 192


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
class Quality:
    height: int  # as in "720p": the shorter side, so vertical videos are labelled correctly
    size: int | None  # bytes, estimated


@dataclass
class QualityList:
    title: str
    videos: list[Quality]
    mp3_size: int | None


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
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host.endswith("twitch.tv") and host != "clips.twitch.tv" and "/clip/" not in parsed.path:
        return None  # streams and recordings can last for hours
    for name, domains in PLATFORMS.items():
        if any(host == d or host.endswith("." + d) for d in domains):
            return name
    return None


def normalize(url: str) -> str:
    """Strip tracking params so the same post hits the cache."""
    p = urlparse(url)
    host = (p.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    keep = ID_PARAMS.get(platform_of(url), ())
    query = "&".join(kv for kv in p.query.split("&") if kv.split("=", 1)[0] in keep)
    return f"https://{host}{p.path.rstrip('/')}" + (f"?{query}" if query else "")


class _Progress:
    """Turns yt-dlp's per-file progress into one number from 0 to 1 that never goes down."""

    def __init__(self, callback: ProgressCallback):
        self.callback = callback
        self.last = -1.0
        self.item, self.items = 1, 1  # position in an Instagram album

    def report(self, value: float) -> None:
        value = min(max(value, 0.0), 1.0)
        if value > self.last:
            self.last = value
            self.callback(value)

    def item_done(self) -> None:
        self.report(self.item / self.items)

    def hook(self, d: dict) -> None:
        if d.get("status") == "finished":
            part = 1.0
        elif total := d.get("total_bytes") or d.get("total_bytes_estimate"):
            part = (d.get("downloaded_bytes") or 0) / total
        elif d.get("fragment_count"):
            part = (d.get("fragment_index") or 0) / d["fragment_count"]
        else:
            return
        info = d.get("info_dict") or {}
        # Video and sound often come as two files; the sound is the small one at the end.
        if info.get("vcodec") not in (None, "none") and info.get("acodec") == "none":
            part *= 0.9
        elif self.last > 0 and info.get("vcodec") == "none":
            part = 0.9 + part * 0.1
        item, items = self.item, self.items
        if items == 1 and info.get("n_entries") and info.get("playlist_index"):
            item, items = info["playlist_index"], info["n_entries"]
        self.report((item - 1 + part) / items)


def _base_opts(workdir: str, platform: str | None) -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "outtmpl": os.path.join(workdir, "%(playlist_index|0)s_%(id)s.%(ext)s"),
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


def _video_opts(workdir: str, platform: str | None, quality: int | None = None) -> dict:
    opts = _base_opts(workdir, platform)
    # "res" compares the shorter side, so 1080 also means 1080x1920 for vertical videos.
    # When the user picked a quality, it matters more than the codec.
    sort = [f"res:{quality}", "vcodec:h264"] if quality else ["vcodec:h264", "res:1080"]
    opts.update(
        {
            # Prefer H.264/AAC in MP4 so videos play inline on every Telegram client.
            "format": "bv*+ba/b",
            "format_sort": [*sort, "acodec:aac", "ext:mp4:m4a"],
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
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": str(MP3_KBPS)},
                {"key": "FFmpegMetadata"},
            ],
        }
    )
    return opts


def _file_order(name: str) -> tuple[int, str]:
    index = name.split("_", 1)[0]
    return (int(index) if index.isdigit() else 0, name)


def _collect(workdir: str, info: dict, audio: bool) -> list[MediaFile]:
    entries = info.get("entries") or [info]
    by_id = {str(e.get("id")): e for e in entries if e}
    files = []
    for name in sorted(os.listdir(workdir), key=_file_order):
        path = os.path.join(workdir, name)
        ext = os.path.splitext(name)[1].lower()
        if os.path.getsize(path) > config.max_file_mb * 1024 * 1024:
            raise TooBig()
        meta = by_id.get(os.path.splitext(name)[0].split("_", 1)[-1], info)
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


def _best_photo(entry: dict) -> str | None:
    """URL of the largest picture of a post item."""
    thumbs = [th for th in entry.get("thumbnails") or [] if th.get("url")]
    if thumbs:
        # On a tie, the later one wins: yt-dlp lists thumbnails from worst to best.
        return max(enumerate(thumbs), key=lambda p: ((p[1].get("width") or 0) * (p[1].get("height") or 0), p[0]))[1]["url"]
    return entry.get("thumbnail")


def _download_instagram(url: str, workdir: str, opts: dict, progress: _Progress | None = None) -> dict:
    """Download a post that may contain photos, which yt-dlp alone treats as an error."""
    opts = {**opts, "ignore_no_formats_error": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        post = ydl.extract_info(url, download=False, process=False)
        if post is None:
            raise DownloadFailed("no info")
        if post.get("_type") in ("url", "url_transparent"):
            return ydl.process_ie_result(post, download=True)
        is_album = post.get("entries") is not None
        entries = [e for e in (post["entries"] if is_album else [post]) if e][: opts["playlistend"]]
        shared = {k: post[k] for k in ("title", "uploader", "channel", "extractor", "extractor_key", "webpage_url")
                  if post.get(k)}
        done = []
        for index, item in enumerate(entries, start=1):
            if progress:
                progress.item, progress.items = index, len(entries)
            entry = {**shared, **{k: v for k, v in item.items() if v is not None}}
            if entry.get("formats") or entry.get("url"):
                ydl.params["outtmpl"]["default"] = os.path.join(workdir, f"{index}_%(id)s.%(ext)s")
                done.append(ydl.process_ie_result(entry, download=True))
                continue
            photo = _best_photo(entry)
            if not photo:
                continue
            ext = os.path.splitext(urlparse(photo).path)[1].lower()
            path = os.path.join(workdir, f"{index}_{entry['id']}{ext if ext in PHOTO_EXT else '.jpg'}")
            with ydl.urlopen(photo) as response, open(path, "wb") as f:
                shutil.copyfileobj(response, f)
            if progress:
                progress.item_done()
            done.append(entry)
        return {**shared, "entries": done}


def _download_sync(url: str, audio: bool, quality: int | None = None,
                   progress: ProgressCallback | None = None) -> Result:
    platform = platform_of(url)
    audio = audio or platform in AUDIO_ONLY
    if platform == "ok":
        url = url.replace("://m.ok.ru/", "://ok.ru/", 1)  # yt-dlp only knows the desktop address
    os.makedirs(config.download_dir, exist_ok=True)
    workdir = tempfile.mkdtemp(dir=config.download_dir)
    opts = _audio_opts(workdir, platform) if audio else _video_opts(workdir, platform, quality)
    tracker = _Progress(progress) if progress else None
    if tracker:
        opts["progress_hooks"] = [tracker.hook]
    try:
        if platform == "instagram" and not audio:
            info = _download_instagram(url, workdir, opts, tracker)
        else:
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


async def download(url: str, audio: bool = False, quality: int | None = None,
                   progress: ProgressCallback | None = None) -> Result:
    """`progress` gets numbers from 0 to 1 while downloading. It is called from a worker thread."""
    async with _sem():
        return await asyncio.to_thread(_download_sync, url, audio, quality, progress)


def _selected_size(info: dict) -> int | None:
    """Expected file size of the formats yt-dlp picked, or None if any part is unknown."""
    total = 0
    for f in info.get("requested_formats") or [info]:
        size = f.get("filesize") or f.get("filesize_approx")
        if not size:
            return None
        total += int(size)
    return total


def _matches(info: dict, wanted: int) -> bool:
    """False when the video has no such quality and yt-dlp fell back to another one."""
    sides = [s for s in (info.get("width"), info.get("height")) if s]
    if not sides:
        return False
    # Widescreen films are e.g. 1920x804 and still "1080p", so the longer side counts too.
    long_side = wanted * 16 / 9
    return abs(min(sides) - wanted) <= wanted * 0.1 or abs(max(sides) - long_side) <= long_side * 0.1


def _pick_qualities(raw: dict) -> QualityList:
    """Work out which file each quality button would give, using the same rules as the download."""
    limit = config.max_file_mb * 1024 * 1024
    videos: dict[int, Quality] = {}
    for wanted in QUALITIES:
        with yt_dlp.YoutubeDL(_video_opts("", "youtube", wanted)) as ydl:
            info = ydl.process_ie_result(copy.deepcopy(raw), download=False)
        if not _matches(info, wanted):
            continue
        size = _selected_size(info)
        if size is None or size <= limit:
            videos[wanted] = Quality(wanted, size)
    duration = raw.get("duration")
    mp3_size = int(duration * MP3_KBPS * 1000 / 8) if duration else None
    return QualityList(raw.get("title") or "", list(videos.values()), mp3_size)


def _qualities_sync(url: str) -> QualityList:
    try:
        with yt_dlp.YoutubeDL(_video_opts("", "youtube")) as ydl:
            raw = ydl.extract_info(url, download=False, process=False)
        if raw is None or raw.get("_type", "video") != "video":
            raise DownloadFailed("not a single video")
        return _pick_qualities(raw)
    except DownloadFailed:
        raise
    except Exception as e:  # noqa: BLE001
        raise DownloadFailed(str(e) or repr(e)) from e


async def list_qualities(url: str) -> QualityList:
    async with _sem():
        return await asyncio.to_thread(_qualities_sync, url)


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
