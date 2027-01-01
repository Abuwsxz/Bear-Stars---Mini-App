"""Новогоднее событие: мешок подарков, игра «Лови подарки», сундук.

Срок хранится в newyear.conf (его пишет termux/newyear.sh). Нет файла или срок вышел:
событие выключено, призы не выдаются. Все призы выбирает сервер: страница только показывает.
"""
import os, random, time
from pathlib import Path

from aiohttp import web

import core
from core import Refused, one, session, tx

CONF = Path(__file__).resolve().parent / "newyear.conf"
BUDGET = round(float(os.getenv("NY_BUDGET") or 100) * 100)   # призовой фонд на всё событие, по умолчанию 100 ⭐

GAMES_PER_DAY, GAME_SECONDS, GAME_MAX = 3, 20, 30
GIFT_FLAKES, CHEST_COST = 10, 100
# (приз в сотых долях звезды, шанс в процентах)
GIFT = ((2, 50), (5, 30), (10, 15), (25, 4), (100, 1))
CHEST = ((10, 55), (25, 30), (50, 11), (100, 3), (500, 1))
rng = random.SystemRandom()


def end():
    try:
        return int(CONF.read_text().strip().split("=")[1])
    except (OSError, ValueError, IndexError):
        return 0


def active():
    return time.time() < end()


def today():
    return time.strftime("%Y-%m-%d")


def need_active():
    if not active():
        raise Refused("Новогоднее событие закончилось")


def need_player(db, uid):
    core.require_user(db, uid)
    if core.done_count(db, uid) < 1:            # как у промокодов: пустые аккаунты призы не собирают
        raise Refused("Сначала выполни хотя бы одно задание")


def flakes(db, uid):
    return one(db, "SELECT COALESCE(SUM(flakes),0) FROM event_log WHERE user=?", uid)


def count(db, uid, kind):
    return one(db, "SELECT COUNT(*) FROM event_log WHERE user=? AND day=? AND kind=?", uid, today(), kind)


def record(db, uid, kind, stars=0, snow=0):
    db.execute("INSERT INTO event_log(user,kind,stars,flakes,ts,day) VALUES(?,?,?,?,?,?)",
               (uid, kind, stars, snow, int(time.time()), today()))
    if stars:
        db.execute("UPDATE users SET balance=balance+? WHERE id=?", (stars, uid))


def draw(db, table):
    """Случайный приз, который ещё помещается в призовой фонд. 0: фонд закончился."""
    left = BUDGET - core.event_paid(db)
    fit = [(prize, weight) for prize, weight in table if prize <= left]
    return rng.choices([p for p, _ in fit], [w for _, w in fit])[0] if fit else 0


def open_gift(db, uid):
    need_active()
    with tx(db):
        need_player(db, uid)
        if count(db, uid, "gift"):
            raise Refused("Сегодняшний подарок уже открыт. Приходи завтра!")
        prize = draw(db, GIFT)
        record(db, uid, "gift", prize, GIFT_FLAKES)
    return prize


def start_game(db, uid):
    need_active()
    with tx(db):
        need_player(db, uid)
        if count(db, uid, "game") >= GAMES_PER_DAY:
            raise Refused("Игры на сегодня закончились. Приходи завтра!")
        record(db, uid, "game")                 # попытка тратится сразу, перезагрузка её не вернёт
        return one(db, "SELECT MAX(id) FROM event_log WHERE user=? AND kind='game'", uid)


def finish_game(db, uid, game, score):
    """Счёт присылает телефон, поэтому он ничего не решает сам: есть потолок, срок и одна попытка."""
    need_active()
    with tx(db):
        need_player(db, uid)
        row = db.execute("SELECT ts,done FROM event_log WHERE id=? AND user=? AND kind='game'", (game, uid)).fetchone()
        if not row or row["done"]:
            raise Refused("Эта игра уже засчитана")
        if not GAME_SECONDS - 2 <= time.time() - row["ts"] <= 180:
            raise Refused("Игра не засчитана")
        snow = max(0, min(GAME_MAX, score))
        db.execute("UPDATE event_log SET done=1, flakes=? WHERE id=?", (snow, game))
    return snow


def open_chest(db, uid):
    need_active()
    with tx(db):
        need_player(db, uid)
        if flakes(db, uid) < CHEST_COST:
            raise Refused(f"Нужно {CHEST_COST} снежинок")
        prize = draw(db, CHEST)
        if not prize:
            raise Refused("Призовой фонд закончился. Снежинки остались у тебя")
        record(db, uid, "chest", prize, -CHEST_COST)
    return prize


# ---------- маршруты Mini App (вход и бан проверяет web_api.security) ----------

def state(db, uid):
    return {"active": active(), "end": end(), "flakes": flakes(db, uid),
            "eligible": core.done_count(db, uid) >= 1,
            "gift_ready": not count(db, uid, "gift"),
            "games_left": max(0, GAMES_PER_DAY - count(db, uid, "game")), "games_per_day": GAMES_PER_DAY,
            "seconds": GAME_SECONDS, "game_max": GAME_MAX, "chest_cost": CHEST_COST, "gift_flakes": GIFT_FLAKES,
            "gift_odds": [[p / 100, w] for p, w in GIFT], "chest_odds": [[p / 100, w] for p, w in CHEST]}


async def get_state(r):
    with session() as db:
        return web.json_response(state(db, r["uid"]))


async def post_gift(r):
    with session() as db:
        prize = open_gift(db, r["uid"])
        return web.json_response({"stars": prize / 100, "flakes": GIFT_FLAKES, "state": state(db, r["uid"])})


async def post_start(r):
    with session() as db:
        game = start_game(db, r["uid"])
        return web.json_response({"game": game, "state": state(db, r["uid"])})


async def post_finish(r):
    try:
        data = await r.json()
        game, score = int(data["game"]), int(data["score"])
        if not 0 < game < 10 ** 18:
            raise ValueError
    except (ValueError, TypeError, KeyError, OverflowError):
        raise Refused("Некорректный запрос")
    with session() as db:
        snow = finish_game(db, r["uid"], game, score)
        return web.json_response({"flakes": snow, "state": state(db, r["uid"])})


async def post_chest(r):
    with session() as db:
        prize = open_chest(db, r["uid"])
        return web.json_response({"stars": prize / 100, "state": state(db, r["uid"])})


def routes(router):
    router.add_get("/api/newyear", get_state)
    router.add_post("/api/newyear/gift", post_gift)
    router.add_post("/api/newyear/start", post_start)
    router.add_post("/api/newyear/finish", post_finish)
    router.add_post("/api/newyear/chest", post_chest)
