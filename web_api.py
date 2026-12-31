import os, json, hmac, hashlib, sqlite3, time, asyncio, re, io
from urllib.parse import parse_qsl, urlparse
from aiohttp import web
from pathlib import Path

BASE = Path.home() / "bearstars" / "web"
DB = os.getenv("DB", str(Path.home() / "bearstars" / "bot.db"))
TOKEN = os.getenv("BOT_TOKEN", "")

def database():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con

def auth(request):
    if not TOKEN:
        raise web.HTTPServiceUnavailable(text="BOT_TOKEN не задан")
    raw = request.headers.get("X-Telegram-Init-Data", "")
    data = dict(parse_qsl(raw, keep_blank_values=True))
    received = data.pop("hash", "")
    if not received:
        raise web.HTTPUnauthorized(text="Нет Telegram initData")
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received):
        raise web.HTTPUnauthorized(text="Неверная подпись")
    try:
        if time.time() - int(data["auth_date"]) > 86400:
            raise ValueError()
        user = json.loads(data["user"])
        return int(user["id"]), user
    except Exception:
        raise web.HTTPUnauthorized(text="Недействительная авторизация")

def user_row(uid):
    with database() as db:
        return db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()

@web.middleware
async def cors(request, handler):
    origin = request.headers.get("Origin", "")
    allowed = origin == "https://bear-stars.tramplindonald2.workers.dev"

    if request.method == "OPTIONS" and request.path.startswith("/api/"):
        response = web.Response(status=204)
    else:
        try:
            response = await handler(request)
        except web.HTTPException as exc:
            response = exc

    if allowed:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Telegram-Init-Data"
        response.headers["Access-Control-Max-Age"] = "86400"
        response.headers["Vary"] = "Origin"

    return response


@web.middleware
async def security(request, handler):
    if request.path.startswith("/api/"):
        uid, user = auth(request)
        request["uid"] = uid
        request["tg_user"] = user
    return await handler(request)

async def me(r):
    uid = r["uid"]
    u = user_row(uid)
    if not u:
        raise web.HTTPForbidden(text="Сначала запусти бота и пройди регистрацию")
    with database() as db:
        completed = db.execute("SELECT COUNT(*) FROM tasks WHERE user=? AND status IN ('done','revoked')", (uid,)).fetchone()[0]
        invited = db.execute("SELECT COUNT(*) FROM users WHERE ref=?", (uid,)).fetchone()[0]
        earned = completed * 25
        pending = db.execute("SELECT COUNT(*) FROM outs WHERE user=? AND status='wait'", (uid,)).fetchone()[0]
    return web.json_response({
        "user":{"id":uid,"name":u["name"] or r["tg_user"].get("first_name","Пользователь")},
        "balance":u["balance"]/100, "total_earned":earned/100,
        "total_withdrawn":0, "tasks_completed":completed,
        "referrals_count":invited, "referrals_qualified":0,
        "referral_earned":0, "created_at":None,
        "status":"banned" if u["banned"] else "active",
        "withdrawal_pending":bool(pending)
    })

async def tasks(r):
    uid = r["uid"]
    if not user_row(uid):
        raise web.HTTPForbidden(text="Сначала запусти бота")
    with database() as db:
        rows = db.execute("""
        SELECT c.id,c.chat,c.link,c.track_link,c.price,c.slots,
        c.slots-(SELECT COUNT(*) FROM tasks t WHERE t.camp=c.id AND t.status!='cancel') free
        FROM camps c WHERE c.active=1
        AND NOT EXISTS(SELECT 1 FROM tasks t WHERE t.user=? AND t.chat=c.chat AND t.status IN ('hold','done'))
        """, (uid,)).fetchall()
    return web.json_response({"items":[{
        "id":x["id"],"title":"Задание на подписку" if not x["chat"].startswith("bot:") else "Задание в боте",
        "description":"Выполни условие задания. Награда после проверки.",
        "category":"channel" if not x["chat"].startswith("bot:") else "bot",
        "reward":0.25,"button_text":"Открыть задание"
    } for x in rows if x["free"] > 0]})

async def start_task(r):
    uid = r["uid"]
    cid = int(r.match_info["id"])
    with database() as db:
        c = db.execute("SELECT * FROM camps WHERE id=? AND active=1", (cid,)).fetchone()
        if not c:
            raise web.HTTPNotFound(text="Задание недоступно")
        if db.execute("SELECT 1 FROM tasks WHERE user=? AND chat=? AND status IN ('hold','done')", (uid,c["chat"])).fetchone():
            return web.json_response({"message":"Задание уже начато"})
        link = c["track_link"] or c["link"]
    if c["chat"].startswith("bot:"):
        return web.json_response({"message":"Это задание проверяется администратором. Выполни его через бота."})
    return web.json_response({"url":link,"message":"После подписки нажми «Проверить подписку»."})

async def check_task(r):
    uid = r["uid"]
    cid = int(r.match_info["id"])
    from aiogram import Bot
    bot = Bot(TOKEN)
    try:
        with database() as db:
            c = db.execute("SELECT chat FROM camps WHERE id=? AND active=1", (cid,)).fetchone()
            if not c:
                raise web.HTTPNotFound(text="Задание не найдено")
            chat = c["chat"]
            if chat.startswith("bot:"):
                return web.json_response({"message":"Отправь подтверждение через бота."}, status=400)
            try:
                member = await bot.get_chat_member(chat, uid)
                status = member.status
                subscribed = status in ("member","administrator","creator") or (status == "restricted" and member.is_member)
            except Exception:
                subscribed = False
            if not subscribed:
                return web.json_response({"message":"Подписка не найдена."}, status=400)
            exists = db.execute("SELECT 1 FROM tasks WHERE user=? AND chat=? AND status IN ('hold','done')", (uid,chat)).fetchone()
            if exists:
                return web.json_response({"message":"Задание уже отправлено на проверку."})
            db.execute("INSERT INTO tasks(user,camp,chat,status,ts) VALUES(?,?,?,'hold',?)", (uid,cid,chat,int(time.time())))
        return web.json_response({"message":"Подписка подтверждена. Награда будет начислена после проверки через 3 дня."})
    finally:
        await bot.session.close()

async def referrals(r):
    uid = r["uid"]
    with database() as db:
        rows = db.execute("SELECT name FROM users WHERE ref=?", (uid,)).fetchall()
        qualified = db.execute("""
        SELECT COUNT(*) FROM users u WHERE u.ref=? AND
        (SELECT COUNT(*) FROM tasks t WHERE t.user=u.id AND t.status IN ('done','revoked'))>=5
        """, (uid,)).fetchone()[0]
    return web.json_response({
        "referral_link":f"https://t.me/{os.getenv('BOT_USERNAME','') }?start={uid}",
        "total_invited":len(rows),"referrals_qualified":qualified,
        "items":[{"first_name":x["name"] or "Пользователь","status_label":"Приглашён"} for x in rows]
    })

async def transactions(r):
    uid = r["uid"]
    with database() as db:
        rows = db.execute("SELECT ts,status FROM tasks WHERE user=? ORDER BY ts DESC LIMIT 100", (uid,)).fetchall()
    return web.json_response({"items":[{
        "title":"Награда за задание" if x["status"]=="done" else "Задание",
        "type":"income" if x["status"]=="done" else "pending",
        "description":"Подтверждено" if x["status"]=="done" else "Ожидает проверки",
        "amount":0.25 if x["status"]=="done" else 0,
        "created_at":x["ts"]
    } for x in rows]})

async def withdrawals(r):
    uid = r["uid"]
    with database() as db:
        rows = db.execute("SELECT amount,status FROM outs WHERE user=? ORDER BY id DESC", (uid,)).fetchall()
    return web.json_response({"items":[{
        "amount":x["amount"]/100,"status":x["status"],
        "status_label":"Ожидает" if x["status"]=="wait" else x["status"],
        "created_at":None
    } for x in rows]})

