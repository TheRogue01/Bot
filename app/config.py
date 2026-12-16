"""Settings, read from environment variables (see .env.example)."""
import os
from dataclasses import dataclass, field


def _load_dotenv(path: str = ".env") -> None:
    """Read KEY=value lines from .env when running without Docker. Real env vars win."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()


def _ids(value: str) -> set[int]:
    return {int(x) for x in value.replace(" ", "").split(",") if x}


@dataclass(frozen=True)
class Config:
    bot_token: str = os.environ.get("BOT_TOKEN", "")
    admin_ids: set[int] = field(default_factory=lambda: _ids(os.environ.get("ADMIN_IDS", "")))
    # Local Telegram Bot API server, e.g. http://telegram-bot-api:8081 . Empty = official cloud API (50 MB limit).
    bot_api_url: str = os.environ.get("BOT_API_URL", "").rstrip("/")
    # Private channel where the bot uploads files for inline mode (bot must be admin there).
    storage_chat_id: int = int(os.environ.get("STORAGE_CHAT_ID", "0") or 0)
    db_path: str = os.environ.get("DB_PATH", "data/bot.db")
    download_dir: str = os.environ.get("DOWNLOAD_DIR", "downloads")
    cookies_file: str = os.environ.get("COOKIES_FILE", "")
    max_concurrent_downloads: int = int(os.environ.get("MAX_CONCURRENT_DOWNLOADS", "3"))
    rate_limit_seconds: float = float(os.environ.get("RATE_LIMIT_SECONDS", "3"))
    default_lang: str = os.environ.get("DEFAULT_LANG", "uz")

    @property
    def max_file_mb(self) -> int:
        override = os.environ.get("MAX_FILE_MB")
        if override:
            return int(override)
        return 2000 if self.bot_api_url else 50


config = Config()
