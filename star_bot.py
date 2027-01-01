"""Bear Stars: бот заданий со звёздами. pip install aiogram
Запуск: задай переменные BOT_TOKEN и ADMIN_ID, затем python star_bot.py
Рядом должны лежать core.py (общая логика с web_api.py) и папка banners."""
import asyncio, html, json, logging, os, random, re, time
from urllib.parse import urlencode
from aiogram import Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramNetworkError, TelegramServerError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (BotCommand, BufferedInputFile, CallbackQuery, ChatMemberUpdated, FSInputFile,
                           InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb,
                           InputMediaPhoto, MenuButtonWebApp, Message, WebAppInfo)

import core, newyear, watch
from core import (ADMIN_ID as ADMIN, MIN_PRICE, MIN_WITHDRAW, REF_REWARD,
                  REF_TASKS, TASK_REWARD, Limiter, Refused)

assert MIN_PRICE * REF_TASKS > TASK_REWARD * REF_TASKS + REF_REWARD, "настройки ведут в минус"

WEB_APP = os.getenv("WEB_APP_URL", "https://bear-stars.tramplindonald2.workers.dev")
REPORT_HOUR = int(os.getenv("REPORT_HOUR") or 9)    # во сколько (по часам телефона) слать отчёт и копию базы

db = core.connect()
core.init(db)


def one(sql, *a):
    return core.one(db, sql, *a)


def saved(key):
    return one("SELECT v FROM look WHERE k=?", key)


# ---------- новогодняя тема: включается и выключается вручную в /admin ----------

def festive():
    return core.meta(db, "ny_mode") == "1"


NY_TEXT = "🎄 С Новым годом! Пусть он принесёт побольше звёзд"


def ny_text():
    return core.meta(db, "ny_text") or NY_TEXT


# ---------- премиум-эмодзи ----------
# Каждый значок в текстах можно заменить премиум-эмодзи: /admin → Оформление → Эмодзи в текстах.
# Пока замена не задана, показывается обычный эмодзи.
E = {"bear": "🐻", "star": "⭐", "fire": "🔥", "money": "💰", "check": "✅", "gift": "🎁",
     "rocket": "🚀", "crown": "👑", "link": "🔗", "clock": "⏳", "warn": "⚠️", "party": "🎉",
     "shield": "🛡", "chart": "📊", "friends": "🤝", "target": "🎯", "lock": "🔒", "sparkle": "✨"}
E_NAMES = {"bear": "Мишка", "star": "Звезда", "fire": "Огонь", "money": "Деньги", "check": "Галочка",
           "gift": "Подарок", "rocket": "Ракета", "crown": "Корона", "link": "Ссылка", "clock": "Часы",
           "warn": "Внимание", "party": "Праздник", "shield": "Щит", "chart": "График",
           "friends": "Друзья", "target": "Цель", "lock": "Замок", "sparkle": "Блеск"}


def pe(name):
    emoji_id = saved("e_" + name)
    return f'<tg-emoji emoji-id="{html.escape(emoji_id)}">{E[name]}</tg-emoji>' if emoji_id else E[name]


def plain(text):
    """Тот же текст без премиум-эмодзи: запасной вариант, если Telegram их не принял."""
    return re.sub(r'<tg-emoji emoji-id="[^"]*">(.*?)</tg-emoji>', r"\1", text)


def stars(x):
    """Сумма без разметки: для всплывающих окон и админских сообщений."""
    return f"{x / 100:g} ⭐"


def st(x):
    return f"{x / 100:g} {pe('star')}"


def done_count(uid):
    return core.done_count(db, uid)


def free_slots(cid):
    return core.free_slots(db, cid)


def profit():
    """Заработано по подтверждённым подпискам минус всё, что обещано игрокам."""
    income, tasks = db.execute(
        "SELECT COALESCE(SUM(price),0), COUNT(*) FROM tasks JOIN camps ON camps.id=camp "
        "WHERE status IN('done','revoked')").fetchone()
    refs = one("SELECT COALESCE(SUM(ref_paid),0) FROM users") * REF_REWARD
    promo_used = one("SELECT COALESCE(SUM(amount),0) FROM used")
    promo_left = one("SELECT COALESCE(SUM(amount*uses),0) FROM promos")
    return income - tasks * TASK_REWARD - refs - promo_used - promo_left - core.event_paid(db)


def register(uid, name, arg=""):
    ref = int(arg) if arg.isascii() and arg.isdigit() and len(arg) < 16 else None
    if ref == uid or not ref or not one("SELECT 1 FROM users WHERE id=?", ref) or done_count(ref) < core.ref_need(db):
        ref = None
    db.execute("INSERT OR IGNORE INTO users(id,name,ref,joined) VALUES(?,?,?,?)",
               (uid, name[:64], ref, int(time.time())))


def rank(n):
    """Звание по числу заданий. Только для красоты, на награды не влияет."""
    for need, title in ((100, "👑 Легенда"), (50, "💎 Профи"), (20, "🥇 Охотник"), (5, "🥈 Старатель")):
        if n >= need:
            return title, None
    nxt = next(need for need in (5, 20, 50, 100) if n < need)
    return "🥉 Новичок", nxt


async def check_holds(bot):
    rows = db.execute("SELECT user,chat FROM tasks WHERE status='hold' AND ts<=?",
                      (int(time.time()) - core.HOLD,)).fetchall()
    for uid, chat in rows:
        state = "yes" if chat.startswith("bot:") else await core.subscription(bot, chat, uid)
        if state == "yes":
            core.confirm(db, uid, chat)
        elif state == "no":
            db.execute("UPDATE tasks SET status='cancel' WHERE user=? AND chat=? AND status='hold'", (uid, chat))
        await asyncio.sleep(0.05)       # не упираемся в лимиты Telegram


# ---------- кнопки ----------

def kb(*rows):
    return Kb(inline_keyboard=[[Btn(**b) for b in r] for r in rows])


def button(text, data, style=None):
    b = {"text": text, "callback_data": data}
    if style:
        b["style"] = style
    return b


styled = button

SLOTS = {"app": "🚀 Открыть Bear Stars", "tasks": "🎯 Задания", "me": "💎 Профиль",
         "ref": "🤝 Друзья", "top": "🏆 Топ", "out": "🎁 Вывод"}
STYLES = {"app": "primary", "tasks": "success", "out": "success"}


def menu_button(key):
    emoji, text = saved(key), SLOTS[key]
    b = {"text": text.split(" ", 1)[1] if emoji else text}
    if key == "app":
        b["web_app"] = {"url": WEB_APP}
    else:
        b["callback_data"] = key
    if emoji:
        b["icon_custom_emoji_id"] = emoji
    if key in STYLES:
        b["style"] = STYLES[key]
    return b


def main_menu():
    b = menu_button
    rows = [[b("tasks"), b("me")], [b("ref"), b("top")], [b("out")]]
    if WEB_APP:
        rows.insert(0, [b("app")])
        if festive() and newyear.active():
            rows.insert(0, [{"text": "🎄 Новогодний ивент", "web_app": {"url": WEB_APP + "/?p=newyear"}, "style": "danger"}])
    return kb(*rows)


BACK = kb([button("⬅️ В меню", "home", "primary")])


def bar(n, total):
    n = min(n, total)
    return "🟩" * n + "⬜" * (total - n) + f"  {n}/{total}"


async def sticker(m):
    if saved("sticker"):
        try:
            await m.answer_sticker(saved("sticker"))
        except Exception:
            logging.warning("Стикер не отправился")


captcha, wizard, editing = {}, {}, {}
fast = Limiter(1, 0.7)          # не чаще раза в 0.7 с
hourly = Limiter(600, 3600)     # и не больше 600 действий в час
user_r, admin_r = Router(), Router()
user_r.message.filter(F.chat.type == "private")
admin_r.message.filter(F.chat.type == "private", F.from_user.id == ADMIN)
admin_r.callback_query.filter(F.from_user.id == ADMIN)


