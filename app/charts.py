"""Most popular songs by country, from Shazam."""
import asyncio
import logging
import time

from shazamio import Shazam

log = logging.getLogger(__name__)

PLACES = {"UZ": "🇺🇿", "RU": "🇷🇺", "KZ": "🇰🇿", "TR": "🇹🇷", "US": "🇺🇸", "WW": "🌍"}
SIZE = 50
KEEP = 6 * 3600

_cache: dict[str, tuple[float, list[str]]] = {}
_lock = asyncio.Lock()


async def top_songs(place: str) -> list[str]:
    """["Artist - Title", ...], best first. An old list is better than none if Shazam doesn't answer."""
    async with _lock:
        saved = _cache.get(place)
        if saved and time.time() - saved[0] < KEEP:
            return saved[1]
        try:
            shazam = Shazam()
            try:
                chart = await asyncio.wait_for(
                    shazam.top_world_tracks(limit=SIZE) if place == "WW"
                    else shazam.top_country_tracks(place, limit=SIZE), 20)
            finally:
                await shazam.close()
            songs = [f"{row.artist} - {row.title}" for row in chart]
        except Exception:  # noqa: BLE001
            log.exception("Chart %s failed", place)
            return saved[1] if saved else []
        if songs:
            _cache[place] = (time.time(), songs)
        return songs
