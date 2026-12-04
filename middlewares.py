import time
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

import keyboards as kb
import services
from texts import get_text

TOUCH_INTERVAL = 600  # ثانیه. هر کاربر حداکثر هر ده دقیقه یه بار توی دیتابیس آپدیت میشه


class AccessMiddleware(BaseMiddleware):
    """
    ثبت کاربر، بررسی بن بودن، و بررسی عضویت اجباری.
    ادمین‌ها از عضویت اجباری معاف‌اند.
    """

    def __init__(self) -> None:
        self._touched: dict[int, float] = {}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = getattr(event, "from_user", None)
        if user is None or user.is_bot:
            return await handler(event, data)

        db = data["db"]
        settings = data["settings"]
        bot = data["bot"]
        cache = data["cache"]

        now = time.monotonic()
        if now - self._touched.get(user.id, 0) > TOUCH_INTERVAL:
            await db.upsert_user(user.id, user.username, user.first_name)
            self._touched[user.id] = now

        if user.id in settings.admin_ids:
            return await handler(event, data)

        if await db.is_banned(user.id):
            await _reply(event, await get_text(db, "banned"))
            return None

        if isinstance(event, CallbackQuery) and event.data == "check_join":
            return await handler(event, data)

        missing = await services.missing_channels(bot, db, cache, user.id)
        if missing:
            text = await get_text(db, "join_required")
            markup = kb.join_menu(missing)
            if isinstance(event, CallbackQuery):
                await event.answer()
                if event.message:
                    await event.message.answer(text, reply_markup=markup)
            elif isinstance(event, Message):
                await event.answer(text, reply_markup=markup)
            return None

        return await handler(event, data)


async def _reply(event: TelegramObject, text: str) -> None:
    if isinstance(event, CallbackQuery):
        await event.answer(text, show_alert=True)
    elif isinstance(event, Message):
        await event.answer(text)