async def guard(handler, event, data):
    if not event.from_user:
        return
    uid = event.from_user.id
    if uid != ADMIN:
        if one("SELECT banned FROM users WHERE id=?", uid):
            return
        if not fast.allow(uid) or not hourly.allow(uid):
            if isinstance(event, CallbackQuery):
                await event.answer("Не так быстро 🙂")
            return
    return await handler(event, data)


# ---------- экраны ----------

BANNERS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "banners")
file_ids = {}


def banner(key):
    """Картинка раздела; при новогодней теме берётся из banners/newyear."""
    path = os.path.join(BANNERS, "newyear", key + ".jpg")
    return path if festive() and os.path.exists(path) else os.path.join(BANNERS, key + ".jpg")


async def send(m, text, markup=None):
    """Обычное сообщение; если премиум-эмодзи не прошли, шлём без них."""
    try:
        return await m.answer(text, reply_markup=markup)
    except Exception:
        if "<tg-emoji" not in text:
            raise
        return await m.answer(plain(text), reply_markup=markup)


async def show(m, key, text, markup, edit=False):
    """Экран с баннером. edit=True меняет текущее сообщение, не засоряя чат."""
    path = banner(key)
    if not os.path.exists(path):
        return await send(m, text, markup)
    for caption in dict.fromkeys((text, plain(text))):
        photo = file_ids.get(path) or FSInputFile(path)
        try:
            if edit and m.photo:
                sent = await m.edit_media(InputMediaPhoto(media=photo, caption=caption, parse_mode="HTML"),
                                          reply_markup=markup)
            else:
                sent = await m.answer_photo(photo, caption=caption, reply_markup=markup)
        except Exception as e:
            if "not modified" in str(e):
                return
            logging.warning("Экран %s: %s", key, e)
            continue
        if getattr(sent, "photo", None):
            file_ids[path] = sent.photo[-1].file_id
        return


def home_text(uid, hello=False):
    balance, n = one("SELECT balance FROM users WHERE id=?", uid), done_count(uid)
    title = f"{pe('party')} <b>Добро пожаловать в Bear Stars!</b>" if hello else f"{pe('bear')} <b>Bear Stars</b>"
    if festive():
        title += f"\n\n{ny_text()}\n"
    return (f"{title}\n"
            f"Выполняй простые задания и забирай звёзды Telegram\n\n"
            f"{pe('money')} Баланс: <b>{st(balance)}</b>\n"
            f"{pe('check')} Выполнено заданий: <b>{n}</b>\n\n"
            f"<blockquote>{pe('fire')} Подписка = <b>+{st(TASK_REWARD)}</b> сразу\n"
            f"{pe('gift')} Вывод подарками от <b>{st(MIN_WITHDRAW)}</b></blockquote>")


FORWARD = "запусти бота из задания и перешли сюда любое его сообщение. Награда придёт сразу."


@user_r.message(F.forward_origin)
async def got_forward(m: Message):
    """Задание «Бот»: пересланное сообщение доказывает, что игрок запустил бота."""
    uid, origin = m.from_user.id, m.forward_origin
    if not one("SELECT 1 FROM users WHERE id=?", uid):
        return await m.answer("Сначала /start")
    sender = getattr(origin, "sender_user", None)
    if not sender or not sender.is_bot:
        return await m.answer("Это сообщение не от бота. Чтобы выполнить задание, " + FORWARD)
    try:
        core.take_forward(db, uid, sender.username, origin.date.timestamp())
    except Refused as e:
        return await m.answer(f"{e}.")
    await send(m, f"{pe('party')} Задание засчитано! <b>+{st(TASK_REWARD)}</b> на балансе",
               kb([button("🎯 Ещё задания", "tasks", "success"), button("⬅️ В меню", "home")]))


@user_r.message(CommandStart())
async def start(m: Message, command: CommandObject):
    uid = m.from_user.id
    if one("SELECT 1 FROM users WHERE id=?", uid):
        await sticker(m)
        return await show(m, "home", home_text(uid), main_menu())
    if len(captcha) > 5000:
        captcha.clear()
    fruits = ["🍎", "🍌", "🍇", "🍒", "🍋", "🥝"]
    right = random.choice(fruits)
    captcha[uid] = (right, (command.args or "")[:32])
    await send(m, f"{pe('shield')} <b>Быстрая проверка</b>\n\nНажми на {right}, чтобы войти в Bear Stars",
               kb(*[[button(f, f"cap:{f}") for f in row]
                    for row in (lambda s: (s[:3], s[3:]))(random.sample(fruits, 6))]))


@user_r.callback_query(F.data.startswith("cap:"))
async def solve(c: CallbackQuery):
    answer = captcha.pop(c.from_user.id, None)
    if not answer or c.data[4:] != answer[0]:
        return await c.answer("Мимо! Напиши /start ещё раз.", show_alert=True)
    register(c.from_user.id, c.from_user.full_name, answer[1])
    await c.answer("Готово! 🎉")
    await sticker(c.message)
    await c.message.delete()
    await show(c.message, "home", home_text(c.from_user.id, hello=True), main_menu())


def number(data, prefix):
    """Число из callback_data. Данные кнопки может подделать кто угодно, поэтому проверяем."""
    tail = data[len(prefix):]
    return int(tail) if tail.isdigit() and len(tail) < 19 else None


def user_names(u):
    return core.person_names(u.first_name, u.last_name, u.username)


async def task_screen(m, user, after=0):
    uid, names = user.id, user_names(user)
    rows = [r for r in db.execute(
        "SELECT id,COALESCE(track_link,link),chat FROM camps WHERE active=1 AND chat NOT IN "
        "(SELECT chat FROM tasks WHERE user=? AND status!='cancel') ORDER BY id", (uid,)).fetchall()
        if free_slots(r[0]) > 0]
    if not rows:
        return await show(m, "tasks", f"{pe('clock')} <b>Все задания выполнены</b>\n\n"
                          f"Новые появятся совсем скоро — бот пришлёт уведомление.\n"
                          f"А пока позови друзей: за каждого активного <b>+{st(REF_REWARD)}</b>",
                          kb([button("⬅️ В меню", "home", "primary"), button("🤝 Позвать друзей", "ref", "success")]),
                          True)
    cid, link, chat = next((r for r in rows if r[0] > after), rows[0])
    left = len(rows)
    if chat.startswith("bot:"):
        core.mark_start(db, uid, cid, names)
        auto = core.is_auto(db, chat)
        note = one("SELECT note FROM camps WHERE id=?", cid)
        steps = [f"Запусти <a href=\"{html.escape(link)}\">бота</a>", *([html.escape(note)] if note else []),
                 "Вернись и нажми «Проверить»" if auto else "Перешли сюда сообщение этого бота"]
        what = f"{pe('rocket')} <b>Что сделать:</b>\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))
        action = button("✅ Проверить", f"chk:{cid}", "success") if auto else button("📨 Как переслать", f"shot:{cid}", "success")
        warn = "Не меняй имя в Telegram, пока идёт проверка." if auto else "Награда приходит сразу. Подойдёт только новое сообщение от этого бота."
    else:
        what = f"{pe('target')} Подпишись на <a href=\"{html.escape(link)}\">канал</a> и нажми «Проверить»"
        action = button("✅ Проверить", f"chk:{cid}", "success")
        warn = ("Награда приходит сразу. Не отписывайся — при выводе подписки проверяются снова."
                if core.HOLD <= 0 else f"Не отписывайся {core.HOLD_DAYS:g} дн., иначе награда не начислится.")
    text = (f"<b>Задание #{cid}</b> · доступно: {left}\n\n{what}\n\n"
            f"{pe('star')} Награда: <b>+{st(TASK_REWARD)}</b>\n\n"
            f"<blockquote>{pe('warn')} {warn}</blockquote>")
    await show(m, "tasks", text, kb(
        [{"text": "🔗 Перейти", "url": link, "style": "primary"}, action],
        [button("⬅️ В меню", "home"), button("⏭ Следующее", f"skip:{cid}")]), True)