async def create_withdrawal(r):
    uid = r["uid"]
    data = await r.json()
    amount = data.get("amount")
    with database() as db:
        u = db.execute("SELECT balance,banned FROM users WHERE id=?", (uid,)).fetchone()
        if not u or u["banned"]:
            raise web.HTTPForbidden(text="Аккаунт недоступен")
        if db.execute("SELECT 1 FROM outs WHERE user=? AND status='wait'", (uid,)).fetchone():
            raise web.HTTPConflict(text="У тебя уже есть заявка")
        value = u["balance"] if amount == "all" else round(float(amount)*100)
        allowed = (2500,5000,10000,25000,50000,75000,100000)
        if value not in allowed or value > u["balance"]:
            raise web.HTTPBadRequest(text="Недопустимая сумма")
        db.execute("UPDATE users SET balance=balance-? WHERE id=? AND balance>=?", (value,uid,value))
        if db.total_changes == 0:
            raise web.HTTPBadRequest(text="Недостаточно средств")
        db.execute("INSERT INTO outs(user,amount) VALUES(?,?)", (uid,value))
    return web.json_response({"message":"Заявка создана. Ожидай решения администратора."})

async def promo(r):
    uid = r["uid"]
    data = await r.json()
    code = str(data.get("code","")).strip().upper()
    with database() as db:
        u = db.execute("SELECT id FROM users WHERE id=?", (uid,)).fetchone()
        if not u:
            raise web.HTTPForbidden(text="Сначала запусти бота")
        if db.execute("SELECT COUNT(*) FROM tasks WHERE user=? AND status IN ('done','revoked')", (uid,)).fetchone()[0] < 1:
            raise web.HTTPBadRequest(text="Сначала выполни хотя бы одно задание")
        p = db.execute("SELECT amount,uses FROM promos WHERE code=?", (code,)).fetchone()
        if not p or p["uses"] <= 0:
            raise web.HTTPBadRequest(text="Промокод недействителен")
        if db.execute("SELECT 1 FROM used WHERE code=? AND user=?", (code,uid)).fetchone():
            raise web.HTTPConflict(text="Ты уже использовал этот промокод")
        db.execute("INSERT INTO used(code,user) VALUES(?,?)", (code,uid))
        db.execute("UPDATE promos SET uses=uses-1 WHERE code=? AND uses>0", (code,))
        db.execute("UPDATE users SET balance=balance+? WHERE id=?", (p["amount"],uid))
    return web.json_response({"message":"Промокод активирован"})


ADMIN_ID = int(os.getenv("ADMIN_ID", "8191675770"))

def require_admin(r):
    if r["uid"] != ADMIN_ID:
        raise web.HTTPForbidden(text="Доступ запрещён")

async def admin_stats(r):
    require_admin(r)
    with database() as db:
        users=db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        balance=db.execute("SELECT COALESCE(SUM(balance),0) FROM users").fetchone()[0]
        active=db.execute("SELECT COUNT(*) FROM camps WHERE active=1").fetchone()[0]
        pending=db.execute("SELECT COUNT(*),COALESCE(SUM(amount),0) FROM outs WHERE status='wait'").fetchone()
        paid=db.execute("SELECT COALESCE(SUM(amount),0) FROM outs WHERE status='paid'").fetchone()[0]
    return web.json_response({"users":users,"balance":balance/100,"active_tasks":active,
        "pending_withdrawals":pending[0],"pending_amount":pending[1]/100,"paid_amount":paid/100})

async def admin_users(r):
    require_admin(r)
    q=str(r.query.get("q","")).strip()[:64]
    with database() as db:
        if q.isdigit():
            rows=db.execute("SELECT id,name,balance,banned,ref,ref_paid FROM users WHERE id=? LIMIT 30",(int(q),)).fetchall()
        elif q:
            rows=db.execute("SELECT id,name,balance,banned,ref,ref_paid FROM users WHERE name LIKE ? ORDER BY id DESC LIMIT 30",("%"+q+"%",)).fetchall()
        else:
            rows=db.execute("SELECT id,name,balance,banned,ref,ref_paid FROM users ORDER BY id DESC LIMIT 30").fetchall()
    return web.json_response({"items":[{"id":x["id"],"name":x["name"] or "Без имени","balance":x["balance"]/100,
        "banned":bool(x["banned"]),"ref":x["ref"],"ref_paid":x["ref_paid"]} for x in rows]})

