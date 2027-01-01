"""Bear Stars: общая логика бота и веб-API.

Всё, что меняет баланс, заявки, промокоды и задания, живёт только здесь,
чтобы у бота и Mini App были одинаковые проверки. Файл должен лежать
рядом со star_bot.py и web_api.py.
"""
import asyncio, json, logging, math, os, re, sqlite3, tempfile, time
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse

# все суммы в сотых долях звезды: 25 = 0.25 ⭐
TASK_REWARD, REF_REWARD, MIN_WITHDRAW = 25, 100, 2500
MIN_PRICE, MAX_PRICE, MAX_SLOTS = 100, 1_000_000, 100_000
OPEN_REF, REF_TASKS = 5, 3
OUT_AMOUNTS = (2500, 5000, 10000, 25000, 50000, 75000)
OUT_ALL_FROM = 100000                      # «весь баланс» доступен от 1000 ⭐

ADMIN_ID = int(os.getenv("ADMIN_ID") or 0)
DB_PATH = Path(os.getenv("DB") or Path.home() / "bearstars" / "bot.db").expanduser()
HOLD_DAYS = float(os.getenv("HOLD_DAYS") or 0)   # 0 = платить сразу после проверки подписки
WITHDRAW_AGE = int(float(os.getenv("WITHDRAW_AGE_HOURS") or 24) * 3600)  # вывод не раньше, чем через сутки после регистрации
HOLD = int(HOLD_DAYS * 86400)


class Refused(Exception):
    """Отказ с текстом, который можно показать пользователю."""


# ---------- база ----------

def connect():
    db = sqlite3.connect(DB_PATH, isolation_level=None, timeout=10)
    db.row_factory = sqlite3.Row
    # LIKE в SQLite различает регистр русских букв, поэтому ищем через fold()
    db.create_function("fold", 1, lambda v: str(v if v is not None else "").lower(), deterministic=True)
    return db


@contextmanager
def session():
    """Короткое подключение, которое гарантированно закрывается."""
    db = connect()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def tx(db):
    """Всё или ничего. BEGIN IMMEDIATE блокирует запись из второго процесса,
    поэтому проверка и списание неделимы. Внутри нельзя использовать await."""
    db.execute("BEGIN IMMEDIATE")
    try:
        yield db
    except BaseException:
        db.execute("ROLLBACK")
        raise
    db.execute("COMMIT")


