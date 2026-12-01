import asyncio
import hashlib
import hmac
import json
import os
from urllib.parse import parse_qsl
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
WEBAPP_URL = "https://l36012556-boop.github.io/streak-round/"
HOST = "0.0.0.0"
PORT = int(os.getenv("PORT", "8080"))

if not BOT_TOKEN:
    raise RuntimeError("Не задана переменная окружения BOT_TOKEN")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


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
        "• В режиме **Стандарт** есть 1 бесплатный сейв до 15-й серии\n"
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
    app.router.add_post("/api/stars/invoice", create_stars_invoice_handler)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, HOST, PORT)
    await site.start()

    try:
        await dp.start_polling(bot)
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