async def admin_user(r):
    require_admin(r)
    uid=int(r.match_info["uid"])
    with database() as db:
        u=db.execute("SELECT id,name,balance,banned,ref,ref_paid FROM users WHERE id=?",(uid,)).fetchone()
        if not u: raise web.HTTPNotFound(text="Пользователь не найден")
        done=db.execute("SELECT COUNT(*) FROM tasks WHERE user=? AND status IN ('done','revoked')",(uid,)).fetchone()[0]
        pending=db.execute("SELECT COUNT(*) FROM outs WHERE user=? AND status='wait'",(uid,)).fetchone()[0]
    return web.json_response({"id":u["id"],"name":u["name"] or "Без имени","balance":u["balance"]/100,
        "banned":bool(u["banned"]),"ref":u["ref"],"ref_paid":u["ref_paid"],"completed_tasks":done,"pending_withdrawals":pending})

async def admin_balance(r):
    require_admin(r)
    uid=int(r.match_info["uid"])
    data=await r.json()
    try: amount=float(data.get("amount"))
    except (TypeError,ValueError): raise web.HTTPBadRequest(text="Укажи корректную сумму")
    import math
    if not math.isfinite(amount) or amount<0 or amount>1000000000:
        raise web.HTTPBadRequest(text="Сумма вне допустимого диапазона")
    value=round(amount*100)
    with database() as db:
        if not db.execute("SELECT 1 FROM users WHERE id=?",(uid,)).fetchone():
            raise web.HTTPNotFound(text="Пользователь не найден")
        if data.get("action")=="add": db.execute("UPDATE users SET balance=balance+? WHERE id=?",(value,uid))
        elif data.get("action")=="set": db.execute("UPDATE users SET balance=? WHERE id=?",(value,uid))
        else: raise web.HTTPBadRequest(text="Неизвестное действие")
        balance=db.execute("SELECT balance FROM users WHERE id=?",(uid,)).fetchone()[0]
    return web.json_response({"id":uid,"balance":balance/100})

async def admin_ban(r):
    require_admin(r)
    uid=int(r.match_info["uid"])
    if uid==ADMIN_ID: raise web.HTTPBadRequest(text="Нельзя заблокировать администратора")
    banned=(await r.json()).get("banned")
    if not isinstance(banned,bool): raise web.HTTPBadRequest(text="Некорректный статус")
    with database() as db:
        cur=db.execute("UPDATE users SET banned=? WHERE id=?",(int(banned),uid))
        if not cur.rowcount: raise web.HTTPNotFound(text="Пользователь не найден")
    return web.json_response({"id":uid,"banned":banned})


async def admin_camps(r):
    require_admin(r)
    with database() as db:
        rows = db.execute("""
            SELECT c.id,c.chat,c.link,c.price,c.slots,c.active,c.track_link,
                   (SELECT COUNT(*) FROM tasks t WHERE t.camp=c.id AND t.status!='cancel') used
            FROM camps c ORDER BY c.id DESC LIMIT 100
        """).fetchall()
    return web.json_response({"items":[{
        "id":x["id"],"chat":x["chat"],"link":x["link"],"price":x["price"]/100,
        "slots":x["slots"],"used":x["used"],"free":max(0,x["slots"]-x["used"]),
        "active":bool(x["active"]),"track_link":x["track_link"]
    } for x in rows]})

