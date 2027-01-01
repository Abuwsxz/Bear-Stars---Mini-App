"""Bear Stars: API для Mini App. Нужны BOT_TOKEN и ADMIN_ID, рядом должен лежать core.py."""
import asyncio, hashlib, hmac, json, logging, math, os, re, time
from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web

import core, newyear
from core import ADMIN_ID, REF_REWARD, REF_TASKS, TASK_REWARD, Limiter, Refused, one, session, tx

BASE = Path.home() / "bearstars" / "web"
TOKEN = os.getenv("BOT_TOKEN", "")
ORIGINS = {o.strip().rstrip("/") for o in os.getenv(
    "WEB_ORIGIN", "https://bear-stars.tramplindonald2.workers.dev").split(",") if o.strip()}
AUTH_AGE = 86400              # сколько живёт вход пользователя, сек
ADMIN_AUTH_AGE = int(os.getenv("ADMIN_AUTH_AGE") or 3600)   # админу нужен свежий вход

BOT = web.AppKey("bot", object)
JOBS = web.AppKey("jobs", set)

LIMIT_ALL = Limiter(120)
LIMITS = {                    # действия, которые дороже или интересны для перебора
    "/api/promo/redeem": Limiter(5),
    "/api/withdrawals": Limiter(5),
    "check": Limiter(15),
    "newyear": Limiter(20),
}
NUM = r":\d{1,18}"            # id в адресе: только число, влезающее в SQLite


# ---------- вход и защита ----------

def auth(request):
    raw = request.headers.get("X-Telegram-Init-Data", "")
    pairs = parse_qsl(raw, keep_blank_values=True)
    data = dict(pairs)
    received = data.pop("hash", "")
    if not received or len(pairs) != len(data) + 1:
        raise web.HTTPUnauthorized(text="Открой приложение через Telegram-бота")
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected.encode(), received.encode("utf-8", "replace")):
        raise web.HTTPUnauthorized(text="Неверная подпись")
    try:
        age = time.time() - int(data["auth_date"])
        user = json.loads(data["user"])
        uid = int(user["id"])
    except (KeyError, ValueError, TypeError):
        raise web.HTTPUnauthorized(text="Недействительная авторизация")
    if not -300 <= age <= AUTH_AGE:
        raise web.HTTPUnauthorized(text="Сессия устарела. Закрой и открой приложение заново")
    return uid, user, age


@web.middleware
async def outer(request, handler):
    """CORS, заголовки безопасности и перевод ошибок в понятный ответ."""
    origin = request.headers.get("Origin", "")
    if request.method == "OPTIONS" and request.path.startswith("/api/"):
        response = web.Response(status=204)
    else:
        try:
            response = await handler(request)
        except web.HTTPException as exc:
            headers = {k: v for k, v in exc.headers.items() if k.lower() not in ("content-type", "content-length")}
            response = web.Response(status=exc.status, text=exc.text or exc.reason, headers=headers)
        except Refused as exc:
            response = web.Response(status=400, text=str(exc))
        except (asyncio.CancelledError, ConnectionResetError):
            raise
        except Exception:
            logging.exception("%s %s", request.method, request.path)
            response = web.Response(status=500, text="Ошибка сервера. Попробуй позже")
    if origin in ORIGINS:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Telegram-Init-Data"
        response.headers["Access-Control-Max-Age"] = "86400"
    response.headers["Vary"] = "Origin"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@web.middleware
async def security(request, handler):
    """Единственная точка допуска: новый маршрут /api/admin/* закрыт автоматически."""
    path = request.path
    if not path.startswith("/api/"):
        return await handler(request)
    uid, user, age = auth(request)
    request["uid"], request["tg_user"] = uid, user
    if not LIMIT_ALL.allow(uid):
        raise web.HTTPTooManyRequests(text="Слишком много запросов. Подожди минуту")
    is_admin = bool(ADMIN_ID) and uid == ADMIN_ID
    if path.startswith("/api/admin/"):
        if not is_admin:
            raise web.HTTPForbidden(text="Доступ запрещён")
        if age > ADMIN_AUTH_AGE:
            raise web.HTTPUnauthorized(text="Для админ-панели нужен свежий вход. Закрой и открой приложение заново")
        return await handler(request)
    if request.method == "POST":
        limit = LIMITS.get("check" if path.endswith("/check") else
                           "newyear" if path.startswith("/api/newyear/") else path)
        if limit and not limit.allow(uid):
            raise web.HTTPTooManyRequests(text="Слишком много попыток. Подожди минуту")
    with session() as db:
        banned = one(db, "SELECT banned FROM users WHERE id=?", uid)
    if banned is None:
        raise web.HTTPForbidden(text="Сначала запусти бота и пройди регистрацию")
    # заблокированный видит только свой статус и контакты поддержки
    if banned and path not in ("/api/me", "/api/support"):
        raise web.HTTPForbidden(text="Аккаунт заблокирован")
    return await handler(request)


async def body(r):
    try:
        data = await r.json()
    except ValueError:
        raise Refused("Некорректный запрос")
    if not isinstance(data, dict):
        raise Refused("Некорректный запрос")
    return data


def cents(value):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise Refused("Укажи корректную сумму")
    if isinstance(value, bool) or not math.isfinite(number) or not 0 <= number <= 1_000_000_000:
        raise Refused("Сумма вне допустимого диапазона")
    return round(number * 100)


def integer(value, low, high, text):
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        raise Refused(text)
    if isinstance(value, bool) or not low <= number <= high:
        raise Refused(text)
    return number


async def tell(bot, uid, text):
    try:
        await bot.send_message(uid, text)
    except Exception as e:
        logging.warning("Сообщение %s не доставлено: %s", uid, type(e).__name__)


# ---------- пользователь ----------

def qualified(db, uid):
    return one(db, "SELECT COUNT(*) FROM ref_log WHERE ref=?", uid)


async def me(r):
    uid, tg = r["uid"], r["tg_user"]
    with session() as db:
        u = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        completed = core.done_count(db, uid)
        promos = one(db, "SELECT COALESCE(SUM(amount),0) FROM used WHERE user=?", uid)
        earned = completed * TASK_REWARD + core.event_paid(db, uid) + qualified(db, uid) * REF_REWARD + promos
        result = {
            "user": {"id": uid, "first_name": tg.get("first_name") or u["name"] or "Пользователь",
                     "username": tg.get("username")},
            "balance": u["balance"] / 100, "total_earned": earned / 100,
            "total_withdrawn": one(db, "SELECT COALESCE(SUM(amount),0) FROM outs WHERE user=? AND status='paid'", uid) / 100,
            "tasks_completed": completed,
            "referrals_count": one(db, "SELECT COUNT(*) FROM users WHERE ref=?", uid),
            "referrals_qualified": qualified(db, uid),
            "referral_earned": qualified(db, uid) * REF_REWARD / 100,
            "status": "banned" if u["banned"] else "active",
            "status_label": "Заблокирован" if u["banned"] else "Активен",
            "is_admin": bool(ADMIN_ID) and uid == ADMIN_ID,
        }
    return web.json_response(result)


def task_json(cid, chat, status="", note="", auto=False):
    bot = chat.startswith("bot:")
    steps = ["Запусти бота", *([note] if note else []), "Вернись сюда и нажми «Проверить». Не меняй имя в Telegram до проверки" if auto else
             "Перешли сообщение бота в чат с Bear Stars, награда придёт сразу"]
    return {"id": cid, "title": "Задание в боте" if bot else "Задание на подписку",
            "description": "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))
            if bot else "Подпишись на канал и нажми «Проверить» — награда придёт сразу.",
            "category": "bot" if bot else "channel", "auto": bool(auto), "reward": TASK_REWARD / 100,
            "button_text": "Открыть бота" if bot else "Открыть задание", "status": "hold" if status == "wait" else status}


async def tasks(r):
    uid = r["uid"]
    with session() as db:
        free = db.execute("""SELECT c.id,c.chat,c.note,c.auto FROM camps c WHERE c.active=1
            AND c.slots>(SELECT COUNT(*) FROM tasks t WHERE t.camp=c.id AND t.status!='cancel')
            AND NOT EXISTS(SELECT 1 FROM tasks t WHERE t.user=? AND t.chat=c.chat AND t.status!='cancel')
            ORDER BY c.id""", (uid,)).fetchall()
        mine = db.execute("SELECT camp,chat,status,(SELECT auto FROM camps WHERE id=camp) auto FROM tasks WHERE user=? AND status IN ('hold','wait','done') "
                          "ORDER BY ts DESC LIMIT 50", (uid,)).fetchall()
    return web.json_response({"items": [task_json(x["id"], x["chat"], note=x["note"], auto=x["auto"]) for x in free] +
                              [task_json(x["camp"], x["chat"], x["status"], auto=x["auto"]) for x in mine]})


def names(r):
    tg = r["tg_user"]
    return core.person_names(tg.get("first_name"), tg.get("last_name"), tg.get("username"))


async def start_task(r):
    uid, cid = r["uid"], int(r.match_info["id"])
    with session() as db:
        c = db.execute("SELECT * FROM camps WHERE id=? AND active=1", (cid,)).fetchone()
        if not c:
            raise web.HTTPNotFound(text="Задание недоступно")
        if one(db, "SELECT 1 FROM tasks WHERE user=? AND chat=? AND status!='cancel'", uid, c["chat"]):
            return web.json_response({"message": "Задание уже начато"})
        if core.free_slots(db, cid) <= 0:
            raise Refused("Места закончились")
        if c["chat"].startswith("bot:"):
            core.mark_start(db, uid, cid, names(r))
            return web.json_response({"url": c["link"], "message": "Выполни задание, вернись и нажми «Проверить»."
                                      if c["auto"] else "Перешли сообщение бота в чат с Bear Stars."})
    return web.json_response({"url": c["track_link"] or c["link"],
                              "message": "После подписки нажми «Проверить»."})


async def check_task(r):
    uid, cid = r["uid"], int(r.match_info["id"])
    with session() as db:
        chat = one(db, "SELECT chat FROM camps WHERE id=? AND active=1", cid)
        if not chat:
            raise web.HTTPNotFound(text="Задание не найдено")
        if core.is_auto(db, chat):
            core.ask_check(db, uid, cid, names(r))
            return web.json_response({"message": "Проверяем. Бот напишет, когда задание подтвердится."})
        if chat.startswith("bot:"):
            raise Refused("Перешли любое сообщение этого бота в чат с Bear Stars.")
        state = await core.subscription(r.app[BOT], chat, uid)
        if state == "no":
            raise Refused("Подписка не найдена.")
        if state != "yes":
            raise web.HTTPServiceUnavailable(text="Сейчас не получается проверить подписку. Попробуй позже")
        core.take_task(db, uid, cid, "hold")
    return web.json_response({"message": "Засчитано! Награда начислена на баланс." if core.HOLD <= 0 else
        f"Подписка подтверждена. Награда придёт через {core.HOLD_DAYS:g} дн., не отписывайся."})


async def referrals(r):
    uid = r["uid"]
    with session() as db:
        rows = db.execute("""SELECT u.name, l.friend paid,
            (SELECT COUNT(*) FROM tasks t WHERE t.user=u.id AND t.status IN ('done','revoked')) done
            FROM users u LEFT JOIN ref_log l ON l.friend=u.id AND l.ref=u.ref
            WHERE u.ref=? ORDER BY u.id DESC LIMIT 200""", (uid,)).fetchall()
        total = one(db, "SELECT COUNT(*) FROM users WHERE ref=?", uid)
        count, done, need = qualified(db, uid), core.done_count(db, uid), core.ref_need(db)
    link = None
    if done >= need:          # раньше приглашения всё равно не засчитываются
        try:
            name = (await r.app[BOT].me()).username
        except Exception:
            name = os.getenv("BOT_USERNAME", "").lstrip("@")
        link = f"https://t.me/{name}?start={uid}" if name else None
    return web.json_response({
        "referral_link": link,
        "message": None if done >= need else f"Ссылка откроется после {need} заданий ({done}/{need})",
        "total_invited": total, "referrals_qualified": count,
        "reward": REF_REWARD / 100, "tasks_needed": REF_TASKS,
        "items": [{"first_name": x["name"] or "Пользователь",
                   "status": "done" if x["paid"] else "pending",
                   "status_label": f"Засчитан · +{REF_REWARD / 100:g} ⭐" if x["paid"]
                   else f"Заданий {min(x['done'], REF_TASKS)}/{REF_TASKS}"} for x in rows]})


async def transactions(r):
    titles = {"done": "Награда за задание", "cancel": "Задание отменено: нет подписки", "revoked": "Награда отозвана"}
    with session() as db:
        rows = db.execute("SELECT ts,status,chat FROM tasks WHERE user=? ORDER BY ts DESC LIMIT 100", (r["uid"],)).fetchall()
        prizes = db.execute("SELECT ts,stars,kind FROM event_log WHERE user=? AND stars>0 ORDER BY ts DESC LIMIT 100",
                            (r["uid"],)).fetchall()
        friends = db.execute("SELECT l.ts,u.name FROM ref_log l LEFT JOIN users u ON u.id=l.friend WHERE l.ref=? "
                             "ORDER BY l.ts DESC LIMIT 100", (r["uid"],)).fetchall()
        codes = db.execute("SELECT code,amount,ts FROM used WHERE user=? AND amount>0 ORDER BY ts DESC LIMIT 100",
                           (r["uid"],)).fetchall()
        outs = db.execute("SELECT amount,status,ts FROM outs WHERE user=? ORDER BY id DESC LIMIT 100", (r["uid"],)).fetchall()
    moves = {"wait": "Вывод: ожидает", "paid": "Вывод звёзд", "no": "Вывод отклонён, звёзды вернулись"}
    more = [{"title": f"Друг: {x['name'] or 'Пользователь'}", "type": "income", "amount": REF_REWARD / 100,
             "created_at": x["ts"]} for x in friends]
    more += [{"title": f"Промокод {x['code']}", "type": "income", "amount": x["amount"] / 100,
              "created_at": x["ts"]} for x in codes]
    more += [{"title": moves.get(x["status"], "Вывод звёзд"), "type": "withdrawal",
              "amount": None if x["status"] == "no" else -x["amount"] / 100, "created_at": x["ts"]} for x in outs]
    items = more + [{"title": "Новогодний сундук" if x["kind"] == "chest" else "Новогодний подарок", "type": "income",
              "amount": x["stars"] / 100, "created_at": x["ts"]} for x in prizes] + [{
        "title": "Задание с ботом не подтвердилось" if x["status"] == "cancel" and x["chat"].startswith("bot:")
        else titles.get(x["status"], "Задание на проверке"),
        "type": "income" if x["status"] == "done" else "pending",
        "amount": TASK_REWARD / 100 if x["status"] == "done" else None,
        "created_at": x["ts"]} for x in rows]
    return web.json_response({"items": sorted(items, key=lambda x: x["created_at"] or 0, reverse=True)[:100]})


async def withdrawals(r):
    labels = {"wait": "Ожидает", "paid": "Выплачено", "no": "Отклонено"}
    with session() as db:
        rows = db.execute("SELECT amount,status,ts FROM outs WHERE user=? ORDER BY id DESC LIMIT 100", (r["uid"],)).fetchall()
    return web.json_response({"items": [{"amount": x["amount"] / 100, "status": x["status"],
        "status_label": labels.get(x["status"], x["status"]), "created_at": x["ts"]} for x in rows]})


async def create_withdrawal(r):
    uid, username = r["uid"], r["tg_user"].get("username")
    amount = (await body(r)).get("amount")
    if not username:
        raise Refused("Поставь username в настройках Telegram и открой приложение заново")
    with session() as db:
        value, broken = await core.request_out(r.app[BOT], db, uid, "all" if amount == "all" else cents(amount))
    note = f"\nПроверь вручную подписки: {', '.join(broken)}" if broken else ""
    await tell(r.app[BOT], ADMIN_ID, f"Новая заявка на вывод: {value / 100:g} ⭐ (Mini App)\n"
                                     f"Пользователь: @{username}\nID: {uid}{note}\n/outs")
    return web.json_response({"message": "Заявка создана. Ожидай решения администратора."})


async def promo(r):
    code = str((await body(r)).get("code", "")).strip().upper()[:40]
    with session() as db:
        amount = core.redeem(db, r["uid"], code)
    return web.json_response({"message": f"Промокод активирован: +{amount / 100:g} ⭐"})


# ---------- админка: данные ----------

