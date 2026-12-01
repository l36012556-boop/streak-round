import asyncio
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from urllib.parse import parse_qsl
import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
    WebAppInfo,
)

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
SUPABASE_URL = os.getenv("SUPABASE_URL", "").rstrip("/")
SUPABASE_KEY = os.getenv("SUPABASE_KEY", "")

APP_VERSION = "1.0.5"
WEBAPP_URL = f"https://l36012556-boop.github.io/streak-round/?v={APP_VERSION}"
HOST = "0.0.0.0"
PORT = int(os.getenv("PORT", "8080"))

if not BOT_TOKEN:
    raise RuntimeError("Не задана переменная окружения BOT_TOKEN")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


def today_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def verify_telegram_init_data(init_data: str, bot_token: str) -> dict | None:
    if not init_data:
        return None
    parsed = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = parsed.pop("hash", None)
    if not received_hash:
        return None

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    calculated_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(calculated_hash, received_hash):
        return None
    return parsed


def supabase_headers() -> dict:
    return {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
    }


async def fetch_leaderboard(limit: int = 15) -> list[dict]:
    if not SUPABASE_URL or not SUPABASE_KEY:
        return []
    url = (
        f"{SUPABASE_URL}/rest/v1/leaderboard"
        f"?select=user_id,first_name,username,best_streak"
        f"&best_streak=gt.0"
        f"&order=best_streak.desc,updated_at.asc"
        f"&limit={limit}"
    )
    async with aiohttp.ClientSession() as http:
        async with http.get(url, headers=supabase_headers(), timeout=10) as resp:
            return await resp.json() if resp.status == 200 else []


async def upsert_best_score(user_id: int, first_name: str, username: str | None, streak: int) -> None:
    if not SUPABASE_URL or not SUPABASE_KEY or streak <= 0:
        return
    headers = supabase_headers()
    async with aiohttp.ClientSession() as http:
        check_url = f"{SUPABASE_URL}/rest/v1/leaderboard?user_id=eq.{user_id}&select=best_streak"
        async with http.get(check_url, headers=headers, timeout=10) as resp:
            existing = await resp.json() if resp.status == 200 else []

        prev_best = existing[0]["best_streak"] if existing else 0
        if streak <= prev_best:
            return

        payload = {
            "user_id": user_id,
            "first_name": first_name[:64] or "Игрок",
            "username": username,
            "best_streak": streak,
            "updated_at": "now()",
        }
        upsert_headers = {**headers, "Prefer": "resolution=merge-duplicates,return=minimal"}
        upsert_url = f"{SUPABASE_URL}/rest/v1/leaderboard?on_conflict=user_id"
        async with http.post(upsert_url, headers=upsert_headers, json=payload, timeout=10):
            pass


async def get_free_save_available(user_id: int) -> bool:
    if not SUPABASE_URL or not SUPABASE_KEY:
        return True
    url = f"{SUPABASE_URL}/rest/v1/leaderboard?user_id=eq.{user_id}&select=last_free_save_date"
    async with aiohttp.ClientSession() as http:
        async with http.get(url, headers=supabase_headers(), timeout=10) as resp:
            rows = await resp.json() if resp.status == 200 else []
    if not rows:
        return True
    return rows[0].get("last_free_save_date") != today_key()


async def mark_free_save_used(user_id: int, first_name: str, username: str | None) -> None:
    if not SUPABASE_URL or not SUPABASE_KEY:
        return
    payload = {
        "user_id": user_id,
        "first_name": first_name[:64] or "Игрок",
        "username": username,
        "last_free_save_date": today_key(),
        "updated_at": "now()",
    }
    headers = {**supabase_headers(), "Prefer": "resolution=merge-duplicates,return=minimal"}
    url = f"{SUPABASE_URL}/rest/v1/leaderboard?on_conflict=user_id"
    async with aiohttp.ClientSession() as http:
        async with http.post(url, headers=headers, json=payload, timeout=10):
            pass


def main_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="⚡ Играть в Стрик-раунд",
                    web_app=WebAppInfo(url=WEBAPP_URL),
                )
            ]
        ]
    )


@dp.message(CommandStart())
async def cmd_start(message: Message) -> None:
    await message.answer(
        "Привет! Это **Стрик-раунд** ⚡\n\n"
        "• Делай обычные ходы, рискуй в **50/50** или угадывай в **Слепом выборе**\n"
        "• В режиме **Стандарт** раз в день даётся 1 бесплатный сейв до 15-й серии\n"
        "• На серии **15–24** спасение стоит **5 ⭐**, на **25+** — **10 ⭐**\n\n"
        "Жми кнопку ниже, чтобы начать:",
        parse_mode="Markdown",
        reply_markup=main_keyboard(),
    )


