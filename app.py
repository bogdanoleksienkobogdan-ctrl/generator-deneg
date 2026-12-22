import os
import json
import hmac
import hashlib
import asyncio
import random
import time
from urllib.parse import parse_qs, unquote
from contextlib import asynccontextmanager

import aiosqlite
from fastapi import FastAPI, Header, HTTPException, Depends
from fastapi.responses import FileResponse
from pydantic import BaseModel
from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command, CommandObject
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_ID = int(os.getenv("ADMIN_ID", "8267175292"))
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://example.com")
BOT_USERNAME = os.getenv("BOT_USERNAME", "PlateMoneyUpgrader_bot")
DB_PATH = os.getenv("DB_PATH", "data.db")
MIN_WITHDRAW = 30_000_000
MIN_DEPOSIT = 30_000_000

# ============ БАЗА ============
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
        await db.commit()

async def db_conn():
    return await aiosqlite.connect(DB_PATH)

async def get_balance(uid: int) -> int:
    async with await db_conn() as db:
        async with db.execute("SELECT balance FROM users WHERE telegram_id=?", (uid,)) as c:
            r = await c.fetchone()
            return r[0] if r else 0

async def add_balance(uid: int, amount: int, tx_type: str, desc: str):
    async with await db_conn() as db:
        await db.execute("UPDATE users SET balance = balance + ? WHERE telegram_id=?", (amount, uid))
        await db.execute("INSERT INTO transactions (telegram_id, amount, type, description) VALUES (?,?,?,?)",
                         (uid, amount, tx_type, desc))
        await db.commit()

# ============ АВТОРИЗАЦИЯ ============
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
    async with await db_conn() as db:
        await db.execute(
            "INSERT OR IGNORE INTO users (telegram_id, username, first_name) VALUES (?,?,?,NULL)",
            (u["id"], u.get("username"), u.get("first_name")))
        await db.commit()
    return u

async def require_admin(user = Depends(current_user)):
    if user["id"] != ADMIN_ID:
        raise HTTPException(403, "Admin only")
    return user

# ============ FASTAPI ============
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
    async with await db_conn() as db:
        async with db.execute("SELECT username, referrer_id, ref_earned FROM users WHERE telegram_id=?", (user["id"],)) as c:
            row = await c.fetchone()
        async with db.execute("SELECT COUNT(*) FROM users WHERE referrer_id=?", (user["id"],)) as c:
            friends = (await c.fetchone())[0]
    return {
        "telegram_id": user["id"],
        "username": row[0] if row else None,
        "balance": bal,
        "friends": friends,
        "ref_earned": row[2] if row else 0,
        "bot_username": BOT_USERNAME,
    }

class DepositReq(BaseModel):
    roblox_amount: int

@app.post("/api/deposit/roblox")
async def deposit_roblox(req: DepositReq, user = Depends(current_user)):
    if req.roblox_amount < MIN_DEPOSIT:
        raise HTTPException(400, f"Минимум {MIN_DEPOSIT}")
    async with await db_conn() as db:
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
    async with await db_conn() as db:
        await db.execute("INSERT INTO withdrawals (telegram_id, amount_virty, roblox_username) VALUES (?,?,?)",
                         (user["id"], req.amount_virty, req.roblox_username))
        await db.commit()
    return {"ok": True}

