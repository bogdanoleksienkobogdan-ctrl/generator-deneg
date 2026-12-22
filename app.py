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
