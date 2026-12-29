"""Most popular songs by country, from Shazam."""
import asyncio
import csv
import io
import logging
import time

import shazamio.api
from shazamio import Shazam
from shazamio.schemas.charts import ChartTrack

log = logging.getLogger(__name__)

PLACES = {"UZ": "🇺🇿", "RU": "🇷🇺", "KZ": "🇰🇿", "TR": "🇹🇷", "US": "🇺🇸", "WW": "🌍"}
SIZE = 50
KEEP = 6 * 3600

_cache: dict[str, tuple[float, list[str]]] = {}
_lock = asyncio.Lock()


def parse_chart(text: str) -> list[ChartTrack]:
    """Shazam sometimes writes broken quotes in a title, which splits it into too many columns. shazamio then
    drops the whole chart, so this reads such a row as well as it can and skips it if there's nothing usable."""
    songs = []
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 3 or not row[0].strip().isdigit():
            continue  # the lines above the chart
        artist, title = row[1].strip(), ",".join(row[2:]).strip()
        if len(row) > 3:
            title = title.replace('"', "")
        if artist and title:
            songs.append(ChartTrack(rank=int(row[0]), artist=artist, title=title))
    return songs


shazamio.api.parse_chart_csv = parse_chart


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
