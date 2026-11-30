# -*- coding: utf-8 -*-
from __future__ import annotations

import logging
import random
import re
import secrets

from aiogram import F, Router
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from config import SUPER_ADMIN_ID
from database import connect, now, transaction
from utils import answer_callback, esc, safe_int

router = Router()
logger = logging.getLogger("femboy_bot.dungeons")

# Обычные вероятности. Обучающий уровень E появляется
# только вручную или во время массового обучения.
DUNGEON_WEIGHTS = {
    "D": 15,
    "C": 45,
    "B": 25,
    "A": 15,
}

DUNGEON_INFO = {
    "E": {
        "title": "Обучающий данж",
        "difficulty": "Обучение",
        "lives": 0,
        "reward": "Минимальная",
    },
    "D": {
        "title": "Лёгкий данж",
        "difficulty": "Лёгкая",
        "lives": 0,
        "reward": "Небольшая",
    },
    "C": {
        "title": "Средний данж",
        "difficulty": "Средняя",
        "lives": 5,
        "reward": "Хорошая",
    },
    "B": {
        "title": "Сложный данж",
        "difficulty": "Сложная",
        "lives": 3,
        "reward": "Крутая",
    },
    "A": {
        "title": "Хардкорный данж",
        "difficulty": "Хардкор",
        "lives": 1,
        "reward": "Лучшая",
    },
}


def dungeon_keyboard(dungeon_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="⚔️ Войти",
                    callback_data=f"dungeon:join:{dungeon_id}",
                ),
                InlineKeyboardButton(
                    text="👥 Состав",
                    callback_data=f"dungeon:members:{dungeon_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🎒 Снаряжение",
                    callback_data=f"dungeon:gear:{dungeon_id}",
                )
            ],
        ]
    )


def dungeon_card_text(
    difficulty: str,
    members: int = 0,
    slots: int = 1,
) -> str:
    info = DUNGEON_INFO[difficulty]
    lives = "Безлимитно" if info["lives"] == 0 else str(info["lives"])

    return (
        f"🏰✨ <b>{esc(info['title'])}</b> ✨🏰\n\n"
        f"🛡 Сложность: <b>{esc(info['difficulty'])}</b>\n"
        f"👥 Игроки: <b>{members}/{slots}</b>\n"
        f"❤️ Жизни: <b>{lives}</b>\n"
        f"🎁 Награда: <b>{esc(info['reward'])}</b>\n\n"
        "Выбери действие:"
    )


async def post_dungeon(
    message: Message,
    difficulty: str,
    *,
    slots: int = 1,
) -> str | None:
    difficulty = difficulty.upper()
    if difficulty not in DUNGEON_INFO:
        return None

    current_time = now()
    dungeon_id = secrets.token_hex(8)
    slots = max(1, min(4, slots))

    async with transaction() as db:
        await db.execute(
            """
            INSERT INTO dungeon_runs(
                dungeon_id, chat_id, difficulty, status,
                slots, created_at, expires_at
            )
            VALUES (?, ?, ?, 'lobby', ?, ?, ?)
            """,
            (
                dungeon_id,
                message.chat.id,
                difficulty,
                slots,
                current_time,
                current_time + 30 * 60,
            ),
        )
        await db.execute(
            """
            INSERT INTO dungeon_participants(
                dungeon_id, user_id, joined_at
            )
            VALUES (?, ?, ?)
            """,
            (dungeon_id, message.from_user.id, current_time),
        )

    try:
        sent = await message.answer(
            dungeon_card_text(difficulty, members=1, slots=slots),
            reply_markup=dungeon_keyboard(dungeon_id),
        )
    except Exception:
        logger.exception("Не удалось отправить карточку данжа")
        async with transaction() as db:
            await db.execute(
                "DELETE FROM dungeon_participants WHERE dungeon_id = ?",
                (dungeon_id,),
            )
            await db.execute(
                "DELETE FROM dungeon_runs WHERE dungeon_id = ?",
                (dungeon_id,),
            )
        return None

    async with transaction() as db:
        await db.execute(
            "UPDATE dungeon_runs SET message_id = ? WHERE dungeon_id = ?",
            (sent.message_id, dungeon_id),
        )

    return dungeon_id


