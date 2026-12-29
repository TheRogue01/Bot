"""Shazam-style song recognition."""
import asyncio
import logging
import os
import tempfile
import time
from collections import deque
from contextlib import asynccontextmanager

from aiohttp_retry import ExponentialRetry
from shazamio import Shazam
from shazamio.client import HTTPClient
from shazamio.exceptions import RateLimited

log = logging.getLogger(__name__)

SAMPLE_SECONDS = 12
# Where to listen, as a share of the duration. Intros and speech often hide the song, so try a few places.
POSITIONS = (0.4, 0.15, 0.7)
ANSWER_TIMEOUT = 10  # it normally answers within a second

# Measured in December 2026: Shazam answers 3 quick requests from one address and refuses the 4th.
# 10 seconds later it still refused, 30 seconds later it answered again.
BURST = 3
WINDOW = 30
MAX_PAUSE = 600
MAX_WAIT = 45  # how long one person waits for a free slot before we say it's busy

_slots: deque[float] = deque(maxlen=BURST)  # when the latest requests start
_paused_until = float("-inf")
_refusals = 0


class RecognitionBusy(Exception):
    """Shazam refuses or doesn't answer, so we don't know if there is a song."""


@asynccontextmanager
async def shazam_client():
    """shazamio alone repeats a refused request 20 times, which keeps the refusal going."""
    async with HTTPClient(retry_options=ExponentialRetry(attempts=2, statuses={500, 502, 503, 504})) as http:
        yield Shazam(http_client=http)


async def _free_slot(deadline: float) -> None:
    """Wait until Shazam should accept a request. Everyone who uses the bot shares the slots."""
    while True:
        now = time.monotonic()
        start = max(now, _paused_until, _slots[0] + WINDOW if len(_slots) == BURST else now)
        if start > deadline:
            raise RecognitionBusy(f"no free slot for another {start - now:.0f} s")
        _slots.append(start)
        if start > now:
            await asyncio.sleep(start - now)
        if time.monotonic() >= _paused_until:  # refused meanwhile? then wait for the end of that pause
            return


async def _ask(shazam: Shazam, sample: str, deadline: float) -> dict:
    """One question to Shazam. After a refusal everyone pauses, and this question is repeated once."""
    global _paused_until, _refusals
    for last_try in (False, True):
        await _free_slot(deadline)
        try:
            answer = await asyncio.wait_for(shazam.recognize(sample), ANSWER_TIMEOUT)
        except RateLimited as e:
            pause = min(WINDOW * 2 ** _refusals, MAX_PAUSE)
            _refusals += 1
            _paused_until = time.monotonic() + pause
            log.warning("Shazam refused (HTTP 429), pausing for %s s", pause)
            if last_try:
                raise RecognitionBusy("Shazam refused twice (HTTP 429)") from e
        else:
            _refusals = 0
            return answer
    raise AssertionError("unreachable")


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
    """Sample start times. Short clips get fewer samples, because samples that overlap tell nothing new."""
    room = max(duration - SAMPLE_SECONDS, 0)
    if duration < SAMPLE_SECONDS * 2:
        return [round(room / 2, 1)]
    if duration < SAMPLE_SECONDS * 3:
        return [0.0, round(room, 1)]
    return [round(room * p, 1) for p in POSITIONS]


def _song_name(answer: dict) -> str | None:
    track = answer.get("track") or {}
    title, artist = track.get("title"), track.get("subtitle")
    if not title:
        return None
    return f"{artist} - {title}" if artist else title


async def recognize(path: str) -> str | None:
    """Return "Artist - Title" for the song in an audio or video file, or None if there is no match.
    Raises RecognitionBusy if Shazam couldn't be asked."""
    errors: list[Exception] = []
    deadline = time.monotonic() + MAX_WAIT
    fd, sample = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        async with shazam_client() as shazam:
            for start in _starts(await _duration(path)):
                code, _ = await _run("ffmpeg", "-y", "-v", "error", "-ss", str(start), "-t", str(SAMPLE_SECONDS),
                                     "-i", path, "-vn", "-ac", "1", "-ar", "16000", sample)
                if code != 0:
                    log.info("No readable audio in %s", path)
                    return None
                try:
                    answer = await _ask(shazam, sample, deadline)
                except RecognitionBusy:
                    raise
                except Exception as e:  # noqa: BLE001 - one bad answer shouldn't stop the other places
                    log.warning("Shazam didn't answer: %r", e)
                    errors.append(e)
                    if len(errors) == 2:
                        break
                    continue
                if song := _song_name(answer):
                    return song
        if errors:
            raise RecognitionBusy(f"Shazam didn't answer: {errors[0]!r}") from errors[0]  # "no song here" would be wrong if Shazam never answered
        return None
    finally:
        os.unlink(sample)