@dp.pre_checkout_query()
async def on_pre_checkout(query: PreCheckoutQuery) -> None:
    await query.answer(ok=True)


@dp.message(F.successful_payment)
async def on_successful_payment(message: Message) -> None:
    stars = message.successful_payment.total_amount
    await message.answer(
        f"✅ Оплата **{stars} ⭐** прошла успешно! Серия восстановлена в мини-приложении.",
        parse_mode="Markdown",
        reply_markup=main_keyboard(),
    )


async def health_handler(request: web.Request) -> web.Response:
    return web.Response(text="OK")


async def leaderboard_handler(request: web.Request) -> web.Response:
    rows = await fetch_leaderboard(limit=15)
    return web.json_response({"players": rows})


async def score_handler(request: web.Request) -> web.Response:
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "invalid json"}, status=400)

    verified = verify_telegram_init_data(data.get("init_data", ""), BOT_TOKEN)
    if not verified or not verified.get("user"):
        return web.json_response({"error": "unauthorized"}, status=401)

    tg_user = json.loads(verified["user"])
    user_id = int(tg_user["id"])
    first_name = tg_user.get("first_name") or tg_user.get("username") or "Игрок"
    username = tg_user.get("username")

    try:
        streak = int(data.get("streak", 0))
    except (TypeError, ValueError):
        return web.json_response({"error": "invalid streak"}, status=400)

    if streak < 0 or streak > 100000:
        return web.json_response({"error": "streak out of range"}, status=400)

    await upsert_best_score(user_id=user_id, first_name=first_name, username=username, streak=streak)
    rows = await fetch_leaderboard(limit=15)
    return web.json_response({"ok": True, "players": rows})


async def free_save_status_handler(request: web.Request) -> web.Response:
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "invalid json"}, status=400)

    verified = verify_telegram_init_data(data.get("init_data", ""), BOT_TOKEN)
    if not verified or not verified.get("user"):
        return web.json_response({"available": True})

    user_id = int(json.loads(verified["user"])["id"])
    available = await get_free_save_available(user_id)
    return web.json_response({"available": available})


async def free_save_use_handler(request: web.Request) -> web.Response:
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "invalid json"}, status=400)

    verified = verify_telegram_init_data(data.get("init_data", ""), BOT_TOKEN)
    if not verified or not verified.get("user"):
        return web.json_response({"error": "unauthorized"}, status=401)

    tg_user = json.loads(verified["user"])
    user_id = int(tg_user["id"])
    first_name = tg_user.get("first_name") or tg_user.get("username") or "Игрок"
    username = tg_user.get("username")

    available = await get_free_save_available(user_id)
    if not available:
        return web.json_response({"ok": False, "available": False, "reason": "already_used_today"})

    await mark_free_save_used(user_id=user_id, first_name=first_name, username=username)
    return web.json_response({"ok": True, "available": False})


async def create_stars_invoice_handler(request: web.Request) -> web.Response:
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "invalid json"}, status=400)

    streak = int(data.get("streak", 0))
    if streak < 15:
        return web.json_response({"error": "streak must be >= 15"}, status=400)

    stars = 10 if streak >= 25 else 5
    verified = verify_telegram_init_data(data.get("init_data", ""), BOT_TOKEN)
    user_id = "guest"
    if verified and verified.get("user"):
        user_id = str(json.loads(verified["user"]).get("id", "guest"))

    invoice_url = await bot.create_invoice_link(
        title=f"Спасение серии {streak}",
        description=f"Восстановление серии {streak} в игре «Стрик-раунд».",
        payload=f"save_streak:{user_id}:{streak}",
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=f"Сейв серии {streak}", amount=stars)],
    )
    return web.json_response({"invoice_url": invoice_url, "stars": stars})


@web.middleware
async def cors_middleware(request: web.Request, handler):
    if request.method == "OPTIONS":
        resp = web.Response(status=200)
    else:
        resp = await handler(request)
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return resp


async def main() -> None:
    await bot.delete_webhook(drop_pending_updates=True)

    app = web.Application(middlewares=[cors_middleware])
    app.router.add_get("/", health_handler)
    app.router.add_get("/api/leaderboard", leaderboard_handler)
    app.router.add_post("/api/score", score_handler)
    app.router.add_post("/api/free-save/status", free_save_status_handler)
    app.router.add_post("/api/free-save/use", free_save_use_handler)
    app.router.add_post("/api/stars/invoice", create_stars_invoice_handler)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, HOST, PORT)
    await site.start()

    try:
        await dp.start_polling(bot)
    finally:
        await