@router.callback_query(F.data.startswith("dungeon:join:"))
async def dungeon_join_callback(callback: CallbackQuery) -> None:
    dungeon_id = (callback.data or "").removeprefix("dungeon:join:")
    if not re.fullmatch(r"[a-f0-9]{16}", dungeon_id):
        await answer_callback(callback, "Некорректный данж", alert=True)
        return

    async with transaction() as db:
        async with db.execute(
            """
            SELECT chat_id, difficulty, status, slots
            FROM dungeon_runs
            WHERE dungeon_id = ?
            """,
            (dungeon_id,),
        ) as cursor:
            dungeon = await cursor.fetchone()

        if not dungeon or dungeon["status"] != "lobby":
            await answer_callback(callback, "Лобби уже закрыто", alert=True)
            return

        async with db.execute(
            "SELECT COUNT(*) AS total FROM dungeon_participants WHERE dungeon_id = ?",
            (dungeon_id,),
        ) as cursor:
            count_row = await cursor.fetchone()

        count = safe_int(count_row["total"] if count_row else 0)
        slots = safe_int(dungeon["slots"], 1)

        async with db.execute(
            "SELECT 1 FROM dungeon_participants WHERE dungeon_id = ? AND user_id = ?",
            (dungeon_id, callback.from_user.id),
        ) as cursor:
            already_joined = await cursor.fetchone()

        if already_joined:
            await answer_callback(callback, "Ты уже в лобби", alert=True)
            return

        if count >= slots:
            await answer_callback(callback, "В лобби нет свободных мест", alert=True)
            return

        await db.execute(
            "INSERT INTO dungeon_participants(dungeon_id, user_id, joined_at) VALUES (?, ?, ?)",
            (dungeon_id, callback.from_user.id, now()),
        )
        count += 1

        if count >= slots:
            await db.execute(
                "UPDATE dungeon_runs SET status = 'ready' WHERE dungeon_id = ? AND status = 'lobby'",
                (dungeon_id,),
            )

    try:
        await callback.message.edit_text(
            dungeon_card_text(
                str(dungeon["difficulty"]),
                members=count,
                slots=slots,
            ),
            reply_markup=dungeon_keyboard(dungeon_id),
        )
    except Exception:
        logger.exception("Не удалось обновить карточку данжа")

    await answer_callback(callback, "Ты вошёл в лобби! ⚔️")


@router.callback_query(F.data.startswith("dungeon:members:"))
async def dungeon_members_callback(callback: CallbackQuery) -> None:
    dungeon_id = (callback.data or "").removeprefix("dungeon:members:")

    async with connect() as db:
        async with db.execute(
            """
            SELECT u.username, u.user_id
            FROM dungeon_participants AS p
            JOIN users AS u ON u.user_id = p.user_id
            WHERE p.dungeon_id = ?
            ORDER BY p.joined_at
            """,
            (dungeon_id,),
        ) as cursor:
            rows = await cursor.fetchall()

    if not rows:
        await answer_callback(callback, "В лобби пока никого нет", alert=True)
        return

    lines = ["👥✨ <b>СОСТАВ ЛОББИ</b> ✨👥", ""]
    for index, row in enumerate(rows, 1):
        username = str(row["username"] or f"Игрок {row['user_id']}").lstrip("@")
        lines.append(f"{index}. {esc(username)}")

    await answer_callback(callback)
    await callback.message.answer("\n".join(lines))


@router.callback_query(F.data.startswith("dungeon:gear:"))
async def dungeon_gear_callback(callback: CallbackQuery) -> None:
    await answer_callback(
        callback,
        "Подготовка снаряжения появится при подключении Mini App 🎒",
        alert=True,
    )


@router.message(
    lambda message: (
        message.from_user
        and message.from_user.id == SUPER_ADMIN_ID
        and message.text
        and re.fullmatch(r"/?бот\s+\+данж\s+[ABCDE]", message.text.strip(), re.IGNORECASE)
    )
)
async def admin_spawn_dungeon(message: Message) -> None:
    difficulty = message.text.strip().split()[-1].upper()
    dungeon_id = await post_dungeon(message, difficulty, slots=1)

    if dungeon_id is None:
        await message.answer("Не удалось создать данж.")
        return

    await message.answer(
        f"✅ Создан данж сложности <b>{difficulty}</b>."
    )


@router.message(
    lambda message: (
        message.from_user
        and message.from_user.id == SUPER_ADMIN_ID
        and message.text
        and re.fullmatch(
            r"/?бот\s+[+-]масс\s+обучение(?:\s+\d+(?:\.\d+)?)?",
            message.text.strip(),
            re.IGNORECASE,
        )
    )
)
async def admin_training_mode(message: Message) -> None:
    parts = message.text.strip().split()
    operation = parts[1]

    if operation == "-масс":
        async with transaction() as db:
            await db.execute(
                """
                INSERT INTO settings(key, value)
                VALUES ('dungeon_training_until', '0')
                ON CONFLICT(key)
                DO UPDATE SET value = '0'
                """
            )
        await message.answer("✅ Массовое обучение выключено.")
        return

    if len(parts) != 4:
        await message.answer(
            "Укажи длительность в часах: "
            "<code>/бот +масс обучение 2</code>"
        )
        return

    try:
        hours = float(parts[3])
    except ValueError:
        await message.answer("Некорректное время.")
        return

    if hours <= 0:
        await message.answer("Время должно быть больше нуля.")
        return

    training_until = now() + hours * 3600
    async with transaction() as db:
        await db.execute(
            """
            INSERT INTO settings(key, value)
            VALUES ('dungeon_training_until', ?)
            ON CONFLICT(key)
            DO UPDATE SET value = excluded.value
            """,
            (str(training_until),),
        )

    await message.answer(
        f"🎓 Массовое обучение включено на <b>{hours:g} ч.</b>"
    )


def choose_random_difficulty() -> str:
    difficulties = list(DUNGEON_WEIGHTS)
    weights = list(DUNGEON_WEIGHTS.values())
    return random.choices(difficulties, weights=weights, k=1)[0]
