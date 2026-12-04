from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from texts import DEFAULTS, LABELS

BTN_NEW_POST = "ساخت پست"
BTN_MY_CHANNELS = "کانال‌های من"
BTN_HELP = "راهنما"
BTN_CANCEL = "انصراف"


def user_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_NEW_POST)],
            [KeyboardButton(text=BTN_MY_CHANNELS), KeyboardButton(text=BTN_HELP)],
        ],
        resize_keyboard=True,
    )


def cancel_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=BTN_CANCEL)]], resize_keyboard=True)


def post_markup(rows: list[list[dict]]) -> InlineKeyboardMarkup | None:
    if not rows:
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=b["text"], url=b["url"], style=b["style"])
                for b in row
            ]
            for row in rows
        ]
    )


def publish_menu(channels) -> InlineKeyboardMarkup:
    buttons = [
        [InlineKeyboardButton(text=f"انتشار در {c['title']}", callback_data=f"pub:{c['chat_id']}")]
        for c in channels
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons or [[InlineKeyboardButton(text="کانال اضافه کن", callback_data="addch")]])


def my_channels_menu(channels) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=f"حذف {c['title']}", callback_data=f"delch:{c['chat_id']}")]
        for c in channels
    ]
    rows.append([InlineKeyboardButton(text="افزودن کانال", callback_data="addch")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def join_menu(channels) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=c["title"] or "کانال", url=c["link"])]
        for c in channels
        if c["link"]
    ]
    rows.append([InlineKeyboardButton(text="بررسی عضویت", callback_data="check_join")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="آمار", callback_data="adm:stats")],
            [InlineKeyboardButton(text="ارسال همگانی", callback_data="adm:bc")],
            [InlineKeyboardButton(text="کانال‌های اجباری", callback_data="adm:fc")],
            [InlineKeyboardButton(text="مسدود / آزاد کردن کاربر", callback_data="adm:ban")],
            [InlineKeyboardButton(text="ویرایش متن‌ها", callback_data="adm:texts")],
        ]
    )


def required_channels_menu(channels) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="افزودن کانال اجباری", callback_data="adm:fc_add")]]
    rows += [
        [InlineKeyboardButton(text=f"حذف {c['title']}", callback_data=f"adm:fc_del:{c['chat_id']}")]
        for c in channels
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def text_keys_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=LABELS[key], callback_data=f"adm:txt:{key}")]
            for key in LABELS
            if key in DEFAULTS
        ]
    )


def confirm(yes_callback: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="بله، بفرست", callback_data=yes_callback)],
            [InlineKeyboardButton(text="نه", callback_data="adm:cancel")],
        ]
    )