# ============ КЕЙСЫ ============
CASES = {
    "novichok": {
        "name": "Кейс Новичка",
        "price": 5_000_000,
        "drop_min": 1_000_000,
        "drop_max": 12_000_000,
        "outcomes": [
            (1_000_000, 25),
            (3_000_000, 25),
            (5_000_000, 20),
            (8_000_000, 20),
            (12_000_000, 10),
        ],
    },
    "platnyh": {
        "name": "Кейс Блатных",
        "price": 20_000_000,
        "drop_min": 7_000_000,
        "drop_max": 45_000_000,
        "outcomes": [
            (7_000_000, 25),
            (15_000_000, 25),
            (25_000_000, 20),
            (35_000_000, 20),
            (45_000_000, 10),
        ],
    },
    "milliarder": {
        "name": "Кейс Миллиардера",
        "price": 75_000_000,
        "drop_min": 30_000_000,
        "drop_max": 250_000_000,
        "outcomes": [
            (30_000_000, 25),
            (70_000_000, 25),
            (120_000_000, 20),
            (180_000_000, 20),
            (250_000_000, 10),
        ],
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

# ============ КРАШ (с ручной остановкой) ============
class CrashStartReq(BaseModel):
    bet: int

@app.post("/api/game/crash/start")
async def crash_start(req: CrashStartReq, user = Depends(current_user)):
    if req.bet <= 0:
        raise HTTPException(400, "Ставка должна быть больше 0")
    bal = await get_balance(user["id"])
    if bal < req.bet:
        raise HTTPException(400, "Недостаточно VIRTY")
    crash_point = round(random.uniform(1.0, 20.0), 2)
    await add_balance(user["id"], -req.bet, "crash_bet", "Краш ставка")
    async with await db_conn() as db:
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
    async with await db_conn() as db:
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

# ============ АПГРЕЙД ============
UPGRADE_CHANCES = {
    65: 1.538, 50: 2.0, 35: 2.857, 25: 4.0, 15: 6.667, 5: 20.0
}

class UpgradeReq(BaseModel):
    bet: int
    chance: int

@app.post("/api/game/upgrade")
async def play_upgrade(req: UpgradeReq, user = Depends(current_user)):
    if req.bet < 1_000_000:
        raise HTTPException(400, "Минимальная ставка 1 000 000")
    if req.chance not in UPGRADE_CHANCES:
        raise HTTPException(400, "Такого шанса нет")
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

# ============ АДМИН ============
@app.get("/api/admin/users")
async def admin_users(_ = Depends(require_admin)):
    async with await db_conn() as db:
        async with db.execute("SELECT telegram_id, username, balance FROM users") as c:
            rows = await c.fetchall()
    return [{"telegram_id": r[0], "username": r[1], "balance": r[2]} for r in rows]

@app.get("/api/admin/deposits")
async def admin_deposits(_ = Depends(require_admin)):
    async with await db_conn() as db:
        async with db.execute("SELECT id, telegram_id, roblox_amount, method, status, created_at FROM deposits ORDER BY id DESC") as c:
            rows = await c.fetchall()
    return [dict(zip(["id","telegram_id","roblox_amount","method","status","created_at"], r)) for r in rows]

@app.post("/api/admin/deposits/{did}/approve")
async def approve_dep(did: int, admin = Depends(require_admin)):
    async with await db_conn() as db:
        async with db.execute("SELECT telegram_id, roblox_amount FROM deposits WHERE id=? AND status='pending'", (did,)) as c:
            r = await c.fetchone()
            if not r: raise HTTPException(404, "Не найдено")
            tid, amt = r
            await db.execute("UPDATE deposits SET status='approved' WHERE id=?", (did,))
            await db.commit()
        # Реферальный бонус 10%
        async with db.execute("SELECT referrer_id FROM users WHERE telegram_id=?", (tid,)) as c:
            ref = await c.fetchone()
        if ref and ref[0]:
            bonus = int(amt * 0.10)
            await add_balance(ref[0], bonus, "ref_bonus", f"Бонус за реферала {tid}")
            async with await db_conn() as db2:
                await db2.execute("UPDATE users SET ref_earned = ref_earned + ? WHERE telegram_id=?", (bonus, ref[0]))
                await db2.commit()
    await add_balance(tid, amt, "deposit", f"Roblox #{did}")
    return {"ok": True}

@app.post("/api/admin/deposits/{did}/reject")
async def reject_dep(did: int, _ = Depends(require_admin)):
    async with await db_conn() as db:
        await db.execute("UPDATE deposits SET status='rejected' WHERE id=? AND status='pending'", (did,))
        await db.commit()
    return {"ok": True}

@app.get("/api/admin/withdrawals")
async def admin_wd(_ = Depends(require_admin)):
    async with await db_conn() as db:
        async with db.execute("SELECT id, telegram_id, amount_virty, roblox_username, status, created_at FROM withdrawals ORDER BY id DESC") as c:
            rows = await c.fetchall()
    return [dict(zip(["id","telegram_id","amount_virty","roblox_username","status","created_at"], r)) for r in rows]

@app.post("/api/admin/withdrawals/{wid}/approve")
async def approve_wd(wid: int, admin = Depends(require_admin)):
    async with await db_conn() as db:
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
    async with await db_conn() as db:
        await db.execute("UPDATE withdrawals SET status='rejected' WHERE id=? AND status='pending'", (wid,))
        await db.commit()
    return {"ok": True}

# ============ БОТ ============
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
            async with await db_conn() as db:
                await db.execute("INSERT OR IGNORE INTO users (telegram_id, username, first_name, referrer_id) VALUES (?,?,?,?)",
                                 (msg.from_user.id, msg.from_user.username, msg.from_user.first_name, ref_id))
                await db.commit()
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🎰 Открыть GENERATOR DENEG",
                                 web_app=WebAppInfo(url=WEBAPP_URL))
        ]])
        await msg.answer("Добро пожаловать в <b>GENERATOR DENEG</b>!\nВалюта: <b>VIRTY</b>",
                         reply_markup=kb, parse_mode="HTML")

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