@user_r.callback_query(F.data.startswith("skip:"))
async def skip(c: CallbackQuery):
    if not one("SELECT 1 FROM users WHERE id=?", c.from_user.id):
        return await c.answer("Сначала /start", show_alert=True)
    await c.answer()
    await task_screen(c.message, c.from_user, number(c.data, "skip:") or 0)


@user_r.callback_query(F.data.in_({"home", "tasks", "me", "ref", "top", "out"}))
async def menu(c: CallbackQuery, bot: Bot):
    uid, key = c.from_user.id, c.data
    if not one("SELECT 1 FROM users WHERE id=?", uid):
        return await c.answer("Сначала /start", show_alert=True)
    await c.answer()
    if key == "tasks":
        return await task_screen(c.message, c.from_user)
    balance = one("SELECT balance FROM users WHERE id=?", uid)
    n, markup = done_count(uid), BACK
    if key == "home":
        text, markup = home_text(uid), main_menu()
    elif key == "me":
        hold = one("SELECT COUNT(*) FROM tasks WHERE user=? AND status IN('hold','wait')", uid)
        invited = one("SELECT COUNT(*) FROM users WHERE ref=?", uid)
        paid_refs = one("SELECT ref_paid FROM users WHERE id=?", uid) or 0
        out = one("SELECT COALESCE(SUM(amount),0) FROM outs WHERE user=? AND status='paid'", uid)
        title, nxt = rank(n)
        level = f"\n{bar(n, nxt)} до следующего звания" if nxt else ""
        text = (f"{pe('crown')} <b>{html.escape(c.from_user.first_name or 'Профиль')}</b>\n"
                f"Звание: <b>{title}</b>{level}\n\n"
                f"{pe('money')} Баланс: <b>{st(balance)}</b>\n"
                f"{pe('clock')} На проверке: {st(hold * TASK_REWARD)}\n"
                f"{pe('check')} Выполнено заданий: <b>{n}</b>\n"
                f"{pe('friends')} Друзей: <b>{invited}</b>, засчитано: <b>{paid_refs}</b>\n"
                f"{pe('gift')} Выведено: <b>{st(out)}</b>")
        markup = kb([button("🎯 К заданиям", "tasks", "success"), button("⬅️ В меню", "home")])
    elif key == "ref":
        need = core.ref_need(db)
        if n < need:
            text = (f"{pe('lock')} <b>Реферальная ссылка закрыта</b>\n\n"
                    f"Выполни {need} заданий, чтобы её открыть:\n{bar(n, need)}")
            markup = kb([button("🎯 К заданиям", "tasks", "success"), button("⬅️ В меню", "home")])
        else:
            me = await bot.me()
            link = f"https://t.me/{me.username}?start={uid}"
            invited = one("SELECT COUNT(*) FROM users WHERE ref=?", uid) or 0
            paid_refs = one("SELECT ref_paid FROM users WHERE id=?", uid) or 0
            text = (f"{pe('friends')} <b>Зови друзей — получай звёзды</b>\n\n"
                    f"{pe('gift')} <b>+{st(REF_REWARD)}</b> за друга, который выполнит {REF_TASKS} задания\n\n"
                    f"{pe('chart')} Приглашено: <b>{invited}</b> · засчитано: <b>{paid_refs}</b>\n"
                    f"{pe('money')} Заработано на друзьях: <b>{st(paid_refs * REF_REWARD)}</b>\n\n"
                    f"{pe('link')} Твоя ссылка:\n<code>{link}</code>")
            share = "https://t.me/share/url?" + urlencode({"url": link, "text": "Зарабатываю звёзды Telegram в Bear Stars ⭐"})
            markup = kb([{"text": "📋 Скопировать", "copy_text": {"text": link}, "style": "primary"},
                         {"text": "📤 Поделиться", "url": share, "style": "success"}],
                        [button("⬅️ В меню", "home")])
    elif key == "top":
        rows = db.execute(
            "SELECT u.name, COUNT(r.id) FROM users u "
            "JOIN users r ON r.ref=u.id "
            "WHERE u.banned=0 GROUP BY u.id "
            "ORDER BY COUNT(r.id) DESC LIMIT 10"
        ).fetchall()
        medals = ["🥇", "🥈", "🥉"] + [f"{i}." for i in range(4, 11)]
        text = f"{pe('crown')} <b>Топ приглашающих</b>\n\n" + ("\n".join(
            f"{medals[i]} {html.escape((name or 'Игрок')[:32])} — <b>{k}</b>" for i, (name, k) in enumerate(rows))
            or "Пока пусто. Стань первым!")
    else:
        progress = bar(int(max(balance, 0) * 10 // MIN_WITHDRAW), 10).rsplit("  ", 1)[0]
        text = (f"{pe('gift')} <b>Вывод звёзд подарками</b>\n\n"
                f"{pe('money')} Баланс: <b>{st(balance)}</b>\n{progress}\n\n"
                f"<blockquote>Минимум {st(MIN_WITHDRAW)} · нужен username в Telegram\n"
                f"Весь баланс — от 1000 ⭐ · одна заявка за раз</blockquote>")
        markup = kb(
            [button("25 ⭐", "withdraw:2500"), button("50 ⭐", "withdraw:5000"), button("100 ⭐", "withdraw:10000")],
            [button("250 ⭐", "withdraw:25000"), button("500 ⭐", "withdraw:50000"), button("750 ⭐", "withdraw:75000")],
            [button("💎 Весь баланс (от 1000 ⭐)", "withdraw:all", "success")],
            [button("⬅️ В меню", "home")]
        )
    await show(c.message, key, text, markup, True)


busy = set()                    # кто прямо сейчас оформляет вывод


@user_r.callback_query(F.data.startswith("withdraw:"))
async def withdraw(c: CallbackQuery, bot: Bot):
    uid = c.from_user.id
    if not one("SELECT 1 FROM users WHERE id=?", uid):
        return await c.answer("Сначала /start", show_alert=True)
    if not c.from_user.username:
        return await c.answer("Поставь username в настройках Telegram, чтобы мы могли отправить подарок.",
                              show_alert=True)
    raw = c.data.split(":", 1)[1]
    amount = "all" if raw in ("all", "100000") else number(raw, "")
    if uid in busy:
        return await c.answer("Заявка уже оформляется")
    busy.add(uid)
    try:
        requested, broken = await core.request_out(bot, db, uid, amount)
    except Refused as e:
        return await c.answer(str(e)[:190], show_alert=True)
    finally:
        busy.discard(uid)
    await c.answer("🎉 Заявка создана!", show_alert=True)
    await show(c.message, "out", f"{pe('party')} <b>Заявка создана!</b>\n\n"
                                 f"{pe('gift')} Сумма: <b>{st(requested)}</b>\n"
                                 f"{pe('clock')} Подарок придёт вручную, обычно в течение суток.\n"
                                 f"Бот сразу напишет, когда он будет отправлен.", BACK, True)
    note = f"\nПроверь вручную подписки: {', '.join(broken)}" if broken else ""
    await bot.send_message(ADMIN, f"💸 Новая заявка на вывод: {stars(requested)}\n"
                                  f"Пользователь: @{c.from_user.username}\nID: {uid}{html.escape(note)}\n/outs")


@user_r.callback_query(F.data.startswith("chk:"))
async def check(c: CallbackQuery, bot: Bot):
    uid, cid = c.from_user.id, number(c.data, "chk:")
    chat = one("SELECT chat FROM camps WHERE id=? AND active=1", cid)
    if not chat or not one("SELECT 1 FROM users WHERE id=?", uid) or chat.startswith("bot:") and not core.is_auto(db, chat):
        return await c.answer("Задание недоступно")
    if chat.startswith("bot:"):
        try:
            core.ask_check(db, uid, cid, user_names(c.from_user))
        except Refused as e:
            return await c.answer(str(e)[:190], show_alert=True)
        await c.answer("Проверяем! Бот напишет, когда задание подтвердится.", show_alert=True)
        return await task_screen(c.message, c.from_user, cid)
    state = await core.subscription(bot, chat, uid)
    if state != "yes":
        return await c.answer("Подписка не найдена. Подпишись и нажми ещё раз." if state == "no" else
                              "Сейчас не получается проверить. Попробуй через минуту.", show_alert=True)
    try:
        core.take_task(db, uid, cid, "hold")
    except Refused as e:
        return await c.answer(str(e), show_alert=True)
    await c.answer(f"🎉 Засчитано! +{stars(TASK_REWARD)} на балансе" if core.HOLD <= 0 else
                   f"Засчитано! Награда придёт через {core.HOLD_DAYS:g} дн.", show_alert=True)
    await task_screen(c.message, c.from_user, cid)


@user_r.callback_query(F.data.startswith("shot:"))
async def ask_shot(c: CallbackQuery):
    await c.answer("1. Сделай всё, что написано в задании.\n2. Зажми любое его сообщение и выбери «Переслать».\n3. Выбери чат с Bear Stars.", show_alert=True)


@user_r.message(F.photo)
async def got_shot(m: Message):
    await m.answer("Скриншоты больше не нужны: " + FORWARD)


@user_r.message(Command("promo"))
async def promo(m: Message, command: CommandObject):
    uid, code = m.from_user.id, (command.args or "").strip().upper()[:40]
    if not code:
        return await send(m, f"{pe('gift')} Напиши код после команды, например:\n<code>/promo BEAR2027</code>")
    try:
        amount = core.redeem(db, uid, code)
    except Refused as e:
        return await m.answer(f"{e}.")
    await send(m, f"{pe('party')} Промокод активирован: <b>+{st(amount)}</b>")


# ---------- админка ----------

HELP = """Админ-панель. Ещё команды:
/ban ID, /unban ID
/newpromo КОД сумма количество
/delpromo КОД
/send — рассылка: премиум-эмодзи, фото, предпросмотр
/blocked — кто заблокировал бота
/backup
/log — последние действия админа"""

PANEL = kb([button("➕ Добавить задание", "adm:add", "success")],
           [button("📋 Задания", "adm:camps"), button("📣 Рассылка", "adm:post")],
           [button("💸 Заявки", "adm:outs"), button("📊 Статистика", "adm:stats")],
           [button("⏳ Ждут проверки", "adm:waits")],
           [button("🎨 Оформление", "adm:look", "primary"), button("🎄 Новый год", "adm:ny", "danger")],
           [button("🤝 Реф-ссылка", "adm:ref")])
KINDS = {"channel": "канал", "chat": "чат", "bot": "бот"}
sending = set()


def lost_text(lost):
    """Список тех, кому не дошло, с причиной. HTML."""
    if not lost:
        return "Недоступных нет."
    rows = []
    for uid, error in lost[:40]:
        e = error.lower()
        why = ("заблокировал бота" if "blocked" in e else "аккаунт удалён" if "deactivated" in e else
               "чат не найден" if "chat not found" in e else "другая ошибка, возможно временная")
        name = html.escape(one("SELECT name FROM users WHERE id=?", uid) or "Без имени")
        rows.append(f'• <a href="tg://user?id={uid}">{name}</a> <code>{uid}</code>: {why}')
    more = f"\n…и ещё {len(lost) - 40}" if len(lost) > 40 else ""
    return f"Недоступны: {len(lost)}\n" + "\n".join(rows) + more


post = {}            # черновик рассылки: text (HTML) и photo (file_id)


def report():
    day = int(time.time()) - 86400
    return (f"📊 Bear Stars за сутки\n\n"
            f"Новых игроков: {one('SELECT COUNT(*) FROM users WHERE joined>?', day)}\n"
            f"Всего игроков: {one('SELECT COUNT(*) FROM users')}\n"
            f"Заданий выполнено: {one('SELECT COUNT(*) FROM tasks WHERE status=? AND ts>?', 'done', day)}\n"
            f"Друзей засчитано: {one('SELECT COUNT(*) FROM ref_log WHERE ts>?', day)}\n"
            f"Новых заявок: {one('SELECT COUNT(*) FROM outs WHERE ts>?', day)}\n"
            f"Ждут выплаты: {stars(one('SELECT COALESCE(SUM(amount),0) FROM outs WHERE status=?', 'wait'))}\n"
            f"Долг на балансах: {stars(one('SELECT COALESCE(SUM(balance),0) FROM users'))}\n"
            f"Призы события: {stars(core.event_paid(db))}\n"
            f"Твоя прибыль: {stars(profit())}")


@admin_r.message(Command("admin", "camps", "outs", "stats", "ban", "unban", "newpromo",
                         "delpromo", "send", "blocked", "backup", "log"))
async def admin(m: Message, command: CommandObject, bot: Bot):
    cmd, args = command.command, (command.args or "").split()
    if cmd == "admin":
        wizard.clear()
        editing.clear()
    try:
        if cmd == "camps":
            rows = db.execute("SELECT id,link,chat,note,auto,word FROM camps WHERE active=1").fetchall()
            for i, link, chat, note, auto, word in rows:
                await m.answer(f"Задание {i}: {link}\nСвободно мест: {free_slots(i)}" + (f"\nКомментарий: {note}" if note else "")
                               + ("" if not chat.startswith("bot:") else "\nПроверка: " + (("по сообщению тебе в личку" + (f", слово «{word}»" if word else ""))
                                  if auto else "игрок пересылает сообщение")) + ("\n" + WATCH_OFF if auto and not core.watching(db) else ""), parse_mode=None,
                               reply_markup=kb([button("🗑 Убрать", f"stop:{i}", "danger")]
                                               + ([button("✏️ Комментарий", f"cnote:{i}"), button("🔎 Проверка", f"cmode:{i}")] if chat.startswith("bot:") else [])))
            text = f"Активных заданий: {len(rows)}"
        elif cmd == "outs":
            rows = db.execute("SELECT o.id,o.user,o.amount,u.name FROM outs o "
                              "JOIN users u ON u.id=o.user WHERE status='wait' ORDER BY o.id LIMIT 10").fetchall()
            for oid, uid, amount, name in rows:
                try:
                    username = (await bot.get_chat(uid)).username or "нет"
                except Exception:
                    username = "недоступен"
                friends = one("SELECT COUNT(*) FROM users WHERE ref=?", uid)
                await m.answer(
                    f"#{oid} {html.escape(name or 'Без имени')} @{html.escape(username)} (ID {uid})\n{stars(amount)}, "
                    f"заданий {done_count(uid)}, друзей {friends}\nСначала отправь подарок, потом жми «Выплатил».",
                    reply_markup=kb([button("✅ Выплатил", f"pay:{oid}", "success"),
                                     button("❌ Отклонить", f"no:{oid}", "danger")]))
            text = f"Заявок: {len(rows)}"
        elif cmd == "stats":
            text = report()
        elif cmd in ("ban", "unban"):
            uid = int(args[0])
            if uid == ADMIN:
                return await m.answer("Себя заблокировать нельзя.")
            with core.tx(db):
                cur = db.execute("UPDATE users SET banned=? WHERE id=?", (int(cmd == "ban"), uid))
                core.audit(db, "bot", cmd, user=uid)
            text = "Готово." if cur.rowcount else "Такого игрока нет."
        elif cmd == "newpromo":
            code, amount, uses = args[0].strip().upper(), round(float(args[1]) * 100), int(args[2])
            try:
                core.create_promo(db, code, amount, uses, "bot")
            except Refused as e:
                return await m.answer(f"{e}.")
            text = "Код создан."
        elif cmd == "delpromo":
            if not args:
                return await m.answer("Использование: /delpromo КОД")
            code = args[0].strip().upper()
            with core.tx(db):
                cur = db.execute("DELETE FROM promos WHERE code=?", (code,))
                core.audit(db, "bot", "promo_delete", code=code)
            text = "Промокод удалён." if cur.rowcount else "Такого промокода нет."
        elif cmd == "send":
            if not args:
                return await post_start(m)
            return await post_preview(m, m.html_text.split(maxsplit=1)[1])
        elif cmd == "blocked":
            if sending:
                return await m.answer("Идёт рассылка, попробуй после неё.")
            await m.answer("Проверяю. Игроки ничего не получат.")
            lost = []
            sending.add(1)
            try:
                ok, _ = await core.broadcast(db, lambda uid: bot.send_chat_action(uid, "typing"), lost)
            finally:
                sending.clear()
            return await m.answer(f"Бот доступен: {ok}\n" + lost_text(lost))
        elif cmd == "backup":
            core.audit(db, "bot", "backup")
            data = await asyncio.to_thread(core.snapshot)
            return await m.answer_document(BufferedInputFile(data, "bear-stars-backup.sqlite3"))
        elif cmd == "log":
            rows = db.execute("SELECT ts,source,action,detail FROM admin_log ORDER BY id DESC LIMIT 20").fetchall()
            text = "\n".join(f"{time.strftime('%d.%m %H:%M', time.localtime(ts))} [{src}] {act} {det}"
                             for ts, src, act, det in rows) or "Журнал пуст."
        else:
            return await m.answer(HELP, parse_mode=None, reply_markup=PANEL)
    except Exception as e:
        logging.warning("admin %s: %s", cmd, e)
        text = HELP
    await m.answer(text, parse_mode=None)


@admin_r.callback_query(F.data.startswith("adm:"))
async def panel(c: CallbackQuery, bot: Bot):
    await c.answer()
    wizard.clear()
    editing.clear()
    if c.data == "adm:post":
        return await post_start(c.message)
    if c.data == "adm:post_send":
        await c.message.edit_reply_markup()
        if not post:
            return await c.message.answer("Черновика нет. Начни заново: /send")
        text, photo = post["text"], post["photo"]
        post.clear()
        return await cast(c, bot, None, text, kb([menu_button("app")]), photo)
    if c.data == "adm:post_cancel":
        post.clear()
        return await c.message.edit_text("Рассылка отменена.")
    if c.data.startswith("adm:ny"):
        return await newyear_panel(c, bot)
    if c.data in ("adm:ref", "adm:ref_on", "adm:ref_off"):
        if c.data != "adm:ref":
            core.set_ref_limit(db, c.data == "adm:ref_on", "bot")
        on = core.ref_need(db) > 0
        text = ("🤝 Реферальная ссылка\n\n" + (f"Ограничение включено: ссылка открывается после {core.OPEN_REF} заданий." if on else
                "Ограничение выключено: ссылка открыта всем сразу.") + f"\nНаграда, как и раньше, когда друг выполнит {REF_TASKS} задания.")
        markup = kb([button("🔓 Выключить ограничение", "adm:ref_off", "danger") if on else
                     button("🔒 Включить ограничение", "adm:ref_on", "success")])
        try:
            return await (c.message.answer if c.data == "adm:ref" else c.message.edit_text)(text, reply_markup=markup)
        except Exception as e:
            if "not modified" not in str(e):       # повторное нажатие той же кнопки
                raise
            return
    if c.data == "adm:look":
        names = {**{k: "Кнопка: " + v for k, v in SLOTS.items()}, "sticker": "🐻 Стикер приветствия"}
        return await c.message.answer("Что меняем?", reply_markup=kb(
            *[[button(v, f"look:{k}")] for k, v in names.items()],
            [button("✨ Эмодзи в текстах", "adm:emoji", "primary")],
            [button("♻️ Сбросить всё", "look:reset", "danger")]))
    if c.data == "adm:emoji":
        rows = [[button(f"{E[k]} {E_NAMES[k]}{' ✓' if saved('e_' + k) else ''}", f"look:e_{k}")
                 for k in list(E)[i:i + 2]] for i in range(0, len(E), 2)]
        return await c.message.answer(
            "Выбери значок и пришли вместо него премиум-эмодзи. ✓ — уже заменён.\n"
            "Работает, пока у владельца бота есть Telegram Premium; иначе бот сам покажет обычные эмодзи.",
            reply_markup=kb(*rows))
    if c.data == "adm:waits":
        rows = db.execute("SELECT t.user,t.camp,t.chat,u.name,s.names FROM tasks t LEFT JOIN users u ON u.id=t.user "
                          "LEFT JOIN starts s ON s.user=t.user AND s.camp=t.camp WHERE t.status='wait' ORDER BY t.ts LIMIT 20").fetchall()
        for r in rows:
            who = " / ".join(json.loads(r["names"] or "[]")) or r["name"] or "Без имени"
            await c.message.answer(f"Задание {r['camp']}, бот @{r['chat'][4:]}\nИгрок: {who}\nID {r['user']}", parse_mode=None,
                                   reply_markup=kb([button("✅ Принять", f"ok:{r['user']}:{r['camp']}", "success"),
                                                    button("❌ Отклонить", f"bad:{r['user']}:{r['camp']}", "danger")]))
        return await c.message.answer(f"Ждут проверки: {len(rows)}" + ("\n" + WATCH_OFF if core.auto_chats(db) and not core.watching(db) else ""))
    if c.data == "adm:add":
        return await c.message.answer("Что добавить?", reply_markup=kb(
            [button(v.title(), f"new:{k}") for k, v in KINDS.items()]))
    if c.data[4:] in ("camps", "outs", "stats"):
        await admin(c.message, CommandObject(command=c.data[4:]), bot)


# ---------- рассылка с премиум-эмодзи ----------

PACK = re.compile(r"(?:https?://)?(?:t\.me|telegram\.me)/addemoji/(\w+)/?", re.I)
TAGS = re.compile(r'(<tg-emoji .*?</tg-emoji>|<[^>]+>)', re.S)
PLAIN_EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u231A-\u23FF]")


def premium(text, pack):
    """Меняет обычные эмодзи в HTML-тексте на премиум. pack: {эмодзи: id}. Готовые премиум не трогает."""
    ids = {k.replace("\ufe0f", ""): v for k, v in pack.items()}
    if not ids:
        return text
    find = re.compile("(" + "|".join(re.escape(k) for k in sorted(ids, key=len, reverse=True)) + ")\ufe0f?")
    parts = TAGS.split(text)
    parts[::2] = [find.sub(lambda m: f'<tg-emoji emoji-id="{ids[m[1]]}">{m[0]}</tg-emoji>', p) for p in parts[::2]]
    return "".join(parts)


def ordinary(text):
    """Обычные эмодзи, которые ещё остались в тексте."""
    return list(dict.fromkeys(PLAIN_EMOJI.findall("".join(TAGS.split(text)[::2]))))


async def post_start(m):
    post.clear()
    wizard.clear()
    editing.clear()
    editing[ADMIN] = "post"
    await m.answer("Пришли текст рассылки, можно с фото. Сначала покажу, как он выглядит, без твоего согласия не отправлю.\n"
                   "Отмена: /admin")


async def post_preview(m, text, photo=None):
    editing[ADMIN] = "post"
    markup = kb([menu_button("app")])
    try:
        sent = await (m.answer_photo(photo, caption=text, reply_markup=markup) if photo
                      else m.answer(text, reply_markup=markup))
    except Exception as e:
        logging.warning("post preview: %s", e)
        return await m.answer("Telegram не принял это сообщение. Проверь длину: текст до 4096 символов, с фото до 1024.")
    post.update(text=text, photo=photo)
    shown = any(e.type == "custom_emoji" for e in sent.entities or sent.caption_entities or [])
    note = "☝️ Так увидят игроки."
    if "<tg-emoji" in text and not shown:
        note += "\n\n⚠️ Telegram показал обычные эмодзи. Премиум работает, пока у владельца бота (кто создал его в @BotFather) есть Premium."
    left = ordinary(text)
    if left:
        note += ("\n\nОбычные эмодзи: " + " ".join(left) + "\nЧтобы заменить на анимированные, пришли ссылку на набор "
                 "премиум-эмодзи: t.me/addemoji/... Можно несколько наборов по очереди.")
    await m.answer(note + "\n\nИсправить: пришли новый текст.", parse_mode=None, reply_markup=kb(
        [button("📣 Отправить всем", "adm:post_send", "success")], [button("Отмена", "adm:post_cancel", "danger")]))


async def post_step(m, bot):
    """Сообщение админа во время подготовки рассылки: ссылка на набор эмодзи или новый текст."""
    link = PACK.fullmatch((m.text or "").strip())
    if not link:
        if not (m.text or m.caption):
            return await m.answer("Нужен текст или фото с подписью. Отмена: /admin")
        return await post_preview(m, m.html_text, m.photo[-1].file_id if m.photo else None)
    if not post:
        return await m.answer("Сначала пришли текст рассылки, потом ссылку на набор.")
    try:
        found = (await bot.get_sticker_set(link[1])).stickers
    except Exception:
        return await m.answer("Не нашёл такой набор. Проверь ссылку.")
    pack = {}
    for s in found:
        if s.custom_emoji_id and s.emoji and (s.is_animated or s.is_video):
            pack.setdefault(s.emoji, s.custom_emoji_id)
    if not pack:
        return await m.answer("В этом наборе нет анимированных эмодзи. Пришли другой.")
    text = premium(post["text"], pack)
    if text == post["text"]:
        return await m.answer("В этом наборе нет подходящих эмодзи. Есть такие: " + " ".join(list(pack)[:60])
                              + "\nПришли другой набор или вставь эти эмодзи в текст.", parse_mode=None)
    await post_preview(m, text, post["photo"])


async def newyear_panel(c, bot):
    action = c.data[6:]
    if action == "_toggle":
        core.set_meta(db, "ny_mode", "0" if festive() else "1")
    elif action == "_text":
        editing[ADMIN] = "ny_text"
        return await c.message.answer("Пришли новогодний текст для главного экрана, до 300 символов. "
                                      "Можно жирный, курсив и премиум-эмодзи.\nОтмена: /admin")
    elif action == "_default":
        core.set_meta(db, "ny_text", "")
    elif action == "_cast":
        return await c.message.answer("Отправить всем игрокам новогодний баннер с твоим текстом?", reply_markup=kb(
            [button("📣 Да, отправить всем", "adm:ny_send", "success")]))
    elif action == "_send":
        await c.message.edit_reply_markup()
        markup = kb([{"text": "🎁 Забрать подарок", "web_app": {"url": WEB_APP + "/?p=newyear"}, "style": "danger"}]
                    if newyear.active() else [button("🎯 К заданиям", "tasks", "success")])
        text = ny_text() + (f"\n\n{pe('gift')} В Mini App открыт <b>новогодний ивент</b>: подарок каждый день, "
                            "мини-игра и сундук с призами" if newyear.active() else "")
        return await cast(c, bot, os.path.join(BANNERS, "newyear", "newyear.jpg"), text, markup)
    until = time.strftime("%d.%m.%Y %H:%M", time.localtime(newyear.end())) if newyear.active() else None
    await c.message.answer(
        f"🎄 Новый год\n\nТема бота: {'включена' if festive() else 'выключена'}\n"
        f"Ивент в Mini App: {'до ' + until if until else 'не запущен'}\n"
        f"Выдано призов: {stars(core.event_paid(db))} из {stars(newyear.BUDGET)}\n\nТекст на главном экране:\n{plain(ny_text())}",
        reply_markup=kb([button("🌙 Выключить тему" if festive() else "🎄 Включить тему", "adm:ny_toggle",
                                "danger" if festive() else "success")],
                        [button("✏️ Изменить текст", "adm:ny_text"), button("↩️ Обычный текст", "adm:ny_default")],
                        [button("📣 Объявить всем", "adm:ny_cast", "primary")]))


@admin_r.callback_query(F.data.startswith("look:"))
async def choose_look(c: CallbackQuery):
    key = c.data[5:]
    await c.answer()
    editing.clear()
    if key == "reset":
        db.execute("DELETE FROM look WHERE k NOT LIKE 'support_contact_%'")
        return await c.message.answer("Сброшено.", reply_markup=PANEL)
    if key not in SLOTS and key != "sticker" and key[2:] not in E:
        return
    editing[ADMIN] = key
    await c.message.answer("Пришли стикер." if key == "sticker" else
                           "Пришли один премиум-эмодзи (не стикер).")


@admin_r.message(lambda m: ADMIN in editing and not (m.text or "").startswith("/"))
async def set_look(m: Message, bot: Bot):
    key = editing[ADMIN]
    if key == "post":
        return await post_step(m, bot)
    if key.startswith("note:"):
        return await save_note(m, key, m.text)
    if key.startswith("word:"):
        if not m.text or len(m.text) > 60:
            return await m.answer("Нужно слово или фраза до 60 символов. Отмена: /admin")
        return await save_mode(m, int(key[5:]), True, m.text)
    if key == "ny_text":
        if not m.text or len(m.text) > 300:
            return await m.answer("Нужен текст до 300 символов. Отмена: /admin")
        core.set_meta(db, "ny_text", m.html_text)
        editing.clear()
        await send(m, m.html_text)
        return await m.answer("Сохранено. Так текст увидят игроки, когда тема включена.", reply_markup=PANEL)
    if key == "sticker":
        value = m.sticker.file_id if m.sticker else None
    else:
        value = next((e.custom_emoji_id for e in m.entities or [] if e.type == "custom_emoji"), None)
    if not value:
        return await m.answer("Это не то. Пришли ещё раз или нажми /admin.")
    try:                            # проверяем, разрешает ли Telegram такой эмодзи
        if key.startswith("e_"):
            await m.answer(f'Так будет выглядеть: <tg-emoji emoji-id="{html.escape(value)}">{E[key[2:]]}</tg-emoji>')
        elif key != "sticker":
            await m.answer("Так будет выглядеть:", reply_markup=kb(
                [{"text": "Пример", "callback_data": "x", "icon_custom_emoji_id": value}]))
    except Exception:
        return await m.answer("Telegram не разрешил. Нужен Premium у владельца бота.")
    db.execute("INSERT OR REPLACE INTO look VALUES(?,?)", (key, value))
    editing.clear()
    await m.answer("Сохранено.", reply_markup=PANEL)


NOTE_ASK = ("Что игрок должен сделать в боте? Выбери готовый вариант или напиши свой текст, "
            f"до {core.NOTE_MAX} символов.")


def note_kb():
    return kb(*[[button(title, f"note:{i}")] for i, (title, _) in enumerate(core.NOTES)])


WATCH_OFF = "⚠️ Вход в твой аккаунт не выполнен, автопроверка не работает. Войди в Termux: python ~/bearstars/login.py"


async def ask_mode(m, cid):
    await m.answer("Как проверять игроков в этом задании?\n\n🤖 По сообщению мне в личку: тот бот пишет тебе, когда человек "
                   "выполнил задание, и награда выдаётся сама. В задании должна стоять твоя личная ссылка из того бота.\n\n"
                   "📨 Пересылка: игрок сам пересылает сообщение бота.", reply_markup=kb(
                       [button("🤖 По сообщению мне", f"mode1:{cid}", "success")], [button("📨 Пересылка", f"mode0:{cid}")]))


async def save_mode(m, cid, auto, word=""):
    try:
        core.set_check(db, cid, auto, word, "bot")
    except Refused as e:
        return await m.answer(f"{e}.")
    editing.clear()
    await m.answer(("Готово: награда выдаётся по сообщению тебе в личку" + (f" со словом «{core.tidy(word)}»." if word else ".")
                    + ("" if core.watching(db) else "\n\n" + WATCH_OFF)) if auto else "Готово: игрок пересылает сообщение бота.",
                   parse_mode=None, reply_markup=PANEL)


@admin_r.callback_query(F.data.startswith(("cmode:", "mode1:", "mode0:", "anyw:")))
async def check_mode(c: CallbackQuery):
    action, _, tail = c.data.partition(":")
    cid = number(tail, "") or 0
    await c.answer()
    wizard.clear()
    editing.clear()
    if action == "cmode":
        return await ask_mode(c.message, cid)
    if action in ("mode0", "anyw"):
        return await save_mode(c.message, cid, action == "anyw")
    editing[ADMIN] = f"word:{cid}"
    await c.message.answer("Пришли слово или фразу, которая есть в сообщении только тогда, когда человек всё выполнил. "
                           "Например: выполнил задание.\n\nЕсли тот бот пишет тебе только о выполнивших, нажми кнопку.",
                           reply_markup=kb([button("Подходит любое сообщение", f"anyw:{cid}")]))


async def ask_proofs(bot):
    """Сообщение подошло нескольким игрокам: выбирает админ."""
    for p in db.execute("SELECT * FROM proofs WHERE state='ask' ORDER BY id LIMIT 5").fetchall():
        people = json.loads(p["people"])
        rows = [[button(f"✅ {(one('SELECT name FROM users WHERE id=?', uid) or 'Без имени')[:30]} · {uid}", f"prf:{p['id']}:{uid}")]
                for uid in people]
        await bot.send_message(ADMIN, f"🤔 Не могу точно определить игрока. Сообщение от @{p['chat'][4:]}:\n\n{p['text'][:700]}\n\nКому выдать награду?",
                               parse_mode=None, reply_markup=kb(*rows, [button("Никому", f"prf:{p['id']}:0", "danger")]))
        db.execute("UPDATE proofs SET state='asked' WHERE id=?", (p["id"],))


@admin_r.callback_query(F.data.startswith("prf:"))
async def choose_proof(c: CallbackQuery):
    _, pid, uid = c.data.split(":")
    p = db.execute("SELECT * FROM proofs WHERE id=? AND state IN ('ask','asked')", (int(pid),)).fetchone()
    await c.message.edit_reply_markup()
    if not p:
        return await c.answer("Уже обработано")
    db.execute("UPDATE proofs SET state='used', people=? WHERE id=?", (uid, p["id"]))
    await c.answer("Готово" if uid == "0" or core.accept(db, int(uid), p["chat"]) else "Уже обработано")


async def ask_price(m):
    await m.answer(f"Сколько спонсор платит за 1 человека, ⭐? Минимум {MIN_PRICE / 100:g}.")


async def save_note(m, key, text):
    """Новый комментарий к уже созданному заданию. key: note:НОМЕР."""
    if text is None:
        return await m.answer("Нужен текст. Отмена: /admin")
    try:
        note = core.set_note(db, int(key[5:]), text, "bot")
    except Refused as e:
        return await m.answer(f"{e}.")
    editing.clear()
    await m.answer("Сохранено. Игрок увидит: " + (note or "только «Запусти бота»"), parse_mode=None, reply_markup=PANEL)


@admin_r.callback_query(F.data.startswith("cnote:"))
async def edit_note(c: CallbackQuery):
    wizard.clear()
    editing.clear()
    editing[ADMIN] = f"note:{number(c.data, 'cnote:') or 0}"
    await c.answer()
    await c.message.answer(NOTE_ASK, reply_markup=note_kb())


@admin_r.callback_query(F.data.startswith("note:"))
async def ready_note(c: CallbackQuery):
    i, w, key = number(c.data, "note:"), wizard.get(ADMIN), str(editing.get(ADMIN, ""))
    await c.answer()
    if i is None or i >= len(core.NOTES):
        return
    if key.startswith("note:"):
        return await save_note(c.message, key, core.NOTES[i][1])
    if w and "link" in w and "note" not in w:
        w["note"] = core.NOTES[i][1]
        await ask_price(c.message)


@admin_r.callback_query(F.data.startswith("new:"))
async def new_task(c: CallbackQuery):
    kind = c.data[4:]
    if kind not in KINDS:
        return await c.answer()
    wizard[ADMIN] = {"kind": kind}
    await c.answer()
    await c.message.answer(f"Пришли ссылку на {KINDS[kind]} (https://t.me/...).\n"
                           + ("Сначала проверь сам: запусти этого бота и попробуй переслать его сообщение. "
                              "Если пересылка запрещена, задание выполнить не получится." if kind == "bot" else
                              "Для приватного канала или чата: ссылка и ID через пробел."))


@admin_r.message(F.text, ~F.text.startswith("/"), lambda m: ADMIN in wizard)
async def steps(m: Message, bot: Bot):
    w = wizard[ADMIN]
    try:
        if "link" not in w:
            link, *cid = m.text.split()
            try:
                chat = await core.resolve_chat(bot, w["kind"], link, cid[0] if cid else "")
            except Refused as e:
                return await m.answer(f"{e} и пришли ссылку снова.")
            w.update(link=link, chat=chat)
            if w["kind"] == "bot":
                return await m.answer(NOTE_ASK, reply_markup=note_kb())
            w["note"] = ""
            return await ask_price(m)
        if "note" not in w:
            try:
                w["note"] = core.clean_note(m.text)
            except Refused as e:
                return await m.answer(f"{e}. Пришли короче.")
            return await ask_price(m)
        if "price" not in w:
            price = round(float(m.text.replace(",", ".")) * 100)
            assert MIN_PRICE <= price <= core.MAX_PRICE
            w["price"] = price
            return await m.answer("Сколько людей спонсор уже ОПЛАТИЛ?")
        slots = int(m.text)
        assert 0 < slots <= core.MAX_SLOTS
    except Exception:
        return await m.answer("Не получилось, проверь и пришли ещё раз. Отмена: /admin")
    try:
        cid = await core.create_camp(bot, db, w["link"], w["chat"], w["price"], slots, "bot", w["note"])
    except Refused as e:
        return await m.answer(f"{e}.")
    wizard.clear()
    await m.answer(f"Задание {cid} добавлено. Предоплата: {stars(w['price'] * slots)}.",
                   reply_markup=kb([button("📣 Оповестить игроков", "notify", "success")],
                                   [button("➕ Ещё задание", "adm:add")]))
    if w["kind"] == "bot":
        await ask_mode(m, cid)


@admin_r.callback_query(F.data == "notify")
async def notify(c: CallbackQuery, bot: Bot):
    await c.message.edit_reply_markup()
    await c.answer("Отправляю")
    markup = kb([button("🎯 Смотреть задания", "tasks", "success")])
    text = (f"{pe('fire')} <b>Новые задания уже здесь!</b>\n\n"
            f"Забирай <b>+{st(TASK_REWARD)}</b> за каждое — награда приходит сразу {pe('rocket')}")
    await cast(c, bot, banner("tasks"), text, markup)


async def cast(c, bot, path, text, markup, file_id=None):
    """Рассылка текста или картинки с подписью всем незаблокированным игрокам."""
    if sending:
        return await c.message.answer("Рассылка уже идёт.")
    sending.add(1)
    core.audit(db, "bot", "broadcast")
    photo = {"id": file_id}

    async def deliver(uid, caption):
        if file_id or path and os.path.exists(path):
            msg = await bot.send_photo(uid, photo.get("id") or FSInputFile(path), caption=caption, reply_markup=markup)
            photo["id"] = msg.photo[-1].file_id
        else:
            await bot.send_message(uid, caption, reply_markup=markup)

    async def one_user(uid):
        try:
            await deliver(uid, text)
        except Exception as e:
            if "<tg-emoji" not in text or "retry" in type(e).__name__.lower():
                raise
            await deliver(uid, plain(text))
    lost = []
    try:
        sent, _ = await core.broadcast(db, one_user, lost)
    finally:
        sending.clear()
    await c.message.answer(f"Оповещено: {sent}\n" + lost_text(lost))


@admin_r.callback_query(F.data.startswith("stop:"))
async def stop_task(c: CallbackQuery):
    cid = number(c.data, "stop:")
    with core.tx(db):
        db.execute("UPDATE camps SET active=0 WHERE id=?", (cid,))
        core.audit(db, "bot", "camp_stop", id=cid)
    await c.message.edit_reply_markup()
    await c.answer("Убрано")


@admin_r.callback_query(F.data.startswith(("ok:", "bad:")))
async def review(c: CallbackQuery, bot: Bot):
    action, uid, cid = c.data.split(":")
    uid = int(uid)
    chat = one("SELECT chat FROM tasks WHERE user=? AND camp=? AND status='wait'", uid, int(cid))
    if not chat:
        return await c.answer("Уже обработано")
    if action == "ok":
        done = core.confirm(db, uid, chat, old="wait")
    else:
        done = db.execute("DELETE FROM tasks WHERE user=? AND chat=? AND status='wait'", (uid, chat)).rowcount
    await c.message.edit_reply_markup()
    if not done:
        return await c.answer("Уже обработано")
    await c.answer("Готово")
    try:
        await bot.send_message(uid, f"✅ Задание принято! +{stars(TASK_REWARD)} на балансе" if action == "ok"
                               else "❌ Задание не принято. Проверь, что задание выполнено, и попробуй снова.")
    except Exception:
        pass


@admin_r.callback_query(F.data.startswith(("pay:", "no:")))
async def decide(c: CallbackQuery, bot: Bot):
    action, oid = c.data.split(":")
    try:
        uid, amount = core.decide_out(db, int(oid), action == "pay", "bot")
    except Refused:
        return await c.answer("Уже обработано")
    await c.message.edit_reply_markup()
    await c.answer("Готово")
    try:
        await bot.send_message(uid, f"🎁 Подарок на {stars(amount)} отправлен! Спасибо, что ты с Bear Stars 🐻"
                               if action == "pay" else f"Заявка отклонена, {stars(amount)} вернулись на баланс.")
    except Exception:
        pass


async def track_join(event: ChatMemberUpdated, bot: Bot):
    old = event.old_chat_member
    new = event.new_chat_member

    def is_member(member):
        return (
            member.status in ("member", "administrator", "creator")
            or (member.status == "restricted" and member.is_member)
        )

    if is_member(old) or not is_member(new):
        return

    invite = event.invite_link
    link = invite.invite_link if invite else None
    if not link:
        return

    chat = "@" + event.chat.username.lower() if event.chat.username else str(event.chat.id)
    row = db.execute(
        "SELECT id FROM camps WHERE chat IN (?,?) AND track_link=? AND active=1",
        (chat, str(event.chat.id), link)
    ).fetchone()
    if not row:
        return

    camp_id = row[0]
    user = new.user
    cur = db.execute(
        "INSERT OR IGNORE INTO campaign_joins"
        "(camp,user_id,username,first_name,joined_at) VALUES(?,?,?,?,?)",
        (camp_id, user.id, user.username, user.first_name, int(time.time()))
    )
    if not cur.rowcount:
        return

    username = "@" + user.username if user.username else "не указан"
    message = (
        "Новое вступление по Bear Stars\n\n"
        f"Кампания: #{camp_id}\n"
        f"Пользователь: {html.escape(username)}\n"
        f"Имя: {html.escape(user.first_name or 'не указано')}\n"
        f"Telegram ID: <code>{user.id}</code>\n"
        f"Время: {time.strftime('%d.%m.%Y %H:%M:%S')}"
    )
    try:
        await bot.send_message(ADMIN, message)
    except Exception:
        logging.exception("Не удалось отправить уведомление админу")


# ---------- фоновые задачи ----------

async def send_notices(bot):
    """Доставляет сообщения из таблицы notices (их пишут и бот, и веб-API)."""
    for nid, uid, text in db.execute("SELECT id,user,text FROM notices ORDER BY id LIMIT 30").fetchall():
        db.execute("DELETE FROM notices WHERE id=?", (nid,))
        try:
            await bot.send_message(uid, html.escape(text))
        except Exception as e:
            logging.info("Уведомление %s не доставлено: %s", uid, type(e).__name__)
        await asyncio.sleep(0.05)


async def daily(bot):
    """Раз в сутки в REPORT_HOUR: отчёт и свежая копия базы админу."""
    today = time.strftime("%Y-%m-%d")
    if time.localtime().tm_hour < REPORT_HOUR or core.meta(db, "last_daily") == today:
        return
    core.set_meta(db, "last_daily", today)
    await bot.send_message(ADMIN, report(), parse_mode=None)
    data = await asyncio.to_thread(core.snapshot)
    await bot.send_document(ADMIN, BufferedInputFile(data, f"bear-stars-{today}.sqlite3"),
                            caption="Ежедневная копия базы")


async def newyear_end(bot):
    """Когда ивент закончился, один раз напоминает админу вернуть обычную тему."""
    if newyear.active():
        if core.meta(db, "ny_seen") != "1":
            core.set_meta(db, "ny_seen", "1")
    elif core.meta(db, "ny_seen") == "1":
        core.set_meta(db, "ny_seen", "0")
        await bot.send_message(ADMIN, f"🎄 Новогодний ивент закончился.\nВыдано призов: {stars(core.event_paid(db))}\n"
                               + ("Тема бота ещё новогодняя: /admin → 🎄 Новый год → Выключить." if festive() else ""))


async def worker(bot):
    tick = 0
    while True:
        for job in (send_notices, ask_proofs, daily, newyear_end) + ((check_holds,) if tick % 60 == 0 else ()):
            try:
                await job(bot)
            except Exception:
                logging.exception("worker %s", job.__name__)
        tick += 1
        await asyncio.sleep(10)


async def watching_task(bot):
    async def tell(text):
        try:
            await bot.send_message(ADMIN, text, parse_mode=None)
        except Exception as e:
            logging.warning("Админу не доставлено: %s", type(e).__name__)
    try:
        await watch.run(db, tell)
    except ImportError:
        logging.warning("Нет библиотеки telethon: автопроверка заданий «Бот» выключена")


async def setup(bot):
    """Кнопка Mini App рядом с полем ввода и список команд."""
    try:
        if WEB_APP:
            await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="Bear Stars", web_app=WebAppInfo(url=WEB_APP)))
        await bot.set_my_commands([BotCommand(command="start", description="Главное меню"),
                                   BotCommand(command="promo", description="Активировать промокод")])
    except Exception as e:
        logging.warning("Не удалось настроить меню: %s", e)


async def main():
    from aiogram.client.default import DefaultBotProperties
    logging.basicConfig(level=logging.INFO)
    if not ADMIN:
        raise SystemExit("Задай ADMIN_ID")
    bot = Bot(os.environ["BOT_TOKEN"], default=DefaultBotProperties(parse_mode="HTML"))
    dp = Dispatcher()
    for r in (admin_r, user_r):
        r.message.middleware(guard)
        r.callback_query.middleware(guard)
        dp.include_router(r)
    dp.chat_member.register(track_join)
    while True:                     # нет интернета при запуске: ждём связь, а не выключаемся
        try:
            await bot.me()
            break
        except (TelegramNetworkError, TelegramServerError) as e:
            logging.warning("Нет связи с Telegram, пробую снова: %s", e)
            await asyncio.sleep(5)
    await setup(bot)
    task = asyncio.create_task(worker(bot))
    watcher = asyncio.create_task(watching_task(bot))
    try:
        await dp.start_polling(bot, allowed_updates=["message", "callback_query", "chat_member"])
    finally:
        task.cancel()
        watcher.cancel()


if __name__ == "__main__":
    asyncio.run(main())
