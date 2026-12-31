"""Bear Stars: бот заданий со звёздами. pip install aiogram
Запуск: задай переменные BOT_TOKEN и ADMIN_ID, затем python star_bot.py"""
import asyncio, html, logging, os, random, sqlite3, time
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (CallbackQuery, FSInputFile, InlineKeyboardButton as Btn,
                           InlineKeyboardMarkup as Kb, InputMediaPhoto, Message,
                           ChatMemberUpdated)

# все суммы в сотых долях звезды: 25 = 0.25 ⭐
TASK_REWARD, REF_REWARD, MIN_WITHDRAW = 25, 100, 2500
MIN_PRICE = 100          # меньше 1 ⭐ за подписчика от спонсора не берём
OPEN_REF, REF_TASKS = 5, 3
HOLD = 3 * 86400
ADMIN = int(os.getenv("ADMIN_ID", "0"))
assert MIN_PRICE * REF_TASKS > TASK_REWARD * REF_TASKS + REF_REWARD, "настройки ведут в минус"

db = sqlite3.connect(os.getenv("DB", "bot.db"), isolation_level=None)
db.executescript("""
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT, ref INTEGER,
 balance INTEGER DEFAULT 0, banned INTEGER DEFAULT 0, ref_paid INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS camps(id INTEGER PRIMARY KEY, chat TEXT, link TEXT,
 price INTEGER, slots INTEGER, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS tasks(user INTEGER, camp INTEGER, chat TEXT, status TEXT,
 ts INTEGER, UNIQUE(user, chat));
CREATE TABLE IF NOT EXISTS outs(id INTEGER PRIMARY KEY, user INTEGER, amount INTEGER,
 status TEXT DEFAULT 'wait');
CREATE TABLE IF NOT EXISTS promos(code TEXT PRIMARY KEY, amount INTEGER, uses INTEGER);
CREATE TABLE IF NOT EXISTS look(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS used(code TEXT, user INTEGER, UNIQUE(code, user));
""")

cols = {r[1] for r in db.execute("PRAGMA table_info(camps)")}
if "track_link" not in cols:
    db.execute("ALTER TABLE camps ADD COLUMN track_link TEXT")
db.execute("""CREATE TABLE IF NOT EXISTS campaign_joins(
    camp INTEGER, user_id INTEGER, username TEXT, first_name TEXT,
    joined_at INTEGER, UNIQUE(camp, user_id))""")

def one(sql, *a):
    row = db.execute(sql, a).fetchone()
    return row[0] if row else None

def stars(x):
    return f"{x / 100:g} ⭐"

def done_count(uid):
    return one("SELECT COUNT(*) FROM tasks WHERE user=? AND status IN('done','revoked')", uid)

def free_slots(cid):
    return one("SELECT slots-(SELECT COUNT(*) FROM tasks WHERE camp=camps.id AND status!='cancel') "
               "FROM camps WHERE id=? AND active=1", cid) or 0

def profit():
    """Заработано по подтверждённым подпискам минус всё, что обещано игрокам."""
    income, tasks = db.execute(
        "SELECT COALESCE(SUM(price),0), COUNT(*) FROM tasks JOIN camps ON camps.id=camp "
        "WHERE status IN('done','revoked')").fetchone()
    refs = one("SELECT COALESCE(SUM(ref_paid),0) FROM users") * REF_REWARD
    promo_used = one("SELECT COALESCE(SUM(amount),0) FROM used JOIN promos USING(code)")
    promo_left = one("SELECT COALESCE(SUM(amount*uses),0) FROM promos")
    return income - tasks * TASK_REWARD - refs - promo_used - promo_left

def register(uid, name, arg=""):
    if one("SELECT 1 FROM users WHERE id=?", uid):
        return
    ref = int(arg) if arg.isascii() and arg.isdigit() and len(arg) < 16 else None
    if ref == uid or not ref or done_count(ref) < OPEN_REF:
        ref = None
    db.execute("INSERT INTO users(id,name,ref) VALUES(?,?,?)", (uid, name, ref))

