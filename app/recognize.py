"""Shazam-style song recognition."""
import asyncio
import logging
import os
import tempfile

from shazamio import Shazam

log = logging.getLogger(__name__)

SAMPLE_SECONDS = 12
# Where to listen, as a share of the duration. Intros and speech often hide the song, so try a few places.
POSITIONS = (0.4, 0.15, 0.7)
ANSWER_TIMEOUT = 20


async def _run(*args: str) -> tuple[int, bytes]:
    proc = await asyncio.create_subprocess_exec(
        *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    out, _ = await proc.communicate()
    return proc.returncode, out


async def _duration(path: str) -> float:
    code, out = await _run("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path)
    try:
        return float(out.decode().strip()) if code == 0 else 0.0
    except ValueError:
        return 0.0


def _starts(duration: float) -> list[float]:
    """Sample start times. Short clips are heard once, from the beginning."""
    if duration <= SAMPLE_SECONDS * 1.5:
        return [0.0]
    return [round((duration - SAMPLE_SECONDS) * p, 1) for p in POSITIONS]


def _song_name(answer: dict) -> str | None:
    track = answer.get("track") or {}
    title, artist = track.get("title"), track.get("subtitle")
    if not title:
        return None
    return f"{artist} - {title}" if artist else title


async def recognize(path: str) -> str | None:
    """Return "Artist - Title" for the song in an audio or video file, or None if there is no match."""
    error: Exception | None = None
    fd, sample = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        async with Shazam() as shazam:
            for start in _starts(await _duration(path)):
                code, _ = await _run("ffmpeg", "-y", "-v", "error", "-ss", str(start), "-t", str(SAMPLE_SECONDS),
                                     "-i", path, "-vn", "-ac", "1", "-ar", "16000", sample)
                if code != 0:
                    log.info("No readable audio in %s", path)
                    return None
                try:
                    answer = await asyncio.wait_for(shazam.recognize(sample), ANSWER_TIMEOUT)
                except Exception as e:  # noqa: BLE001 - one bad answer shouldn't stop the other places
                    log.info("Shazam didn't answer: %r", e)
                    error = e
                    continue
                if song := _song_name(answer):
                    return song
        if error:
            raise error  # "no song here" would be wrong if Shazam never answered
        return None
    finally:
        os.unlink(sample)
