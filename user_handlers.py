import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

import keyboards as kb
import services
from db import Database
from texts import get_text

log = logging.getLogger(__name__)
router = Router(name="user")


class Draft(StatesGroup):
    content = State()
    buttons = State()
    ready = State()
    add_channel = State()


@router.message(CommandStart())
async def on_start(message: Message, state: FSMContext, db: Database) -> None:
    await state.clear()
    name = message.from_user.first_name or ""
    await message.answer(await get_text(db, "welcome", name=name), reply_markup=kb.user_menu())


@router.message(Command("help"))
@router.message(F.text == kb.BTN_HELP)
async def on_help(message: Message, db: Database) -> None:
    await message.answer(await get_text(db, "help"))


@router.message(Command("cancel"))
@router.message(F.text == kb.BTN_CANCEL)
async def on_cancel(message: Message, state: FSMContext, db: Database) -> None:
    await state.clear()
    await message.answer(await get_text(db, "cancelled"), reply_markup=kb.user_menu())


@router.message(F.text == kb.BTN_NEW_POST)
async def on_new_post(message: Message, state: FSMContext, db: Database) -> None:
    await state.set_state(Draft.content)
    await message.answer(await get_text(db, "send_content"), reply_markup=kb.cancel_menu())


@router.message(Draft.content)
async def on_content(message: Message, state: FSMContext, db: Database) -> None:
    await state.update_data(src_chat=message.chat.id, src_msg=message.message_id)
    await state.set_state(Draft.buttons)
    await message.answer(await get_text(db, "send_buttons"))


@router.message(Draft.buttons)
async def on_buttons(message: Message, state: FSMContext, db: Database) -> None:
    text = (message.text or "").strip()
    rows: list[list[dict]] = []

    if text != "/skip":
        try:
            rows = services.parse_buttons(text)
        except ValueError as e:
            await message.answer(await get_text(db, "bad_buttons", error=str(e)))
            return

    await state.update_data(rows=rows)
    data = await state.get_data()
    await state.set_state(Draft.ready)

    # پیش‌نمایش: همون پست با دکمه‌های رنگی
    await message.bot.copy_message(
        chat_id=message.chat.id,
        from_chat_id=data["src_chat"],
        message_id=data["src_msg"],
        reply_markup=kb.post_markup(rows),
    )
    channels = await db.list_user_channels(message.from_user.id)
    await message.answer(await get_text(db, "preview"), reply_markup=kb.publish_menu(channels))


@router.callback_query(Draft.ready, F.data.startswith("pub:"))
async def on_publish(callback: CallbackQuery, state: FSMContext, db: Database) -> None:
    chat_id = int(callback.data.split(":", 1)[1])
    data = await state.get_data()

    if "src_msg" not in data:
        await callback.answer(await get_text(db, "expired"), show_alert=True)
        return
    if not await db.get_user_channel(callback.from_user.id, chat_id):
        await callback.answer("این کانال متعلق به تو نیست.", show_alert=True)
        return

    try:
        await callback.bot.copy_message(
            chat_id=chat_id,
            from_chat_id=data["src_chat"],
            message_id=data["src_msg"],
            reply_markup=kb.post_markup(data.get("rows", [])),
        )
    except (TelegramBadRequest, TelegramForbiddenError) as e:
        await callback.answer()
        await callback.message.answer(await get_text(db, "publish_failed", error=str(e)))
        return

    await state.clear()
    await callback.answer()
    await callback.message.answer(await get_text(db, "published"), reply_markup=kb.user_menu())


@router.message(F.text == kb.BTN_MY_CHANNELS)
async def on_my_channels(message: Message, db: Database) -> None:
    channels = await db.list_user_channels(message.from_user.id)
    text = "کانال‌هایی که ثبت کردی:" if channels else await get_text(db, "no_channels")
    await message.answer(text, reply_markup=kb.my_channels_menu(channels))


@router.callback_query(F.data == "addch")
async def on_add_channel_button(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(Draft.add_channel)
    await callback.answer()
    await callback.message.answer(
        "یه پیام از کانالت فوروارد کن، یا @username یا آیدی عددی‌اش رو بفرست.",
        reply_markup=kb.cancel_menu(),
    )


@router.message(Draft.add_channel)
async def on_channel_received(message: Message, state: FSMContext, db: Database) -> None:
    try:
        chat = await services.resolve_chat(message.bot, message)
    except ValueError as e:
        await message.answer(str(e))
        return

    if not await services.bot_can_post(message.bot, chat.id):
        await message.answer("ربات باید توی این کانال ادمین باشه و اجازه ارسال پیام داشته باشه.")
        return
    if not await services.user_is_admin(message.bot, chat.id, message.from_user.id):
        await message.answer("تو باید ادمین همین کانال باشی.")
        return

    title = chat.title or str(chat.id)
    await db.add_user_channel(message.from_user.id, chat.id, title)
    await state.clear()
    await message.answer(await get_text(db, "channel_added", title=title), reply_markup=kb.user_menu())


@router.callback_query(F.data.startswith("delch:"))
async def on_remove_channel(callback: CallbackQuery, db: Database) -> None:
    chat_id = int(callback.data.split(":", 1)[1])
    await db.remove_user_channel(callback.from_user.id, chat_id)
    channels = await db.list_user_channels(callback.from_user.id)
    await callback.answer("حذف شد.")
    await callback.message.edit_reply_markup(reply_markup=kb.my_channels_menu(channels))


@router.callback_query(F.data == "check_join")
async def on_check_join(callback: CallbackQuery, db: Database, bot, cache) -> None:
    missing = await services.missing_channels(bot, db, cache, callback.from_user.id)
    if missing:
        await callback.answer(await get_text(db, "join_still_missing"), show_alert=True)
        return
    await callback.answer(await get_text(db, "join_ok"))
    await callback.message.answer(
        await get_text(db, "welcome", name=callback.from_user.first_name or ""),
        reply_markup=kb.user_menu(),
    )