def confirm(uid, chat):
    """Подписка выдержала 3 дня: платим игроку и, если пора, пригласившему."""
    cur = db.execute("UPDATE tasks SET status='done' WHERE user=? AND chat=? AND status='hold'", (uid, chat))
    if not cur.rowcount:
        return
    db.execute("UPDATE users SET balance=balance+? WHERE id=?", (TASK_REWARD, uid))

async def subscribed(bot, chat, uid):
    """True / False, а None значит проверить не получилось (никого не наказываем)."""
    if chat.startswith("bot:"):
        return None          # запуск чужого бота Telegram проверить не даёт
    try:
        m = await bot.get_chat_member(chat, uid)
    except Exception:
        logging.warning("Не могу проверить %s: бот точно админ?", chat)
        return None
    return m.status in ("member", "administrator", "creator") or bool(getattr(m, "is_member", False))

async def check_holds(bot):
    for uid, chat in db.execute("SELECT user,chat FROM tasks WHERE status='hold' AND ts<=?",
                                (int(time.time()) - HOLD,)).fetchall():
        ok = await subscribed(bot, chat, uid)
        if ok:
            confirm(uid, chat)
        elif ok is False:
            db.execute("UPDATE tasks SET status='cancel' WHERE user=? AND chat=? AND status='hold'", (uid, chat))

async def request_out(bot, uid, amount):
    if one("SELECT 1 FROM outs WHERE user=? AND status='wait'", uid):
        return "Твоя заявка уже на проверке.", 0

    balance = one("SELECT balance FROM users WHERE id=? AND banned=0", uid)
    if balance is None:
        return "Аккаунт недоступен.", 0

    if amount == 100000:
        amount = balance
        if amount < 100000:
            return "Для заявки 1000+ ⭐ нужно накопить минимум 1000 ⭐.", 0

    if amount not in (2500, 5000, 10000, 25000, 50000, 75000) and amount < 100000:
        return "Недопустимая сумма.", 0

    if balance < amount:
        return f"Недостаточно звёзд. Баланс: {stars(balance)}.", 0

    chats = db.execute(
        "SELECT DISTINCT chat FROM tasks WHERE user=? AND status='done'",
        (uid,)
    ).fetchall()

    missing = []
    for (chat,) in chats:
        if chat.startswith("bot:"):
            continue
        result = await subscribed(bot, chat, uid)
        if result is None:
            return f"Не удалось проверить подписку на {chat}. Попробуй позже.", 0
        if result is False:
            link = one(
                "SELECT COALESCE(track_link,link) FROM camps WHERE chat=? ORDER BY active DESC LIMIT 1",
                chat
            )
            missing.append(link or chat)

    if missing:
        return "Сначала подпишись обратно на каналы:\n" + "\n".join(missing), 0

    cur = db.execute(
        "UPDATE users SET balance=balance-? WHERE id=? AND balance>=? AND banned=0",
        (amount, uid, amount)
    )
    if not cur.rowcount:
        return "Не удалось создать заявку. Проверь баланс.", 0

    db.execute("INSERT INTO outs(user,amount) VALUES(?,?)", (uid, amount))
    return "Заявка создана. Подарок будет отправлен вручную.", amount

def kb(*rows):
    return Kb(inline_keyboard=[[Btn(**b) for b in r] for r in rows])

def button(text, data):
    return {"text": text, "callback_data": data}

SLOTS = {"tasks": "📋 Задания", "me": "👤 Профиль", "ref": "🔗 Пригласить",
         "top": "🏆 Топ", "out": "💸 Вывод"}
STYLES = {"tasks": "primary", "out": "success"}     # синий и зелёный

def saved(key):
    return one("SELECT v FROM look WHERE k=?", key)

def menu_button(key):
    emoji, text = saved(key), SLOTS[key]
    b = button(text.split(" ", 1)[1] if emoji else text, key)
    if emoji:
        b["icon_custom_emoji_id"] = emoji
    if key in STYLES:
        b["style"] = STYLES[key]
    return b

def main_menu():
    b = menu_button
    return kb([b("tasks"), b("me")], [b("ref"), b("top")], [b("out")])