async def admin_create_camp(r):
    require_admin(r)
    data = await r.json()
    kind = str(data.get("kind","")).strip()
    link = str(data.get("link","")).strip()
    chat_id = str(data.get("chat_id","")).strip()
    try:
        price = round(float(data.get("price")) * 100)
        slots = int(data.get("slots"))
    except (TypeError, ValueError, OverflowError):
        raise web.HTTPBadRequest(text="Проверь цену и количество мест")
    if kind not in ("channel","chat","bot"):
        raise web.HTTPBadRequest(text="Неизвестный тип задания")
    if not 100 <= price <= 1_000_000 or not 1 <= slots <= 100_000:
        raise web.HTTPBadRequest(text="Цена: от 1 до 10000 Stars, мест: от 1 до 100000")
    from urllib.parse import urlparse
    parsed = urlparse(link)
    if parsed.scheme != "https" or parsed.netloc.lower() not in ("t.me","www.t.me") or not parsed.path.strip("/"):
        raise web.HTTPBadRequest(text="Нужна корректная ссылка https://t.me/...")
    slug = parsed.path.strip("/").split("/")[0]
    if slug.startswith("+") or slug == "joinchat":
        if kind != "bot" and not chat_id:
            raise web.HTTPBadRequest(text="Для приватной ссылки обязательно укажи ID канала или чата")
    if kind == "bot":
        if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", slug):
            raise web.HTTPBadRequest(text="Укажи публичную ссылку на Telegram-бота")
        chat = "bot:" + slug.lower()
        track_link = None
    else:
        chat = chat_id or ("@" + slug)
        from aiogram import Bot
        bot = Bot(TOKEN)
        try:
            me = await bot.get_me()
            member = await bot.get_chat_member(chat, me.id)
            if member.status != "administrator":
                raise web.HTTPBadRequest(text="Сначала выдай боту права администратора в канале или чате")
            invite = await bot.create_chat_invite_link(chat_id=chat, name="Bear Stars")
            track_link = invite.invite_link
        except web.HTTPException:
            raise
        except Exception:
            raise web.HTTPBadRequest(text="Не удалось создать отслеживаемую ссылку. Проверь ID и права бота на приглашение.")
        finally:
            await bot.session.close()
    with database() as db:
        cur = db.execute(
            "INSERT INTO camps(chat,link,track_link,price,slots,active) VALUES(?,?,?,?,?,1)",
            (chat,link,track_link,price,slots)
        )
        camp_id = cur.lastrowid
    return web.json_response({"id":camp_id,"message":"Задание создано"})

async def admin_stop_camp(r):
    require_admin(r)
    cid = int(r.match_info["cid"])
    with database() as db:
        cur = db.execute("UPDATE camps SET active=0 WHERE id=? AND active=1", (cid,))
        if not cur.rowcount:
            raise web.HTTPNotFound(text="Активное задание не найдено")
    return web.json_response({"message":"Задание отключено"})

async def admin_outs(r):
    require_admin(r)
    with database() as db:
        rows = db.execute("""
            SELECT o.id,o.user,o.amount,o.status,u.name,u.ref_paid
            FROM outs o LEFT JOIN users u ON u.id=o.user
            WHERE o.status='wait' ORDER BY o.id ASC LIMIT 100
        """).fetchall()
    return web.json_response({"items":[{
        "id":x["id"],"user":x["user"],"amount":x["amount"]/100,
        "name":x["name"] or "Без имени","ref_paid":x["ref_paid"] or 0
    } for x in rows]})

async def admin_decide_out(r):
    require_admin(r)
    oid = int(r.match_info["oid"])
    action = (await r.json()).get("action")
    if action not in ("paid","no"):
        raise web.HTTPBadRequest(text="Неизвестное решение")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT user,amount FROM outs WHERE id=? AND status='wait'", (oid,)).fetchone()
        if not row:
            raise web.HTTPConflict(text="Заявка уже обработана")
        uid, amount = row["user"], row["amount"]
        db.execute("UPDATE outs SET status=? WHERE id=? AND status='wait'", (action,oid))
        if action == "no":
            db.execute("UPDATE users SET balance=balance+? WHERE id=?", (amount,uid))
    from aiogram import Bot
    bot = Bot(TOKEN)
    try:
        message = "Подарок отправлен!" if action == "paid" else "Заявка отклонена, звёзды возвращены."
        try:
            await bot.send_message(uid, message)
        except Exception:
            pass
    finally:
        await bot.session.close()
    return web.json_response({"message":"Заявка отмечена как выплаченная" if action=="paid" else "Заявка отклонена, сумма возвращена"})

