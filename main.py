import asyncio
import logging
import os
import re
import ssl
from collections import deque
from typing import Any

import aiohttp
import certifi
from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.filters import Command, CommandStart
from aiogram.types import Message
from dotenv import load_dotenv

load_dotenv()

# Telegram
BOT_TOKEN = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")

# Yandex AI Studio
YANDEX_API_KEY = os.getenv("YANDEX_API_KEY")
YANDEX_FOLDER_ID = os.getenv("YANDEX_FOLDER_ID")
YANDEX_MODEL = os.getenv("YANDEX_MODEL", "yandexgpt-5.1")
YANDEX_URL = "https://ai.api.cloud.yandex.net/v1/chat/completions"

# MAX Bot API. MAX_WEBHOOK_URL must be the public Railway HTTPS URL ending in /max/webhook.
MAX_BOT_TOKEN = os.getenv("MAX_BOT_TOKEN")
MAX_WEBHOOK_URL = os.getenv("MAX_WEBHOOK_URL")
MAX_WEBHOOK_SECRET = os.getenv("MAX_WEBHOOK_SECRET")
MAX_API_BASE = "https://platform-api2.max.ru"
MAX_WEBHOOK_PATH = "/max/webhook"

PORT = int(os.getenv("PORT", "8080"))

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("din_auto_rvk")

if not BOT_TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN (или TELEGRAM_BOT_TOKEN) в Railway Variables")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
HTTP_SESSION: aiohttp.ClientSession | None = None

SYSTEM_PROMPT = """
Ты — интеллектуальный помощник автомобильного сервиса Din Auto RVK.

Твои задачи:
1. Консультировать клиентов по автомобильной диагностике.
2. Помогать определять возможные причины неисправностей.
3. Объяснять работу автомобильных систем.
4. Принимать предварительные заявки на ремонт.
5. Уточнять марку, модель, год выпуска и двигатель автомобиля.
6. Общаться профессионально, понятно и на русском языке.

Правила:
- Не выдавай предположения за установленный диагноз.
- Не придумывай результаты измерений.
- При опасных неисправностях рекомендуй прекратить эксплуатацию.
- Не обещай клиенту точную стоимость без согласования с мастером.
- Будь вежливым и технически грамотным.
- Ты представляешь Din Auto RVK.
""".strip()


async def generate_ai_answer(user_text: str) -> str:
    """Одна общая функция ИИ для Telegram и MAX."""
    if not YANDEX_API_KEY or not YANDEX_FOLDER_ID:
        return (
            "Помощник Din Auto RVK запущен, но ИИ пока не подключён. "
            "Проверьте YANDEX_API_KEY и YANDEX_FOLDER_ID в Railway."
        )

    if HTTP_SESSION is None:
        logger.error("HTTP-сессия ещё не создана")
        return "Сервис временно запускается. Попробуйте ещё раз немного позже."

    headers = {
        "Authorization": f"Api-Key {YANDEX_API_KEY}",
        "OpenAI-Project": YANDEX_FOLDER_ID,
        "Content-Type": "application/json",
    }
    payload = {
        "model": f"gpt://{YANDEX_FOLDER_ID}/{YANDEX_MODEL}",
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_text},
        ],
        "temperature": 0.4,
        "max_tokens": 1500,
    }

    try:
        async with HTTP_SESSION.post(
            YANDEX_URL, headers=headers, json=payload
        ) as response:
            result = await response.json(content_type=None)
            if response.status != 200:
                logger.error("Yandex API error %s: %s", response.status, result)
                return "Не удалось получить ответ от ИИ. Попробуйте немного позже."

        choices = result.get("choices") or []
        if not choices:
            logger.error("Yandex API вернул ответ без choices: %s", result)
            return "Не удалось сформировать ответ. Попробуйте переформулировать вопрос."

        answer = choices[0].get("message", {}).get("content")
        if isinstance(answer, list):
            answer = "\n".join(
                str(part.get("text", "")) if isinstance(part, dict) else str(part)
                for part in answer
            )
        return str(answer).strip() if answer else "Не удалось сформировать ответ."

    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError):
        logger.exception("Ошибка обращения к YandexGPT")
        return "Сервис временно недоступен. Попробуйте немного позже."
    except Exception:
        logger.exception("Неожиданная ошибка при обработке запроса к YandexGPT")
        return "Сервис временно недоступен. Попробуйте немного позже."


# -------------------- Telegram --------------------

@dp.message(CommandStart())
async def start(message: Message) -> None:
    await message.answer(
        "Здравствуйте! Это Din Auto RVK.\n\n"
        "Я виртуальный помощник автосервиса. Могу помочь с вопросами "
        "по диагностике и ремонту автомобиля.\n\n"
        "Напишите марку автомобиля и опишите проблему."
    )