async def admin_stats(r):
    with session() as db:
        wait = db.execute("SELECT COUNT(*),COALESCE(SUM(amount),0) FROM outs WHERE status='wait'").fetchone()
        return web.json_response({
            "ref_limit": core.ref_need(db) > 0, "ref_need": core.OPEN_REF,
            "users": one(db, "SELECT COUNT(*) FROM users"),
            "balance": one(db, "SELECT COALESCE(SUM(balance),0) FROM users") / 100,
            "active_tasks": one(db, "SELECT COUNT(*) FROM camps WHERE active=1"),
            "pending_withdrawals": wait[0], "pending_amount": wait[1] / 100,
            "paid_amount": one(db, "SELECT COALESCE(SUM(amount),0) FROM outs WHERE status='paid'") / 100})


def user_json(x):
    return {"id": x["id"], "name": x["name"] or "Без имени", "balance": x["balance"] / 100,
            "banned": bool(x["banned"]), "ref": x["ref"]}


async def admin_users(r):
    q = r.query.get("q", "").strip()[:64]
    where, args = "", ()
    if re.fullmatch(r"[0-9]{1,18}", q):
        where, args = "WHERE id=?", (int(q),)
    elif q:
        where = r"WHERE fold(name) LIKE ? ESCAPE '\'"
        args = ("%" + re.sub(r"([\\%_])", r"\\\1", q.lower()) + "%",)
    with session() as db:
        rows = db.execute(f"SELECT * FROM users {where} ORDER BY id DESC LIMIT 30", args).fetchall()
    return web.json_response({"items": [user_json(x) for x in rows]})


# ---------- просмотр базы: только чтение ----------

DB_PAGE = 50
DB_MONEY = {"balance", "amount", "price", "stars"}              # хранятся в сотых долях звезды
DB_TIME = {"ts", "joined", "joined_at"}
DB_USER = {"users": ("id", "ref"), "ref_log": ("ref", "friend")}
DB_ORDER = ("users", "tasks", "outs", "camps", "promos", "used", "ref_log", "proofs", "event_log", "campaign_joins", "admin_log")


