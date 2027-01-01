"""Bear Stars: общая логика бота и веб-API.

Всё, что меняет баланс, заявки, промокоды и задания, живёт только здесь,
чтобы у бота и Mini App были одинаковые проверки. Файл должен лежать
рядом со star_bot.py и web_api.py.
"""
import asyncio, json, logging, math, os, re, sqlite3, tempfile, time, unicodedata
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse

# все суммы в сотых долях звезды: 25 = 0.25 ⭐
TASK_REWARD, REF_REWARD, MIN_WITHDRAW = 25, 100, 2500
MIN_PRICE, MAX_PRICE, MAX_SLOTS = 100, 1_000_000, 100_000
OPEN_REF, REF_TASKS = 5, 3
NOTE_MAX = 300                             # длина комментария к заданию с ботом
# готовые комментарии: (кнопка, что увидит игрок)
NOTES = (("Только запустить", ""),
         ("Подписаться на спонсоров", "Подпишись на всех спонсоров, которых покажет бот, и нажми там «Проверить»"),
         ("Выполнить задание", "Выполни первое задание внутри бота"),
         ("Спонсоры и задание", "Подпишись на всех спонсоров, которых покажет бот, и выполни там первое задание"))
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
    CREATE TABLE IF NOT EXISTS proofs(id INTEGER PRIMARY KEY, chat TEXT, msg INTEGER, text TEXT, ts INTEGER,
     state TEXT, people TEXT, UNIQUE(chat, msg));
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
        for table, column, kind in (("camps", "track_link", "TEXT"), ("camps", "note", "TEXT"), ("camps", "auto", "INTEGER DEFAULT 0"),
                                    ("camps", "word", "TEXT"), ("starts", "names", "TEXT"), ("starts", "asked", "INTEGER"),
                                    ("outs", "ts", "INTEGER"),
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


def mark_start(db, uid, cid, names=()):
    """Запоминает, когда игрок впервые открыл задание с ботом и как его тогда звали."""
    db.execute("INSERT INTO starts(user,camp,ts,names) VALUES(?,?,?,?) ON CONFLICT(user,camp) DO UPDATE SET names=excluded.names",
               (uid, cid, int(time.time()), json.dumps(list(names), ensure_ascii=False)))


# ---------- автопроверка заданий «Бот» по сообщениям владельцу (читает watch.py) ----------

PROOF_WAIT = 86400                         # сколько ждём сообщение о выполнении


def tidy(text):
    """Имена и сообщения в одном виде: без невидимых символов и лишних пробелов."""
    text = "".join(c for c in unicodedata.normalize("NFC", text or "") if unicodedata.category(c) != "Cf")
    return re.sub(r"[\s\u3164\u115f\u1160\u2800]+", " ", text).strip()


def person_names(first, last="", username=""):
    """Как игрока могут назвать в сообщении."""
    found = (f"{first or ''} {last or ''}", first, "@" + username if username else "")
    return list(dict.fromkeys(n for n in map(tidy, found) if n))


def named(text, names):
    """Есть ли в тексте имя целиком: «Саша» не находится внутри «Сашатан»."""
    text = tidy(text)
    return any(re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", text) for n in names)


def is_auto(db, chat):
    return bool(one(db, "SELECT 1 FROM camps WHERE chat=? AND auto=1 AND chat LIKE 'bot:%' LIMIT 1", chat))


def watching(db):
    return time.time() - int(meta(db, "watch_ok") or 0) < 600


def auto_chats(db):
    return [r["chat"] for r in db.execute("""SELECT DISTINCT chat FROM camps c WHERE auto=1 AND chat LIKE 'bot:%'
        AND (active=1 OR EXISTS(SELECT 1 FROM tasks t WHERE t.camp=c.id AND t.status='wait'))""")]


def ask_check(db, uid, cid, names):
    """Игрок нажал «Проверить»: ставим в очередь, награду выдаст settle."""
    started = one(db, "SELECT ts FROM starts WHERE user=? AND camp=?", uid, cid)
    if not started:
        raise Refused("Сначала открой задание и запусти бота")
    if not watching(db):
        raise Refused("Проверка сейчас не работает. Попробуй позже, задание не пропадёт")
    take_task(db, uid, cid, "wait")
    db.execute("UPDATE starts SET asked=?, names=? WHERE user=? AND camp=?",
               (int(time.time()), json.dumps(list(names), ensure_ascii=False), uid, cid))


def add_proof(db, chat, msg, text, ts, fresh=True):
    """fresh=False: старое сообщение, только образец текста. Вызывается внутри транзакции."""
    words = [tidy(r["word"]).lower() for r in db.execute("SELECT word FROM camps WHERE chat=? AND auto=1", (chat,))]
    fits = not words or any(w in tidy(text).lower() for w in words)
    db.execute("INSERT OR IGNORE INTO proofs(chat,msg,text,ts,state) VALUES(?,?,?,?,?)",
               (chat, msg, text[:1000], ts, "new" if fresh and fits else "old"))


def settle(db, chat):
    """Сопоставляет новые сообщения с игроками. Один подходит: награда. Несколько: решает админ."""
    now = int(time.time())
    for p in db.execute("SELECT * FROM proofs WHERE chat=? AND state='new' AND ts>? ORDER BY id",
                        (chat, now - 2 * PROOF_WAIT)).fetchall():
        fit = [r for r in db.execute("""SELECT s.user, s.names, t.status FROM starts s JOIN camps c ON c.id=s.camp
            LEFT JOIN tasks t ON t.user=s.user AND t.chat=c.chat JOIN users u ON u.id=s.user AND u.banned=0
            WHERE c.chat=? AND s.ts<=? AND COALESCE(t.status,'cancel') IN ('wait','cancel')""", (chat, p["ts"] + 60))
               if named(p["text"], json.loads(r["names"] or "[]"))]
        # имя вроде «Новый» есть почти в каждом сообщении этого бота: по нему человека не узнать
        others = [r["text"] for r in db.execute("SELECT text FROM proofs WHERE chat=? AND id!=? ORDER BY id DESC LIMIT 20", (chat, p["id"]))]
        known = len(others) >= 3                # пока образцов мало, решает админ
        if known:
            fit = [r for r in fit if 2 * sum(named(t, json.loads(r["names"])) for t in others) < len(others)]
        ready = [r for r in fit if r["status"] == "wait"]
        if not ready:
            continue                            # игрок ещё не нажал «Проверить» или это человек не от нас
        if known and len({r["user"] for r in fit}) == 1:
            db.execute("UPDATE proofs SET state='used', people=? WHERE id=?", (str(ready[0]["user"]), p["id"]))
            accept(db, ready[0]["user"], chat)
        else:
            people = list(dict.fromkeys(r["user"] for r in ready))[:8]
            db.execute("UPDATE proofs SET state='ask', people=? WHERE id=?", (json.dumps(people), p["id"]))


def accept(db, uid, chat):
    if not confirm(db, uid, chat, old="wait"):
        return False
    notice(db, uid, f"✅ Задание принято! +{TASK_REWARD / 100:g} ⭐ на балансе")
    return True


def expire(db, chat):
    """Сообщение о выполнении не пришло за сутки: отказ, задание можно взять снова."""
    for r in db.execute("""SELECT t.user FROM tasks t JOIN starts s ON s.user=t.user AND s.camp=t.camp
            WHERE t.chat=? AND t.status='wait' AND s.asked>0 AND s.asked<?""", (chat, int(time.time()) - PROOF_WAIT)).fetchall():
        if any(r["user"] in json.loads(p["people"]) for p in
               db.execute("SELECT people FROM proofs WHERE chat=? AND state IN ('ask','asked')", (chat,))):
            continue                            # ждём ответа админа, игрок не виноват
        if db.execute("UPDATE tasks SET status='cancel' WHERE user=? AND chat=? AND status='wait'", (r["user"], chat)).rowcount:
            notice(db, r["user"], "❌ Задание с ботом не подтвердилось. Проверь, что всё выполнено, и попробуй снова.")


def take_forward(db, uid, username, sent):
    """Игрок переслал сообщение бота username, отправленное в момент sent. Засчитывает задание."""
    chat = "bot:" + (username or "").lower()
    camps = [r["id"] for r in db.execute("SELECT id FROM camps WHERE chat=? AND active=1 ORDER BY id", (chat,))]
    if not camps:
        raise Refused("Для этого бота сейчас нет задания")
    if is_auto(db, chat):
        raise Refused("Для этого задания пересылать ничего не нужно. Открой его и нажми «Проверить»")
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


def clean_note(text):
    note = str(text or "").strip()
    if len(note) > NOTE_MAX:
        raise Refused(f"Комментарий: не длиннее {NOTE_MAX} символов")
    return note


def set_note(db, cid, text, source):
    note = clean_note(text)
    with tx(db):
        if not db.execute("UPDATE camps SET note=? WHERE id=? AND active=1 AND chat LIKE 'bot:%'", (note, cid)).rowcount:
            raise Refused("Активное задание с ботом не найдено")
        audit(db, source, "camp_note", id=cid, note=note)
    return note


def set_check(db, cid, auto, word, source):
    """Способ проверки задания «Бот»: по сообщению владельцу или по пересылке."""
    word = tidy(str(word or ""))[:60] if auto else ""
    with tx(db):
        chat = one(db, "SELECT chat FROM camps WHERE id=? AND active=1 AND chat LIKE 'bot:%'", cid)
        if not chat:
            raise Refused("Активное задание с ботом не найдено")
        # способ один на бота, даже если заданий с ним несколько
        db.execute("UPDATE camps SET auto=?, word=? WHERE chat=?", (int(bool(auto)), word, chat))
        audit(db, source, "camp_check", id=cid, auto=bool(auto), word=word)


async def create_camp(bot, db, link, chat, price, slots, source, note=""):
    note = clean_note(note) if chat.startswith("bot:") else ""
    if not MIN_PRICE <= price <= MAX_PRICE or not 1 <= slots <= MAX_SLOTS:
        raise Refused("Цена: от 1 до 10000 Stars, мест: от 1 до 100000")
    track = None
    if not chat.startswith("bot:"):
        try:
            track = (await bot.create_chat_invite_link(chat_id=chat, name="Bear Stars")).invite_link
        except Exception:
            raise Refused("Не удалось создать отслеживаемую ссылку. Боту нужно право приглашать пользователей")
    with tx(db):
        cid = db.execute("INSERT INTO camps(chat,link,track_link,price,slots,note) VALUES(?,?,?,?,?,?)",
                         (chat, link, track, price, slots, note)).lastrowid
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