async def sticker(m):
    if saved("sticker"):
        try:
            await m.answer_sticker(saved("sticker"))
        except Exception:
            logging.warning("Стикер не отправился")

captcha, last, wizard, shots, editing = {}, {}, {}, {}, {}
user_r, admin_r = Router(), Router()
user_r.message.filter(F.chat.type == "private")
admin_r.message.filter(F.chat.type == "private", F.from_user.id == ADMIN)
admin_r.callback_query.filter(F.from_user.id == ADMIN)

async def guard(handler, event, data):
    uid = event.from_user.id
    if one("SELECT banned FROM users WHERE id=?", uid):
        return
    if uid != ADMIN:
        if time.time() - last.get(uid, 0) < 0.7:
            if isinstance(event, CallbackQuery):
                await event.answer("Не так быстро")
            return
        last[uid] = time.time()
    return await handler(event, data)

@user_r.message(CommandStart())
async def start(m: Message, command: CommandObject):
    uid = m.from_user.id
    if one("SELECT 1 FROM users WHERE id=?", uid):
        await sticker(m)
        return await show(m, "home", "🐻 <b>Bear Stars</b>\nВыбирай:", main_menu())
    fruits = ["🍎", "🍌", "🍇", "🍒"]
    right = random.choice(fruits)
    captcha[uid] = (right, command.args or "")
    await m.answer(f"Проверка: нажми {right}",
                   reply_markup=kb([button(f, f"cap:{f}") for f in random.sample(fruits, 4)]))

@user_r.callback_query(F.data.startswith("cap:"))
async def solve(c: CallbackQuery):
    saved = captcha.pop(c.from_user.id, None)
    if not saved or c.data[4:] != saved[0]:
        return await c.answer("Неверно. Напиши /start ещё раз.", show_alert=True)
    register(c.from_user.id, c.from_user.full_name, saved[1])
    await sticker(c.message)
    await c.message.delete()
    await show(c.message, "home", "🐻 <b>Добро пожаловать в Bear Stars!</b>\nВыбирай:", main_menu())

BANNERS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "banners")
file_ids = {}

async def show(m, key, text, markup, edit=False):
    """Экран с баннером. edit=True меняет текущее сообщение, не засоряя чат."""
    path = os.path.join(BANNERS, key + ".jpg")
    if not os.path.exists(path):
        return await m.answer(text, reply_markup=markup)
    photo = file_ids.get(key) or FSInputFile(path)
    try:
        if edit and m.photo:
            sent = await m.edit_media(InputMediaPhoto(media=photo, caption=text, parse_mode="HTML"),
                                      reply_markup=markup)
        else:
            sent = await m.answer_photo(photo, caption=text, reply_markup=markup)
    except Exception as e:
        return logging.warning("Экран %s: %s", key, e)
    if getattr(sent, "photo", None):
        file_ids[key] = sent.photo[-1].file_id

def bar(n, total):
    n = min(n, total)
    return "🟩" * n + "⬜" * (total - n) + f"  {n}/{total}"

def styled(text, data, style):
    return {"text": text, "callback_data": data, "style": style}

BACK = kb([styled("⬅️ В меню", "home", "primary")])

async def task_screen(m, uid, after=0):
    rows = [r for r in db.execute(
        "SELECT id,COALESCE(track_link,link),chat FROM camps WHERE active=1 AND chat NOT IN "
        "(SELECT chat FROM tasks WHERE user=?) ORDER BY id", (uid,)).fetchall() if free_slots(r[0]) > 0]
    if not rows:
        return await show(m, "tasks", "😴 <b>Заданий пока нет</b>\nЗагляни позже.", BACK, True)
    cid, link, chat = next((r for r in rows if r[0] > after), rows[0])
    if chat.startswith("bot:"):
        what = "Запусти <a href=\"{}\">бота</a> и пришли скриншот"
        action = styled("📸 Отправить скрин", f"shot:{cid}", "success")
        warn = "Скриншот проверяется вручную."
    else:
        what = "Подпишись на <a href=\"{}\">канал</a> и нажми «Подтвердить»"
        action = styled("✅ Подтвердить", f"chk:{cid}", "success")
        warn = "Не отписывайся 3 дня, иначе награда не начислится."
    text = (f"💬 {what.format(html.escape(link))}\n\n<b>Награда: +{stars(TASK_REWARD)}</b>\n\n"
            f"<blockquote>⚠️ <b>Важно:</b> {warn}</blockquote>")
    await show(m, "tasks", text, kb(
        [{"text": "🔗 Перейти", "url": link, "style": "success"}, action],
        [styled("⬅️ В меню", "home", "primary"), styled("⏭ Пропустить", f"skip:{cid}", "primary")]), True)

