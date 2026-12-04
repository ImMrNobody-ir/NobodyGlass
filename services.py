import asyncio
import logging
import re
import time

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import Chat, Message

from db import Database

log = logging.getLogger(__name__)

# رنگ‌ها به مقدار style در Bot API
COLORS: dict[str, str] = {
    "آبی": "primary",
    "blue": "primary",
    "سبز": "success",
    "green": "success",
    "قرمز": "danger",
    "red": "danger",
}

_URL_RE = re.compile(r"^(https?://|tg://)\S+$")
MAX_ROWS = 12
MAX_PER_ROW = 4


class MembershipCache:
    """فقط نتیجه‌ی «عضو هست» کش میشه. «عضو نیست» همیشه دوباره چک میشه."""

    def __init__(self, ttl: int) -> None:
        self.ttl = ttl
        self._ok: dict[int, float] = {}

    def is_member(self, user_id: int) -> bool:
        exp = self._ok.get(user_id)
        return exp is not None and exp > time.monotonic()

    def mark_member(self, user_id: int) -> None:
        self._ok[user_id] = time.monotonic() + self.ttl


def _normalize_url(url: str) -> str:
    if url.startswith(("t.me/", "telegram.me/")):
        url = "https://" + url
    elif url.startswith("@"):
        url = "https://t.me/" + url[1:]
    if not _URL_RE.match(url):
        raise ValueError(f"لینک «{url}» معتبر نیست.")
    return url


def parse_buttons(raw: str) -> list[list[dict]]:
    """
    فرمت هر دکمه: متن | لینک | رنگ
    هر خط یک ردیفه. دکمه‌های یک ردیف با || جدا میشن.
    """
    rows: list[list[dict]] = []
    for line_no, line in enumerate(raw.strip().splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        row: list[dict] = []
        for part in line.split("||"):
            pieces = [p.strip() for p in part.split("|")]
            if len(pieces) != 3:
                raise ValueError(f"خط {line_no}: باید به شکل «متن | لینک | رنگ» باشه.")
            text, url, color = pieces
            if not text or len(text) > 64:
                raise ValueError(f"خط {line_no}: متن دکمه باید بین ۱ تا ۶۴ کاراکتر باشه.")
            style = None
            if color:
                style = COLORS.get(color.lower()) or COLORS.get(color)
                if style is None:
                    raise ValueError(f"خط {line_no}: رنگ «{color}» شناخته نشد. آبی، سبز یا قرمز بنویس.")
            row.append({"text": text, "url": _normalize_url(url), "style": style})
        if len(row) > MAX_PER_ROW:
            raise ValueError(f"خط {line_no}: توی هر ردیف حداکثر {MAX_PER_ROW} دکمه می‌شه.")
        rows.append(row)

    if not rows:
        raise ValueError("هیچ دکمه‌ای پیدا نشد.")
    if len(rows) > MAX_ROWS:
        raise ValueError(f"حداکثر {MAX_ROWS} ردیف می‌شه.")
    return rows


async def resolve_chat(bot: Bot, message: Message) -> Chat:
    """کانال رو از روی پیام فوروارد شده یا @username یا آیدی عددی پیدا می‌کنه."""
    origin = getattr(message, "forward_origin", None)
    chat = getattr(origin, "chat", None) or getattr(message, "forward_from_chat", None)

    if chat is None:
        raw = (message.text or "").strip()
        if not raw:
            raise ValueError("یه پیام از کانال فوروارد کن یا آیدی‌اش رو بفرست.")
        if raw.lstrip("-").isdigit():
            ref: int | str = int(raw)
        else:
            ref = raw if raw.startswith("@") else "@" + raw.rstrip("/").split("/")[-1]
        try:
            chat = await bot.get_chat(ref)
        except TelegramBadRequest:
            raise ValueError("این کانال پیدا نشد. آیدی یا لینکش رو دوباره چک کن.")

    if chat.type not in ("channel", "supergroup"):
        raise ValueError("این یه کانال یا گروه نیست.")
    return chat


async def bot_can_post(bot: Bot, chat_id: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id, bot.id)
    except TelegramBadRequest:
        return False
    if member.status == "creator":
        return True
    return member.status == "administrator" and getattr(member, "can_post_messages", None) is not False


async def user_is_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except TelegramBadRequest:
        return False
    return member.status in ("creator", "administrator")


async def invite_link(bot: Bot, chat: Chat) -> str | None:
    if chat.username:
        return f"https://t.me/{chat.username}"
    try:
        return await bot.export_chat_invite_link(chat.id)
    except (TelegramBadRequest, TelegramForbiddenError):
        return None


async def missing_channels(bot: Bot, db: Database, cache: MembershipCache, user_id: int) -> list:
    if cache.is_member(user_id):
        return []

    missing = []
    for ch in await db.list_required_channels():
        try:
            member = await bot.get_chat_member(ch["chat_id"], user_id)
        except TelegramBadRequest as e:
            # اگه ربات توی اون کانال ادمین نباشه، کاربر رو قفل نمی‌کنیم
            log.warning("membership check failed for %s: %s", ch["chat_id"], e)
            continue
        if member.status in ("left", "kicked"):
            missing.append(ch)

    if not missing:
        cache.mark_member(user_id)
    return missing


async def broadcast(bot: Bot, db: Database, from_chat_id: int, message_id: int, rate: int) -> dict[str, int]:
    """
    کپی پیام به همه کاربرهای فعال، با سرعت محدود.
    وقتی تلگرام بگه زیاد فرستادی، صبر می‌کنه و دوباره امتحان می‌کنه.
    """
    result = {"sent": 0, "failed": 0, "blocked": 0}
    pause = 1 / max(rate, 1)

    async for uid in db.iter_user_ids():
        for _ in range(2):
            try:
                await bot.copy_message(chat_id=uid, from_chat_id=from_chat_id, message_id=message_id)
                result["sent"] += 1
                break
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after + 1)
            except TelegramForbiddenError:
                result["blocked"] += 1
                await db.mark_blocked(uid)
                break
            except TelegramBadRequest:
                result["failed"] += 1
                break
            except Exception:
                log.exception("broadcast to %s failed", uid)
                result["failed"] += 1
                break
        else:
            result["failed"] += 1
        await asyncio.sleep(pause)

    return result
