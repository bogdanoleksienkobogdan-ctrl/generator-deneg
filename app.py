import os
import json
import hmac
import hashlib
import asyncio
import random
from urllib.parse import parse_qs, unquote
from contextlib import asynccontextmanager

import aiosqlite
from fastapi import FastAPI, Header, HTTPException, Depends
from fastapi.responses import FileResponse
from pydantic import BaseModel
from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command, CommandObject
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo, LabeledPrice

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_ID = int(os.getenv("ADMIN_ID", "8267175292"))
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://example.com")
BOT_USERNAME = os.getenv("BOT_USERNAME", "PlateMoneyUpgrader_bot")
DB_PATH = os.getenv("DB_PATH", "data_v3.db")
MIN_WITHDRAW = 30_000_000
MIN_DEPOSIT = 30_000_000

STAR_PACKAGES = {
    10: 60_000_000,
    25: 130_000_000,
    50: 250_000_000,
    100: 500_000_000,
}

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""CREATE TABLE IF NOT EXISTS users (
            telegram_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT,
            balance INTEGER DEFAULT 0, referrer_id INTEGER,
            ref_earned INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        await db.execute("""CREATE TABLE IF NOT EXISTS deposits (
            id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_id INTEGER,
            roblox_amount INTEGER, method TEXT, status TEXT DEFAULT 'pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        await db.execute("""CREATE TABLE IF NOT EXISTS withdrawals (
            id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_id INTEGER,
            amount_virty INTEGER, roblox_username TEXT, status TEXT DEFAULT 'pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        await db.execute("""CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_id INTEGER,
            amount INTEGER, type TEXT, description TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        await db.execute("""CREATE TABLE IF NOT EXISTS crash_games (
            id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_id INTEGER,
            bet INTEGER, crash_point REAL, status TEXT DEFAULT 'active',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        await db.execute("""CREATE TABLE IF NOT EXISTS promocodes (
            code TEXT PRIMARY KEY, amount INTEGER, max_uses INTEGER,
            uses INTEGER DEFAULT 0, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        await db.execute("""CREATE TABLE IF NOT EXISTS promo_used (
            telegram_id INTEGER, code TEXT, used_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (telegram_id, code))""")
        await db.commit()

def db_conn():
    return aiosqlite.connect(DB_PATH)

async def get_balance(uid: int) -> int:
    async with db_conn() as db:
        async with db.execute("SELECT balance FROM users WHERE telegram_id=?", (uid,)) as c:
            r = await c.fetchone()
            return r[0] if r else 0

async def add_balance(uid: int, amount: int, tx_type: str, desc: str):
    async with db_conn() as db:
        await db.execute("UPDATE users SET balance = balance + ? WHERE telegram_id=?", (amount, uid))
        await db.execute("INSERT INTO transactions (telegram_id, amount, type, description) VALUES (?,?,?,?)",
                         (uid, amount, tx_type, desc))
        await db.commit()

def validate_init_data(init_data: str, bot_token: str):
    try:
        parsed = parse_qs(init_data, keep_blank_values=True)
        if "hash" not in parsed:
            return None
        received = parsed["hash"][0]
        parts = []
        for k, vals in parsed.items():
            if k == "hash": continue
            for v in vals:
                parts.append(f"{k}={v}")
        check_str = "\n".join(sorted(parts))
        secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
        computed = hmac.new(secret, check_str.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(computed, received):
            return None
        return {"user": json.loads(unquote(parsed["user"][0]))}
    except Exception:
        return None

async def current_user(authorization: str = Header(None)):
    if not authorization or not authorization.startswith("tma "):
        raise HTTPException(401, "No initData")
    data = validate_init_data(authorization[4:], BOT_TOKEN)
    if not data:
        raise HTTPException(401, "Bad initData")
    u = data["user"]
    async with db_conn() as db:
        await db.execute(
            "INSERT OR IGNORE INTO users (telegram_id, username, first_name, referrer_id) VALUES (?,?,?,NULL)",
            (u["id"], u.get("username"), u.get("first_name")))
        await db.commit()
    return u

async def require_admin(user = Depends(current_user)):
    if user["id"] != ADMIN_ID:
        raise HTTPException(403, "Admin only")
    return user

@asynccontextmanager
async def lifespan(app):
    await init_db()
    yield

app = FastAPI(lifespan=lifespan)

@app.get("/")
async def root():
    return FileResponse("index.html")

@app.get("/api/me")
async def me(user = Depends(current_user)):
    bal = await get_balance(user["id"])
    async with db_conn() as db:
        async with db.execute("SELECT username, ref_earned FROM users WHERE telegram_id=?", (user["id"],)) as c:
            row = await c.fetchone()
        async with db.execute("SELECT COUNT(*) FROM users WHERE referrer_id=?", (user["id"],)) as c:
            friends = (await c.fetchone())[0]
    return {
        "telegram_id": user["id"],
        "username": row[0] if row else None,
        "balance": bal,
        "friends": friends,
        "ref_earned": row[1] if row else 0,
        "bot_username": BOT_USERNAME,
        "is_admin": user["id"] == ADMIN_ID,
    }

class DepositReq(BaseModel):
    roblox_amount: int

@app.post("/api/deposit/roblox")
async def deposit_roblox(req: DepositReq, user = Depends(current_user)):
    if req.roblox_amount < MIN_DEPOSIT:
        raise HTTPException(400, f"Минимум {MIN_DEPOSIT}")
    async with db_conn() as db:
        await db.execute("INSERT INTO deposits (telegram_id, roblox_amount, method) VALUES (?,?, 'roblox')",
                         (user["id"], req.roblox_amount))
        await db.commit()
    return {"ok": True}

class WithdrawReq(BaseModel):
    amount_virty: int
    roblox_username: str

@app.post("/api/withdraw")
async def withdraw(req: WithdrawReq, user = Depends(current_user)):
    if req.amount_virty < MIN_WITHDRAW:
        raise HTTPException(400, f"Минимум {MIN_WITHDRAW}")
    bal = await get_balance(user["id"])
    if bal < req.amount_virty:
        raise HTTPException(400, "Недостаточно VIRTY")
    async with db_conn() as db:
        await db.execute("INSERT INTO withdrawals (telegram_id, amount_virty, roblox_username) VALUES (?,?,?)",
                         (user["id"], req.amount_virty, req.roblox_username))
        await db.commit()
    return {"ok": True}

class StarsReq(BaseModel):
    stars: int

@app.post("/api/stars/invoice")
async def stars_invoice(req: StarsReq, user = Depends(current_user)):
    if req.stars not in STAR_PACKAGES:
        raise HTTPException(400, "Такого пакета нет")
    virt = STAR_PACKAGES[req.stars]
    if not bot:
        raise HTTPException(500, "Бот не настроен")
    try:
        link = await bot.create_invoice_link(
            title=f"{virt:,} VIRTY",
            description=f"Пополнение VIRTY за {req.stars} Stars",
            payload=f"stars_{req.stars}_{user['id']}",
            provider_token="",
            currency="XTR",
            prices=[LabeledPrice(label=f"{req.stars} Stars", amount=req.stars)],
        )
        return {"invoice_url": link}
    except Exception as e:
        raise HTTPException(500, f"Invoice error: {str(e)}")

CASES = {
    "bomzh": {
        "name": "Кейс Бомж",
        "price": 5_000_000,
        "outcomes": [(1_000_000, 25), (3_000_000, 25), (5_000_000, 20), (10_000_000, 20), (15_000_000, 10)],
    },
    "sredn": {
        "name": "Кейс Средничек",
        "price": 40_000_000,
        "outcomes": [(30_000_000, 30), (40_000_000, 30), (50_000_000, 20), (65_000_000, 15), (80_000_000, 5)],
    },
    "bogat": {
        "name": "Кейс Богатый",
        "price": 70_000_000,
        "outcomes": [(50_000_000, 30), (70_000_000, 30), (90_000_000, 20), (120_000_000, 15), (150_000_000, 5)],
    },
}

def pick_outcome(outcomes):
    r = random.randint(1, 100)
    s = 0
    for val, chance in outcomes:
        s += chance
        if r <= s:
            return val
    return outcomes[-1][0]

class CaseReq(BaseModel):
    case_id: str

@app.post("/api/game/case")
async def play_case(req: CaseReq, user = Depends(current_user)):
    if req.case_id not in CASES:
        raise HTTPException(400, "Такого кейса нет")
    case = CASES[req.case_id]
    bal = await get_balance(user["id"])
    if bal < case["price"]:
        raise HTTPException(400, "Недостаточно VIRTY")
    await add_balance(user["id"], -case["price"], "case_bet", f"Кейс {case['name']}")
    won = pick_outcome(case["outcomes"])
    if won > 0:
        await add_balance(user["id"], won, "case_win", f"Выигрыш в кейсе {case['name']}")
    return {"ok": True, "won": won, "case_name": case["name"]}

def random_crash_point():
    r = random.random()
    if r < 0.50:
        return round(random.uniform(1.01, 1.5), 2)
    elif r < 0.75:
        return round(random.uniform(1.5, 2.5), 2)
    elif r < 0.90:
        return round(random.uniform(2.5, 4.0), 2)
    elif r < 0.98:
        return round(random.uniform(4.0, 7.0), 2)
    else:
        return round(random.uniform(7.0, 15.0), 2)

class CrashStartReq(BaseModel):
    bet: int

@app.post("/api/game/crash/start")
async def crash_start(req: CrashStartReq, user = Depends(current_user)):
    if req.bet <= 0:
        raise HTTPException(400, "Ставка должна быть больше 0")
    bal = await get_balance(user["id"])
    if bal < req.bet:
        raise HTTPException(400, "Недостаточно VIRTY")
    crash_point = random_crash_point()
    await add_balance(user["id"], -req.bet, "crash_bet", "Краш ставка")
    async with db_conn() as db:
        cur = await db.execute(
            "INSERT INTO crash_games (telegram_id, bet, crash_point, status) VALUES (?,?,?,'active')",
            (user["id"], req.bet, crash_point))
        gid = cur.lastrowid
        await db.commit()
    return {"ok": True, "game_id": gid}

class CrashStopReq(BaseModel):
    game_id: int
    multiplier: float

@app.post("/api/game/crash/stop")
async def crash_stop(req: CrashStopReq, user = Depends(current_user)):
    async with db_conn() as db:
        async with db.execute(
            "SELECT bet, crash_point, status FROM crash_games WHERE id=? AND telegram_id=?",
            (req.game_id, user["id"])) as c:
            r = await c.fetchone()
        if not r:
            raise HTTPException(404, "Игра не найдена")
        bet, crash_point, status = r
        if status != 'active':
            raise HTTPException(400, "Игра уже завершена")
        if req.multiplier < 1.0:
            raise HTTPException(400, "Множитель минимум 1.0")
        if req.multiplier <= crash_point:
            win = int(bet * req.multiplier)
            await db.execute("UPDATE crash_games SET status='cashed' WHERE id=?", (req.game_id,))
            await db.commit()
            await add_balance(user["id"], win, "crash_win", f"Краш x{req.multiplier}")
            return {"ok": True, "won": win, "crash_point": crash_point, "cashed": True}
        else:
            await db.execute("UPDATE crash_games SET status='crashed' WHERE id=?", (req.game_id,))
            await db.commit()
            return {"ok": True, "won": 0, "crash_point": crash_point, "cashed": False}

UPGRADE_CHANCES = {70: 1.4, 50: 2.0, 25: 4.0, 10: 10.0}

class UpgradeReq(BaseModel):
    bet: int
    chance: int

@app.post("/api/game/upgrade")
async def play_upgrade(req: UpgradeReq, user = Depends(current_user)):
    if req.bet < 1_000_000:
        raise HTTPException(400, "Минимальная ставка 1 000 000")
    if req.chance not in UPGRADE_CHANCES:
        raise HTTPException(400, "Шанс должен быть 70, 50, 25 или 10")
    bal = await get_balance(user["id"])
    if bal < req.bet:
        raise HTTPException(400, "Недостаточно VIRTY")
    await add_balance(user["id"], -req.bet, "upgrade_bet", "Апгрейд ставка")
    roll = random.randint(1, 100)
    if roll <= req.chance:
        win = int(req.bet * UPGRADE_CHANCES[req.chance])
        await add_balance(user["id"], win, "upgrade_win", f"Апгрейд {req.chance}%")
        return {"ok": True, "won": win, "success": True, "roll": roll, "multiplier": UPGRADE_CHANCES[req.chance]}
    return {"ok": True, "won": 0, "success": False, "roll": roll, "multiplier": UPGRADE_CHANCES[req.chance]}

class PromoReq(BaseModel):
    code: str

@app.post("/api/promo/activate")
async def activate_promo(req: PromoReq, user = Depends(current_user)):
    code = req.code.strip().upper()
    if not code:
        raise HTTPException(400, "Введи код")
    async with db_conn() as db:
        async with db.execute("SELECT amount, max_uses, uses FROM promocodes WHERE code=?", (code,)) as c:
            p = await c.fetchone()
        if not p:
            raise HTTPException(400, "Такого промокода нет")
        amount, max_uses, uses = p
        if uses >= max_uses:
            raise HTTPException(400, "Промокод закончился")
        async with db.execute("SELECT 1 FROM promo_used WHERE telegram_id=? AND code=?", (user["id"], code)) as c:
            if await c.fetchone():
                raise HTTPException(400, "Ты уже активировал этот код")
        await db.execute("INSERT INTO promo_used (telegram_id, code) VALUES (?,?)", (user["id"], code))
        await db.execute("UPDATE promocodes SET uses = uses + 1 WHERE code=?", (code,))
        await db.commit()
    await add_balance(user["id"], amount, "promo", f"Промокод {code}")
    return {"ok": True, "amount": amount}

@app.get("/api/admin/users")
async def admin_users(_ = Depends(require_admin)):
    async with db_conn() as db:
        async with db.execute("SELECT telegram_id, username, balance FROM users") as c:
            rows = await c.fetchall()
    return [{"telegram_id": r[0], "username": r[1], "balance": r[2]} for r in rows]

@app.get("/api/admin/deposits")
async def admin_deposits(_ = Depends(require_admin)):
    async with db_conn() as db:
        async with db.execute("SELECT id, telegram_id, roblox_amount, method, status, created_at FROM deposits ORDER BY id DESC") as c:
            rows = await c.fetchall()
    return [dict(zip(["id","telegram_id","roblox_amount","method","status","created_at"], r)) for r in rows]

@app.post("/api/admin/deposits/{did}/approve")
async def approve_dep(did: int, admin = Depends(require_admin)):
    async with db_conn() as db:
        async with db.execute("SELECT telegram_id, roblox_amount FROM deposits WHERE id=? AND status='pending'", (did,)) as c:
            r = await c.fetchone()
            if not r: raise HTTPException(404, "Не найдено")
            tid, amt = r
            await db.execute("UPDATE deposits SET status='approved' WHERE id=?", (did,))
            await db.commit()
        async with db.execute("SELECT referrer_id FROM users WHERE telegram_id=?", (tid,)) as c:
            ref = await c.fetchone()
        if ref and ref[0]:
            bonus = int(amt * 0.10)
            await add_balance(ref[0], bonus, "ref_bonus", f"Бонус за реферала {tid}")
            async with db_conn() as db2:
                await db2.execute("UPDATE users SET ref_earned = ref_earned + ? WHERE telegram_id=?", (bonus, ref[0]))
                await db2.commit()
    await add_balance(tid, amt, "deposit", f"Roblox #{did}")
    return {"ok": True}

@app.post("/api/admin/deposits/{did}/reject")
async def reject_dep(did: int, _ = Depends(require_admin)):
    async with db_conn() as db:
        await db.execute("UPDATE deposits SET status='rejected' WHERE id=? AND status='pending'", (did,))
        await db.commit()
    return {"ok": True}

@app.get("/api/admin/withdrawals")
async def admin_wd(_ = Depends(require_admin)):
    async with db_conn() as db:
        async with db.execute("SELECT id, telegram_id, amount_virty, roblox_username, status, created_at FROM withdrawals ORDER BY id DESC") as c:
            rows = await c.fetchall()
    return [dict(zip(["id","telegram_id","amount_virty","roblox_username","status","created_at"], r)) for r in rows]

@app.post("/api/admin/withdrawals/{wid}/approve")
async def approve_wd(wid: int, admin = Depends(require_admin)):
    async with db_conn() as db:
        async with db.execute("SELECT telegram_id, amount_virty FROM withdrawals WHERE id=? AND status='pending'", (wid,)) as c:
            r = await c.fetchone()
            if not r: raise HTTPException(404, "Не найдено")
            tid, amt = r
            await db.execute("UPDATE withdrawals SET status='approved' WHERE id=?", (wid,))
            await db.commit()
    await add_balance(tid, -amt, "withdraw", f"Вывод #{wid}")
    return {"ok": True}

@app.post("/api/admin/withdrawals/{wid}/reject")
async def reject_wd(wid: int, _ = Depends(require_admin)):
    async with db_conn() as db:
        await db.execute("UPDATE withdrawals SET status='rejected' WHERE id=? AND status='pending'", (wid,))
        await db.commit()
    return {"ok": True}

@app.post("/api/admin/promo/create")
async def create_promo(req: dict, _ = Depends(require_admin)):
    code = str(req.get("code", "")).strip().upper()
    amount = int(req.get("amount", 0))
    max_uses = int(req.get("max_uses", 1))
    if not code or amount <= 0:
        raise HTTPException(400, "Нужен код и сумма")
    async with db_conn() as db:
        await db.execute("INSERT OR REPLACE INTO promocodes (code, amount, max_uses, uses) VALUES (?,?,?,0)",
                         (code, amount, max_uses))
        await db.commit()
    return {"ok": True}

@app.get("/api/admin/promo/list")
async def list_promo(_ = Depends(require_admin)):
    async with db_conn() as db:
        async with db.execute("SELECT code, amount, max_uses, uses, created_at FROM promocodes ORDER BY created_at DESC") as c:
            rows = await c.fetchall()
    return [{"code": r[0], "amount": r[1], "max_uses": r[2], "uses": r[3], "created_at": r[4]} for r in rows]

bot = Bot(token=BOT_TOKEN) if BOT_TOKEN else None
dp = Dispatcher()

if bot:
    @dp.message(Command("start"))
    async def start(msg: types.Message, command: CommandObject):
        ref_id = None
        if command.args and command.args.startswith("ref_"):
            try:
                ref_id = int(command.args[4:])
            except Exception:
                ref_id = None
        if ref_id and ref_id != msg.from_user.id:
            async with db_conn() as db:
                await db.execute("INSERT OR IGNORE INTO users (telegram_id, username, first_name, referrer_id) VALUES (?,?,?,?)",
                                 (msg.from_user.id, msg.from_user.username, msg.from_user.first_name, ref_id))
                await db.commit()
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🎰 Открыть GENERATOR DENEG",
                                 web_app=WebAppInfo(url=WEBAPP_URL))
        ]])
        await msg.answer("Добро пожаловать в <b>GENERATOR DENEG</b>!\nВалюта: <b>VIRTY</b>",
                         reply_markup=kb, parse_mode="HTML")

    @dp.pre_checkout_query()
    async def pre_checkout(q: types.PreCheckoutQuery):
        await bot.answer_pre_checkout_query(q.id, ok=True)

    @dp.message(lambda m: m.successful_payment is not None)
    async def on_payment(msg: types.Message):
        payload = msg.successful_payment.invoice_payload
        parts = payload.split("_")
        try:
                        st = int(parts[1])
            uid = int(parts[2])
        except Exception:
            return
        virt = STAR_PACKAGES.get(st, 0)
        if virt > 0:
            await add_balance(uid, virt, "stars", f"Покупка {st} ⭐")
            await msg.answer(f"✅ Оплачено {st} ⭐\nНачислено <b>{virt:,} VIRTY</b>", parse_mode="HTML")

async def main():
    import uvicorn
    config = uvicorn.Config(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
    server = uvicorn.Server(config)
    if bot:
        await asyncio.gather(server.serve(), dp.start_polling(bot))
    else:
        await server.serve()

if __name__ == "__main__":
    asyncio.run(main())
    