@user_r.callback_query(F.data.startswith("skip:"))
async def skip(c: CallbackQuery):
    if not one("SELECT 1 FROM users WHERE id=?", c.from_user.id):
        return await c.answer("Сначала /start", show_alert=True)
    await c.answer()
    await task_screen(c.message, c.from_user.id, int(c.data[5:]))

@user_r.callback_query(F.data.in_({"home", "tasks", "me", "ref", "top", "out"}))
async def menu(c: CallbackQuery, bot: Bot):
    uid, key = c.from_user.id, c.data
    if not one("SELECT 1 FROM users WHERE id=?", uid):
        return await c.answer("Сначала /start", show_alert=True)
    await c.answer()
    if key == "tasks":
        return await task_screen(c.message, uid)
    balance = one("SELECT balance FROM users WHERE id=?", uid)
    n, markup = done_count(uid), BACK
    if key == "home":
        text = f"🐻 <b>Bear Stars</b>\n\nВыполняй задания и получай ⭐\n💰 Баланс: <b>{stars(balance)}</b>"
        markup = main_menu()
    elif key == "me":
        hold = one("SELECT COUNT(*) FROM tasks WHERE user=? AND status='hold'", uid)
        text = (f"👤 <b>Профиль</b>\n\n💰 Баланс: <b>{stars(balance)}</b>\n"
                f"⏳ Ожидает: {stars(hold * TASK_REWARD)}\n✅ Выполнено: {n}")
    elif key == "ref":
        if n < OPEN_REF:
            text = f"🔒 <b>Ссылка откроется после {OPEN_REF} заданий</b>\n\n{bar(n, OPEN_REF)}"
        else:
            me = await bot.me()
            invited = one("SELECT COUNT(*) FROM users WHERE ref=?", uid) or 0
            text = (f"🔗 <b>Приглашай друзей в Bear Stars</b>\n\n"
                    f"Приглашено: <b>{invited}</b>\n\n"
                    f"<code>https://t.me/{me.username}?start={uid}</code>")
    elif key == "top":
        rows = db.execute(
            "SELECT u.name, COUNT(r.id) FROM users u "
            "JOIN users r ON r.ref=u.id "
            "WHERE u.banned=0 GROUP BY u.id "
            "ORDER BY COUNT(r.id) DESC LIMIT 10"
        ).fetchall()
        text = "🏆 <b>Топ приглашающих</b>\n\n" + ("\n".join(
            f"{i}. {html.escape(name[:40])}: {k}" for i, (name, k) in enumerate(rows, 1)) or "Пока пусто.")
    else:
        progress = bar(int(max(balance, 0) * 10 // MIN_WITHDRAW), 10).rsplit("  ", 1)[0]
        text = (f"💸 <b>Вывод от {stars(MIN_WITHDRAW)}</b>\n\n💰 Баланс: <b>{stars(balance)}</b>\n{progress}")
        markup = kb(
            [button("25 ⭐", "withdraw:2500"), button("50 ⭐", "withdraw:5000")],
            [button("100 ⭐", "withdraw:10000"), button("250 ⭐", "withdraw:25000")],
            [button("500 ⭐", "withdraw:50000"), button("750 ⭐", "withdraw:75000")],
            [button("1000+ ⭐ (весь баланс)", "withdraw:100000")],
            [button("⬅️ В меню", "home")]
        )
    await show(c.message, key, text, markup, True)

@user_r.callback_query(F.data.startswith("withdraw:"))
async def withdraw(c: CallbackQuery, bot: Bot):
    uid = c.from_user.id
    if not one("SELECT 1 FROM users WHERE id=?", uid):
        return await c.answer("Сначала /start", show_alert=True)
    if not c.from_user.username:
        return await c.answer("Поставь username в настройках Telegram.", show_alert=True)

    amount = int(c.data.split(":")[1])
    text, requested = await request_out(bot, uid, amount)
    await c.answer(text[:190], show_alert=True)

    if requested:
        await show(
            c.message, "out",
            f"Заявка создана!\n\nСумма: {stars(requested)}\nПодарок отправят вручную.",
            BACK, True
        )
        await bot.send_message(
            ADMIN,
            f"Новая заявка на вывод: {stars(requested)}\n"
            f"Пользователь: @{c.from_user.username}\nID: {uid}\n/outs"
        )

@user_r.callback_query(F.data.startswith("chk:"))
async def check(c: CallbackQuery, bot: Bot):
    uid, cid = c.from_user.id, int(c.data[4:])
    chat = one("SELECT chat FROM camps WHERE id=? AND active=1", cid)
    if not chat or not one("SELECT 1 FROM users WHERE id=?", uid):
        return await c.answer("Задание недоступно")
    if not await subscribed(bot, chat, uid):
        return await c.answer("Подписка не найдена", show_alert=True)
    if free_slots(cid) <= 0:
        return await c.answer("Места закончились", show_alert=True)
    cur = db.execute("INSERT OR IGNORE INTO tasks VALUES(?,?,?,'hold',?)", (uid, cid, chat, int(time.time())))
    if cur.rowcount:
        confirm(uid, chat)
    await c.answer("Засчитано! Награда начислена на баланс." if cur.rowcount else "Уже засчитано", show_alert=True)
    await task_screen(c.message, uid, cid)

@user_r.callback_query(F.data.startswith("shot:"))
async def ask_shot(c: CallbackQuery):
    shots[c.from_user.id] = int(c.data[5:])
    await c.answer()
    await c.message.answer("Пришли скриншот одним фото.")

@user_r.message(F.photo)
async def got_shot(m: Message, bot: Bot):
    uid = m.from_user.id
    cid = shots.pop(uid, None)
    chat = one("SELECT chat FROM camps WHERE id=? AND active=1", cid)
    if not chat or not chat.startswith("bot:") or free_slots(cid) <= 0 \
            or not one("SELECT 1 FROM users WHERE id=?", uid):
        return await m.answer("Задание недоступно.")
    if not db.execute("INSERT OR IGNORE INTO tasks VALUES(?,?,?,'wait',?)",
                      (uid, cid, chat, int(time.time()))).rowcount:
        return await m.answer("Уже отправлено.")
    await bot.send_photo(ADMIN, m.photo[-1].file_id, caption=f"Задание {cid}, игрок {uid}",
                         reply_markup=kb([button("✅ Принять", f"ok:{uid}:{cid}"),
                                          button("❌ Отклонить", f"bad:{uid}:{cid}")]))
    await m.answer("Отправлено на проверку.")

@user_r.message(Command("promo"))
async def promo(m: Message, command: CommandObject):
    uid, code = m.from_user.id, (command.args or "").strip().upper()
    amount = one("SELECT amount FROM promos WHERE code=? AND uses>0", code)
    if not amount or done_count(uid) < 1:
        return await m.answer("Код недоступен (нужно хотя бы 1 выполненное задание).")
    if not db.execute("INSERT OR IGNORE INTO used VALUES(?,?)", (code, uid)).rowcount:
        return await m.answer("Ты уже использовал этот код.")
    db.execute("UPDATE promos SET uses=uses-1 WHERE code=?", (code,))
    db.execute("UPDATE users SET balance=balance+? WHERE id=?", (amount, uid))
    await m.answer(f"+{stars(amount)}")

HELP = """Админ-панель. Ещё команды:
/ban ID, /unban ID
/newpromo КОД сумма количество
/delpromo КОД
/send текст
/backup"""

PANEL = kb([button("➕ Добавить задание", "adm:add")], [button("📋 Задания", "adm:camps")],
           [button("💸 Заявки", "adm:outs"), button("📊 Статистика", "adm:stats")],
           [button("🎨 Оформление", "adm:look")])
KINDS = {"channel": "канал", "chat": "чат", "bot": "бот"}

@admin_r.message(Command("admin", "camps", "outs", "stats", "ban", "unban", "newpromo", "delpromo", "send", "backup"))
async def admin(m: Message, command: CommandObject, bot: Bot):
    cmd, args = command.command, (command.args or "").split()
    if cmd == "admin":
        wizard.clear()
        editing.clear()
    try:
        if cmd == "camps":
            rows = db.execute("SELECT id,link FROM camps WHERE active=1").fetchall()
            for i, link in rows:
                await m.answer(f"Задание {i}: {link}\nСвободно мест: {free_slots(i)}", parse_mode=None,
                               reply_markup=kb([button("🗑 Убрать", f"stop:{i}")]))
            text = f"Активных заданий: {len(rows)}"
        elif cmd == "outs":
            rows = db.execute("SELECT o.id,o.user,o.amount,u.name,u.ref_paid FROM outs o "
                              "JOIN users u ON u.id=o.user WHERE status='wait' LIMIT 10").fetchall()
            for oid, uid, amount, name, refs in rows:
                chat = await bot.get_chat(uid)
                await m.answer(
                    f"#{oid} {html.escape(name)} @{chat.username} (ID {uid})\n{stars(amount)}, "
                    f"заданий {done_count(uid)}, друзей {refs}\nСначала отправь подарок, потом жми «Выплатил».",
                    reply_markup=kb([button("✅ Выплатил", f"pay:{oid}"), button("❌ Отклонить", f"no:{oid}")]))
            text = f"Заявок: {len(rows)}"
        elif cmd == "stats":
            text = (f"Игроков: {one('SELECT COUNT(*) FROM users')}\n"
                    f"Долг на балансах: {stars(one('SELECT COALESCE(SUM(balance),0) FROM users'))}\n"
                    f"В заявках: {stars(one('SELECT COALESCE(SUM(amount),0) FROM outs WHERE status=?', 'wait'))}\n"
                    f"Выплачено: {stars(one('SELECT COALESCE(SUM(amount),0) FROM outs WHERE status=?', 'paid'))}\n"
                    f"Твоя прибыль: {stars(profit())}")
        elif cmd in ("ban", "unban"):
            db.execute("UPDATE users SET banned=? WHERE id=?", (int(cmd == "ban"), int(args[0])))
            text = "Готово."
        elif cmd == "newpromo":
            code, amount, uses = args[0].strip().upper(), round(float(args[1]) * 100), int(args[2])
            if amount <= 0 or uses <= 0:
                return await m.answer("Сумма и количество использований должны быть больше нуля.")
            db.execute("INSERT INTO promos VALUES(?,?,?)", (code, amount, uses))
            text = "Код создан."
        elif cmd == "delpromo":
            if not args:
                return await m.answer("Использование: /delpromo КОД")
            code = args[0].strip().upper()
            cur = db.execute("DELETE FROM promos WHERE code=?", (code,))
            text = "Промокод удалён." if cur.rowcount else "Такого промокода нет."
        elif cmd == "send":
            msg, sent = html.escape(command.args or ""), 0
            if not msg:
                raise ValueError
            for (uid,) in db.execute("SELECT id FROM users WHERE banned=0").fetchall():
                try:
                    await bot.send_message(uid, msg)
                    sent += 1
                except Exception:
                    pass
                await asyncio.sleep(0.1)
            text = f"Отправлено: {sent}"
        elif cmd == "backup":
            return await m.answer_document(FSInputFile(os.getenv("DB", "bot.db")))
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
    if c.data == "adm:look":
        names = {**SLOTS, "sticker": "🐻 Стикер приветствия"}
        return await c.message.answer("Что меняем?", reply_markup=kb(
            *[[button(v, f"look:{k}")] for k, v in names.items()],
            [button("♻️ Сбросить всё", "look:reset")]))
    if c.data == "adm:add":
        return await c.message.answer("Что добавить?", reply_markup=kb(
            [button(v.title(), f"new:{k}") for k, v in KINDS.items()]))
    await admin(c.message, CommandObject(command=c.data[4:]), bot)

@admin_r.callback_query(F.data.startswith("look:"))
async def choose_look(c: CallbackQuery):
    key = c.data[5:]
    await c.answer()
    editing.clear()
    if key == "reset":
        db.execute("DELETE FROM look WHERE k NOT LIKE 'support_contact_%'")
        return await c.message.answer("Сброшено.", reply_markup=PANEL)
    editing[ADMIN] = key
    await c.message.answer("Пришли стикер." if key == "sticker" else
                           "Пришли один премиум-эмодзи (не стикер).")

@admin_r.message(lambda m: ADMIN in editing and not (m.text or "").startswith("/"))
async def set_look(m: Message):
    key = editing[ADMIN]
    if key == "sticker":
        value = m.sticker.file_id if m.sticker else None
    else:
        value = next((e.custom_emoji_id for e in m.entities or [] if e.type == "custom_emoji"), None)
    if not value:
        return await m.answer("Это не то. Пришли ещё раз или нажми /admin.")
    if key != "sticker":
        try:                        # проверяем, разрешает ли Telegram такую кнопку
            await m.answer("Так будет выглядеть:", reply_markup=kb(
                [{"text": "Пример", "callback_data": "x", "icon_custom_emoji_id": value}]))
        except Exception:
            return await m.answer("Telegram не разрешил. Нужен Premium у владельца бота.")
    db.execute("INSERT OR REPLACE INTO look VALUES(?,?)", (key, value))
    editing.clear()
    await m.answer("Сохранено.", reply_markup=PANEL)

@admin_r.callback_query(F.data.startswith("new:"))
async def new_task(c: CallbackQuery):
    kind = c.data[4:]
    wizard[ADMIN] = {"kind": kind}
    await c.answer()
    await c.message.answer(f"Пришли ссылку на {KINDS[kind]} (https://t.me/...).\n"
                           "Для приватного канала или чата: ссылка и ID через пробел.")

@admin_r.message(F.text, ~F.text.startswith("/"), lambda m: ADMIN in wizard)
async def steps(m: Message, bot: Bot):
    w = wizard[ADMIN]
    try:
        if "link" not in w:
            link, *cid = m.text.split()
            assert link.startswith("https://t.me/")
            name = link[13:].split("?")[0].strip("/")
            if w["kind"] == "bot":
                chat = "bot:" + name.lower()
            else:
                chat = cid[0] if cid else "@" + name
                me = await bot.get_chat_member(chat, bot.id)
                if me.status != "administrator":
                    return await m.answer("Сделай бота админом и пришли ссылку снова.")
            w.update(link=link, chat=chat)
            return await m.answer(f"Сколько спонсор платит за 1 человека, ⭐? Минимум {MIN_PRICE / 100:g}.")
        if "price" not in w:
            price = round(float(m.text.replace(",", ".")) * 100)
            assert MIN_PRICE <= price <= 1_000_000
            w["price"] = price
            return await m.answer("Сколько людей спонсор уже ОПЛАТИЛ?")
        slots = int(m.text)
        assert 0 < slots <= 100_000
    except Exception:
        return await m.answer("Не получилось, проверь и пришли ещё раз. Отмена: /admin")
    track_link = None
    if not w["chat"].startswith("bot:"):
        try:
            invite = await bot.create_chat_invite_link(
                chat_id=w["chat"], name="Bear Stars"
            )
            track_link = invite.invite_link
        except Exception:
            logging.exception("Не удалось создать ссылку кампании")
            return await m.answer(
                "Не удалось создать отслеживаемую ссылку. "
                "Проверь права бота: ему нужно разрешение приглашать пользователей."
            )
    cur = db.execute(
        "INSERT INTO camps(chat,link,track_link,price,slots) VALUES(?,?,?,?,?)",
        (w["chat"], w["link"], track_link, w["price"], slots)
    )
    wizard.clear()
    await m.answer(f"Задание {cur.lastrowid} добавлено. Предоплата: {stars(w['price'] * slots)}.",
                   reply_markup=kb([button("📣 Оповестить игроков", "notify")],
                                   [button("➕ Ещё задание", "adm:add")]))

@admin_r.callback_query(F.data == "notify")
async def notify(c: CallbackQuery, bot: Bot):
    await c.message.edit_reply_markup()
    await c.answer("Отправляю")
    path = os.path.join(BANNERS, "tasks.jpg")
    markup = kb([{"text": "📝 Перейти к заданиям", "callback_data": "tasks", "style": "primary"}])
    text, photo, sent = "🔄 <b>Задания обновились!</b>\n\nВыполняй и забирай звёздочки ⭐", None, 0
    for (uid,) in db.execute("SELECT id FROM users WHERE banned=0").fetchall():
        try:
            if os.path.exists(path):
                msg = await bot.send_photo(uid, photo or FSInputFile(path), caption=text, reply_markup=markup)
                photo = msg.photo[-1].file_id
            else:
                await bot.send_message(uid, text, reply_markup=markup)
            sent += 1
        except Exception:
            pass
        await asyncio.sleep(0.1)
    await c.message.answer(f"Оповещено: {sent}")

@admin_r.callback_query(F.data.startswith("stop:"))
async def stop_task(c: CallbackQuery):
    db.execute("UPDATE camps SET active=0 WHERE id=?", (int(c.data[5:]),))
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
        db.execute("UPDATE tasks SET status='hold' WHERE user=? AND chat=?", (uid, chat))
        confirm(uid, chat)
    else:
        db.execute("DELETE FROM tasks WHERE user=? AND chat=?", (uid, chat))
    await c.message.edit_reply_markup()
    await c.answer("Готово")
    try:
        await bot.send_message(uid, "Задание принято!" if action == "ok" else "Скриншот отклонён.")
    except Exception:
        pass

@admin_r.callback_query(F.data.startswith(("pay:", "no:")))
async def decide(c: CallbackQuery, bot: Bot):
    action, oid = c.data.split(":")
    row = db.execute("SELECT user,amount FROM outs WHERE id=? AND status='wait'", (int(oid),)).fetchone()
    if not row:
        return await c.answer("Уже обработано")
    uid, amount = row
    db.execute("UPDATE outs SET status=? WHERE id=?", ("paid" if action == "pay" else "no", int(oid)))
    if action == "no":
        db.execute("UPDATE users SET balance=balance+? WHERE id=?", (amount, uid))
    await c.message.edit_reply_markup()
    await c.answer("Готово")
    try:
        await bot.send_message(uid, "Подарок отправлен!" if action == "pay" else "Заявка отклонена, звёзды возвращены.")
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

    chat = "@" + event.chat.username if event.chat.username else str(event.chat.id)
    row = db.execute(
        "SELECT id FROM camps WHERE chat=? AND track_link=? AND active=1",
        (chat, link)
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
        "Новое вступление по Bear Stars\\n\\n"
        f"Кампания: #{camp_id}\\n"
        f"Пользователь: {html.escape(username)}\\n"
        f"Имя: {html.escape(user.first_name or 'не указано')}\\n"
        f"Telegram ID: <code>{user.id}</code>\\n"
        f"Время: {time.strftime('%d.%m.%Y %H:%M:%S')}"
    )
    try:
        await bot.send_message(ADMIN, message)
    except Exception:
        logging.exception("Не удалось отправить уведомление админу")


async def worker(bot):
    while True:
        try:
            await check_holds(bot)
        except Exception:
            logging.exception("worker")
        await asyncio.sleep(600)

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
    task = asyncio.create_task(worker(bot))
    await dp.start_polling(
        bot, allowed_updates=["message", "callback_query", "chat_member"]
    )

if __name__ == "__main__":
    asyncio.run(main())
