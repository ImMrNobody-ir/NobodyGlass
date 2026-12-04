import asyncio
import logging

from aiogram import Bot, Dispatcher

import admin_handlers
import user_handlers
from config import load_settings
from db import Database
from middlewares import AccessMiddleware
from services import MembershipCache


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    settings = load_settings()

    db = Database(settings.db_path)
    await db.connect()

    bot = Bot(token=settings.bot_token)
    dp = Dispatcher()
    dp.workflow_data.update(
        db=db,
        settings=settings,
        cache=MembershipCache(settings.membership_cache_ttl),
    )

    access = AccessMiddleware()
    dp.message.outer_middleware(access)
    dp.callback_query.outer_middleware(access)

    dp.include_routers(admin_handlers.router, user_handlers.router)

    try:
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
