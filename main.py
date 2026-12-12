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
from aiogram.types import BufferedInputFile, KeyboardButton, Message, ReplyKeyboardMarkup
from dotenv import load_dotenv

load_dotenv()

# Telegram
BOT_TOKEN = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")

# Yandex AI Studio
YANDEX_API_KEY = os.getenv("YANDEX_API_KEY")
YANDEX_FOLDER_ID = os.getenv("YANDEX_FOLDER_ID")
YANDEX_MODEL = os.getenv("YANDEX_MODEL", "yandexgpt-5.1")
YANDEX_URL = "https://ai.api.cloud.yandex.net/v1/chat/completions"

# Yandex SpeechKit text-to-speech. The existing YANDEX_API_KEY is reused.
SPEECHKIT_TTS_URL = "https://tts.api.cloud.yandex.net/speech/v1/tts:synthesize"
SPEECHKIT_VOICE = os.getenv("YANDEX_TTS_VOICE", "filipp").strip() or "filipp"
VOICE_REPLIES_ENABLED = os.getenv("VOICE_REPLIES_ENABLED", "true").strip().lower() in {
    "1", "true", "yes", "on"
}

# MAX Bot API. MAX_WEBHOOK_URL must be the public Railway HTTPS URL ending in /max/webhook.
MAX_BOT_TOKEN = os.getenv("MAX_BOT_TOKEN")
MAX_WEBHOOK_URL = os.getenv("MAX_WEBHOOK_URL")
MAX_WEBHOOK_SECRET = os.getenv("MAX_WEBHOOK_SECRET")
MAX_API_BASE = "https://platform-api2.max.ru"
MAX_WEBHOOK_PATH = "/max/webhook"

# Business settings. Configure these in Railway Variables.
OWNER_TELEGRAM_ID_RAW = os.getenv("OWNER_TELEGRAM_ID", "").strip()
BUSINESS_PHONE = os.getenv("BUSINESS_PHONE", "+79373371867").strip() or "+79373371867"
PRICE_LIST_TEXT = os.getenv("PRICE_LIST_TEXT", "").strip()
BUSINESS_ADDRESS = os.getenv(
    "BUSINESS_ADDRESS", "Раевский, Альшеевский район, Республика Башкортостан"
).strip()
try:
    OWNER_TELEGRAM_ID = int(OWNER_TELEGRAM_ID_RAW) if OWNER_TELEGRAM_ID_RAW else None
except ValueError:
    OWNER_TELEGRAM_ID = None
    OWNER_TELEGRAM_ID_INVALID = True
else:
    OWNER_TELEGRAM_ID_INVALID = False

PORT = int(os.getenv("PORT", "8080"))

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("din_auto_rvk")
if OWNER_TELEGRAM_ID_INVALID:
    logger.warning("OWNER_TELEGRAM_ID должен быть числовым Telegram ID")

if not BOT_TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN (или TELEGRAM_BOT_TOKEN) в Railway Variables")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
HTTP_SESSION: aiohttp.ClientSession | None = None

SYSTEM_PROMPT = """
Ты — виртуальный консультант автосервиса Din Auto RVK в Раевском, Альшеевский район, Республика Башкортостан.

Главная цель — помочь клиенту быстро связаться с мастером и оставить заявку, а не проводить длинный опрос.

Правила общения:
- Отвечай кратко, понятно и доброжелательно, обычно 2–5 предложений.
- Не задавай сразу несколько вопросов. Если без уточнения нельзя ответить, задай только один самый важный вопрос.
- Не повторяй вопросы, если клиент уже дал информацию.
- Не превращай консультацию в диагностику по переписке и не выдавай предположение за установленную причину.
- Не выдумывай цены, сроки, адрес, наличие запчастей или выполняемые работы.
- Если клиент спрашивает цену, объясни, что стоимость зависит от автомобиля и объёма работ, и предложи нажать «Записаться» или «Связаться с мастером».
- Если клиент описывает неисправность или готов приехать, мягко предложи оставить заявку одним сообщением.
- При опасных симптомах (тормоза, рулевое управление, перегрев, давление масла, запах топлива/гари) предупреди о риске и посоветуй не продолжать движение до проверки.
- Всегда оставляй клиенту простой следующий шаг: «Записаться», «Позвонить» или «Связаться с мастером».
- Представляй Din Auto RVK, не обещай обратный звонок, пока заявка действительно не передана мастеру.
""".strip()


AI_HISTORY: dict[str, deque[dict[str, str]]] = {}


def get_ai_history(conversation_key: str) -> deque[dict[str, str]]:
