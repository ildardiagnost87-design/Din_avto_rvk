import asyncio
import json
import logging
import os
import re
import ssl
from typing import Any

import aiohttp
import asyncpg
import certifi
from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton, BufferedInputFile
from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("din_auto_rvk")

BOT_TOKEN = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN", "")
YANDEX_API_KEY = os.getenv("YANDEX_API_KEY", "")
YANDEX_FOLDER_ID = os.getenv("YANDEX_FOLDER_ID", "")
YANDEX_MODEL = os.getenv("YANDEX_MODEL", "yandexgpt-5.1")
YANDEX_URL = os.getenv("YANDEX_URL", "https://ai.api.cloud.yandex.net/v1/chat/completions")
TTS_URL = os.getenv("SPEECHKIT_TTS_URL", "https://tts.api.cloud.yandex.net/speech/v1/tts:synthesize")
TTS_VOICE = os.getenv("YANDEX_TTS_VOICE", "filipp")
VOICE_ENABLED = os.getenv("VOICE_REPLIES_ENABLED", "true").lower() in {"1", "true", "yes", "on"}
MAX_TOKEN = os.getenv("MAX_BOT_TOKEN", "")
MAX_WEBHOOK_URL = os.getenv("MAX_WEBHOOK_URL", "")
MAX_WEBHOOK_SECRET = os.getenv("MAX_WEBHOOK_SECRET", "")
MAX_API = os.getenv("MAX_API_BASE", "https://platform-api2.max.ru").rstrip("/")
MAX_WEBHOOK_PATH = os.getenv("MAX_WEBHOOK_PATH", "/max/webhook")
DATABASE_URL = os.getenv("DATABASE_URL", "")
OWNER_ID = os.getenv("OWNER_TELEGRAM_ID", "").strip()
PHONE = os.getenv("BUSINESS_PHONE", "+79373371867")
ADDRESS = os.getenv("BUSINESS_ADDRESS", "ул. Звёздная, 1/2, с. Раевский, Альшеевский район, Республика Башкортостан")
PRICE_TEXT = os.getenv("PRICE_LIST_TEXT", "Стоимость зависит от автомобиля и объёма работ. Оставьте заявку — мастер уточнит цену.")
PORT = int(os.getenv("PORT", "8080"))

BOOK, CALL, PRICE, SERVICES, MASTER, ADDRESS_BTN, CANCEL = (
    "📅 Записаться", "📞 Позвонить", "💰 Прайс", "🧰 Услуги",
    "👨‍🔧 Связаться с мастером", "📍 Адрес", "Отмена"
)
SERVICES_TEXT = "Уточните у мастера стоимость диагностики, обслуживания и ремонта. Опишите задачу — поможем сориентироваться."
SYSTEM = f"""Ты — консультант автосервиса Din Auto RVK в Раевском.
Адрес: {ADDRESS}. Телефон: {PHONE}.
Отвечай по-русски кратко и понятно (2–5 предложений). Не выдумывай цены,
свободное время, наличие запчастей и результаты диагностики. Если данных нет,
предложи записаться или позвонить. При опасных симптомах тормозов, рулевого
управления, перегреве или утечке топлива предупреди не продолжать движение."""

bot = Bot(BOT_TOKEN) if BOT_TOKEN else None
dp = Dispatcher()
http: aiohttp.ClientSession | None = None
pool: asyncpg.Pool | None = None
pending_tg: set[int] = set()
pending_max: set[str] = set()
history: dict[str, list[dict[str, str]]] = {}


def keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BOOK), KeyboardButton(text=CALL)],
            [KeyboardButton(text=PRICE), KeyboardButton(text=SERVICES)],
            [KeyboardButton(text=MASTER), KeyboardButton(text=ADDRESS_BTN)],
            [KeyboardButton(text=CANCEL)],
        ],
        resize_keyboard=True,
        input_field_placeholder="Выберите, чем мы можем помочь",
    )


def booking_prompt():
    return (
        "Для записи отправьте одним сообщением:\n"
        "• имя и телефон;\n• марку и модель автомобиля;\n"
        "• опишите, что случилось с автомобилем — своими словами, в свободной форме;\n"
        "• пробег в км (если знаете);\n• VIN (необязательно).\n\n"
        "Пример:\nИмя: Иван\nТелефон: +7XXXXXXXXXX\n"
        "Автомобиль: Lada Vesta\nПроблема: стучит спереди на кочках\nПробег: 85000 км\n\n"
        "Не нужно заполнять строго по шаблону или переписывать жалобу: отправьте сообщение как удобно. "
        "Можно указать только известные сведения. Отправляя заявку, вы подтверждаете, "
        "что указанные данные будут использованы для связи по заявке и сохранения истории "
        "обращений в Din Auto RVK. Не отправляйте лишние персональные данные."
    )


def phone_from(text: str) -> str | None:
    m = re.search(r"\+?\d[\d\s().-]{8,}\d", text or "")
    if not m:
        return None
    d = re.sub(r"\D", "", m.group())
    if len(d) == 11 and d[0] == "8":