def init(db):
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
    CREATE TABLE IF NOT EXISTS starts(user INTEGER, camp INTEGER, ts INTEGER, UNIQUE(user, camp));
    CREATE TABLE IF NOT EXISTS campaign_joins(camp INTEGER, user_id INTEGER, username TEXT,
     first_name TEXT, joined_at INTEGER, UNIQUE(camp, user_id));
    CREATE TABLE IF NOT EXISTS admin_log(id INTEGER PRIMARY KEY, ts INTEGER, source TEXT,
     action TEXT, detail TEXT);
    CREATE TABLE IF NOT EXISTS event_log(id INTEGER PRIMARY KEY, user INTEGER, kind TEXT,
     stars INTEGER DEFAULT 0, flakes INTEGER DEFAULT 0, ts INTEGER, day TEXT, done INTEGER DEFAULT 0);
    CREATE INDEX IF NOT EXISTS event_user ON event_log(user, day);
    CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS notices(id INTEGER PRIMARY KEY, user INTEGER, text TEXT);
    CREATE TABLE IF NOT EXISTS ref_log(ref INTEGER, friend INTEGER PRIMARY KEY, ts INTEGER);
    CREATE INDEX IF NOT EXISTS tasks_camp ON tasks(camp);
    CREATE INDEX IF NOT EXISTS users_ref ON users(ref);
    """)
    with tx(db):
        for table, column, kind in (("camps", "track_link", "TEXT"), ("outs", "ts", "INTEGER"),
                                    ("users", "joined", "INTEGER"), ("used", "ts", "INTEGER"),
                                    ("used", "amount", "INTEGER")):
            if column not in {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
                if (table, column) == ("used", "amount"):       # старые активации: сумма известна, пока промокод не удалён
                    db.execute("UPDATE used SET amount=(SELECT amount FROM promos p WHERE p.code=used.code)")
        db.execute("DELETE FROM look WHERE k='last_daily'")     # служебная отметка переехала в meta
        # @Channel и @channel это один канал: иначе за него можно получить награду дважды
        db.execute("UPDATE camps SET chat=lower(chat) WHERE chat LIKE '@%' AND chat!=lower(chat)")
        db.execute("UPDATE OR IGNORE tasks SET chat=lower(chat) WHERE chat LIKE '@%' AND chat!=lower(chat)")
    try:
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_wait ON outs(user) WHERE status='wait'")
    except sqlite3.IntegrityError:
        logging.warning("У кого-то уже две заявки в ожидании. Обработай их и перезапусти.")
    try:
        os.chmod(DB_PATH, 0o600)
    except OSError:
        pass


def snapshot():
    """Целостная копия базы, даже если в этот момент в неё пишут."""
    fd, path = tempfile.mkstemp(suffix=".sqlite3")
    os.close(fd)
    try:
        with session() as src:
            dst = sqlite3.connect(path)
            try:
                src.backup(dst)
            finally:
                dst.close()
        return Path(path).read_bytes()
    finally:
        os.unlink(path)


def one(db, sql, *a):
    row = db.execute(sql, a).fetchone()
    return row[0] if row else None


def event_paid(db, uid=None):
    """Сколько звёзд выдано призами событий: всего или одному игроку."""
    if uid is None:
        return one(db, "SELECT COALESCE(SUM(stars),0) FROM event_log")
    return one(db, "SELECT COALESCE(SUM(stars),0) FROM event_log WHERE user=?", uid)


def meta(db, key):
    return one(db, "SELECT v FROM meta WHERE k=?", key)


def set_meta(db, key, value):
    db.execute("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)", (key, value))


def notice(db, uid, text):
    """Сообщение пользователю. Его отправит бот, даже если событие случилось в веб-API."""
    db.execute("INSERT INTO notices(user,text) VALUES(?,?)", (uid, text))


def ref_need(db):
    """Сколько заданий открывают реф-ссылку. 0: админ выключил ограничение."""
    return 0 if meta(db, "ref_free") == "1" else OPEN_REF


def set_ref_limit(db, on, source):
    with tx(db):
        set_meta(db, "ref_free", "0" if on else "1")
        audit(db, source, "ref_limit_on" if on else "ref_limit_off")


def audit(db, source, action, **detail):
    db.execute("INSERT INTO admin_log(ts,source,action,detail) VALUES(?,?,?,?)",
               (int(time.time()), source, action, json.dumps(detail, ensure_ascii=False)))


class Limiter:
    """Не больше limit событий за window секунд на ключ."""
    def __init__(self, limit, window=60):
        self.limit, self.window, self.hits = limit, window, {}

    def allow(self, key):
        now = time.monotonic()
        if len(self.hits) > 10000:          # не даём словарю расти бесконечно
            self.hits = {k: q for k, q in self.hits.items() if q and now - q[-1] < self.window}
        q = self.hits.setdefault(key, deque())
        while q and now - q[0] >= self.window:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        return True


# ---------- пользователи и задания ----------

def require_user(db, uid):
    u = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not u:
        raise Refused("Сначала запусти бота и пройди регистрацию")
    if u["banned"]:
        raise Refused("Аккаунт заблокирован")
    return u


def done_count(db, uid):
    return one(db, "SELECT COUNT(*) FROM tasks WHERE user=? AND status IN('done','revoked')", uid)


def free_slots(db, cid):
    return one(db, "SELECT slots-(SELECT COUNT(*) FROM tasks WHERE camp=camps.id AND status!='cancel') "
                   "FROM camps WHERE id=? AND active=1", cid) or 0


def take_task(db, uid, cid, status):
    """Занимает место в задании. Отменённое задание можно взять заново."""
    with tx(db):
        require_user(db, uid)
        chat = one(db, "SELECT chat FROM camps WHERE id=? AND active=1", cid)
        if not chat:
            raise Refused("Задание недоступно")
        old = one(db, "SELECT status FROM tasks WHERE user=? AND chat=?", uid, chat)
        if old and old != "cancel":
            raise Refused("Задание уже отправлено на проверку" if old in ("hold", "wait") else "Уже засчитано")
        if free_slots(db, cid) <= 0:
            raise Refused("Места закончились")
        db.execute("INSERT INTO tasks(user,camp,chat,status,ts) VALUES(?,?,?,?,?) ON CONFLICT(user,chat) "
                   "DO UPDATE SET camp=excluded.camp, status=excluded.status, ts=excluded.ts",
                   (uid, cid, chat, status, int(time.time())))
    if status == "hold" and (HOLD <= 0 or chat.startswith("bot:")):
        confirm(db, uid, chat)
    return chat


def mark_start(db, uid, cid):
    """Запоминает, когда игрок впервые открыл задание с ботом."""
    db.execute("INSERT OR IGNORE INTO starts(user,camp,ts) VALUES(?,?,?)", (uid, cid, int(time.time())))


def take_forward(db, uid, username, sent):
    """Игрок переслал сообщение бота username, отправленное в момент sent. Засчитывает задание."""
    chat = "bot:" + (username or "").lower()
    camps = [r["id"] for r in db.execute("SELECT id FROM camps WHERE chat=? AND active=1 ORDER BY id", (chat,))]
    if not camps:
        raise Refused("Для этого бота сейчас нет задания")
    started = one(db, "SELECT MIN(s.ts) FROM starts s JOIN camps c ON c.id=s.camp WHERE s.user=? AND c.chat=? AND c.active=1", uid, chat)
    if not started:
        raise Refused("Сначала открой это задание в разделе «Задания»")
    if sent < started - 60:                  # минута запаса: часы телефона и Telegram могут расходиться
        raise Refused("Это старое сообщение. Напиши тому боту /start и перешли его новый ответ")
    return take_task(db, uid, next((c for c in camps if free_slots(db, c) > 0), camps[0]), "hold")


def confirm(db, uid, chat, old="hold"):
    """Засчитывает задание и начисляет награду ровно один раз."""
    with tx(db):
        cur = db.execute("UPDATE tasks SET status='done' WHERE user=? AND chat=? AND status=?", (uid, chat, old))
        if cur.rowcount:
            db.execute("UPDATE users SET balance=balance+? WHERE id=?", (TASK_REWARD, uid))
            pay_referral(db, uid)
        return bool(cur.rowcount)


def pay_referral(db, uid):
    """Друг выполнил REF_TASKS заданий: один раз платим тому, кто его пригласил.
    Вызывается внутри транзакции confirm."""
    ref = one(db, "SELECT ref FROM users WHERE id=? AND banned=0", uid)
    if not ref or done_count(db, uid) < REF_TASKS:
        return
    if one(db, "SELECT banned FROM users WHERE id=?", ref) != 0:
        return
    if not db.execute("INSERT OR IGNORE INTO ref_log(ref,friend,ts) VALUES(?,?,?)",
                      (ref, uid, int(time.time()))).rowcount:
        return                          # за этого друга уже платили
    db.execute("UPDATE users SET balance=balance+?, ref_paid=ref_paid+1 WHERE id=?", (REF_REWARD, ref))
    notice(db, ref, f"🤝 Твой друг выполнил {REF_TASKS} задания! +{REF_REWARD / 100:g} ⭐ на баланс")


async def subscription(bot, chat, uid):
    """yes / no; unknown: временный сбой; broken: бот больше не видит этот канал."""
    from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
    if chat.startswith("bot:"):
        return "broken"                     # запуск чужого бота Telegram проверить не даёт
    try:
        m = await bot.get_chat_member(chat, uid)
    except TelegramBadRequest as e:
        text = str(e).lower()
        if any(s in text for s in ("user not found", "member not found", "participant_id_invalid",
                                   "user_not_participant")):
            return "no"
        logging.warning("Не могу проверить %s: бот точно админ?", chat)
        return "broken"
    except TelegramForbiddenError:
        logging.warning("Бота удалили из %s", chat)
        return "broken"
    except Exception as e:
        logging.warning("Сбой проверки %s: %s", chat, type(e).__name__)
        return "unknown"
    ok = m.status in ("member", "administrator", "creator") or bool(getattr(m, "is_member", False))
    return "yes" if ok else "no"


# ---------- вывод ----------

def _out_value(db, uid, amount):
    u = require_user(db, uid)
    left = (u["joined"] or 0) + WITHDRAW_AGE - time.time()
    if left > 0:
        raise Refused(f"Вывод откроется через {math.ceil(left / 3600)} ч после регистрации")
    if one(db, "SELECT 1 FROM outs WHERE user=? AND status='wait'", uid):
        raise Refused("Твоя заявка уже на проверке")
    if amount == "all":
        if u["balance"] < OUT_ALL_FROM:
            raise Refused("Весь баланс можно вывести от 1000 ⭐")
        return u["balance"]
    if amount not in OUT_AMOUNTS:
        raise Refused("Недопустимая сумма")
    if amount > u["balance"]:
        raise Refused("Недостаточно звёзд")
    return amount


async def request_out(bot, db, uid, amount):
    """amount: сумма из OUT_AMOUNTS или "all".
    Возвращает (сумма, каналы, подписку на которые проверить не удалось)."""
    _out_value(db, uid, amount)             # дешёвый отказ до запросов к Telegram
    missing, broken = [], []
    chats = [r["chat"] for r in db.execute("SELECT DISTINCT chat FROM tasks WHERE user=? AND status='done' "
                                           "AND chat NOT LIKE 'bot:%'", (uid,))]
    gate = asyncio.Semaphore(8)             # по несколько каналов сразу, но не упираясь в лимиты Telegram

    async def ask(chat):
        async with gate:
            return await subscription(bot, chat, uid)
    for chat, state in zip(chats, await asyncio.gather(*map(ask, chats))):
        if state == "unknown":
            raise Refused("Не удалось проверить подписки. Попробуй позже")
        if state == "broken":
            broken.append(chat)
        if state == "no":
            missing.append(one(db, "SELECT COALESCE(track_link,link) FROM camps WHERE chat=? "
                                   "ORDER BY active DESC LIMIT 1", chat) or chat)
    if missing:
        raise Refused("Сначала подпишись обратно на каналы:\n" + "\n".join(missing))
    with tx(db):                            # пока ждали Telegram, всё могло измениться
        value = _out_value(db, uid, amount)
        db.execute("UPDATE users SET balance=balance-? WHERE id=?", (value, uid))
        db.execute("INSERT INTO outs(user,amount,ts) VALUES(?,?,?)", (uid, value, int(time.time())))
    return value, broken


def decide_out(db, oid, paid, source):
    with tx(db):
        cur = db.execute("UPDATE outs SET status=? WHERE id=? AND status='wait'", ("paid" if paid else "no", oid))
        if not cur.rowcount:
            raise Refused("Заявка уже обработана")
        uid, amount = db.execute("SELECT user,amount FROM outs WHERE id=?", (oid,)).fetchone()
        if not paid:
            db.execute("UPDATE users SET balance=balance+? WHERE id=?", (amount, uid))
        audit(db, source, "out_paid" if paid else "out_refused", id=oid, user=uid, amount=amount)
    return uid, amount


# ---------- промокоды ----------

def redeem(db, uid, code):
    with tx(db):
        require_user(db, uid)
        if done_count(db, uid) < 1:
            raise Refused("Сначала выполни хотя бы одно задание")
        amount = one(db, "SELECT amount FROM promos WHERE code=? AND uses>0", code)
        if not amount:
            raise Refused("Промокод недействителен")
        if not db.execute("INSERT OR IGNORE INTO used(code,user,amount,ts) VALUES(?,?,?,?)",
                          (code, uid, amount, int(time.time()))).rowcount:
            raise Refused("Ты уже использовал этот промокод")
        db.execute("UPDATE promos SET uses=uses-1 WHERE code=?", (code,))
        db.execute("UPDATE users SET balance=balance+? WHERE id=?", (amount, uid))
    return amount


def create_promo(db, code, amount, uses, source):
    if not re.fullmatch(r"[A-Z0-9_-]{3,40}", code):
        raise Refused("Код: 3–40 символов, только латиница, цифры, _ и -")
    if not 0 < amount <= 100_000_000 or not 0 < uses <= 1_000_000:
        raise Refused("Сумма и количество активаций должны быть больше нуля")
    with tx(db):
        if not db.execute("INSERT OR IGNORE INTO promos(code,amount,uses) VALUES(?,?,?)",
                          (code, amount, uses)).rowcount:
            raise Refused("Такой промокод уже существует")
        audit(db, source, "promo_create", code=code, amount=amount, uses=uses)


# ---------- кампании ----------

async def resolve_chat(bot, kind, link, chat_id=""):
    """Проверяет ссылку и права бота, возвращает единое имя чата для базы."""
    if kind not in ("channel", "chat", "bot"):
        raise Refused("Неизвестный тип задания")
    try:
        url = urlparse(link)
    except ValueError:
        url = urlparse("")
    path = url.path.strip("/")
    if url.scheme != "https" or url.netloc.lower() not in ("t.me", "www.t.me") or not path \
            or re.search(r"\s", link) or len(link) > 300:
        raise Refused("Нужна корректная ссылка https://t.me/...")
    slug = path.split("/")[0]
    public = re.fullmatch(r"[A-Za-z0-9_]{4,32}", slug) and slug != "joinchat"
    if kind == "bot":
        if not public:
            raise Refused("Укажи публичную ссылку на Telegram-бота")
        return "bot:" + slug.lower()
    if chat_id and not re.fullmatch(r"@[A-Za-z0-9_]{4,32}|-\d{5,20}", chat_id):
        raise Refused("ID канала: @username или -100...")
    if not chat_id and not public:
        raise Refused("Для приватной ссылки обязательно укажи ID канала или чата")
    try:
        chat = await bot.get_chat(chat_id or "@" + slug)
        member = await bot.get_chat_member(chat.id, bot.id)
    except Exception:
        raise Refused("Бот не видит этот канал или чат. Добавь его администратором")
    if member.status != "administrator":
        raise Refused("Сначала выдай боту права администратора в канале или чате")
    return "@" + chat.username.lower() if chat.username else str(chat.id)


async def create_camp(bot, db, link, chat, price, slots, source):
    if not MIN_PRICE <= price <= MAX_PRICE or not 1 <= slots <= MAX_SLOTS:
        raise Refused("Цена: от 1 до 10000 Stars, мест: от 1 до 100000")
    track = None
    if not chat.startswith("bot:"):
        try:
            track = (await bot.create_chat_invite_link(chat_id=chat, name="Bear Stars")).invite_link
        except Exception:
            raise Refused("Не удалось создать отслеживаемую ссылку. Боту нужно право приглашать пользователей")
    with tx(db):
        cid = db.execute("INSERT INTO camps(chat,link,track_link,price,slots) VALUES(?,?,?,?,?)",
                         (chat, link, track, price, slots)).lastrowid
        audit(db, source, "camp_create", id=cid, chat=chat, price=price, slots=slots)
    return cid


async def broadcast(db, send, lost=None):
    """send(uid) отправляет одно сообщение. Учитывает паузы, которые просит Telegram.
    lost: список, куда складываются (id, причина) тех, кому не дошло."""
    from aiogram.exceptions import TelegramRetryAfter
    sent = failed = 0
    for (uid,) in db.execute("SELECT id FROM users WHERE banned=0").fetchall():
        for _ in range(2):
            try:
                await send(uid)
                sent += 1
                break
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after + 1)
            except Exception as e:
                failed += 1
                if lost is not None:
                    lost.append((uid, str(e)))
                break
        else:
            failed += 1
            if lost is not None:
                lost.append((uid, "retry after"))
        await asyncio.sleep(0.1)
    return sent, failed