async def admin_promos(r):
    require_admin(r)
    with database() as db:
        rows = db.execute("SELECT code,amount,uses FROM promos ORDER BY code LIMIT 200").fetchall()
    return web.json_response({"items":[{"code":x["code"],"amount":x["amount"]/100,"uses":x["uses"]} for x in rows]})

async def admin_create_promo(r):
    require_admin(r)
    data = await r.json()
    code = str(data.get("code","")).strip().upper()
    try:
        amount = round(float(data.get("amount"))*100)
        uses = int(data.get("uses"))
    except (TypeError,ValueError,OverflowError):
        raise web.HTTPBadRequest(text="Проверь сумму и количество активаций")
    if not re.fullmatch(r"[A-Z0-9_-]{3,40}", code):
        raise web.HTTPBadRequest(text="Код: 3–40 символов, только латиница, цифры, _ и -")
    if amount <= 0 or amount > 100_000_000 or uses < 1 or uses > 1_000_000:
        raise web.HTTPBadRequest(text="Сумма и количество активаций должны быть больше нуля")
    with database() as db:
        try:
            db.execute("INSERT INTO promos(code,amount,uses) VALUES(?,?,?)", (code,amount,uses))
        except sqlite3.IntegrityError:
            raise web.HTTPConflict(text="Такой промокод уже существует")
    return web.json_response({"message":"Промокод создан"})

async def admin_delete_promo(r):
    require_admin(r)
    code = str(r.match_info["code"]).strip().upper()
    with database() as db:
        cur = db.execute("DELETE FROM promos WHERE code=?", (code,))
        if not cur.rowcount:
            raise web.HTTPNotFound(text="Промокод не найден")
    return web.json_response({"message":"Промокод удалён"})

async def admin_broadcast(r):
    require_admin(r)
    message = str((await r.json()).get("text","")).strip()
    if not message or len(message) > 3500:
        raise web.HTTPBadRequest(text="Текст рассылки должен содержать от 1 до 3500 символов")
    from aiogram import Bot
    bot = Bot(TOKEN)
    sent = failed = 0
    try:
        with database() as db:
            users = db.execute("SELECT id FROM users WHERE banned=0 ORDER BY id").fetchall()
        for (uid,) in users:
            try:
                await bot.send_message(uid, message)
                sent += 1
            except Exception:
                failed += 1
            await asyncio.sleep(0.1)
    finally:
        await bot.session.close()
    return web.json_response({"sent":sent,"failed":failed,"message":f"Отправлено: {sent}, не доставлено: {failed}"})

async def admin_notify_tasks(r):
    require_admin(r)
    from aiogram import Bot
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    bot = Bot(TOKEN)
    sent = failed = 0
    markup = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Перейти к заданиям", callback_data="tasks")
    ]])
    try:
        with database() as db:
            users = db.execute("SELECT id FROM users WHERE banned=0 ORDER BY id").fetchall()
        for (uid,) in users:
            try:
                await bot.send_message(uid, "Задания обновились!\n\nОткрой Bear Stars и посмотри новые задания.", reply_markup=markup)
                sent += 1
            except Exception:
                failed += 1
            await asyncio.sleep(0.1)
    finally:
        await bot.session.close()
    return web.json_response({"sent":sent,"failed":failed,"message":f"Оповещено: {sent}, не доставлено: {failed}"})

async def admin_look(r):
    require_admin(r)
    with database() as db:
        rows = db.execute("SELECT k,v FROM look ORDER BY k").fetchall()
    return web.json_response({"items":[{"key":x["k"],"value":x["v"]} for x in rows]})

async def admin_backup(r):
    require_admin(r)
    path = Path(DB).expanduser().resolve()
    if not path.is_file():
        raise web.HTTPNotFound(text="Файл базы данных не найден")
    return web.FileResponse(
        path,
        headers={"Content-Disposition": 'attachment; filename="bear-stars-backup.sqlite3"'}
    )



