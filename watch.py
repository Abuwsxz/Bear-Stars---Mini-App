"""Автопроверка заданий «Бот» по сообщениям, которые приходят владельцу в личку.

Вход в аккаунт делает login.py и хранит его в owner.json рядом с этим файлом.
Читаются только чаты с ботами из заданий, где включена автопроверка. Ничего не отправляется.
"""
import asyncio, json, logging, time
from pathlib import Path

import core

FILE = Path(__file__).resolve().parent / "owner.json"
EVERY = 20                   # как часто смотреть новые сообщения, сек


def make_client(data):
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    return TelegramClient(StringSession(data.get("session", "")), data["api_id"], data["api_hash"],
                          receive_updates=False, device_model="Bear Stars", app_version="1.0")


async def poll(client, db, chat):
    """Забирает новые сообщения одного бота, отправленные им самим."""
    key = "watch_" + chat
    last = core.meta(db, key)
    if last is None:            # первый раз: старые сообщения нужны только как образцы текста
        found = await client.get_messages(chat[4:], limit=20)
        fresh = False
    else:
        found = await client.get_messages(chat[4:], min_id=int(last), limit=200)
        fresh = True
    found = sorted(found, key=lambda m: m.id)
    with core.tx(db):
        for m in found:
            if not m.out and m.message:
                core.add_proof(db, chat, m.id, m.message, int(m.date.timestamp()), fresh)
        core.set_meta(db, key, str(max([m.id for m in found] + [int(last or 0)])))


async def cycle(client, db):
    from telethon.errors import FloodWaitError, UnauthorizedError
    for chat in core.auto_chats(db):
        try:
            await poll(client, db, chat)
        except (UnauthorizedError, FloodWaitError, ConnectionError, OSError, asyncio.TimeoutError):
            raise
        except Exception as e:          # например, у бота сменился адрес: остальные боты проверяем дальше
            logging.warning("Автопроверка %s: %s", chat, type(e).__name__)
            continue
        core.settle(db, chat)
        core.expire(db, chat)           # только после удачного чтения: за простой сервера игроков не наказываем
    core.set_meta(db, "watch_ok", str(int(time.time())))


async def run(db, tell):
    """Работает внутри бота. Нет owner.json: ждёт, пока владелец войдёт."""
    from telethon.errors import FloodWaitError, UnauthorizedError
    client, loaded, told = None, None, False
    try:
        while True:
            pause = EVERY
            try:
                text = FILE.read_text() if FILE.exists() else None
                if text != loaded:                  # вошли, вышли или сменили аккаунт
                    if client:
                        await client.disconnect()
                    client, loaded, told = make_client(json.loads(text)) if text else None, text, False
                    if not text:
                        core.set_meta(db, "watch_ok", "0")
                if client:
                    if not client.is_connected():
                        await client.connect()
                    if not await client.is_user_authorized():
                        raise UnauthorizedError(None, "нет входа")
                    await cycle(client, db)
                    told = False
            except UnauthorizedError:
                pause = 300                         # вдруг это сбой Telegram: пробуем дальше, но пишем один раз
                core.set_meta(db, "watch_ok", "0")
                if not told:
                    told = True
                    await tell("⚠️ Вход в твой аккаунт больше не действует, автопроверка заданий остановлена.\n"
                               "Войди заново в Termux: python ~/bearstars/login.py")
            except FloodWaitError as e:
                pause = e.seconds + 5
                logging.warning("Автопроверка: Telegram просит подождать %s с", e.seconds)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logging.warning("Автопроверка: %s", type(e).__name__)
            await asyncio.sleep(pause)
    finally:
        if client:
            await client.disconnect()