def db_tables(db):
    names = [x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    return sorted(names, key=lambda n: (DB_ORDER.index(n) if n in DB_ORDER else 99, n))


async def admin_db(r):
    with session() as db:
        tables = [{"name": n, "rows": one(db, f'SELECT COUNT(*) FROM "{n}"')} for n in db_tables(db)]
    path = os.path.abspath(core.DB_PATH)
    return web.json_response({"tables": tables, "size": os.path.getsize(path), "path": path})


async def admin_db_table(r):
    table, q = r.match_info["table"], r.query.get("q", "").strip()[:64]
    page = integer(r.query.get("page", 0), 0, 1_000_000, "Некорректная страница")
    with session() as db:
        # имена таблиц и столбцов берём только из самой базы, текст из запроса в SQL не попадает
        if table not in db_tables(db):
            raise web.HTTPNotFound(text="Такой таблицы нет")
        columns = [x["name"] for x in db.execute(f'PRAGMA table_info("{table}")')]
        people = [c for c in DB_USER.get(table, ("user", "user_id")) if c in columns]
        where, args = "", []
        if q:
            like = "%" + re.sub(r"([\\%_])", r"\\\1", q.lower()) + "%"
            tests = [f"""fold("{c}") LIKE ? ESCAPE '\\'""" for c in columns]
            tests += [f""""{c}" IN (SELECT id FROM users WHERE fold(name) LIKE ? ESCAPE '\\')""" for c in people]
            where, args = "WHERE " + " OR ".join(tests), [like] * len(tests)
        sort = r.query.get("sort")
        order = f'"{sort}"' if sort in columns else "rowid"
        way = "ASC" if r.query.get("dir") == "asc" else "DESC"
        total = one(db, f'SELECT COUNT(*) FROM "{table}" {where}', *args)
        rows = db.execute(f'SELECT * FROM "{table}" {where} ORDER BY {order} {way}, rowid DESC LIMIT ? OFFSET ?',
                          (*args, DB_PAGE, page * DB_PAGE)).fetchall()
        ids = {x[c] for x in rows for c in people if x[c]}
        names = {str(i): one(db, "SELECT name FROM users WHERE id=?", i) for i in ids}
    return web.json_response({
        "columns": [{"name": c, "type": "money" if c in DB_MONEY else "time" if c in DB_TIME else
                     "user" if c in people else "text"} for c in columns],
        "rows": [[x[c] / 100 if c in DB_MONEY and isinstance(x[c], int) else x[c] for c in columns] for x in rows],
        "names": names, "total": total, "page": page, "pages": max(1, -(-total // DB_PAGE))})


# ---------- рефералы: просмотр и правка ----------
# Числа всегда считаются по живым связям users.ref и ref_log, поэтому везде совпадают.
# ref_log.ref = 0: друг снят с зачёта вручную, автоматически за него больше не платим.

REFS = """SELECT u.id, u.name, u.balance, u.banned, u.ref,
    (SELECT COUNT(*) FROM users f WHERE f.ref=u.id) invited,
    (SELECT COUNT(*) FROM ref_log l WHERE l.ref=u.id) counted FROM users u"""


def ref_json(x):
    return {"id": x["id"], "name": x["name"] or "Без имени", "invited": x["invited"], "counted": x["counted"],
            "earned": x["counted"] * REF_REWARD / 100, "balance": x["balance"] / 100, "banned": bool(x["banned"])}


async def admin_refs(r):
    q = r.query.get("q", "").strip().lower()[:64]
    page = integer(r.query.get("page", 0), 0, 1_000_000, "Некорректная страница")
    sort = "counted" if r.query.get("sort") == "counted" else "invited"
    with session() as db:
        rows = [x for x in db.execute(f"SELECT * FROM ({REFS}) ORDER BY {sort} DESC, invited DESC, id DESC")
                if (q in str(x["id"]) or q in (x["name"] or "").lower() if q else x["invited"] or x["counted"])]
        linked = one(db, "SELECT COUNT(*) FROM users WHERE ref IS NOT NULL")
    return web.json_response({"items": [ref_json(x) for x in rows[page * DB_PAGE:(page + 1) * DB_PAGE]],
                              "total": len(rows), "pages": max(1, -(-len(rows) // DB_PAGE)), "linked": linked})


def ref_card(db, uid):
    x = db.execute(f"SELECT * FROM ({REFS}) WHERE id=?", (uid,)).fetchone()
    if not x:
        raise web.HTTPNotFound(text="Пользователь не найден")
    friends = db.execute("""SELECT u.id, u.name, u.banned, l.ref counted_for,
        (SELECT COUNT(*) FROM tasks t WHERE t.user=u.id AND t.status='done') tasks
        FROM users u LEFT JOIN ref_log l ON l.friend=u.id WHERE u.ref=? ORDER BY u.id DESC LIMIT 300""", (uid,)).fetchall()
    return {**ref_json(x), "reward": REF_REWARD / 100, "tasks_needed": REF_TASKS,
            "inviter": {"id": x["ref"], "name": one(db, "SELECT name FROM users WHERE id=?", x["ref"])} if x["ref"] else None,
            "friends": [{"id": f["id"], "name": f["name"] or "Без имени", "banned": bool(f["banned"]), "tasks": f["tasks"],
                         "counted": f["counted_for"] == uid, "removed": f["counted_for"] == 0} for f in friends]}


async def admin_ref_user(r):
    with session() as db:
        return web.json_response(ref_card(db, int(r.match_info["uid"])))


async def admin_ref_edit(r):
    uid, data = int(r.match_info["uid"]), await body(r)
    friend = integer(data.get("friend"), 1, 10 ** 18 - 1, "Укажи Telegram ID друга цифрами")
    action, pay = data.get("action"), data.get("money") is True
    if action not in ("link", "unlink", "count", "uncount"):
        raise Refused("Неизвестное действие")
    with session() as db, tx(db):
        person = db.execute("SELECT id,name,ref FROM users WHERE id=?", (friend,)).fetchone()
        if one(db, "SELECT 1 FROM users WHERE id=?", uid) is None or not person:
            raise Refused("Такого игрока нет в базе: он должен сначала запустить бота")
        counted = one(db, "SELECT ref FROM ref_log WHERE friend=?", friend)
        change = 0
        if action == "link":
            if person["ref"] == uid:
                raise Refused("Этот друг уже привязан")
            if person["ref"]:
                raise Refused(f"Его пригласил другой игрок: {person['ref']}. Сначала отвяжи его там")
            up, seen = uid, set()
            while up and up not in seen:            # друг не может оказаться выше по цепочке
                if up == friend:
                    raise Refused("Так нельзя: получится круг из приглашений")
                seen.add(up)
                up = one(db, "SELECT ref FROM users WHERE id=?", up)
            db.execute("UPDATE users SET ref=? WHERE id=?", (uid, friend))
        else:
            if person["ref"] != uid:
                raise Refused("Этот друг не привязан к игроку. Обнови список")
            if action == "count":
                if counted:
                    raise Refused("Этот друг уже засчитан")
                db.execute("INSERT INTO ref_log(ref,friend,ts) VALUES(?,?,?) ON CONFLICT(friend) DO UPDATE SET ref=excluded.ref, ts=excluded.ts",
                           (uid, friend, int(time.time())))
                change = 1
            elif counted == uid:
                db.execute("UPDATE ref_log SET ref=0 WHERE friend=?", (friend,))
                change = -1
            elif action == "uncount":
                raise Refused("Этот друг и так не засчитан")
            if action == "unlink":
                db.execute("UPDATE users SET ref=NULL WHERE id=?", (friend,))
        old = one(db, "SELECT balance FROM users WHERE id=?", uid)
        new = max(0, old + change * REF_REWARD) if pay else old
        db.execute("UPDATE users SET ref_paid=MAX(0,ref_paid+?), balance=? WHERE id=?", (change, new, uid))
        core.audit(db, "web", "ref_" + action, user=uid, friend=friend, old=old, new=new)
        card = ref_card(db, uid)
    return web.json_response(card)


async def admin_ref_limit(r):
    on = (await body(r)).get("on")
    if not isinstance(on, bool):
        raise Refused("Некорректный статус")
    with session() as db:
        core.set_ref_limit(db, on, "web")
    return web.json_response({"ref_limit": on, "message": f"Ссылка открывается после {core.OPEN_REF} заданий" if on
                              else "Ссылка открыта всем сразу"})


async def admin_user(r):
    uid = int(r.match_info["uid"])
    with session() as db:
        u = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not u:
            raise web.HTTPNotFound(text="Пользователь не найден")
        return web.json_response({**user_json(u), "completed_tasks": core.done_count(db, uid),
            "pending_withdrawals": one(db, "SELECT COUNT(*) FROM outs WHERE user=? AND status='wait'", uid)})


async def admin_balance(r):
    uid, data = int(r.match_info["uid"]), await body(r)
    value, action = cents(data.get("amount")), data.get("action")
    if action not in ("add", "set"):
        raise Refused("Неизвестное действие")
    with session() as db, tx(db):
        old = one(db, "SELECT balance FROM users WHERE id=?", uid)
        if old is None:
            raise web.HTTPNotFound(text="Пользователь не найден")
        new = old + value if action == "add" else value
        db.execute("UPDATE users SET balance=? WHERE id=?", (new, uid))
        core.audit(db, "web", "balance", user=uid, old=old, new=new)
    await tell(r.app[BOT], ADMIN_ID, f"🔐 Админ-панель: баланс {uid} изменён {old / 100:g} → {new / 100:g} ⭐")
    return web.json_response({"id": uid, "balance": new / 100})


async def admin_ban(r):
    uid, banned = int(r.match_info["uid"]), (await body(r)).get("banned")
    if uid == ADMIN_ID:
        raise Refused("Нельзя заблокировать администратора")
    if not isinstance(banned, bool):
        raise Refused("Некорректный статус")
    with session() as db, tx(db):
        if not db.execute("UPDATE users SET banned=? WHERE id=?", (int(banned), uid)).rowcount:
            raise web.HTTPNotFound(text="Пользователь не найден")
        core.audit(db, "web", "ban" if banned else "unban", user=uid)
    return web.json_response({"id": uid, "banned": banned})


async def admin_camps(r):
    with session() as db:
        rows = db.execute("""SELECT c.*,(SELECT COUNT(*) FROM tasks t WHERE t.camp=c.id AND t.status!='cancel') used
            FROM camps c ORDER BY c.id DESC LIMIT 100""").fetchall()
        watch = core.watching(db)
    return web.json_response({"items": [{
        "id": x["id"], "chat": x["chat"], "link": x["link"], "price": x["price"] / 100,
        "slots": x["slots"], "used": x["used"], "free": max(0, x["slots"] - x["used"]),
        "active": bool(x["active"]), "track_link": x["track_link"], "bot": x["chat"].startswith("bot:"),
        "auto": bool(x["auto"]), "word": x["word"] or "",
        "note": x["note"] or ""} for x in rows], "watch": watch, "notes": [list(n) for n in core.NOTES]})


async def admin_create_camp(r):
    data = await body(r)
    link = str(data.get("link", "")).strip()
    price = cents(data.get("price"))
    slots = integer(data.get("slots"), 1, core.MAX_SLOTS, "Мест: от 1 до 100000")
    chat = await core.resolve_chat(r.app[BOT], str(data.get("kind", "")), link, str(data.get("chat_id") or "").strip())
    with session() as db:
        cid = await core.create_camp(r.app[BOT], db, link, chat, price, slots, "web", data.get("note"))
        if chat.startswith("bot:"):
            core.set_check(db, cid, data.get("auto") is True, data.get("word"), "web")
    return web.json_response({"id": cid, "message": "Задание создано"})


async def admin_camp_note(r):
    data, cid = await body(r), int(r.match_info["cid"])
    with session() as db:
        core.set_note(db, cid, data.get("note"), "web")
        if isinstance(data.get("auto"), bool):
            core.set_check(db, cid, data["auto"], data.get("word"), "web")
    return web.json_response({"message": "Сохранено"})


async def admin_stop_camp(r):
    cid = int(r.match_info["cid"])
    with session() as db, tx(db):
        if not db.execute("UPDATE camps SET active=0 WHERE id=? AND active=1", (cid,)).rowcount:
            raise web.HTTPNotFound(text="Активное задание не найдено")
        core.audit(db, "web", "camp_stop", id=cid)
    return web.json_response({"message": "Задание отключено"})


async def admin_outs(r):
    with session() as db:
        rows = db.execute("""SELECT o.id,o.user,o.amount,u.name,
            (SELECT COUNT(*) FROM users f WHERE f.ref=o.user) friends,
            (SELECT COUNT(*) FROM tasks t WHERE t.user=o.user AND t.status='done') done
            FROM outs o LEFT JOIN users u ON u.id=o.user
            WHERE o.status='wait' ORDER BY o.id LIMIT 100""").fetchall()
    return web.json_response({"items": [{"id": x["id"], "user": x["user"], "amount": x["amount"] / 100,
        "name": x["name"] or "Без имени", "friends": x["friends"], "done": x["done"]} for x in rows]})


async def admin_decide_out(r):
    action = (await body(r)).get("action")
    if action not in ("paid", "no"):
        raise Refused("Неизвестное решение")
    with session() as db:
        uid, _ = core.decide_out(db, int(r.match_info["oid"]), action == "paid", "web")
    await tell(r.app[BOT], uid, "Подарок отправлен!" if action == "paid" else "Заявка отклонена, звёзды возвращены.")
    return web.json_response({"message": "Заявка отмечена как выплаченная" if action == "paid"
                              else "Заявка отклонена, сумма возвращена"})


async def admin_promos(r):
    with session() as db:
        rows = db.execute("SELECT code,amount,uses FROM promos ORDER BY code LIMIT 200").fetchall()
    return web.json_response({"items": [{"code": x["code"], "amount": x["amount"] / 100, "uses": x["uses"]} for x in rows]})


async def admin_create_promo(r):
    data = await body(r)
    uses = integer(data.get("uses"), 1, 1_000_000, "Активаций: от 1 до 1000000")
    with session() as db:
        core.create_promo(db, str(data.get("code", "")).strip().upper(), cents(data.get("amount")), uses, "web")
    return web.json_response({"message": "Промокод создан"})


async def admin_delete_promo(r):
    code = r.match_info["code"].strip().upper()
    with session() as db, tx(db):
        if not db.execute("DELETE FROM promos WHERE code=?", (code,)).rowcount:
            raise web.HTTPNotFound(text="Промокод не найден")
        core.audit(db, "web", "promo_delete", code=code)
    return web.json_response({"message": "Промокод удалён"})


# ---------- админка: рассылки и копия базы ----------

def launch_broadcast(r, send):
    """Рассылка идёт в фоне: иначе туннель рвёт долгий запрос и его повторяют."""
    app, jobs = r.app, r.app[JOBS]
    if jobs:
        raise web.HTTPConflict(text="Предыдущая рассылка ещё идёт")
    with session() as db:
        core.audit(db, "web", "broadcast")

    async def run():
        try:
            with session() as db:
                sent, failed = await core.broadcast(db, send)
            await tell(app[BOT], ADMIN_ID, f"Рассылка завершена. Отправлено: {sent}, не доставлено: {failed}")
        except Exception:
            logging.exception("Рассылка")
    job = asyncio.create_task(run())
    jobs.add(job)
    job.add_done_callback(jobs.discard)
    return web.json_response({"message": "Рассылка запущена. Итог придёт от бота в Telegram."})


async def admin_broadcast(r):
    text = str((await body(r)).get("text", "")).strip()
    if not 1 <= len(text) <= 3500:
        raise Refused("Текст рассылки должен содержать от 1 до 3500 символов")
    bot = r.app[BOT]
    return launch_broadcast(r, lambda uid: bot.send_message(uid, text))


async def admin_notify_tasks(r):
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    markup = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Перейти к заданиям", callback_data="tasks")]])
    bot = r.app[BOT]
    return launch_broadcast(r, lambda uid: bot.send_message(
        uid, "Задания обновились!\n\nОткрой Bear Stars и посмотри новые задания.", reply_markup=markup))


async def admin_backup(r):
    with session() as db:
        core.audit(db, "web", "backup")
    data = await asyncio.to_thread(core.snapshot)
    await tell(r.app[BOT], ADMIN_ID, "🔐 Админ-панель: скачана резервная копия базы. Если это не ты, "
                                     "срочно смени токен бота в @BotFather.")
    return web.Response(body=data, content_type="application/octet-stream",
                        headers={"Content-Disposition": 'attachment; filename="bear-stars-backup.sqlite3"'})


async def admin_look(r):
    with session() as db:
        rows = db.execute("SELECT k,v FROM look ORDER BY k").fetchall()
    return web.json_response({"items": [{"key": x["k"], "value": x["v"]} for x in rows]})


async def admin_reset_look(r):
    with session() as db, tx(db):
        db.execute("DELETE FROM look WHERE k NOT LIKE 'support_contact_%'")
        core.audit(db, "web", "look_reset")
    return web.json_response({"message": "Оформление сброшено"})


# ---------- поддержка ----------

cache = {}                    # ключ -> (до какого времени, значение)


async def cached(key, load, ttl=300):
    hit = cache.get(key)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    try:
        value = await load()
    except Exception as e:
        logging.warning("%s: %s", key, type(e).__name__)
        value = None
    cache[key] = (time.monotonic() + ttl, value)
    return value


def support_items(db, active_only=False):
    items = []
    for row in db.execute("SELECT v FROM look WHERE k LIKE 'support_contact_%'").fetchall():
        try:
            item = json.loads(row["v"])
            item["order"], item["user_id"] = int(item.get("order", 0)), int(item["user_id"])
        except (TypeError, ValueError, KeyError, AttributeError):
            continue
        if not active_only or item.get("active", True):
            items.append(item)
    return sorted(items, key=lambda x: (x["order"], str(x.get("id", ""))))


async def support_list(r, admin):
    with session() as db:
        found = [(x, one(db, "SELECT name FROM users WHERE id=?", x["user_id"]))
                 for x in support_items(db, not admin)]
    result = []
    for x, name in found:
        chat = await cached(("chat", x["user_id"]), lambda: r.app[BOT].get_chat(x["user_id"]))
        item = {"id": x.get("id"), "role": x.get("role", ""), "bio": x.get("bio", ""),
                "name": (chat and chat.first_name) or name or "Пользователь",
                "username": (chat and chat.username) or "", "avatar_url": f"/support-avatar/{x.get('id')}"}
        if admin:             # Telegram ID сотрудников обычным пользователям не отдаём
            item.update(user_id=x["user_id"], active=x.get("active", True), order=x["order"])
        result.append(item)
    return web.json_response({"items": result})


async def support_contacts(r):
    return await support_list(r, False)


async def admin_support_contacts(r):
    return await support_list(r, True)


async def support_avatar(r):
    """Открыт без входа (тег <img> не шлёт заголовки), поэтому только показываемые контакты и кэш."""
    with session() as db:
        uid = next((x["user_id"] for x in support_items(db, True) if str(x.get("id")) == r.match_info["cid"]), None)
    if uid is None:
        raise web.HTTPNotFound(text="Контакт не найден")
    bot = r.app[BOT]

    async def load():
        photos = (await bot.get_user_profile_photos(uid, limit=1)).photos
        if not photos:
            return None
        sizes = photos[0]
        size = next((s for s in sizes if s.width >= 200), sizes[-1])
        return (await bot.download(size.file_id)).read()
    data = await cached(("avatar", uid), load, 3600)
    if not data:
        raise web.HTTPNotFound(text="Нет фотографии профиля")
    return web.Response(body=data, content_type="image/jpeg", headers={"Cache-Control": "public, max-age=300"})


async def admin_save_support_contact(r):
    data = await body(r)
    role, bio = str(data.get("role", "")).strip()[:48], str(data.get("bio", "")).strip()[:240]
    active = data.get("active", True)
    order = integer(data.get("order") or 0, -10000, 10000, "Некорректный порядок")
    uid = integer(data.get("user_id"), 1, 10 ** 18, "Выбери зарегистрированного пользователя")
    if not role:
        raise Refused("Укажи должность")
    if not isinstance(active, bool):
        raise Refused("Некорректный статус профиля")
    with session() as db, tx(db):
        if not one(db, "SELECT 1 FROM users WHERE id=?", uid):
            raise Refused("Этот пользователь ещё не зарегистрирован в Bear Stars")
        cid = str(data.get("id") or "")
        if cid:
            if not re.fullmatch(r"[0-9]{1,6}", cid) or not one(db, "SELECT 1 FROM look WHERE k=?", "support_contact_" + cid):
                raise web.HTTPNotFound(text="Профиль не найден")
        else:
            keys = [x["k"].rsplit("_", 1)[1] for x in db.execute("SELECT k FROM look WHERE k LIKE 'support_contact_%'")]
            cid = str(max([int(k) for k in keys if k.isdigit()], default=0) + 1)
        item = {"id": cid, "user_id": uid, "role": role, "bio": bio, "active": active, "order": order}
        db.execute("INSERT OR REPLACE INTO look(k,v) VALUES(?,?)",
                   ("support_contact_" + cid, json.dumps(item, ensure_ascii=False)))
        core.audit(db, "web", "support_save", id=cid, user=uid)
    return web.json_response({"item": item, "message": "Профиль сохранён"})


async def admin_delete_support_contact(r):
    cid = r.match_info["cid"]
    with session() as db, tx(db):
        if not db.execute("DELETE FROM look WHERE k=?", ("support_contact_" + cid,)).rowcount:
            raise web.HTTPNotFound(text="Профиль не найден")
        core.audit(db, "web", "support_delete", id=cid)
    return web.json_response({"message": "Профиль удалён"})


# ---------- приложение ----------

async def telegram(app):
    from aiogram import Bot
    app[BOT] = bot = Bot(TOKEN)
    yield
    for job in list(app[JOBS]):
        job.cancel()
    await bot.session.close()


# только эти файлы: база, .bak и исходники наружу не попадут
STATIC = {"/": "index.html", "/app.js": "app.js", "/boot.js": "boot.js", "/config.js": "config.js", "/style-v2.css": "style-v2.css",
          "/bear-logo.webp": "bear-logo.webp", "/assets/bear-logo.webp": "assets/bear-logo.webp"}


async def static(r):
    path = BASE / STATIC[r.path]
    if not path.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(path)


def make_app():
    app = web.Application(middlewares=[outer, security], client_max_size=64 * 1024)
    app[JOBS] = set()
    app.cleanup_ctx.append(telegram)
    get, post = app.router.add_get, app.router.add_post
    for path in STATIC:
        get(path, static)
    get("/support-avatar/{cid:[0-9]{1,6}}", support_avatar)
    get("/api/me", me)
    get("/api/tasks", tasks)
    post("/api/tasks/{id%s}/start" % NUM, start_task)
    post("/api/tasks/{id%s}/check" % NUM, check_task)
    get("/api/transactions", transactions)
    get("/api/withdrawals", withdrawals)
    post("/api/withdrawals", create_withdrawal)
    get("/api/referrals", referrals)
    post("/api/promo/redeem", promo)
    get("/api/support", support_contacts)
    newyear.routes(app.router)
    get("/api/admin/stats", admin_stats)
    get("/api/admin/users", admin_users)
    get("/api/admin/users/{uid%s}" % NUM, admin_user)
    post("/api/admin/users/{uid%s}/balance" % NUM, admin_balance)
    post("/api/admin/users/{uid%s}/ban" % NUM, admin_ban)
    get("/api/admin/db", admin_db)
    get("/api/admin/db/{table:[a-z_]{1,40}}", admin_db_table)
    get("/api/admin/refs", admin_refs)
    get("/api/admin/refs/{uid%s}" % NUM, admin_ref_user)
    post("/api/admin/refs/{uid%s}" % NUM, admin_ref_edit)
    post("/api/admin/ref-limit", admin_ref_limit)
    get("/api/admin/camps", admin_camps)
    post("/api/admin/camps", admin_create_camp)
    post("/api/admin/camps/{cid%s}/stop" % NUM, admin_stop_camp)
    post("/api/admin/camps/{cid%s}/note" % NUM, admin_camp_note)
    get("/api/admin/outs", admin_outs)
    post("/api/admin/outs/{oid%s}/decide" % NUM, admin_decide_out)
    get("/api/admin/promos", admin_promos)
    post("/api/admin/promos", admin_create_promo)
    post("/api/admin/promos/{code}/delete", admin_delete_promo)
    post("/api/admin/broadcast", admin_broadcast)
    post("/api/admin/notify-tasks", admin_notify_tasks)
    get("/api/admin/look", admin_look)
    post("/api/admin/look/reset", admin_reset_look)
    get("/api/admin/support", admin_support_contacts)
    post("/api/admin/support", admin_save_support_contact)
    post("/api/admin/support/{cid:[0-9]{1,6}}/delete", admin_delete_support_contact)
    get("/api/admin/backup", admin_backup)
    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if not TOKEN:
        raise SystemExit("BOT_TOKEN не задан в окружении")
    if not ADMIN_ID:
        raise SystemExit("ADMIN_ID не задан в окружении")
    logging.info("База: %s", core.DB_PATH)
    with session() as connection:
        core.init(connection)
    # только этот телефон: снаружи API доступен через туннель cloudflared
    web.run_app(make_app(), host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT") or 8080))