def support_items(db, active_only=False):
    rows = db.execute("SELECT k,v FROM look WHERE k LIKE 'support_contact_%' ORDER BY k").fetchall()
    items = []
    for row in rows:
        try:
            item = json.loads(row["v"])
            if isinstance(item, dict) and (not active_only or item.get("active", True)):
                items.append(item)
        except (TypeError, ValueError):
            continue
    return sorted(items, key=lambda x: (int(x.get("order", 0)), str(x.get("id", ""))))

async def enrich_support_items(items):
    from aiogram import Bot
    bot = Bot(TOKEN)
    result = []
    try:
        with database() as db:
            for item in items:
                uid = int(item.get("user_id", 0))
                u = db.execute("SELECT name FROM users WHERE id=?", (uid,)).fetchone()
                if not u:
                    continue
                name = u["name"] or "Пользователь"
                username = ""
                try:
                    chat = await bot.get_chat(uid)
                    name = chat.first_name or name
                    username = chat.username or ""
                except Exception:
                    pass
                result.append({"id":item.get("id"),"user_id":uid,"role":item.get("role",""),
                    "name":name,"username":username,"bio":item.get("bio",""),
                    "active":item.get("active",True),"order":item.get("order",0),
                    "avatar_url":f"/support-avatar/{uid}"})
    finally:
        await bot.session.close()
    return result

async def support_avatar(r):
    uid = int(r.match_info["uid"])
    with database() as db:
        rows = db.execute("SELECT v FROM look WHERE k LIKE 'support_contact_%'").fetchall()
        allowed = False
        for row in rows:
            try:
                if int(json.loads(row["v"]).get("user_id", 0)) == uid:
                    allowed = True
                    break
            except (TypeError, ValueError, AttributeError):
                continue
        if not allowed:
            raise web.HTTPNotFound(text="Аватар контакта не найден")
    from aiogram import Bot
    bot = Bot(TOKEN)
    try:
        photos = await bot.get_user_profile_photos(uid, limit=1)
        if not photos.photos or not photos.photos[0]:
            raise web.HTTPNotFound(text="У пользователя нет фотографии профиля")
        file = await bot.get_file(photos.photos[0][-1].file_id)
        if not file.file_path:
            raise web.HTTPNotFound(text="Фото профиля недоступно")
        data = io.BytesIO()
        await bot.download_file(file.file_path, destination=data)
        return web.Response(body=data.getvalue(), content_type="image/jpeg",
                            headers={"Cache-Control":"public, max-age=300"})
    finally:
        await bot.session.close()

async def support_contacts(r):
    with database() as db:
        items = support_items(db, True)
    return web.json_response({"items":await enrich_support_items(items)})

async def admin_support_contacts(r):
    require_admin(r)
    with database() as db:
        items = support_items(db)
    return web.json_response({"items":await enrich_support_items(items)})

async def admin_save_support_contact(r):
    require_admin(r)
    data = await r.json()
    role = str(data.get("role", "")).strip()[:48]
    bio = str(data.get("bio", "")).strip()[:240]
    active = data.get("active", True)
    try:
        order = int(data.get("order", 0))
        uid = int(data.get("user_id", 0))
    except (TypeError, ValueError, OverflowError):
        raise web.HTTPBadRequest(text="Выбери зарегистрированного пользователя и укажи порядок")
    if not role or uid <= 0:
        raise web.HTTPBadRequest(text="Выбери пользователя и укажи должность")
    if not isinstance(active, bool):
        raise web.HTTPBadRequest(text="Некорректный статус профиля")
    with database() as db:
        if not db.execute("SELECT 1 FROM users WHERE id=?", (uid,)).fetchone():
            raise web.HTTPBadRequest(text="Этот пользователь ещё не зарегистрирован в Bear Stars")
        raw_id = data.get("id")
        if raw_id:
            contact_id = str(raw_id)
            if not re.fullmatch(r"[0-9]{1,6}", contact_id):
                raise web.HTTPBadRequest(text="Некорректный ID профиля")
            key = "support_contact_" + contact_id
            if not db.execute("SELECT 1 FROM look WHERE k=?", (key,)).fetchone():
                raise web.HTTPNotFound(text="Профиль не найден")
        else:
            rows = db.execute("SELECT k FROM look WHERE k LIKE 'support_contact_%'").fetchall()
            ids = [int(m.group(1)) for row in rows if (m := re.fullmatch(r"support_contact_([0-9]+)", row["k"]))]
            contact_id = str(max(ids, default=0) + 1)
            key = "support_contact_" + contact_id
        item = {"id":contact_id,"user_id":uid,"role":role,"bio":bio,"active":active,"order":order}
        db.execute("INSERT OR REPLACE INTO look(k,v) VALUES(?,?)",(key,json.dumps(item,ensure_ascii=False)))
    return web.json_response({"item":item,"message":"Профиль сохранён"})

