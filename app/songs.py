"""Backup source for songs. YouTube often refuses servers; then the same song is looked up on SoundCloud."""
import asyncio
import logging
import re
import time
from collections import OrderedDict

import yt_dlp

from .downloader import DownloadFailed, Result, TooBig, Track, download, search_music

log = logging.getLogger(__name__)

# YouTube address -> the song behind it, for songs people picked from a list.
_known: OrderedDict[str, tuple[str, int]] = OrderedDict()

_by_name: OrderedDict[str, Track] = OrderedDict()  # chart and recognized songs that were looked up before

_EXTRAS = re.compile(r"\([^)]*\)|\[[^\]]*\]|\b(?:feat|ft)\b.*", re.IGNORECASE)
# Changed versions of a song. Skipped unless the person asked for one.
_VARIANT = re.compile(r"slowed|sped|speed|remix|rmx|mashup|nightcore|bass|reverb|cover|karaoke|instrumental|edit|mix\b"
                      r"|минус|ремикс", re.IGNORECASE)
_PREVIEW_SECONDS = 31  # SoundCloud gives only 30 seconds of some paid songs


def full_name(track: Track) -> str:
    """Titles without an artist get the channel's name, so another artist's song isn't taken for this one."""
    if re.search(r"\s[-–—|]\s", track.title):
        return track.title
    artist = re.sub(r"\s*-\s*Topic$|VEVO$", "", track.uploader)
    return f"{artist} - {track.title}" if artist else track.title


def remember(tracks: list[Track], name: str | None = None) -> None:
    for tr in tracks:
        _known[tr.video_id] = (name or full_name(tr), tr.duration)
        _known.move_to_end(tr.video_id)
    while len(_known) > 5000:
        _known.popitem(last=False)


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower().replace("'", "")))


def pick(title: str, duration: int, found: list[dict]) -> list[str]:
    """Addresses of the same song in SoundCloud results. Empty when unsure: no song beats a wrong one."""
    good = []
    base = _EXTRAS.sub(" ", title)
    wanted = _words(base) or _words(title)
    for e in found:
        name = f"{e.get('title') or ''} {e.get('uploader') or ''}"
        seconds = e.get("duration") or 0
        if seconds <= _PREVIEW_SECONDS or (duration and abs(seconds - duration) > 10):
            continue
        if _VARIANT.search(name) and not _VARIANT.search(title):
            continue
        if len(wanted & _words(name)) >= 0.75 * len(wanted):
            good.append(e["url"])
    return good


def _search(query: str) -> list[dict]:
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": True}) as ydl:
        return [e for e in ydl.extract_info(f"scsearch20:{query}", download=False).get("entries") or [] if e]


def address(track_id: str) -> str:
    """The page of a song picked from a list. SoundCloud ids start with ~, which YouTube ids never contain."""
    if track_id.startswith("~"):
        return f"https://api.soundcloud.com/tracks/{track_id[1:]}"
    return f"https://www.youtube.com/watch?v={track_id}"


async def search(query: str, limit: int) -> list[Track]:
    """Songs from YouTube, or from SoundCloud when YouTube's search doesn't work."""
    if limit == 1 and (known_track := _by_name.get(query)):
        return [known_track]
    for attempt in range(2):
        try:
            tracks = await search_music(query, limit=limit)
            remember(tracks)
            if limit == 1 and tracks:
                _by_name[query] = tracks[0]
                while len(_by_name) > 2000:
                    _by_name.popitem(last=False)
            return tracks
        except Exception as e:  # noqa: BLE001
            log.warning("YouTube search failed (attempt %d) for %s: %s", attempt + 1, query, e)
    found = await asyncio.to_thread(_search, query)
    return [Track(f"~{e['id']}", e.get("title") or "?", e.get("uploader") or "", int(e["duration"]))
            for e in found if e.get("id") and (e.get("duration") or 0) > _PREVIEW_SECONDS][:limit]


HEAD_START = 8  # seconds YouTube gets before SoundCloud is asked too; it normally needs less than 5
_REFUSED = re.compile(r"not a bot|HTTP Error 4(?:03|29)|try again later", re.IGNORECASE)
_REFUSED_FOR = 600
_refused_at = float("-inf")


def _clean_up(task: asyncio.Task) -> None:
    """The slower source finished after the song was sent."""
    if not task.cancelled() and not task.exception() and task.result():
        task.result().cleanup()


async def fetch(url: str, progress=None) -> Result:
    """A song from YouTube or, when YouTube is slow or refuses, from SoundCloud. The first one ready wins."""
    global _refused_at
    song = _known.get(url.rsplit("v=", 1)[-1])
    youtube = asyncio.create_task(download(url, audio=True, song=True, progress=progress))
    if song is None:
        return await youtube
    just_refused = time.monotonic() - _refused_at < _REFUSED_FOR
    await asyncio.wait({youtube}, timeout=0 if just_refused else HEAD_START)
    if youtube.done() and not youtube.exception():
        return youtube.result()
    soundcloud = asyncio.create_task(from_soundcloud(*song, progress))
    running, winner = {youtube, soundcloud}, None
    try:
        while running and winner is None:
            done, running = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if task is youtube and task.exception():
                    if _REFUSED.search(str(task.exception())):
                        _refused_at = time.monotonic()
                elif winner is None and task.result():
                    winner = task
    finally:
        for task in (youtube, soundcloud):
            if task is not winner:
                task.add_done_callback(_clean_up)
    if winner is None:
        raise youtube.exception()
    if winner is soundcloud:
        log.info("Song for %s came from SoundCloud", url)
    return winner.result()


async def from_soundcloud(title: str, duration: int, progress=None) -> Result | None:
    query = " ".join(_EXTRAS.sub(" ", title).split()) or title
    try:
        choices = pick(title, duration, await asyncio.to_thread(_search, query))
    except Exception as e:  # noqa: BLE001 - the backup failing must not hide the first error
        log.warning("SoundCloud search failed for %s: %s", title, e)
        return None
    for url in choices[:4]:  # some copies are locked, others play fine
        try:
            return await download(url, audio=True, song=True, progress=progress)
        except (DownloadFailed, TooBig) as e:
            log.info("SoundCloud copy %s failed: %s", url, e)
    return None
