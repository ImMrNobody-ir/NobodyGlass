import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    bot_token: str
    admin_ids: frozenset[int]
    db_path: str
    broadcast_rate: int
    membership_cache_ttl: int


def load_settings() -> Settings:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("BOT_TOKEN تنظیم نشده.")

    raw_admins = os.getenv("ADMIN_IDS", "")
    admin_ids = frozenset(int(x) for x in raw_admins.replace(" ", "").split(",") if x)

    return Settings(
        bot_token=token,
        admin_ids=admin_ids,
        db_path=os.getenv("DB_PATH", "data/bot.sqlite3"),
        broadcast_rate=int(os.getenv("BROADCAST_RATE", "20")),
        membership_cache_ttl=int(os.getenv("MEMBERSHIP_CACHE_TTL", "120")),
    )