async def admin_delete_support_contact(r):
    require_admin(r)
    cid = str(r.match_info["cid"])
    if not re.fullmatch(r"[0-9]{1,6}", cid):
        raise web.HTTPBadRequest(text="Некорректный ID профиля")
    with database() as db:
        cur = db.execute("DELETE FROM look WHERE k=?",("support_contact_"+cid,))
        if not cur.rowcount:
            raise web.HTTPNotFound(text="Профиль не найден")
    return web.json_response({"message":"Профиль удалён"})

async def admin_reset_look(r):
    require_admin(r)
    with database() as db:
        db.execute("DELETE FROM look WHERE k NOT LIKE 'support_contact_%'")
    return web.json_response({"message":"Оформление сброшено"})

app = web.Application(middlewares=[cors, security])
app.router.add_get("/", lambda r: web.FileResponse(BASE/"index.html"))
app.router.add_get("/style-v2.css", lambda r: web.FileResponse(BASE/"style-v2.css"))
app.router.add_get("/bear-logo.webp", lambda r: web.FileResponse(BASE/"bear-logo.webp"))
app.router.add_get("/api/admin/stats", admin_stats)
app.router.add_get("/api/admin/users", admin_users)
app.router.add_get("/api/admin/users/{uid}", admin_user)
app.router.add_post("/api/admin/users/{uid}/balance", admin_balance)
app.router.add_post("/api/admin/users/{uid}/ban", admin_ban)
app.router.add_get("/api/admin/camps", admin_camps)
app.router.add_post("/api/admin/camps", admin_create_camp)
app.router.add_post("/api/admin/camps/{cid}/stop", admin_stop_camp)
app.router.add_get("/api/admin/outs", admin_outs)
app.router.add_post("/api/admin/outs/{oid}/decide", admin_decide_out)
app.router.add_get("/api/admin/promos", admin_promos)
app.router.add_post("/api/admin/promos", admin_create_promo)
app.router.add_post("/api/admin/promos/{code}/delete", admin_delete_promo)
app.router.add_post("/api/admin/broadcast", admin_broadcast)
app.router.add_post("/api/admin/notify-tasks", admin_notify_tasks)
app.router.add_get("/api/admin/look", admin_look)
app.router.add_post("/api/admin/look/reset", admin_reset_look)
app.router.add_get("/api/support", support_contacts)
app.router.add_get("/support-avatar/{uid}", support_avatar)
app.router.add_get("/api/admin/support", admin_support_contacts)
app.router.add_post("/api/admin/support", admin_save_support_contact)
app.router.add_post("/api/admin/support/{cid}/delete", admin_delete_support_contact)
app.router.add_get("/api/admin/backup", admin_backup)
app.router.add_get("/api/me", me)
app.router.add_get("/api/tasks", tasks)
app.router.add_post("/api/tasks/{id}/start", start_task)
app.router.add_post("/api/tasks/{id}/check", check_task)
app.router.add_get("/api/transactions", transactions)
app.router.add_get("/api/withdrawals", withdrawals)
app.router.add_post("/api/withdrawals", create_withdrawal)
app.router.add_get("/api/referrals", referrals)
app.router.add_post("/api/promo/redeem", promo)

if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("BOT_TOKEN не задан в окружении")
    web.run_app(app, host="0.0.0.0", port=int(os.getenv("PORT","8080")))