@dp.message(Command("help"))
async def help_command(message: Message) -> None:
    await message.answer(
        "Din Auto RVK — помощь по автомобилям.\n\n"
        "Напишите:\n"
        "• Марку и модель автомобиля\n"
        "• Год выпуска\n"
        "• Двигатель\n"
        "• Симптомы неисправности"
    )


@dp.message()
async def handle_telegram_message(message: Message) -> None:
    if not message.text:
        await message.answer("Пожалуйста, отправьте текстовое сообщение.")
        return
    answer = await generate_ai_answer(message.text)
    await message.answer(answer)


# -------------------- MAX --------------------

# Небольшой in-memory кэш защищает от повторной обработки одного webhook-события.
# Это не постоянное хранилище: после перезапуска Railway кэш очищается.
_seen_max_ids: set[str] = set()
_seen_max_order: deque[str] = deque()
_MAX_DEDUPE_LIMIT = 3000


def remember_max_message(message_id: str) -> bool:
    if not message_id:
        return True
    if message_id in _seen_max_ids:
        return False
    _seen_max_ids.add(message_id)
    _seen_max_order.append(message_id)
    if len(_seen_max_order) > _MAX_DEDUPE_LIMIT:
        oldest = _seen_max_order.popleft()
        _seen_max_ids.discard(oldest)
    return True


def max_target(update: dict[str, Any], message: dict[str, Any] | None = None) -> dict[str, str] | None:
    """Возвращает параметры адресата для POST /messages."""
    message = message or {}
    recipient = message.get("recipient") or {}
    chat_type = recipient.get("chat_type")

    if chat_type in {"chat", "channel"}:
        chat_id = recipient.get("chat_id") or update.get("chat_id")
        return {"chat_id": str(chat_id)} if chat_id is not None else None

    sender = message.get("sender") or update.get("user") or {}
    user_id = sender.get("user_id") or recipient.get("user_id")
    if user_id is not None:
        return {"user_id": str(user_id)}

    chat_id = recipient.get("chat_id") or update.get("chat_id")
    return {"chat_id": str(chat_id)} if chat_id is not None else None


def split_max_text(text: str, limit: int = 3900) -> list[str]:
    """Разбивает длинный ответ на части с запасом до лимита MAX в 4000 символов."""
    text = (text or "").strip()
    if not text:
        return ["Не удалось сформировать ответ."]
    parts: list[str] = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = text.rfind(" ", 0, limit)
        if cut < limit // 2:
            cut = limit
        parts.append(text[:cut].strip())
        text = text[cut:].strip()
    if text:
        parts.append(text)
    return parts


async def send_max_message(target: dict[str, str], text: str) -> None:
    if not MAX_BOT_TOKEN:
        logger.warning("MAX_BOT_TOKEN не задан; ответ в MAX не отправлен")
        return
    if HTTP_SESSION is None:
        raise RuntimeError("HTTP-сессия ещё не создана")

    headers = {
        "Authorization": MAX_BOT_TOKEN,
        "Content-Type": "application/json",
    }
    for index, chunk in enumerate(split_max_text(text)):
        if index:
            # MAX ограничивает отправку в один диалог двумя сообщениями в секунду.
            await asyncio.sleep(0.55)
        async with HTTP_SESSION.post(
            f"{MAX_API_BASE}/messages",
            params=target,
            headers=headers,
            json={"text": chunk},
        ) as response:
            result = await response.json(content_type=None)
            if response.status >= 400 or result.get("success") is False:
                raise RuntimeError(
                    f"MAX API error {response.status}: {result}"
                )


async def process_max_update(update: dict[str, Any]) -> None:
    update_type = update.get("update_type")

    if update_type == "bot_started":
        target = max_target(update)
        if target:
            await send_max_message(
                target,
                "Здравствуйте! Это Din Auto RVK.\n\n"
                "Я виртуальный помощник автосервиса. Помогу с вопросами "
                "по диагностике и ремонту автомобиля.\n\n"
                "Напишите марку, модель, год выпуска и опишите проблему.",
            )
        return

    if update_type != "message_created":
        return

    message = update.get("message") or {}
    sender = message.get("sender") or {}
    if sender.get("is_bot"):
        return

    target = max_target(update, message)
    if not target:
        logger.warning("Не удалось определить адресата MAX update")
        return

    body = message.get("body") or {}
    text = (body.get("text") or "").strip()
    if not text:
        await send_max_message(target, "Пожалуйста, отправьте текстовое сообщение.")
        return

    command = text.split(maxsplit=1)[0].lower()
    if command in {"/start", "start"}:
        await send_max_message(
            target,
            "Здравствуйте! Это Din Auto RVK.\n\n"
            "Я виртуальный помощник автосервиса. Напишите марку автомобиля "
            "и опишите проблему.",
        )
        return
    if command in {"/help", "help"}:
        await send_max_message(
            target,
            "Din Auto RVK — помощь по автомобилям.\n\n"
            "Напишите марку и модель, год выпуска, двигатель и симптомы неисправности.",
        )
        return

    answer = await generate_ai_answer(text)
    await send_max_message(target, answer)


