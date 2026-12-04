import asyncio
import logging

from aiogram import F, Router
from aiogram.filters import BaseFilter, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message, TelegramObject

import keyboards as kb
import services
from config import Settings
from db import Database
from texts import DEFAULTS, get_text

log = logging.getLogger(__name__)
router = Router(name="admin")
_bg_tasks: set[asyncio.Task] = set()


class IsAdmin(BaseFilter):
    async def __call__(self, event: TelegramObject, settings: Settings) -> bool:
        user = getattr(event, "from_user", None)
        return user is not None and user.id in settings.admin_ids


router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())


class AdminFlow(StatesGroup):
    bc_wait = State()
    bc_confirm = State()
    fc_add = State()
    ban_wait = State()
    text_wait = State()


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)


# ---------- menu ----------

@router.message(Command("admin"))
async def admin_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("پنل مدیریت", reply_markup=kb.admin_menu())


@router.message(Command("cancel"))
@router.callback_query(F.data == "adm:cancel")
async def admin_cancel(event: Message | CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if isinstance(event, CallbackQuery):
        await event.answer()
        await event.message.answer("لغو شد.", reply_markup=kb.admin_menu())
    else:
        await event.answer("لغو شد.", reply_markup=kb.admin_menu())


@router.callback_query(F.data == "adm:stats")
async def admin_stats(callback: CallbackQuery, db: Database) -> None:
    s = await db.stats()
    text = (
        f"کل کاربرها: {s['users']}\n"
        f"فعال ۲۴ ساعت اخیر: {s['active_day']}\n"
        f"فعال ۷ روز اخیر: {s['active_week']}\n"
        f"بلاک کرده‌ها: {s['blocked']}\n"
        f"مسدود شده‌ها: {s['banned']}\n"
        f"کانال‌های اجباری: {s['required']}\n"
        f"کانال‌های ثبت‌شده توسط کاربرها: {s['user_channels']}"
    )
    await callback.answer()
    await callback.message.answer(text, reply_markup=kb.admin_menu())


# ---------- broadcast ----------

@router.callback_query(F.data == "adm:bc")
async def bc_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminFlow.bc_wait)
    await callback.answer()
    await callback.message.answer("پیامی که می‌خوای برای همه فرستاده بشه رو بفرست. هر نوع پیامی قبوله. انصراف: /cancel")


@router.message(AdminFlow.bc_wait)
async def bc_received(message: Message, state: FSMContext) -> None:
    await state.update_data(src_chat=message.chat.id, src_msg=message.message_id)
    await state.set_state(AdminFlow.bc_confirm)
    await message.answer("همین پیام برای همه کاربرهای فعال فرستاده بشه؟", reply_markup=kb.confirm("adm:bc_go"))


@router.callback_query(AdminFlow.bc_confirm, F.data == "adm:bc_go")
async def bc_go(callback: CallbackQuery, state: FSMContext, db: Database, bot, settings: Settings) -> None:
    data = await state.get_data()
    await state.clear()
    await callback.answer("ارسال شروع شد.")
    _spawn(_run_broadcast(bot, db, settings, callback.from_user.id, data["src_chat"], data["src_msg"]))


async def _run_broadcast(bot, db: Database, settings: Settings, admin_id: int, src_chat: int, src_msg: int) -> None:
    result = await services.broadcast(bot, db, src_chat, src_msg, settings.broadcast_rate)
    await bot.send_message(
        admin_id,
        f"ارسال همگانی تموم شد.\nرسیده: {result['sent']}\nناموفق: {result['failed']}\nبلاک کرده: {result['blocked']}",
    )


# ---------- forced join channels ----------

@router.callback_query(F.data == "adm:fc")
async def fc_list(callback: CallbackQuery, db: Database) -> None:
    channels = await db.list_required_channels()
    await callback.answer()
    text = "کانال‌های اجباری:" if channels else "هنوز کانال اجباری ثبت نشده."
    await callback.message.answer(text, reply_markup=kb.required_channels_menu(channels))