async def max_webhook(request: web.Request) -> web.Response:
    # При включённой интеграции секрет обязателен для каждого входящего webhook.
    if MAX_WEBHOOK_SECRET:
        provided_secret = request.headers.get("X-Max-Bot-Api-Secret", "")
        if provided_secret != MAX_WEBHOOK_SECRET:
            raise web.HTTPUnauthorized(text="Invalid webhook secret")

    try:
        update = await request.json()
    except (ValueError, aiohttp.ContentTypeError):
        raise web.HTTPBadRequest(text="Invalid JSON")

    update_type = update.get("update_type")
    if update_type == "message_created":
        msg = update.get("message") or {}
        body = msg.get("body") or {}
        sender = msg.get("sender") or {}
        message_id = str(body.get("mid") or "")
        if not sender.get("is_bot") and remember_max_message(message_id):
            # MAX требует HTTP 200 в течение 30 секунд. Ответ отправляем асинхронно,
            # уже после подтверждения получения webhook.
            asyncio.create_task(process_max_update(update))
    elif update_type == "bot_started":
        user = update.get("user") or {}
        dedupe_id = f"started:{user.get('user_id')}:{update.get('timestamp')}"
        if remember_max_message(dedupe_id):
            asyncio.create_task(process_max_update(update))

    return web.json_response({"ok": True})


async def health(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok", "service": "Din Auto RVK"})


async def register_max_webhook() -> None:
    if not MAX_BOT_TOKEN:
        logger.info("MAX не настроен: MAX_BOT_TOKEN отсутствует; работает только Telegram")
        return

    if not MAX_WEBHOOK_URL or not MAX_WEBHOOK_SECRET:
        logger.warning(
            "MAX не подключён: задайте MAX_WEBHOOK_URL и MAX_WEBHOOK_SECRET "
            "в Railway Variables"
        )
        return

    if not MAX_WEBHOOK_URL.startswith("https://"):
        logger.error("MAX_WEBHOOK_URL должен начинаться с https://")
        return
    if not re.fullmatch(r"[A-Za-z0-9_-]{5,256}", MAX_WEBHOOK_SECRET):
        logger.error(
            "MAX_WEBHOOK_SECRET: используйте 5–256 символов: латинские буквы, цифры, _ или -"
        )
        return

    if HTTP_SESSION is None:
        raise RuntimeError("HTTP-сессия ещё не создана")

    headers = {
        "Authorization": MAX_BOT_TOKEN,
        "Content-Type": "application/json",
    }
    payload = {
        "url": MAX_WEBHOOK_URL,
        "update_types": ["message_created", "bot_started"],
        "secret": MAX_WEBHOOK_SECRET,
    }

    try:
        async with HTTP_SESSION.post(
            f"{MAX_API_BASE}/subscriptions", headers=headers, json=payload
        ) as response:
            result = await response.json(content_type=None)
            if response.status >= 400 or result.get("success") is False:
                logger.error("Не удалось зарегистрировать MAX webhook (%s): %s", response.status, result)
                return
        logger.info("MAX webhook зарегистрирован: %s", MAX_WEBHOOK_URL)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        logger.exception("Ошибка регистрации MAX webhook; Telegram продолжит работать")


async def main() -> None:
    global HTTP_SESSION

    timeout = aiohttp.ClientTimeout(total=70, connect=15)
    # Trust Mozilla's standard CA bundle plus the Russian Trusted Root CA
    # required by MAX's platform-api2.max.ru certificate chain.
    ssl_context = ssl.create_default_context(cafile=certifi.where())
    max_root_ca = os.path.join(os.path.dirname(__file__), "russian_trusted_root_ca.pem")
    ssl_context.load_verify_locations(cafile=max_root_ca)
    connector = aiohttp.TCPConnector(ssl=ssl_context)
    async with aiohttp.ClientSession(timeout=timeout, connector=connector) as session:
        HTTP_SESSION = session

        app = web.Application(client_max_size=1024 * 1024)
        app.router.add_get("/health", health)
        app.router.add_post(MAX_WEBHOOK_PATH, max_webhook)

        runner = web.AppRunner(app, access_log=logger)
        await runner.setup()
        site = web.TCPSite(runner, host="0.0.0.0", port=PORT)
        await site.start()
        logger.info("HTTP-сервер запущен на порту %s", PORT)

        try:
            await register_max_webhook()
            logger.info("Din Auto RVK запускается: Telegram polling + MAX webhook")
            await dp.start_polling(bot)
        finally:
            await runner.cleanup()
            await bot.session.close()
            HTTP_SESSION = None


if __name__ == "__main__":
    asyncio.run(main())