@router.callback_query(F.data == "adm:fc_add")
async def fc_add_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminFlow.fc_add)
    await callback.answer()
    await callback.message.answer(
        "یه پیام از کانال فوروارد کن، یا @username یا آیدی عددی‌اش رو بفرست. "
        "ربات باید توی کانال ادمین باشه. انصراف: /cancel"
    )


@router.message(AdminFlow.fc_add)
async def fc_add_received(message: Message, state: FSMContext, db: Database) -> None:
    try:
        chat = await services.resolve_chat(message.bot, message)
    except ValueError as e:
        await message.answer(str(e))
        return

    if not await services.bot_can_post(message.bot, chat.id):
        await message.answer("ربات توی این کانال ادمین نیست.")
        return

    link = await services.invite_link(message.bot, chat)
    if link is None:
        await message.answer("ربات نتونست لینک دعوت بسازه. دسترسی «دعوت کاربر» رو بهش بده.")
        return

    await db.add_required_channel(chat.id, chat.title or str(chat.id), link)
    await state.clear()
    await message.answer(f"کانال {chat.title or chat.id} به لیست اجباری اضافه شد.", reply_markup=kb.admin_menu())


@router.callback_query(F.data.startswith("adm:fc_del:"))
async def fc_del(callback: CallbackQuery, db: Database) -> None:
    chat_id = int(callback.data.rsplit(":", 1)[1])
    await db.remove_required_channel(chat_id)
    channels = await db.list_required_channels()
    await callback.answer("حذف شد.")
    await callback.message.edit_reply_markup(reply_markup=kb.required_channels_menu(channels))


# ---------- ban / unban ----------

@router.callback_query(F.data == "adm:ban")
async def ban_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminFlow.ban_wait)
    await callback.answer()
    await callback.message.answer("آیدی عددی کاربر رو بفرست. اگه مسدود باشه آزاد میشه، وگرنه مسدود میشه.")


@router.message(AdminFlow.ban_wait)
async def ban_received(message: Message, state: FSMContext, db: Database) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("فقط آیدی عددی بفرست.")
        return
    uid = int(raw)
    currently_banned = await db.is_banned(uid)
    await db.set_banned(uid, not currently_banned)
    await state.clear()
    await message.answer(
        "کاربر آزاد شد." if currently_banned else "کاربر مسدود شد.",
        reply_markup=kb.admin_menu(),
    )


# ---------- editable texts ----------

@router.callback_query(F.data == "adm:texts")
async def texts_menu(callback: CallbackQuery) -> None:
    await callback.answer()
    await callback.message.answer("کدوم متن رو می‌خوای عوض کنی؟", reply_markup=kb.text_keys_menu())


@router.callback_query(F.data.startswith("adm:txt:"))
async def text_pick(callback: CallbackQuery, state: FSMContext, db: Database) -> None:
    key = callback.data.split(":", 2)[2]
    if key not in DEFAULTS:
        await callback.answer("نامعتبره.", show_alert=True)
        return
    await state.set_state(AdminFlow.text_wait)
    await state.update_data(key=key)
    current = await get_text(db, key)
    await callback.answer()
    await callback.message.answer(
        f"متن فعلی:\n\n{current}\n\n"
        "متن جدید رو بفرست. اگه جای نام کاربر لازمه، {name} رو بذار. "
        "برای برگشت به متن اصلی /reset رو بفرست."
    )


@router.message(AdminFlow.text_wait)
async def text_received(message: Message, state: FSMContext, db: Database) -> None:
    data = await state.get_data()
    await state.clear()
    key = data["key"]
    value = "" if (message.text or "").strip() == "/reset" else (message.text or "")
    await db.set_setting(f"text:{key}", value)
    await message.answer("ذخیره شد.", reply_markup=kb.admin_menu())
