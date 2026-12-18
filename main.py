import asyncio
import hashlib
import html
import hmac
import json
from io import BytesIO
import logging
import os
import re
import shutil
import ssl
import secrets
import time
import wave
from datetime import datetime, date
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from zoneinfo import ZoneInfo
from typing import Any
from urllib.parse import urljoin, urlsplit

import aiohttp
import asyncpg
import certifi
from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.filters import Command, CommandStart
from aiogram import F
from aiogram.types import (
    Message, ReplyKeyboardMarkup, KeyboardButton, BufferedInputFile,
    CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton,
)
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
STT_URL = os.getenv("SPEECHKIT_STT_URL", "https://stt.api.cloud.yandex.net/speech/v1/stt:recognize")
TTS_VOICE = os.getenv("YANDEX_TTS_VOICE", "filipp")
SPEECHKIT_FOLDER_ID = os.getenv("SPEECHKIT_FOLDER_ID", "").strip()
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
PRICE_TEXT = """ПРАЙС И УСЛУГИ DIN AUTO RVK

Развал-схождение — 2 000 руб.
Компьютерная диагностика — 1 500 руб.
Чип-тюнинг (переход на Euro 2) — от 3 000 руб.
EGR / DPF off на дизельных автомобилях — от 10 000 руб.

Дополнительные услуги:
Поиск и выявление любых неисправностей.
Работа с одометрами.
Мелкий ремонт ходовой под ключ.
Регулировка клапанов.
Ремонт головки блока цилиндров (ГБЦ).

Другие работы обговариваются индивидуально.
Для уточнения стоимости и записи свяжитесь с мастером."""
PORT = int(os.getenv("PORT", "8080"))

BOOK, CALL, PRICE, SERVICES, MASTER, ADDRESS_BTN, CANCEL = (
    "📅 Записаться", "📞 Позвонить", "💰 Прайс", "🧰 Услуги",
    "👨‍🔧 Связаться с мастером", "📍 Адрес", "Отмена"
)
SERVICES_TEXT = f"""УСЛУГИ DIN AUTO RVK

🔧 Компьютерная диагностика.
🔎 Поиск и выявление любых неисправностей.
⚙️ Чип-тюнинг, включая переход на Euro 2.
🧰 Работа с одометрами.
📐 Развал-схождение.
🚗 EGR / DPF off на дизельных автомобилях.
🔩 Мелкий ремонт ходовой под ключ.
🛠️ Регулировка клапанов.
🔧 Ремонт головки блока цилиндров (ГБЦ).
➕ Другие работы по автомобилю.

Цены смотрите отдельно в кнопке «💰 Прайс».
Чтобы записаться или уточнить услугу, нажмите «📅 Записаться»
или «👨‍🔧 Связаться с мастером».
Телефон: {PHONE}."""


SYSTEM = f"""Ты — консультант автосервиса Din Auto RVK в Раевском.
Адрес: {ADDRESS}. Телефон: {PHONE}.
Основные услуги: компьютерная диагностика, поиск и выявление любых неисправностей,
чип-тюнинг и переход на Euro 2, работа с одометрами, развал-схождение,
мелкий ремонт ходовой под ключ, регулировка клапанов, ремонт головки блока
цилиндров (ГБЦ), EGR / DPF off на дизельных автомобилях и другие работы.
Известные цены: развал-схождение — 2 000 рублей; компьютерная диагностика —
1 500 рублей; чип-тюнинг (переход на Euro 2) — от 3 000 рублей;
EGR / DPF off на дизельных автомобилях — от 10 000 рублей.
Не придумывай стоимость других работ, свободное время, наличие запчастей
и результаты диагностики. Если цена не указана, предложи уточнить её у мастера
или записаться. Отвечай по-русски кратко и понятно (2–5 предложений).
При опасных симптомах тормозов, рулевого управления, перегреве или утечке топлива
предупреди не продолжать движение."""

bot = Bot(BOT_TOKEN) if BOT_TOKEN else None
dp = Dispatcher()
http: aiohttp.ClientSession | None = None
pool: asyncpg.Pool | None = None
pending_tg: set[int] = set()
pending_max: set[str] = set()
draft_tg: dict[int, str] = {}
draft_max: dict[str, str] = {}
draft_phone_tg: dict[int, str] = {}
draft_phone_max: dict[str, str] = {}
booking_step_tg: dict[int, str] = {}
booking_step_max: dict[str, str] = {}
pending_owner_confirmation: dict[int, int] = {}
history: dict[str, list[dict[str, str]]] = {}


PHONE_SHARE = "📱 Поделиться телефоном"


def keyboard(booking: bool = False):
    rows = [
        [KeyboardButton(text=BOOK), KeyboardButton(text=CALL)],
        [KeyboardButton(text=PRICE), KeyboardButton(text=SERVICES)],
        [KeyboardButton(text=MASTER), KeyboardButton(text=ADDRESS_BTN)],
    ]
    if booking:
        # Telegram передаёт номер только после явного нажатия клиентом этой кнопки.
        rows.append([KeyboardButton(text=PHONE_SHARE, request_contact=True)])
    rows.append([KeyboardButton(text=CANCEL)])
    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        input_field_placeholder="Выберите действие или поделитесь телефоном",
    )


def booking_prompt():
    return (
        "Чтобы оформить заявку, нужны четыре обязательных пункта:\n"
        "1. Что случилось с автомобилем — опишите своими словами.\n"
        "2. Имя владельца автомобиля.\n"
        "3. Марка и модель автомобиля.\n"
        "4. Номер телефона вручную писать не нужно — нажмите кнопку «📱 Поделиться телефоном» под сообщением.\n\n"
        "Можно отправить описание, имя и автомобиль одним сообщением или отвечать по очереди. "
        "Номер я получу только после вашего нажатия на кнопку и согласия поделиться контактом.\n\n"
        "Пример одним сообщением:\n"
        "Имя владельца: Иван\n"
        "Автомобиль: Lada Vesta\n"
        "Жалоба: стучит спереди на неровностях\n\n"
        "Жалобу не нужно переписывать по шаблону — опишите неисправность как удобно. "
        "Пробег и VIN можно добавить по желанию.\n\n"
        "Отправляя заявку, вы подтверждаете использование указанных данных для связи по заявке "
        "и ведения истории обращений Din Auto RVK. Не отправляйте лишние персональные данные."
    )


def phone_from(text: str) -> str | None:
    m = re.search(r"\+?\d[\d\s().-]{8,}\d", text or "")
    if not m:
        return None
    d = re.sub(r"\D", "", m.group())
    if len(d) == 11 and d[0] == "8":
        d = "7" + d[1:]
    elif len(d) == 10:
        d = "7" + d
    return "+" + d if len(d) == 11 and d[0] == "7" else None


def mileage_from(text: str) -> int | None:
    m = re.search(r"(?:пробег|одометр)\s*[:\-]?\s*(\d{1,3}(?:[ \u00a0]?\d{3})+|\d{4,6})\s*(?:км)?", text, re.I)
    if not m:
        return None
    n = int(re.sub(r"\D", "", m.group(1)))
    return n if n <= 2_000_000 else None


def owner_name_from(text: str) -> str | None:
    """Извлекает имя владельца из явно обозначенного поля или фразы «меня зовут»."""
    raw = (text or "").strip()
    patterns = [
        r"(?im)^\s*(?:имя(?:\s+владельца)?|фио|владелец(?:\s+автомобиля)?|контактное\s+лицо)\s*[:\-]\s*([^\n,;]{2,60})",
        r"(?i)(?:меня[ \t]+зовут|зовут|это)[ \t]+([А-ЯЁA-Z][А-ЯЁа-яёA-Za-z-]*(?:[ \t]+[А-ЯЁA-Z][А-ЯЁа-яёA-Za-z-]*){0,2})",
        r"(?i)\bя[ \t]+([А-ЯЁA-Z][А-ЯЁа-яёA-Za-z-]{1,30})(?=[,.;!?]|[ \t]+(?:владелец|телефон|машина|автомобиль)\b)",
    ]
    for pattern in patterns:
        match = re.search(pattern, raw)
        if match:
            value = match.group(1).strip(" .;,:")
            if 2 <= len(value) <= 60:
                return value
    return None


def vehicle_from(text: str) -> str | None:
    """Извлекает марку и модель из подписанного поля или обычной речи."""
    raw = (text or "").strip()
    for line in raw.splitlines():
        line = line.strip(" •-\t")
        match = re.match(
            r"^(?:авто(?:мобиль)?|машина|марка(?:\s+и\s+модель)?|модель)\s*[:\-]\s*(.+)$",
            line,
            re.IGNORECASE,
        )
        if match:
            value = match.group(1).strip(" .;,")
            if 2 <= len(value) <= 160:
                return value

    brands = (
        r"Lada|Лада|ВАЗ|УАЗ|ГАЗ|Toyota|Тойота|Kia|Киа|Hyundai|Хендай|Хёндай|"
        r"Nissan|Ниссан|Renault|Рено|Volkswagen|Фольксваген|VW|Skoda|Шкода|"
        r"Chevrolet|Шевроле|Ford|Форд|Opel|Опель|Mitsubishi|Митсубиси|Мицубиси|"
        r"Mazda|Мазда|Honda|Хонда|BMW|БМВ|Mercedes|Мерседес|Audi|Ауди|"
        r"Geely|Джили|Chery|Черри|Haval|Хавал|Great Wall|Грейт Волл|"
        r"Daewoo|Дэу|Datsun|Датсун|Peugeot|Пежо|Citroen|Ситроен"
    )
    match = re.search(
        rf"(?i)\b({brands})\s+([A-Za-zА-ЯЁа-яё0-9][A-Za-zА-ЯЁа-яё0-9._-]{{0,25}})",
        raw,
    )
    if match:
        value = f"{match.group(1)} {match.group(2)}".strip(" .;,")
        if 3 <= len(value) <= 80:
            return value

    model_aliases = (
        (r"\b(?:приор[аыеу])\b", "ВАЗ Priora"),
        (r"\b(?:вест[аыеу])\b", "Lada Vesta"),
        (r"\b(?:грант[аыеу])\b", "Lada Granta"),
        (r"\b(?:калин[аыеу])\b", "Lada Kalina"),
        (r"\b(?:нива)\b", "Lada Niva"),
        (r"\b(?:солярис[аеу]?)\b", "Hyundai Solaris"),
        (r"\b(?:рио)\b", "Kia Rio"),
        (r"\b(?:камри)\b", "Toyota Camry"),
        (r"\b(?:логан[аеу]?)\b", "Renault Logan"),
        (r"\b(?:дастер[аеу]?)\b", "Renault Duster"),
        (r"\b(?:поло)\b", "Volkswagen Polo"),
    )
    for pattern, canonical in model_aliases:
        if re.search(pattern, raw, re.IGNORECASE):
            return canonical
    return None



def complaint_from(text: str) -> str | None:
    """Извлекает жалобу; остальные поля заявки не принимает за неисправность."""
    raw = (text or "").strip()
    pattern = r"(?im)^\s*(?:жалоба(?:\s+клиента)?|проблема|неисправность|что\s+случилось|что\s+беспокоит|суть\s+обращения)\s*[:\-]\s*([^\n]+)"
    match = re.search(pattern, raw, re.I)
    if match:
        value = re.sub(r"\+?\d[\d\s().-]{8,}\d", " ", match.group(1)).strip(" .;,")
        return value[:1000] if len(value) >= 3 else None

    kept = []
    field_line = re.compile(
        r"^(?:имя(?:\s+владельца)?|фио|владелец(?:\s+автомобиля)?|контактное\s+лицо|"
        r"меня\s+зовут|зовут|телефон|номер|авто(?:мобиль)?|машина|марка(?:\s+и\s+модель)?|"
        r"модель|пробег|одометр|vin|услуга|конкретная\s+услуга|вид\s+работы|желаемое\s+время\s+записи|удобное\s+время|дата\s+записи|время\s+записи)\s*[:\-]",
        re.IGNORECASE,
    )
    for line in raw.splitlines():
        line = line.strip()
        if not line or field_line.match(line):
            continue
        line = re.sub(r"\+?\d[\d\s().-]{8,}\d", " ", line).strip(" .;,")
        if line:
            kept.append(line)
    value = " ".join(kept).strip(" .;,")
    if re.search(r"(?i)\b(?:сколько\s+стоит|какая\s+цена|прайс|стоимость)\b", value):
        return None

    # Очищаем свободную речь от уже выделяемых контактов и пожелания по времени.
    cleaned = re.sub(r"\+?\d[\d\s().-]{8,}\d", " ", value)
    cleaned = re.sub(r"(?i)\b(?:телефон|мой\s+номер|номер\s+телефона)\b[:\s]*", " ", cleaned)
    cleaned = re.sub(
        r"(?i)\b(?:меня\s+зовут|зовут)\s+[А-ЯЁA-Z][А-ЯЁа-яёA-Za-z-]*(?:\s+[А-ЯЁA-Z][А-ЯЁа-яёA-Za-z-]*){0,2}",
        " ", cleaned,
    )
    cleaned = re.sub(r"(?i)\bя\s+[А-ЯЁA-Z][А-ЯЁа-яёA-Za-z-]{1,30}(?=[,.;])", " ", cleaned)
    cleaned = re.sub(r"(?i)\b(?:здравствуйте|добрый\s+день|добрый\s+вечер|пожалуйста)\b", " ", cleaned)
    cleaned = re.sub(r"(?i)\b(?:у\s+меня|на\s+моей|на\s+моем|мой\s+автомобиль|моя\s+машина)\b", " ", cleaned)
    cleaned = re.sub(
        r"(?i)\b(?:смогу|могу|хочу|нужно|надо|можно)\s+(?:приехать|подъехать|заехать)\s+(?:в|на)\s+"
        r"(?:сегодня|завтра|послезавтра|понедельник|вторник|среду|четверг|пятницу|субботу|воскресенье)"
        r"(?:\s+(?:утром|днем|днём|вечером|после\s+обеда|в\s+\d{1,2}[:.]\d{2}))?", " ", cleaned,
    )
    appointment = requested_appointment_from(raw) if "requested_appointment_from" in globals() else None
    if appointment:
        cleaned = re.sub(re.escape(appointment), " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"(?i)\b(?:хочу|нужно|надо|сделать|провести|запишите|записать|мне)\b", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .;,:-")

    symptom_words = r"(?i)(?:стуч|стук|гремит|грохот|вибрац|шумит|шум|не\s+завод|не\s+запуска|глохнет|ошибк|горит\s+чек|не\s+работает|теч[еет]|перегрев|дымит|тянет|дергает|дёргает|троит|свистит|скрипит|неисправност|потеря\s+мощности)"
    service_match = re.search(
        r"(?i)(?:поиск\w*\s+(?:и\s+)?(?:выявлен\w*\s+)?(?:люб\w*\s+)?неисправност\w*|"
        r"выяв(?:ить|лен\w*)\s+(?:люб\w*\s+)?неисправност\w*|найти\s+(?:(?:и\s+)?выявить\s+)?(?:люб\w*\s+)?(?:причин\w*\s+)?(?:неисправност\w*|поломк\w*)|"
        r"определить\s+(?:причин\w*\s+)?(?:неисправност\w*|поломк\w*)|"
        r"(?:найд\w*|выяв\w*|определ\w*)\s+причин\w*\s+(?:стук\w*|шум\w*|вибрац\w*|ошибк\w*|перегрев\w*|поломк\w*)|"
        r"компьютерн\w*\s+диагностик\w*|развал[- ]схожд\w*|чип.?тюнинг(?:\s+(?:на\s+)?euro\s*2)?|"
        r"egr\s*/?\s*dpf\s*off|работ\w*\s+с\s+одометр\w*|услуг\w*\s+(?:по|с)\s+одометр\w*|"
        r"ремонт\w*\s+(?:ходов\w*|гбц|головк\w*\s+блок\w*)|регулировк\w*\s+клапан\w*)",
        cleaned,
    )
    if service_match:
        # Если клиент просит найти причину конкретного симптома, сохраним и сам симптом.
        cause = re.search(r"(?i)причин\w*\s+(.+)$", cleaned)
        if cause and re.search(symptom_words, cause.group(1)):
            return cause.group(1).strip(" .;,")[:1000]
        return None
    if re.search(symptom_words, cleaned):
        return cleaned[:1000] if len(cleaned) >= 3 else None
    if re.search(r"(?i)\b(?:записаться|запишите|хочу\s+запис|нужна\s+запись)\b", value):
        return None
    return None


def service_name_from(text: str) -> str | None:
    """Извлекает конкретную услугу как из отдельного поля, так и из обычной речи."""
    raw = text or ""
    match = re.search(
        r"(?im)^\s*(?:услуга|конкретная\s+услуга|вид\s+работы|требуемая\s+работа)\s*[:\-]\s*([^\n]{2,300})",
        raw,
    )
    if match:
        return match.group(1).strip(" .;,")
    service_patterns = (
        r"поиск\w*\s+(?:и\s+)?(?:выявлен\w*\s+)?(?:люб\w*\s+)?неисправност\w*",
        r"выяв(?:ить|лен\w*)\s+(?:люб\w*\s+)?неисправност\w*",
        r"найти\s+(?:(?:и\s+)?выявить\s+)?(?:люб\w*\s+)?(?:причин\w*\s+)?(?:неисправност\w*|поломк\w*)",
        r"определить\s+(?:причин\w*\s+)?(?:неисправност\w*|поломк\w*)",
        r"(?:найд\w*|выяв\w*|определ\w*)\s+причин\w*\s+(?:стук\w*|шум\w*|вибрац\w*|ошибк\w*|перегрев\w*|поломк\w*)",
        r"компьютерн\w*\s+диагностик\w*",
        r"развал[- ]схожд\w*",
        r"чип.?тюнинг(?:\s+(?:на\s+)?euro\s*2)?",
        r"egr\s*/?\s*dpf\s*off",
        r"работ\w*\s+с\s+одометр\w*",
        r"услуг\w*\s+(?:по|с)\s+одометр\w*",
        r"ремонт\w*\s+(?:ходов\w*|гбц|головк\w*\s+блок\w*)",
        r"регулировк\w*\s+клапан\w*",
    )
    for pattern in service_patterns:
        match = re.search(pattern, raw, re.IGNORECASE)
        if match:
            return match.group(0).strip(" .;,")[:250]
    return None


def requested_appointment_from(text: str) -> str | None:
    """Извлекает пожелание клиента по дате/времени, не считая его подтверждённой записью."""
    patterns = (
        r"(?im)^\s*(?:желаем(?:ая|ое)\s+дата\s+и\s+время|желаемое\s+время\s+записи|"
        r"удобное\s+время|время\s+записи|дата\s+записи|когда\s+приехать)\s*[:\-]\s*([^\n]{2,100})",
        r"(?i)\b(?:сегодня|завтра|послезавтра)(?:\s+(?:утром|днем|днём|вечером|после\s+обеда|в\s+\d{1,2}[:.]\d{2}))?",
        r"(?i)\b(?:в\s+)?(?:понедельник|вторник|среду|четверг|пятницу|субботу|воскресенье)(?:\s+(?:утром|днем|днём|вечером|после\s+обеда|в\s+\d{1,2}[:.]\d{2}))?",
        r"(?i)\b\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?(?:\s+(?:в\s+)?\d{1,2}[:.]\d{2})?",
        r"(?i)\b(?:в\s+)?\d{1,2}[:.]\d{2}\b",
        r"(?i)\b(?:запишите|записать|приехать|подъехать|заехать)\s+(?:меня\s+)?(?:на|в)\s+([^\n,.;]{2,70})",
    )
    for pattern in patterns:
        match = re.search(pattern, text or "")
        if match:
            value = (match.group(1) if match.lastindex else match.group(0)).strip(" .;,")
            if value and not re.search(r"(?i)\b(?:диагностик|ремонт|развал|чип-тюнинг)\b", value):
                return value[:100]
    return None


def work_description_from(text: str) -> str | None:
    """Единое описание обращения: конкретная услуга либо жалоба на неисправность."""
    return service_name_from(text) or complaint_from(text)


def request_type_from(text: str) -> str | None:
    if service_name_from(text):
        return "service"
    if complaint_from(text):
        return "complaint"
    return None


def looks_like_service_request(text: str) -> bool:
    """Распознаёт текстовую заявку, даже если клиент не использовал слово «запись»."""
    value = (text or "").lower().replace("ё", "е")
    if re.search(r"(?i)\b(?:сколько\s+стоит|какая\s+цена|прайс|стоимость)\b", value):
        return False
    if re.search(r"(?i)\b(?:не\s+надо|не\s+хочу|не\s+записывай|отмена|отменить)\b", value):
        return False
    has_work = bool(re.search(
        r"(?i)(?:диагностик|поиск\w*\s+(?:и\s+)?выявлен|выяв(?:ить|лен\w*)\s+неисправност|"
        r"найти\s+(?:(?:и\s+)?выявить\s+)?(?:причин\w*\s+)?(?:неисправност\w*|поломк\w*)|"
        r"определить\s+(?:причин\w*\s+)?(?:неисправност\w*|поломк\w*)|развал|схожд|чип.?тюнинг|egr|dpf|одометр|"
        r"ходов(?:ая|ку)|подвеск|тормоз|рулев|двигател|клапан|гбц|головк[аи]\s+блок|ремонт|"
        r"стучит|стук|гремит|вибрац|не\s+завод|глохнет|ошибк[аи]|не\s+работает|"
        r"теч[еет]|неисправност|перегрев|дымит|свистит|скрипит)", value
    ))
    has_action_or_context = bool(re.search(
        r"(?i)(?:запис|найти|выявить|определить|поиск|проверить|причин\w*|завтра|послезавтра|сегодня|утром|вечером|в\s+\d{1,2}[:.]\d{2}|"
        r"нужно|надо|хочу|сдела\w*|провед\w*|нужен|нужна|требуется|приехать|подъехать|заехать|"
        r"меня\s+зовут|имя\s+владельца|телефон|мой\s+автомобиль|у\s+меня|на\s+моем|на\s+моей)", value
    ))
    return has_work and has_action_or_context


def _append_field(details: str, label: str, value: str | None) -> str:
    if not value:
        return details
    if re.search(rf"(?im)^\s*{re.escape(label)}\s*[:\-]", details):
        return details
    return f"{details.rstrip()}\n{label}: {value}".strip()


async def extract_booking_fields(text: str) -> dict[str, str | None]:
    """Извлекает поля заявки из свободной речи с помощью YandexGPT; отсутствующее оставляет пустым."""
    empty: dict[str, str | None] = {
        "owner_name": None, "vehicle": None, "phone": None,
        "requested_appointment": None, "request_type": None,
        "service": None, "complaint": None,
    }
    if not text or not YANDEX_API_KEY or not YANDEX_FOLDER_ID or http is None:
        return empty

    now_local = datetime.now(ZoneInfo("Asia/Tashkent")).strftime("%d.%m.%Y %H:%M")
    prompt = f"""Ты извлекаешь сведения из сообщения клиента автосервиса. Это может быть текст или неточная расшифровка голосового сообщения.
Верни ТОЛЬКО один JSON-объект без Markdown и пояснений со строковыми полями:
owner_name, vehicle, phone, requested_appointment, request_type, service, complaint.
Если сведения нет или оно неясно — ставь null. НИЧЕГО НЕ ВЫДУМЫВАЙ и не делай вывод о марке, имени или времени только по догадке.
owner_name — имя владельца, только если оно названо клиентом.
vehicle — марка и модель, только если они прямо названы (можно нормализовать очевидную форму вроде «на Приоре» в «ВАЗ Priora», если это однозначно).
phone — номер телефона, только если произнесён/написан полностью; номер словами не угадывай.
requested_appointment — пожелание клиента по дате/времени визита. Относительные даты («завтра», «в пятницу») разрешается уточнить относительно текущей даты/времени {now_local} по часовому поясу Asia/Tashkent. Сохраняй часть дня, если точного времени нет. Не назначай время самостоятельно.
request_type — только "service", "complaint" или null. Если клиент просит конкретную работу из сервиса (например, компьютерная диагностика, поиск и выявление любых неисправностей, просьба найти/выявить причину стука, шума, вибрации или другой неисправности, развал-схождение, чип-тюнинг, ремонт ходовой, регулировка клапанов, ремонт ГБЦ, EGR/DPF off, работа с одометрами), ставь service и впиши название в service. Если описывает симптом/неисправность (стучит, глохнет, не заводится и т.п.), ставь complaint и кратко передай жалобу в complaint. Если есть и услуга, и симптом, заполни оба поля, а request_type поставь service только когда клиент прямо просит конкретную услугу; иначе complaint.
Не считай вопрос о цене готовой записью, но извлекай поля, если они есть.
Сообщение клиента:
<message>{text[:4000]}</message>"""
    configured_model = YANDEX_MODEL.strip().rstrip("/")
    model_uri = configured_model.removesuffix("/latest") if configured_model.startswith("gpt://") else f"gpt://{YANDEX_FOLDER_ID}/{configured_model.removesuffix('/latest')}"
    payload = {
        "model": model_uri,
        "messages": [
            {"role": "system", "content": "Извлекай только явно присутствующие данные. Возвращай валидный JSON."},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": 350,
        "temperature": 0,
        "stream": False,
    }
    try:
        async with http.post(
            YANDEX_URL,
            headers={
                "Authorization": f"Api-Key {YANDEX_API_KEY}",
                "OpenAI-Project": YANDEX_FOLDER_ID,
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=20,
        ) as response:
            data = await response.json(content_type=None)
            if response.status >= 400:
                log.warning("Ошибка извлечения полей заявки YandexGPT HTTP %s: %s", response.status, str(data)[:400])
                return empty
        content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
        if isinstance(content, list):
            content = "".join(str(part.get("text", "")) if isinstance(part, dict) else str(part) for part in content)
        match = re.search(r"\{.*\}", str(content), re.S)
        parsed = json.loads(match.group(0)) if match else {}
        result = {key: (str(parsed.get(key)).strip() if parsed.get(key) is not None else None) for key in empty}
        for key, max_len in (("owner_name", 60), ("vehicle", 100), ("phone", 40), ("requested_appointment", 100), ("service", 250), ("complaint", 600)):
            if result[key]:
                result[key] = result[key][:max_len].strip(" .;,\n") or None
        if result["request_type"] not in {"service", "complaint"}:
            result["request_type"] = "service" if result["service"] else ("complaint" if result["complaint"] else None)
        if result["phone"] and not phone_from(result["phone"]):
            result["phone"] = None
        if result["owner_name"] and (len(result["owner_name"]) < 2 or re.search(r"\d", result["owner_name"])):
            result["owner_name"] = None
        log.info("YandexGPT извлёк поля заявки: name=%s vehicle=%s phone=%s time=%s type=%s",
                 bool(result["owner_name"]), bool(result["vehicle"]), bool(result["phone"]),
                 bool(result["requested_appointment"]), result["request_type"])
        return result
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, TypeError, KeyError):
        log.exception("Не удалось извлечь поля заявки через YandexGPT")
        return empty


async def enrich_booking_details(details: str) -> str:
    """Сохраняет оригинальное сообщение и добавляет отдельные распознанные поля."""
    extracted = await extract_booking_fields(details)
    enriched = details.strip()

    if extracted.get("owner_name") and not owner_name_from(enriched):
        enriched = _append_field(enriched, "Имя владельца", extracted["owner_name"])
    if extracted.get("vehicle") and not vehicle_from(enriched):
        enriched = _append_field(enriched, "Автомобиль", extracted["vehicle"])
    if extracted.get("phone") and not phone_from(enriched):
        enriched = _append_field(enriched, "Телефон", phone_from(extracted["phone"]) or extracted["phone"])
    if extracted.get("requested_appointment") and not re.search(
        r"(?im)^\s*(?:желаемое\s+время\s+записи|удобное\s+время|дата\s+записи|время\s+записи)\s*[:\-]", enriched
    ):
        # Сохраняем нормализованное значение YandexGPT отдельным полем;
        # исходная формулировка клиента остаётся в тексте выше.
        enriched = _append_field(enriched, "Желаемое время записи", extracted["requested_appointment"])
    if extracted.get("service") and not service_name_from(enriched):
        enriched = _append_field(enriched, "Услуга", extracted["service"])
    elif extracted.get("complaint") and not re.search(r"(?im)^\s*жалоба\s*[:\-]", enriched):
        enriched = _append_field(enriched, "Жалоба", extracted["complaint"])
    return enriched[:8000]


def label_booking_reply(text: str, step: str) -> str:
    """Если бот ждёт одно поле, помечает короткий ответ нужным названием поля."""
    value = (text or "").strip()
    if not value:
        return value
    if step == "name" and not owner_name_from(value):
        return f"Имя владельца: {value}"
    if step == "vehicle" and not vehicle_from(value):
        return f"Автомобиль: {value}"
    if step == "complaint" and not complaint_from(value):
        if not (phone_from(value) or owner_name_from(value) or vehicle_from(value)):
            return f"Жалоба: {value}"
    if step == "phone" and phone_from(value) and not re.search(r"(?i)телефон\s*[:\-]", value):
        return f"Телефон: {phone_from(value)}"
    return value


def is_booking_intent(text: str) -> bool:
    """Detect natural-language booking requests, including SpeechKit transcripts."""
    value = re.sub(r"\s+", " ", (text or "").lower().replace("ё", "е")).strip(" .,!?:;\n\t")
    if not value:
        return False
    if re.search(r"\b(?:не хочу|не надо|не записывай|отменить запись|отмена)\b", value):
        return False
    patterns = (
        r"\bзапис(?:аться|ать|ываюсь|ывайте)\b",
        r"\bзапиш(?:и|ите|усь|емся)\b",
        r"\bзапись\s+(?:на|к|ко)\b",
        r"\b(?:оформить|сделать)\s+(?:мне\s+)?запись\b",
        r"\bнужна\s+(?:мне\s+)?запись\b",
        r"\bможно\s+(?:мне\s+)?записаться\b",
        r"\bхочу\s+(?:на|к|ко)\s+(?:диагностик|ремонт|развал|мастер|прием|чип)\w*\b",
    )
    return any(re.search(pattern, value) for pattern in patterns)


def missing_booking_field(details: str) -> str | None:
    """Возвращает первое обязательное поле, которого не хватает в заявке."""
    if not complaint_from(details):
        return "complaint"
    if not owner_name_from(details):
        return "name"
    if not vehicle_from(details):
        return "vehicle"
    if not phone_from(details):
        return "phone"
    return None


def missing_booking_fields(details: str) -> list[str]:
    labels = {
        "complaint": "описание работы/неисправности",
        "name": "имя владельца",
        "vehicle": "марку и модель автомобиля",
        "phone": "номер телефона (нажмите кнопку «Поделиться телефоном» ниже)",
    }
    missing = []
    if not complaint_from(details): missing.append(labels["complaint"])
    if not owner_name_from(details): missing.append(labels["name"])
    if not vehicle_from(details): missing.append(labels["vehicle"])
    if not phone_from(details): missing.append(labels["phone"])
    return missing


def booking_question(field: str) -> str:
    prompts = {
        "complaint": "Опишите, пожалуйста, что случилось с автомобилем. Можно своими словами, переписывать по шаблону не нужно.",
        "name": "Как зовут владельца автомобиля? Напишите имя и, при желании, фамилию.",
        "vehicle": "Укажите марку и модель автомобиля, например: Lada Vesta или Toyota Camry.",
        "phone": "Нажмите кнопку «📱 Поделиться телефоном» ниже. Вводить номер вручную не нужно.",
    }
    return prompts[field]



def append_phone_to_draft(draft: str, phone: str) -> str:
    """Добавляет телефон к сохранённому сообщению, не требуя повторять жалобу."""
    return f"{draft.rstrip()}\nТелефон: {phone}".strip()


def vin_from(text: str) -> str | None:
    m = re.search(r"\b[A-HJ-NPR-Z0-9]{17}\b", text.upper())
    return m.group() if m else None


async def init_db():
    global pool
    if not DATABASE_URL:
        log.warning("DATABASE_URL отсутствует: CRM не включена.")
        return
    pool = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=5, command_timeout=30)
    async with pool.acquire() as c:
        await c.execute("""
        CREATE TABLE IF NOT EXISTS customers(
          id BIGSERIAL PRIMARY KEY, name TEXT, phone TEXT, phone_normalized TEXT UNIQUE,
          created_at TIMESTAMPTZ DEFAULT NOW(), updated_at TIMESTAMPTZ DEFAULT NOW());
        CREATE TABLE IF NOT EXISTS customer_channels(
          id BIGSERIAL PRIMARY KEY, customer_id BIGINT REFERENCES customers(id) ON DELETE CASCADE,
          platform TEXT NOT NULL, platform_user_id TEXT NOT NULL, username TEXT,
          UNIQUE(platform, platform_user_id));
        CREATE TABLE IF NOT EXISTS vehicles(
          id BIGSERIAL PRIMARY KEY, customer_id BIGINT REFERENCES customers(id) ON DELETE CASCADE,
          make_model TEXT, vin TEXT, mileage_km INTEGER,
          created_at TIMESTAMPTZ DEFAULT NOW(), updated_at TIMESTAMPTZ DEFAULT NOW());
        CREATE TABLE IF NOT EXISTS leads(
          id BIGSERIAL PRIMARY KEY, customer_id BIGINT REFERENCES customers(id) ON DELETE CASCADE,
          platform TEXT NOT NULL, details TEXT NOT NULL, status TEXT DEFAULT 'new',
          created_at TIMESTAMPTZ DEFAULT NOW());
        ALTER TABLE leads ADD COLUMN IF NOT EXISTS complaint TEXT;
        ALTER TABLE leads ADD COLUMN IF NOT EXISTS vehicle_id BIGINT REFERENCES vehicles(id) ON DELETE SET NULL;
        ALTER TABLE leads ADD COLUMN IF NOT EXISTS appointment_date TEXT;
        ALTER TABLE leads ADD COLUMN IF NOT EXISTS requested_appointment TEXT;
        ALTER TABLE leads ADD COLUMN IF NOT EXISTS request_type TEXT;
        ALTER TABLE leads ADD COLUMN IF NOT EXISTS service_name TEXT;
        ALTER TABLE leads ADD COLUMN IF NOT EXISTS confirmed_at TIMESTAMPTZ;
        ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS status TEXT DEFAULT 'не указан';
        ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS next_service_date DATE;
        ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS plate_number TEXT;
        CREATE TABLE IF NOT EXISTS work_orders(
          id BIGSERIAL PRIMARY KEY,
          customer_id BIGINT REFERENCES customers(id) ON DELETE CASCADE,
          vehicle_id BIGINT REFERENCES vehicles(id) ON DELETE SET NULL,
          work_description TEXT NOT NULL,
          amount NUMERIC(12,2),
          status TEXT NOT NULL DEFAULT 'выполнено',
          next_service_date DATE,
          created_at TIMESTAMPTZ DEFAULT NOW());
        CREATE INDEX IF NOT EXISTS leads_created_idx ON leads(created_at DESC);
        CREATE INDEX IF NOT EXISTS leads_vehicle_idx ON leads(vehicle_id);
        CREATE INDEX IF NOT EXISTS work_orders_customer_idx ON work_orders(customer_id, created_at DESC);
        """)
    log.info("CRM PostgreSQL подключена, таблицы проверены.")


async def save_lead(platform: str, user_id: str, username: str | None, details: str) -> int | None:
    """Создаёт или обновляет заявку, включая черновик с неполными данными."""
    if pool is None:
        log.error("Заявка не сохранена: PostgreSQL pool is None (DATABASE_URL/подключение).")
        return None

    phone = phone_from(details)
    name = owner_name_from(details)
    vehicle, mileage, vin = vehicle_from(details), mileage_from(details), vin_from(details)
    service_name = service_name_from(details)
    complaint = work_description_from(details)
    request_type = request_type_from(details)
    requested_appointment = requested_appointment_from(details)
    complete = bool(phone and name and vehicle and complaint)
    lead_status = "new" if complete else "incomplete"

    try:
        async with pool.acquire() as c:
            async with c.transaction():
                # Сначала ищем карточку по постоянному ID аккаунта Telegram/MAX.
                channel_customer_id = await c.fetchval(
                    """SELECT customer_id FROM customer_channels
                       WHERE platform=$1 AND platform_user_id=$2 FOR UPDATE""",
                    platform, str(user_id)
                )
                phone_customer_id = None
                if phone:
                    phone_customer_id = await c.fetchval(
                        "SELECT id FROM customers WHERE phone_normalized=$1 FOR UPDATE", phone
                    )

                if channel_customer_id:
                    cid = channel_customer_id
                    if phone_customer_id and phone_customer_id != channel_customer_id:
                        log.warning(
                            "Номер %s уже связан с customer_id=%s, а канал — с customer_id=%s; "
                            "не объединяю карточки автоматически.",
                            phone, phone_customer_id, channel_customer_id
                        )
                        await c.execute(
                            "UPDATE customers SET name=COALESCE($1,name), updated_at=NOW() WHERE id=$2",
                            name, cid
                        )
                    else:
                        await c.execute(
                            """UPDATE customers SET
                                 name=COALESCE($1,name),
                                 phone=COALESCE($2,phone),
                                 phone_normalized=COALESCE($2,phone_normalized),
                                 updated_at=NOW()
                               WHERE id=$3""",
                            name, phone, cid
                        )
                elif phone_customer_id:
                    cid = phone_customer_id
                    await c.execute(
                        "UPDATE customers SET name=COALESCE($1,name), updated_at=NOW() WHERE id=$2",
                        name, cid
                    )
                else:
                    cid = await c.fetchval(
                        """INSERT INTO customers(name,phone,phone_normalized)
                           VALUES($1,$2,$2) RETURNING id""",
                        name, phone
                    )

                await c.execute(
                    """INSERT INTO customer_channels(customer_id,platform,platform_user_id,username)
                       VALUES($1,$2,$3,$4)
                       ON CONFLICT(platform,platform_user_id) DO UPDATE SET
                         customer_id=EXCLUDED.customer_id,
                         username=COALESCE(EXCLUDED.username,customer_channels.username)""",
                    cid, platform, str(user_id), username
                )

                if vehicle or mileage is not None or vin:
                    existing_vehicle_id = None
                    if vin:
                        existing_vehicle_id = await c.fetchval(
                            "SELECT id FROM vehicles WHERE customer_id=$1 AND vin=$2 ORDER BY id DESC LIMIT 1",
                            cid, vin
                        )
                    if not existing_vehicle_id and vehicle:
                        existing_vehicle_id = await c.fetchval(
                            """SELECT id FROM vehicles
                               WHERE customer_id=$1 AND LOWER(TRIM(make_model))=LOWER(TRIM($2))
                               ORDER BY id DESC LIMIT 1""",
                            cid, vehicle
                        )
                    if existing_vehicle_id:
                        await c.execute(
                            """UPDATE vehicles SET
                               make_model=COALESCE($1,make_model),
                               vin=COALESCE($2,vin),
                               mileage_km=COALESCE($3,mileage_km),
                               updated_at=NOW()
                               WHERE id=$4""",
                            vehicle, vin, mileage, existing_vehicle_id
                        )
                    else:
                        await c.execute(
                            """INSERT INTO vehicles(customer_id,make_model,vin,mileage_km)
                               VALUES($1,$2,$3,$4)""",
                            cid, vehicle, vin, mileage
                        )

                # Пока клиент передаёт недостающие данные, обновляем его же черновик.
                draft_id = await c.fetchval(
                    """SELECT id FROM leads
                       WHERE customer_id=$1 AND platform=$2 AND status='incomplete'
                       ORDER BY created_at DESC LIMIT 1 FOR UPDATE""",
                    cid, platform
                )
                if draft_id:
                    await c.execute(
                        """UPDATE leads SET details=$1, complaint=$2, status=$3,
                               requested_appointment=$4, request_type=$5, service_name=$6
                           WHERE id=$7""",
                        details[:8000], complaint, lead_status, requested_appointment, request_type, service_name, draft_id
                    )
                    lead_id = draft_id
                else:
                    lead_id = await c.fetchval(
                        """INSERT INTO leads(customer_id,platform,details,complaint,status,requested_appointment,request_type,service_name)
                           VALUES($1,$2,$3,$4,$5,$6,$7,$8) RETURNING id""",
                        cid, platform, details[:8000], complaint, lead_status, requested_appointment, request_type, service_name
                    )
        log.info(
            "Заявка %s: lead_id=%s platform=%s user_id=%s missing=%s",
            "завершена" if complete else "сохранена как черновик",
            lead_id, platform, user_id,
            [label for ok, label in ((complaint, "описание"), (name, "имя"), (vehicle, "автомобиль"), (phone, "телефон")) if not ok],
        )
        return int(lead_id) if lead_id is not None else None
    except Exception:
        log.exception("Ошибка сохранения заявки/черновика в PostgreSQL")
        return None


async def load_incomplete_lead(platform: str, user_id: str) -> str | None:
    """Восстанавливает незавершённую заявку после перезапуска приложения."""
    if pool is None:
        return None
    try:
        async with pool.acquire() as c:
            return await c.fetchval(
                """SELECT l.details
                   FROM leads l
                   JOIN customer_channels ch ON ch.customer_id=l.customer_id
                        AND ch.platform=l.platform
                   WHERE l.platform=$1 AND ch.platform_user_id=$2 AND l.status='incomplete'
                   ORDER BY l.created_at DESC LIMIT 1""",
                platform, str(user_id)
            )
    except Exception:
        log.exception("Не удалось восстановить черновик заявки: platform=%s user_id=%s", platform, user_id)
        return None


async def cancel_incomplete_lead(platform: str, user_id: str) -> None:
    """Помечает незавершённый черновик отменённым, чтобы он не восстановился позднее."""
    if pool is None:
        return
    try:
        async with pool.acquire() as c:
            await c.execute(
                """UPDATE leads SET status='cancelled'
                   WHERE id = (
                     SELECT l.id FROM leads l
                     JOIN customer_channels ch ON ch.customer_id=l.customer_id
                          AND ch.platform=l.platform
                     WHERE l.platform=$1 AND ch.platform_user_id=$2
                       AND l.status='incomplete'
                     ORDER BY l.created_at DESC LIMIT 1
                   )""",
                platform, str(user_id)
            )
    except Exception:
        log.exception("Не удалось отменить черновик: platform=%s user_id=%s", platform, user_id)


async def owner_only(message: Message) -> bool:
    if not OWNER_ID:
        await message.answer("Команды CRM закрыты. Добавьте OWNER_TELEGRAM_ID в Railway.")
        return False
    if str(message.from_user.id if message.from_user else "") != OWNER_ID:
        await message.answer("Нет доступа.")
        return False
    return True


@dp.message(Command("myid"))
async def myid(message: Message):
    await message.answer(f"Ваш Telegram ID: {message.from_user.id if message.from_user else 'не определён'}. Укажите его в Railway как OWNER_TELEGRAM_ID.")


@dp.message(Command("stats"))
async def stats(message: Message):
    if not await owner_only(message):
        return
    if pool is None:
        await message.answer("PostgreSQL не подключена. Проверьте DATABASE_URL.")
        return
    async with pool.acquire() as c:
        a = await c.fetchval("SELECT COUNT(*) FROM customers")
        b = await c.fetchval("SELECT COUNT(*) FROM vehicles")
        d = await c.fetchval("SELECT COUNT(*) FROM leads")
        e = await c.fetchval("SELECT COUNT(*) FROM leads WHERE created_at > NOW()-INTERVAL '30 days'")
    await message.answer(f"CRM Din Auto RVK\nКлиентов: {a}\nАвтомобилей: {b}\nЗаявок: {d}\nЗа 30 дней: {e}")


@dp.message(Command("leads"))
async def leads(message: Message):
    if not await owner_only(message):
        return
    if pool is None:
        await message.answer("PostgreSQL не подключена.")
        return
    async with pool.acquire() as c:
        rows = await c.fetch("""SELECT l.id,l.platform,l.details,l.status,l.appointment_date,l.requested_appointment,l.request_type,l.service_name,l.complaint,l.created_at,c.name,c.phone
          FROM leads l JOIN customers c ON c.id=l.customer_id ORDER BY l.created_at DESC LIMIT 10""")
    if not rows:
        await message.answer("Заявок пока нет.")
        return
    out = ["Последние заявки:"]
    for r in rows:
        if r["status"] == "incomplete":
            status_label = "🟡 Черновик — ожидаются недостающие данные"
        elif r["status"] == "cancelled":
            status_label = "⛔ Отменена клиентом"
        elif r["status"] == "confirmed" and r["appointment_date"]:
            status_label = f"✅ Подтверждена: {r['appointment_date']}"
        else:
            status_label = "🕓 Ожидает подтверждения мастером"
        out.append(
            f"\n#{r['id']} {r['created_at'].astimezone().strftime('%d.%m %H:%M')} · {r['platform']}\n"
            f"{status_label}\n{r['name'] or 'Имя не указано'} · {r['phone']}\n"
            f"Обращение ({'услуга' if r['request_type'] == 'service' else 'жалоба' if r['request_type'] == 'complaint' else 'тип не определён'}): "
            f"{r['service_name'] or r['complaint'] or work_description_from(r['details']) or 'не указано'}\n"
            f"Пожелание по времени: {r['requested_appointment'] or requested_appointment_from(r['details']) or 'не указано'}\n"
            f"{r['details'][:400]}"
        )
    await message.answer("\n".join(out)[:3900])


@dp.message(Command("addwork"))
async def add_work(message: Message):
    """Добавить выполненную работу: /addwork телефон | работа | сумма | статус | YYYY-MM-DD следующего ТО"""
    if not await owner_only(message):
        return
    if pool is None:
        await message.answer("PostgreSQL не подключена. Проверьте DATABASE_URL.")
        return
    raw = (message.text or "").partition(" ")[2].strip()
    parts = [x.strip() for x in raw.split("|")]
    if len(parts) < 3 or not parts[0] or not parts[1]:
        await message.answer(
            "Добавление выполненной работы:\n"
            "/addwork телефон | работа | сумма | статус | дата следующего ТО\n\n"
            "Пример:\n/addwork +79373371867 | Замена масла и фильтра | 4500 | выполнено | 2027-06-15\n\n"
            "Сумма и дата следующего ТО необязательны. Если их нет, оставьте поле пустым: телефон | работа | | выполнено |"
        )
        return
    phone = phone_from(parts[0])
    if not phone:
        await message.answer("Не распознал телефон. Укажите номер клиента, например +79991234567.")
        return
    description = parts[1][:1000]
    amount = None
    if len(parts) > 2 and parts[2]:
        try:
            amount = round(float(parts[2].replace(" ", "").replace(",", ".")), 2)
            if amount < 0:
                raise ValueError
        except ValueError:
            await message.answer("Сумма должна быть числом, например 4500 или 4500.50.")
            return
    status = parts[3][:80] if len(parts) > 3 and parts[3] else "выполнено"
    next_date = None
    if len(parts) > 4 and parts[4]:
        try:
            from datetime import date
            next_date = date.fromisoformat(parts[4])
        except ValueError:
            await message.answer("Дата следующего ТО должна быть в формате ГГГГ-ММ-ДД, например 2027-06-15.")
            return
    async with pool.acquire() as c:
        customer = await c.fetchrow("SELECT id FROM customers WHERE phone_normalized=$1", phone)
        if not customer:
            await message.answer("Клиент с таким телефоном не найден. Сначала сохраните его заявку через бота.")
            return
        vehicle = await c.fetchrow("SELECT id FROM vehicles WHERE customer_id=$1 ORDER BY id DESC LIMIT 1", customer["id"])
        vehicle_id = vehicle["id"] if vehicle else None
        await c.execute("""INSERT INTO work_orders(customer_id,vehicle_id,work_description,amount,status,next_service_date)
          VALUES($1,$2,$3,$4,$5,$6)""", customer["id"], vehicle_id, description, amount, status, next_date)
        if vehicle_id and next_date:
            # Статус автомобиля управляется отдельно в CRM; запись о работе его не перезаписывает.
            await c.execute("UPDATE vehicles SET next_service_date=COALESCE($1,next_service_date), updated_at=NOW() WHERE id=$2",
                            next_date, vehicle_id)
    amount_text = f"\nСтоимость: {amount:.2f} руб." if amount is not None else ""
    date_text = f"\nСледующее ТО: {next_date.strftime('%d.%m.%Y')}" if next_date else ""
    await message.answer(f"Запись о работе добавлена в историю клиента.{amount_text}\nСтатус: {status}{date_text}")


@dp.message(Command("car"))
async def car_card(message: Message):
    """Карточка клиента: /car +79991234567 или /car 12 (ID из /clients)."""
    if not await owner_only(message):
        return
    if pool is None:
        await message.answer("PostgreSQL не подключена.")
        return

    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer(
            "Карточка клиента:\n"
            "Укажите номер телефона или ID клиента из /clients.\n"
            "Пример: /car +79991234567 или /car 12"
        )
        return

    query = parts[1].strip()
    phone = phone_from(query)
    async with pool.acquire() as c:
        if phone:
            customer = await c.fetchrow(
                "SELECT id, name, phone, created_at, updated_at "
                "FROM customers WHERE phone_normalized=$1", phone
            )
        elif query.isdigit():
            customer = await c.fetchrow(
                "SELECT id, name, phone, created_at, updated_at "
                "FROM customers WHERE id=$1", int(query)
            )
        else:
            customer = None

        if not customer:
            await message.answer(
                "Клиент не найден. Проверьте телефон или ID из команды /clients."
            )
            return

        channels = await c.fetch(
            "SELECT platform, platform_user_id, username "
            "FROM customer_channels WHERE customer_id=$1 ORDER BY id",
            customer["id"],
        )
        vehicles = await c.fetch(
            "SELECT make_model, vin, mileage_km, status, next_service_date FROM vehicles "
            "WHERE customer_id=$1 ORDER BY id DESC LIMIT 10",
            customer["id"],
        )
        requests = await c.fetch(
            "SELECT id, platform, details, complaint, status, created_at FROM leads "
            "WHERE customer_id=$1 ORDER BY created_at DESC LIMIT 15",
            customer["id"],
        )
        work_rows = await c.fetch(
            "SELECT work_description, amount, status, next_service_date, created_at "
            "FROM work_orders WHERE customer_id=$1 ORDER BY created_at DESC LIMIT 15",
            customer["id"],
        )

    created = customer["created_at"].astimezone().strftime("%d.%m.%Y")
    updated = customer["updated_at"].astimezone().strftime("%d.%m.%Y %H:%M")
    out = [
        f"🚗 КАРТОЧКА КЛИЕНТА №{customer['id']}",
        f"Имя: {customer['name'] or 'не указано'}",
        f"Телефон: {customer['phone']}",
        f"В CRM с: {created}",
        f"Последнее обновление: {updated}",
    ]
    if channels:
        out.append("\nКаналы связи:")
        for ch in channels:
            contact = f"@{ch['username']}" if ch["username"] else ch["platform_user_id"]
            out.append(f"• {ch['platform']}: {contact}")

    out.append("\nАвтомобили:")
    if vehicles:
        for i, v in enumerate(vehicles, 1):
            out.append(f"{i}. {v['make_model'] or 'Марка/модель не указана'}")
            out.append(f"   VIN: {v['vin'] or 'не указан'}")
            mileage = f"{v['mileage_km']} км" if v["mileage_km"] is not None else "не указан"
            out.append(f"   Пробег: {mileage}")
            out.append(f"   Статус: {v['status'] or 'не указан'}")
            next_to = v["next_service_date"].strftime("%d.%m.%Y") if v["next_service_date"] else "не назначено"
            out.append(f"   Следующее ТО: {next_to}")
    else:
        out.append("Данные об автомобиле пока не сохранены.")

    out.append("\nИстория выполненных работ:")
    if work_rows:
        for w in work_rows:
            when = w["created_at"].astimezone().strftime("%d.%m.%Y %H:%M")
            amount_text = f"{w['amount']:.2f} руб." if w["amount"] is not None else "стоимость не указана"
            next_text = w["next_service_date"].strftime("%d.%m.%Y") if w["next_service_date"] else "не назначено"
            out.append(f"• {when}: {w['work_description']}\n  Стоимость: {amount_text}\n  Статус: {w['status']}\n  Следующее ТО: {next_text}")
    else:
        out.append("Выполненные работы пока не внесены.")

    out.append("\nИстория обращений:")
    if requests:
        for r in requests:
            when = r["created_at"].astimezone().strftime("%d.%m.%Y %H:%M")
            out.append(
                f"#{r['id']} · {when} · {r['platform']} · {r['status']}\n"
                f"Жалоба: {r['complaint'] or 'не указана'}\n{r['details'][:500]}"
            )
    else:
        out.append("Обращений пока нет.")

    await message.answer("\n\n".join(out)[:3900])


@dp.message(Command("clients"))
async def clients(message: Message):
    if not await owner_only(message):
        return
    if pool is None:
        await message.answer("PostgreSQL не подключена.")
        return
    async with pool.acquire() as c:
        rows = await c.fetch("""SELECT c.id,c.name,c.phone,v.make_model,v.mileage_km,v.status,v.next_service_date
          FROM customers c LEFT JOIN LATERAL
          (SELECT make_model,mileage_km,status,next_service_date FROM vehicles WHERE customer_id=c.id ORDER BY id DESC LIMIT 1) v ON TRUE
          ORDER BY c.updated_at DESC LIMIT 15""")
    if not rows:
        await message.answer("Клиентов пока нет.")
        return
    out = ["Последние клиенты:"]
    for r in rows:
        km = f", пробег {r['mileage_km']} км" if r["mileage_km"] is not None else ""
        status_text = f"\nСтатус: {r['status'] or 'не указан'}" if r["status"] else ""
        next_text = f"\nСледующее ТО: {r['next_service_date'].strftime('%d.%m.%Y')}" if r["next_service_date"] else ""
        out.append(f"#{r['id']} {r['name'] or 'Имя не указано'} · {r['phone']}\n{r['make_model'] or 'Авто не указано'}{km}{status_text}{next_text}")
    await message.answer("\n\n".join(out)[:3900])


async def ask_ai(text: str, key: str) -> str:
    if not YANDEX_API_KEY or not YANDEX_FOLDER_ID or http is None:
        return f"Онлайн-консультант временно недоступен. Позвоните: {PHONE}."
    h = history.setdefault(key, [])
    # OpenAI-compatible Chat Completions API: model/messages use the OpenAI schema.
    configured_model = YANDEX_MODEL.strip().rstrip("/")
    if configured_model.startswith("gpt://"):
        model_uri = configured_model.removesuffix("/latest")
    else:
        # Older Railway values may contain /latest; the current API example uses an explicit model URI.
        configured_model = configured_model.removesuffix("/latest")
        model_uri = f"gpt://{YANDEX_FOLDER_ID}/{configured_model}"

    messages = [{"role": "system", "content": SYSTEM}]
    for item in h[-10:]:
        role = item.get("role", "user")
        content = item.get("content") or item.get("text") or ""
        if content:
            messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": text})

    payload = {
        "model": model_uri,
        "messages": messages,
        "max_tokens": 700,
        "temperature": 0.3,
        "stream": False,
    }
    try:
        async with http.post(
            YANDEX_URL,
            headers={
                "Authorization": f"Api-Key {YANDEX_API_KEY}",
                "OpenAI-Project": YANDEX_FOLDER_ID,
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=35,
        ) as r:
            data = await r.json(content_type=None)
            if r.status >= 400:
                log.error("Yandex API %s: %s", r.status, str(data)[:500])
                return f"Не удалось получить ответ. Позвоните: {PHONE}."
            answer = (
                data.get("choices", [{}])[0]
                .get("message", {})
                .get("content", "")
            )
            # Backward-compatible fallback in case an older endpoint response is returned.
            if not answer:
                answer = data.get("result", {}).get("alternatives", [{}])[0].get("message", {}).get("text", "")
            if not answer:
                log.error("Yandex API returned an empty answer: %s", str(data)[:500])
                return f"Не удалось сформировать ответ. Позвоните: {PHONE}."
            h.extend([{"role": "user", "text": text}, {"role": "assistant", "text": answer}])
            history[key] = h[-12:]
            return answer
    except Exception:
        log.exception("Ошибка YandexGPT")
        return f"Консультант временно недоступен. Позвоните: {PHONE}."


async def _convert_audio_to_oggopus(audio: bytes, platform: str) -> bytes | None:
    """Convert MP3/M4A or other FFmpeg-readable audio to OggOpus when FFmpeg exists."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        log.warning(
            "Для аудио из %s нужен FFmpeg: входной файл не OggOpus/WAV, а FFmpeg не установлен",
            platform,
        )
        return None
    try:
        process = await asyncio.create_subprocess_exec(
            ffmpeg,
            "-hide_banner", "-loglevel", "error",
            "-i", "pipe:0",
            "-ac", "1", "-ar", "48000",
            "-c:a", "libopus", "-b:a", "32k",
            "-f", "ogg", "pipe:1",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(process.communicate(audio), timeout=20)
        if process.returncode != 0 or not stdout.startswith(b"OggS"):
            log.warning(
                "FFmpeg не смог подготовить аудио из %s: %s",
                platform, stderr.decode("utf-8", "replace")[:300],
            )
            return None
        return stdout
    except (OSError, asyncio.TimeoutError):
        log.exception("Ошибка конвертации аудио из %s", platform)
        return None


async def _convert_audio_to_lpcm(audio: bytes, platform: str) -> bytes | None:
    """Подготавливает улучшенную моно-дорожку 16 кГц для второго варианта STT."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        log.warning("FFmpeg не установлен: резервная конвертация аудио из %s недоступна", platform)
        return None
    try:
        process = await asyncio.create_subprocess_exec(
            ffmpeg,
            "-hide_banner", "-loglevel", "error",
            "-i", "pipe:0",
            "-vn", "-ac", "1", "-ar", "16000",
            "-af", "highpass=f=70,lowpass=f=7600,dynaudnorm=f=150:g=10",
            "-f", "s16le", "pipe:1",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(process.communicate(audio), timeout=25)
        if process.returncode != 0 or not stdout:
            log.warning(
                "FFmpeg не смог подготовить резервное LPCM-аудио из %s: %s",
                platform, stderr.decode("utf-8", "replace")[:350],
            )
            return None
        return stdout
    except (OSError, asyncio.TimeoutError):
        log.exception("Ошибка преобразования аудио из %s в LPCM", platform)
        return None


async def reconcile_voice_transcripts(candidates: list[str], platform: str) -> str | None:
    """Осторожно сводит независимые варианты STT, не придумывая сведения клиента."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        value = re.sub(r"\s+", " ", str(candidate or "")).strip(" \t\r\n.,;-")
        key = value.casefold()
        if value and key not in seen:
            cleaned.append(value[:4000])
            seen.add(key)
    if not cleaned:
        return None
    fallback = max(cleaned, key=len)
    if len(cleaned) == 1 and not (YANDEX_API_KEY and YANDEX_FOLDER_ID and http is not None):
        return cleaned[0]
    if len(cleaned) == 1:
        # Даже один вариант полезно нормализовать, но только при высокой близости к оригиналу.
        pass
    if not YANDEX_API_KEY or not YANDEX_FOLDER_ID or http is None:
        return fallback

    transcript_list = "\n".join(f"Вариант {i + 1}: {value}" for i, value in enumerate(cleaned[:3]))
    prompt = f"""Ты редактор автоматической расшифровки русской речи для автосервиса.
Ниже один или несколько вариантов распознавания ОДНОГО голосового сообщения.
Верни только итоговую расшифровку, без пояснений и без кавычек.

Задача — исправить только очевидные ошибки распознавания и пунктуацию, сохранив смысл и все сведения клиента.
Контекст автосервиса Din Auto RVK. Слова и названия, которые могут встретиться:
компьютерная диагностика, поиск и выявление неисправностей, развал-схождение,
чип-тюнинг, Euro 2, EGR, DPF, одометр, приборная панель, ходовая, подвеска, регулировка клапанов, ГБЦ;
Lada/Лада Vesta/Вesta, Granta/Гранта, Priora/Приора, Kalina/Калина, Niva/Нива,
УАЗ, ГАЗ, Toyota/Тойота, Kia/Киа, Hyundai/Хендай, Renault/Рено, Nissan/Ниссан,
Volkswagen/Фольксваген, Skoda/Шкода, Chevrolet/Шевроле, Ford/Форд, BMW/БМВ,
Mercedes/Мерседес, Audi/Ауди, Mazda/Мазда, Honda/Хонда, Geely/Джили, Chery/Черри, Haval/Хавал.

Строгие правила:
1. Не добавляй марку, модель, имя, телефон, дату, время, услугу или неисправность, которых нет в вариантах.
2. Не угадывай цифры и не исправляй телефон по предположению. Если варианты расходятся в цифрах, оставь наиболее ясно совпадающую часть или напиши [неразборчиво] вместо спорной цифры.
3. Используй автомобильный термин только тогда, когда он действительно близок по звучанию к распознанным словам.
4. Не превращай жалобу в заказ услуги и наоборот.
5. Не пересказывай и не сокращай. Сохрани разговорную формулировку клиента.
6. Если сомневаешься, оставь исходную формулировку, а не выдумывай исправление.

{transcript_list}
"""
    configured_model = YANDEX_MODEL.strip().rstrip("/")
    model_uri = configured_model.removesuffix("/latest") if configured_model.startswith("gpt://") else f"gpt://{YANDEX_FOLDER_ID}/{configured_model.removesuffix('/latest')}"
    payload = {
        "model": model_uri,
        "messages": [
            {"role": "system", "content": "Исправляй расшифровку консервативно. Не выдумывай данные. Возвращай только текст."},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": 500,
        "temperature": 0,
        "stream": False,
    }
    try:
        async with http.post(
            YANDEX_URL,
            headers={
                "Authorization": f"Api-Key {YANDEX_API_KEY}",
                "OpenAI-Project": YANDEX_FOLDER_ID,
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=22,
        ) as response:
            data = await response.json(content_type=None)
            if response.status >= 400:
                log.warning("Voice transcript correction HTTP %s: %s", response.status, str(data)[:350])
                return fallback
        content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
        if isinstance(content, list):
            content = "".join(str(part.get("text", "")) if isinstance(part, dict) else str(part) for part in content)
        corrected = re.sub(r"\s+", " ", str(content or "")).strip().strip('"«»')
        if not corrected or len(corrected) > max(500, len(fallback) * 2):
            return fallback
        norm = lambda value: re.sub(r"[^0-9a-zа-яё]", "", value.casefold())
        corrected_norm = norm(corrected)
        similarity = max(
            SequenceMatcher(None, norm(candidate), corrected_norm).ratio()
            for candidate in cleaned
        )
        # Защита от того, чтобы LLM заменила исходную речь своим предположением.
        minimum_similarity = 0.48 if len(cleaned) > 1 else 0.62
        if similarity < minimum_similarity:
            log.warning("Коррекция расшифровки отклонена как слишком отличающаяся: platform=%s similarity=%.2f", platform, similarity)
            return fallback
        log.info("Расшифровка %s сверена: вариантов=%s, correction_applied=%s", platform, len(cleaned), corrected != fallback)
        return corrected[:4000]
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, TypeError, KeyError):
        log.exception("Не удалось сверить варианты расшифровки %s", platform)
        return fallback


async def recognize_speech(
    audio: bytes,
    platform: str,
    reference_transcription: str | None = None,
) -> str | None:
    """Распознаёт короткие аудио двумя способами и сверяет варианты для повышения точности."""
    if not YANDEX_API_KEY or http is None:
        log.warning("SpeechKit STT недоступен: нет API-ключа или HTTP-сессии")
        return None
    if not audio:
        log.warning("Получено пустое аудио из %s", platform)
        return None

    folder_id = SPEECHKIT_FOLDER_ID or YANDEX_FOLDER_ID
    base_params = {
        "lang": "ru-RU",
        "topic": "general",
        "rawResults": "false",
        "profanityFilter": "false",
    }
    if folder_id:
        base_params["folderId"] = folder_id

    # Синхронный SpeechKit ограничивает один файл 1 МБ, 30 секундами и одним каналом.
    # Если исходник крупнее, пробуем сначала сжать в OggOpus, а не отбрасываем его сразу.
    attempts: list[tuple[str, bytes, dict[str, str]]] = []
    if audio.startswith(b"RIFF") and audio[8:12] == b"WAVE":
        try:
            with wave.open(BytesIO(audio), "rb") as wav:
                channels = wav.getnchannels()
                sample_width = wav.getsampwidth()
                sample_rate = wav.getframerate()
                frames = wav.readframes(wav.getnframes())
                if channels == 1 and sample_width == 2 and sample_rate in {8000, 16000, 48000}:
                    attempts.append((
                        "original-wav-as-lpcm", frames,
                        {**base_params, "format": "lpcm", "sampleRateHertz": str(sample_rate)},
                    ))
                else:
                    log.info("WAV из %s будет перекодирован: channels=%s width=%s rate=%s", platform, channels, sample_width, sample_rate)
        except (wave.Error, EOFError):
            log.warning("Некорректный WAV-файл из %s; пробую перекодировать", platform)
    elif audio.startswith(b"OggS") and len(audio) <= 1024 * 1024:
        attempts.append(("original-oggopus", audio, {**base_params, "format": "oggopus"}))
    else:
        converted_ogg = await _convert_audio_to_oggopus(audio, platform)
        if converted_ogg and len(converted_ogg) <= 1024 * 1024:
            attempts.append(("converted-oggopus", converted_ogg, {**base_params, "format": "oggopus"}))

    # Независимый LPCM-вариант помогает, когда исходный контейнер/кодек либо громкость мешают STT.
    pcm = await _convert_audio_to_lpcm(audio, platform)
    if pcm and len(pcm) <= 1024 * 1024:
        attempts.append((
            "normalized-lpcm-16000", pcm,
            {**base_params, "format": "lpcm", "sampleRateHertz": "16000"},
        ))

    # Не отправляем одинаковые бинарные данные дважды.
    unique_attempts: list[tuple[str, bytes, dict[str, str]]] = []
    hashes: set[str] = set()
    for attempt in attempts:
        digest = hashlib.sha256(attempt[1]).hexdigest()
        if digest not in hashes:
            hashes.add(digest)
            unique_attempts.append(attempt)

    async def send_stt(label: str, body: bytes, params: dict[str, str]) -> str | None:
        if not body or len(body) > 1024 * 1024:
            return None
        try:
            async with http.post(
                STT_URL,
                params=params,
                headers={"Authorization": f"Api-Key {YANDEX_API_KEY}"},
                data=body,
                timeout=35,
            ) as response:
                data = await response.json(content_type=None)
                if response.status >= 400:
                    log.warning("SpeechKit STT HTTP %s для %s (%s): %s", response.status, platform, label, str(data)[:500])
                    return None
            result = str(data.get("result") or "").strip()
            if result:
                log.info("SpeechKit получил вариант расшифровки: platform=%s mode=%s chars=%s", platform, label, len(result))
                return result[:4000]
            log.warning("SpeechKit вернул пустое распознавание: platform=%s mode=%s", platform, label)
            return None
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            log.exception("Ошибка запроса SpeechKit для %s (%s)", platform, label)
            return None

    tasks = [send_stt(label, body, params) for label, body, params in unique_attempts]
    variants = [value for value in await asyncio.gather(*tasks, return_exceptions=False) if value]
    if reference_transcription:
        variants.append(reference_transcription)
    if not variants:
        log.warning("SpeechKit не распознал аудио из %s: bytes=%s signature=%s", platform, len(audio), audio[:16].hex())
        return None

    return await reconcile_voice_transcripts(variants, platform)


def _is_allowed_max_media_url(url: str) -> bool:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    allowed_host = (
        host == "okcdn.ru" or host.endswith(".okcdn.ru")
        or host == "oneme.ru" or host.endswith(".oneme.ru")
    )
    return parsed.scheme == "https" and allowed_host and not parsed.username and not parsed.password


async def _download_max_audio_url(url: str) -> bytes | None:
    """Download MAX audio only from trusted HTTPS CDN hosts, validating every redirect."""
    if http is None:
        return None
    current_url = url
    for _ in range(4):
        if not _is_allowed_max_media_url(current_url):
            log.warning("Отклонена ссылка на MAX-аудио с недоверенного адреса")
            return None
        try:
            async with http.get(current_url, allow_redirects=False, timeout=25) as response:
                if response.status in {301, 302, 303, 307, 308}:
                    location = response.headers.get("Location")
                    if not location:
                        log.warning("MAX CDN вернул перенаправление без Location")
                        return None
                    current_url = urljoin(current_url, location)
                    continue
                if response.status != 200:
                    log.warning("Скачивание MAX-аудио завершилось HTTP %s", response.status)
                    return None
                # Не используем StreamReader.read(max_bytes): он может вернуть только
                # уже буферизованный фрагмент. Для OGG это обрезает файл, после чего
                # SpeechKit возвращает пустой результат, а FFmpeg сообщает End of file.
                expected_length = response.content_length
                if expected_length is not None and expected_length > 1024 * 1024:
                    log.warning(
                        "MAX-аудио больше лимита синхронного SpeechKit 1 МБ: %s байт",
                        expected_length,
                    )
                    return None

                chunks: list[bytes] = []
                total_size = 0
                async for chunk in response.content.iter_chunked(64 * 1024):
                    total_size += len(chunk)
                    if total_size > 1024 * 1024:
                        log.warning("MAX-аудио больше лимита синхронного SpeechKit 1 МБ")
                        return None
                    chunks.append(chunk)

                audio = b"".join(chunks)
                if not audio:
                    log.warning("MAX CDN вернул пустое аудио")
                    return None
                if expected_length is not None and len(audio) != expected_length:
                    log.warning(
                        "MAX CDN передал неполное аудио: получено %s из %s байт",
                        len(audio), expected_length,
                    )
                    return None

                content_type = response.headers.get("Content-Type", "unknown")
                log.info(
                    "Полностью скачано аудио MAX: %s байт (Content-Length=%s), "
                    "Content-Type=%s, signature=%s",
                    len(audio), expected_length, content_type, audio[:12].hex(),
                )
                return audio
        except (aiohttp.ClientError, asyncio.TimeoutError):
            log.exception("Не удалось скачать входящее аудио MAX")
            return None
    log.warning("Слишком много перенаправлений при скачивании MAX-аудио")
    return None


def max_audio_attachment_url(attachment: dict[str, Any]) -> str:
    payload = attachment.get("payload") or {}
    if not isinstance(payload, dict):
        payload = {}
    return str(
        payload.get("url")
        or attachment.get("url")
        or payload.get("download_url")
        or ""
    ).strip()


async def download_max_voice(
    attachments: list[dict[str, Any]], message_id: str | None = None
) -> bytes | None:
    """Downloads an audio attachment from MAX; reloads the message if its URL is absent."""
    candidate_attachments = [
        item for item in (attachments or []) if isinstance(item, dict)
    ]

    def has_audio_url(items: list[dict[str, Any]]) -> bool:
        return any(
            is_max_audio_attachment(item) and max_audio_attachment_url(item)
            for item in items
        )

    # MAX may omit the media URL in the webhook body but expose it in GET /messages/{mid}.
    if not has_audio_url(candidate_attachments) and message_id:
        try:
            message_data = await max_request("GET", f"/messages/{message_id}")
            if not isinstance(message_data, dict):
                message_data = {}
            message = message_data.get("message") or message_data
            if not isinstance(message, dict):
                message = message_data
            body = message.get("body") or {}
            if not isinstance(body, dict):
                body = {}
            fetched = (
                body.get("attachments")
                or message.get("attachments")
                or message_data.get("attachments")
                or []
            )
            if isinstance(fetched, list) and fetched:
                candidate_attachments = [item for item in fetched if isinstance(item, dict)]
            log.info(
                "MAX audio message reloaded: message_id=%s, attachment_types=%s",
                message_id,
                [item.get("type", "unknown") for item in candidate_attachments],
            )
        except Exception:
            log.exception("Не удалось повторно получить сообщение MAX по message_id=%s", message_id)
            return None

    for attachment in candidate_attachments:
        if not is_max_audio_attachment(attachment):
            continue

        payload = attachment.get("payload") or {}
        if not isinstance(payload, dict):
            payload = {}
        url = max_audio_attachment_url(attachment)
        if not url:
            log.warning(
                "Вложение MAX типа %s не содержит payload.url; payload_keys=%s, token_present=%s",
                attachment.get("type"),
                sorted(payload.keys()),
                bool(payload.get("token")),
            )
            continue

        parsed = urlsplit(url)
        log.info(
            "MAX audio URL found: host=%s, attachment_type=%s, duration=%s, size=%s",
            parsed.hostname or "unknown",
            attachment.get("type"),
            attachment.get("duration") or payload.get("duration"),
            attachment.get("size") or payload.get("size"),
        )
        audio = await _download_max_audio_url(url)
        if audio:
            return audio

    log.warning(
        "В событии MAX не удалось получить аудиоданные; message_id=%s, attachment_types=%s",
        message_id,
        [item.get("type", "unknown") for item in candidate_attachments],
    )
    return None

BRAND_NAME_RE = re.compile(
    r"(?<![\w])(?:din\s+auto\s+rvk|дин\s+авто\s+рвк)(?![\w])",
    re.IGNORECASE,
)


def make_tts_ssml(text: str) -> str:
    """Подготавливает SSML: бренд всегда произносится по-русски как «Дин Авто эр вэ ка»."""
    source = (text or "")[:900]
    parts: list[str] = []
    position = 0
    for match in BRAND_NAME_RE.finditer(source):
        parts.append(html.escape(source[position:match.start()]))
        original_brand = html.escape(match.group(0))
        parts.append(f'<sub alias="Дин Авто эр вэ ка">{original_brand}</sub>')
        position = match.end()
    parts.append(html.escape(source[position:]))
    return "<speak>" + "".join(parts) + "</speak>"


async def make_voice(text: str, audio_format: str = "oggopus") -> bytes | None:
    """Синтезирует речь. Для MP3 делает fallback с SSML на обычный текст."""
    if not VOICE_ENABLED:
        log.warning("Голосовые ответы выключены: VOICE_REPLIES_ENABLED не true")
        return None
    if not YANDEX_API_KEY or http is None:
        log.warning("SpeechKit TTS недоступен: нет YANDEX_API_KEY или HTTP-сессии")
        return None

    plain_text = BRAND_NAME_RE.sub("Дин Авто эр вэ ка", (text or "")[:900])
    requests_to_try = [
        {"ssml": make_tts_ssml(text)},
        {"text": plain_text},
    ]
    # If the caller explicitly configured a folder for a user-account key, pass it.
    for request_index, text_field in enumerate(requests_to_try, start=1):
        fields = {
            **text_field,
            "lang": "ru-RU",
            "voice": TTS_VOICE,
            "format": audio_format,
        }
        if SPEECHKIT_FOLDER_ID:
            fields["folderId"] = SPEECHKIT_FOLDER_ID
        try:
            async with http.post(
                TTS_URL,
                data=fields,
                headers={"Authorization": f"Api-Key {YANDEX_API_KEY}"},
                timeout=35,
            ) as response:
                audio = await response.read()
                if response.status >= 400:
                    log.warning(
                        "SpeechKit TTS HTTP %s (попытка %s/%s, format=%s): %s",
                        response.status, request_index, len(requests_to_try), audio_format,
                        audio[:350],
                    )
                    continue

                if audio_format == "oggopus":
                    valid_audio = audio.startswith(b"OggS")
                elif audio_format == "mp3":
                    valid_audio = (
                        audio.startswith(b"ID3")
                        or (len(audio) > 1 and audio[0] == 0xFF and (audio[1] & 0xE0) == 0xE0)
                    )
                else:
                    valid_audio = bool(audio)

                if valid_audio:
                    log.info(
                        "SpeechKit TTS готов: format=%s, bytes=%s, attempt=%s",
                        audio_format, len(audio), request_index,
                    )
                    return audio
                log.warning(
                    "SpeechKit TTS вернул неаудиоданные: format=%s, bytes=%s, content-type=%s, body=%s",
                    audio_format, len(audio), response.headers.get("Content-Type", "unknown"), audio[:250],
                )
        except (aiohttp.ClientError, asyncio.TimeoutError):
            log.exception("Сетевая ошибка SpeechKit TTS (format=%s)", audio_format)
        except Exception:
            log.exception("Ошибка SpeechKit TTS (format=%s)", audio_format)
    return None


async def answer_tg(message: Message, text: str, *, with_menu: bool = True, booking: bool = False):
    """Отправляет клиенту текстовый и голосовой ответ Telegram."""
    await message.answer(text, reply_markup=keyboard(booking=booking) if with_menu else None)
    audio = await make_voice(text)
    if audio:
        try:
            await message.answer_voice(BufferedInputFile(audio, filename="din-auto-rvk.ogg"))
        except Exception:
            log.exception("Не удалось отправить голосовой ответ Telegram")


async def max_send_voice(uid: str, audio: bytes) -> bool:
    """Загружает MP3 в MAX по официальной схеме /uploads -> upload URL -> /messages."""
    if not MAX_TOKEN:
        log.error("Не отправлен голос в MAX: переменная MAX_BOT_TOKEN отсутствует")
        return False
    if http is None:
        log.error("Не отправлен голос в MAX: HTTP-сессия не создана")
        return False
    if not audio:
        log.error("Не отправлен голос в MAX: SpeechKit вернул пустой аудиофайл")
        return False

    try:
        # MAX выдаёт URL и token отдельным запросом; один URL рассчитан на один файл.
        upload_info = await max_request("POST", "/uploads", params={"type": "audio"})
        upload_url = str(upload_info.get("url") or "").strip()
        token = str(upload_info.get("token") or "").strip()
        if not upload_url or not token:
            log.error(
                "MAX /uploads не вернул обязательные url/token: url_present=%s, token_present=%s, response_keys=%s",
                bool(upload_url), bool(token), sorted(upload_info.keys()),
            )
            return False
        if not _is_allowed_max_media_url(upload_url):
            log.error("MAX /uploads вернул неподдерживаемый или небезопасный upload URL")
            return False

        current_url = upload_url
        upload_result = ""
        uploaded = False
        for redirect_number in range(4):
            if not _is_allowed_max_media_url(current_url):
                log.error("MAX audio upload redirect ведёт на недоверенный хост")
                return False
            form = aiohttp.FormData()
            form.add_field(
                "data", audio,
                filename="din-auto-rvk.mp3",
                content_type="audio/mpeg",
            )
            async with http.post(
                current_url,
                data=form,
                allow_redirects=False,
                timeout=40,
            ) as response:
                upload_result = await response.text()
                if response.status in {301, 302, 303, 307, 308}:
                    location = response.headers.get("Location")
                    if not location:
                        log.error("MAX audio upload вернул redirect без Location")
                        return False
                    current_url = urljoin(current_url, location)
                    continue
                if response.status < 200 or response.status >= 300:
                    log.error(
                        "MAX audio upload завершился HTTP %s: %s",
                        response.status, upload_result[:500],
                    )
                    return False
                uploaded = bool(re.search(r"<retval>\s*1\s*</retval>", upload_result, re.I))
                if not uploaded:
                    try:
                        upload_json = json.loads(upload_result)
                        uploaded = str(upload_json.get("retval", "")) == "1"
                    except (json.JSONDecodeError, AttributeError):
                        uploaded = False
                if not uploaded:
                    log.error(
                        "MAX принял HTTP-запрос, но не подтвердил загрузку аудио: %s",
                        upload_result[:500],
                    )
                    return False
                break
        if not uploaded:
            log.error("MAX audio upload: превышено число перенаправлений")
            return False

        # MAX может принять файл, но ещё некоторое время обрабатывать его.
        # По документации MAX в этот период POST /messages может вернуть HTTP 400.
        # Повторяем отправку с увеличивающимися паузами, не загружая файл повторно.
        message_payload = {
            "attachments": [{
                "type": "audio",
                "payload": {"token": token},
            }]
        }
        retry_delays = (0.7, 1.2, 2.0, 3.5, 5.0, 7.0)
        last_error = None
        for attempt in range(len(retry_delays) + 1):
            try:
                message_result = await max_request(
                    "POST", "/messages", params={"user_id": uid},
                    data=message_payload,
                )
                log.info(
                    "Голосовой ответ MAX отправлен: user_id=%s, audio_bytes=%s, attempt=%s, response_keys=%s",
                    uid, len(audio), attempt + 1,
                    sorted(message_result.keys()) if isinstance(message_result, dict) else [],
                )
                return True
            except RuntimeError as exc:
                last_error = exc
                error_text = str(exc).lower()
                # Повторяем только временную ошибку обработки вложения.
                if "400" not in error_text or not any(
                    marker in error_text
                    for marker in ("вложение", "attachment", "не обработано", "не.обработано")
                ):
                    raise
                if attempt >= len(retry_delays):
                    break
                delay = retry_delays[attempt]
                log.warning(
                    "MAX ещё обрабатывает аудио; повтор отправки %s/%s через %.1f сек.",
                    attempt + 2, len(retry_delays) + 1, delay,
                )
                await asyncio.sleep(delay)

        raise RuntimeError(
            f"MAX не завершил обработку аудиовложения после повторных попыток: {last_error}"
        )
    except Exception:
        log.exception("Не удалось отправить голосовой ответ в MAX")
        return False


async def notify_owner(text: str, lead_id: int | None = None) -> bool:
    """Уведомляет мастера; для сохранённой заявки добавляет кнопку подтверждения."""
    if not bot or not OWNER_ID:
        return False
    try:
        reply_markup = None
        if lead_id is not None:
            reply_markup = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(
                    text="✅ Запись подтверждена",
                    callback_data=f"confirmlead:{int(lead_id)}",
                )
            ]])
        await bot.send_message(
            int(OWNER_ID),
            ("🚗 НОВАЯ ЗАЯВКА — DIN AUTO RVK\n\n" + text)[:3900],
            reply_markup=reply_markup,
        )
        return True
    except Exception:
        log.exception("Не удалось уведомить владельца")
        return False


async def get_lead_for_confirmation(lead_id: int):
    if pool is None:
        return None
    async with pool.acquire() as c:
        return await c.fetchrow(
            """SELECT l.id, l.status, l.details, l.platform,
                      ch.platform_user_id, cu.name, cu.phone
               FROM leads l
               JOIN customers cu ON cu.id=l.customer_id
               LEFT JOIN LATERAL (
                   SELECT platform_user_id FROM customer_channels
                   WHERE customer_id=l.customer_id AND platform=l.platform
                   ORDER BY id DESC LIMIT 1
               ) ch ON TRUE
               WHERE l.id=$1""",
            lead_id,
        )


async def finalize_lead_confirmation(lead_id: int, appointment_date: str):
    """Сохраняет подтверждение и возвращает канал/ID клиента для уведомления."""
    if pool is None:
        return None
    async with pool.acquire() as c:
        async with c.transaction():
            row = await c.fetchrow(
                """SELECT l.id, l.status, l.details, l.platform,
                          ch.platform_user_id, cu.name, cu.phone
                   FROM leads l
                   JOIN customers cu ON cu.id=l.customer_id
                   LEFT JOIN LATERAL (
                       SELECT platform_user_id FROM customer_channels
                       WHERE customer_id=l.customer_id AND platform=l.platform
                       ORDER BY id DESC LIMIT 1
                   ) ch ON TRUE
                   WHERE l.id=$1 FOR UPDATE OF l""",
                lead_id,
            )
            if not row or row["status"] in {"incomplete", "cancelled"}:
                return None
            if row["status"] == "confirmed":
                return {**dict(row), "already_confirmed": True}
            await c.execute(
                "UPDATE leads SET status='confirmed', appointment_date=$1, confirmed_at=NOW() WHERE id=$2",
                appointment_date,
                lead_id,
            )
            result = dict(row)
            result["appointment_date"] = appointment_date
            result["already_confirmed"] = False
            return result


async def send_customer_confirmation(row: Any, appointment_date: str) -> bool:
    """Sends the confirmed appointment details back through the customer's original channel."""
    platform = str(row["platform"] or "")
    user_id = str(row["platform_user_id"] or "")
    details = str(row["details"] or "")
    vehicle = vehicle_from(details) or "не указан"
    work = work_description_from(details) or "не указана"
    message_text = (
        "✅ ВАША ЗАПИСЬ ПОДТВЕРЖДЕНА — DIN AUTO RVK\n\n"
        f"📅 Дата и время: {appointment_date}\n"
        f"🚗 Автомобиль: {vehicle}\n"
        f"🔧 Вид обращения: {work}\n"
        f"\n"
        f"Адрес: {ADDRESS}\nТелефон: {PHONE}"
    )
    try:
        if platform == "telegram" and bot and user_id.isdigit():
            await bot.send_message(int(user_id), message_text)
            return True
        if platform == "max" and user_id:
            await max_send(user_id, message_text)
            return True
        log.warning("Неизвестный канал клиента для подтверждения: platform=%s user_id_present=%s", platform, bool(user_id))
        return False
    except Exception:
        log.exception("Не удалось отправить клиенту подтверждение записи")
        return False


@dp.callback_query(F.data.startswith("confirmlead:"))
async def confirm_lead_callback(callback: CallbackQuery):
    if not OWNER_ID or str(callback.from_user.id) != OWNER_ID:
        await callback.answer("Нет доступа к подтверждению записи.", show_alert=True)
        return
    try:
        lead_id = int((callback.data or "").split(":", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("Некорректный номер заявки.", show_alert=True)
        return
    row = await get_lead_for_confirmation(lead_id)
    if row is None:
        await callback.answer("Заявка не найдена или CRM недоступна.", show_alert=True)
        return
    if row["status"] == "confirmed":
        await callback.answer("Эта запись уже подтверждена.", show_alert=True)
        return
    vehicle = vehicle_from(row["details"]) or "не указан"
    work = work_description_from(row["details"]) or "не указана"
    pending_owner_confirmation[callback.from_user.id] = lead_id
    await callback.answer("Заявка выбрана")
    if callback.message:
        await callback.message.answer(
            f"Подтверждение заявки №{lead_id}\n"
            f"🚗 Марка/модель: {vehicle}\n"
            f"🔧 Вид обращения: {work}\n"
        f"\n"
            f"Пожелание клиента по времени: {requested_appointment_from(row['details']) or 'не указано'}\n\n"
            "Введите согласованные с клиентом дату и время одним сообщением.\n"
            "Например: 22.12.2026 в 14:30\n"
            "Или отправьте «Отмена», чтобы не подтверждать запись."
        )


@dp.message(CommandStart())
async def start(message: Message):
    await answer_tg(message, "Здравствуйте! Это Din Auto RVK 🚗\nВыберите действие или задайте вопрос.")


@dp.message()
async def handle_tg(message: Message):
    if not message.from_user:
        return
    text = (message.text or message.caption or "").strip()
    shared_phone = None
    if message.contact and message.contact.phone_number:
        contact_user_id = getattr(message.contact, "user_id", None)
        if contact_user_id is None or contact_user_id == message.from_user.id:
            shared_phone = phone_from(message.contact.phone_number)
            if shared_phone:
                text = "\n".join(part for part in (text, f"Телефон: {shared_phone}") if part)
        else:
            log.warning(
                "Telegram contact ignored because it belongs to another user: sender_id=%s contact_user_id=%s",
                message.from_user.id, contact_user_id,
            )
    recognized_from_audio = False
    tg_audio = message.voice or message.audio
    if not text and tg_audio:
        audio_duration = getattr(tg_audio, "duration", 0) or 0
        audio_size = getattr(tg_audio, "file_size", None)
        if audio_duration > 30:
            await answer_tg(message, "Голосовое сообщение должно быть не длиннее 30 секунд. Отправьте его частями или напишите текстом.")
            return
        await message.answer("🎧 Получил аудио. Проверяю расшифровку…")
        try:
            audio_buffer = BytesIO()
            await bot.download(tg_audio.file_id, destination=audio_buffer)
            audio_bytes = audio_buffer.getvalue()
            if audio_size and audio_size > 1024 * 1024 and not audio_bytes:
                raise ValueError("Telegram audio file is empty")
            text = await recognize_speech(audio_bytes, "Telegram") or ""
        except Exception:
            log.exception("Не удалось получить аудио Telegram")
            text = ""
        if not text:
            await answer_tg(message, "Не получилось разобрать голосовое сообщение. Попробуйте ещё раз или отправьте текстом.")
            return
        recognized_from_audio = True
        await message.answer(f"📝 Я распознал: {text}")
    if not text:
        await answer_tg(message, "Пожалуйста, отправьте текст или выберите действие в меню.")
        return

    uid = message.from_user.id
    if uid in pending_owner_confirmation:
        if text == CANCEL or text.lower() == "отмена":
            pending_owner_confirmation.pop(uid, None)
            await message.answer("Подтверждение записи отменено. Заявка осталась без изменения.")
            return
        appointment_date = text.strip()
        if len(appointment_date) < 4 or len(appointment_date) > 100:
            await message.answer("Укажите дату и время понятным текстом, например: 22.12.2026 в 14:30.")
            return
        lead_id = pending_owner_confirmation.pop(uid)
        confirmed = await finalize_lead_confirmation(lead_id, appointment_date)
        if not confirmed:
            await message.answer("Не удалось подтвердить запись: CRM недоступна или заявка не найдена.")
            return
        if confirmed.get("already_confirmed"):
            await message.answer(f"Заявка №{lead_id} уже была подтверждена ранее.")
            return
        delivered = await send_customer_confirmation(confirmed, appointment_date)
        vehicle = vehicle_from(confirmed["details"]) or "не указан"
        work = work_description_from(confirmed["details"]) or "не указана"
        await message.answer(
            f"{'✅ Запись подтверждена, клиент уведомлён.' if delivered else '✅ Подтверждение сохранено, но сообщение клиенту не доставлено.'}\n\n"
            f"Заявка №{lead_id}\nДата и время: {appointment_date}\n"
            f"Марка/модель: {vehicle}\nВид работы: {work}"
        )
        return

    if uid not in pending_tg:
        saved_draft = await load_incomplete_lead("telegram", str(uid))
        if saved_draft:
            pending_tg.add(uid)
            draft_tg[uid] = saved_draft
            booking_step_tg[uid] = missing_booking_field(saved_draft) or "details"
            log.info("Восстановлен черновик Telegram: user_id=%s", uid)

    if text == CANCEL:
        await cancel_incomplete_lead("telegram", str(uid))
        pending_tg.discard(uid)
        draft_tg.pop(uid, None)
        draft_phone_tg.pop(uid, None)
        booking_step_tg.pop(uid, None)
        await answer_tg(message, "Заполнение отменено.")
    elif uid not in pending_tg and (recognized_from_audio or text in {BOOK, MASTER} or is_booking_intent(text) or looks_like_service_request(text)):
        log.info("Telegram booking flow started: user_id=%s, voice=%s", uid, recognized_from_audio)
        pending_tg.add(uid)
        draft_phone_tg.pop(uid, None)
        draft = text.strip() if recognized_from_audio or is_booking_intent(text) or looks_like_service_request(text) else ""
        if draft:
            draft = await enrich_booking_details(draft)
        draft_tg[uid] = draft
        missing = missing_booking_field(draft)
        booking_step_tg[uid] = missing or "details"
        if draft:
            lead_id = await save_lead("telegram", str(uid), message.from_user.username, draft)
            if lead_id is None:
                await answer_tg(message, "Я распознал сообщение, но не смог сохранить заявку в CRM. Проверьте подключение PostgreSQL. Пока не отмечаю заявку как оформленную.")
                return
            if missing:
                who = f"@{message.from_user.username}" if message.from_user.username else str(uid)
                await notify_owner(
                    f"Черновая заявка №{lead_id} — требуется уточнение данных\nКанал: Telegram\nКлиент: {who}\n"
                    f"Имя: {owner_name_from(draft) or 'не указано'}\nАвтомобиль: {vehicle_from(draft) or 'не указан'}\n"
                    f"Вид обращения: {work_description_from(draft) or 'не определён'}\n"
                    f"Пожелание по времени: {requested_appointment_from(draft) or 'не указано'}\n\n"
                    f"Исходное сообщение: {draft}\n\nCRM: черновик сохранён, подтверждать запись пока нельзя"
                )
                needed = ", ".join(missing_booking_fields(draft))
                await answer_tg(message, f"📝 Черновая заявка №{lead_id} уже сохранена в CRM. Для завершения нужны: {needed}. Номер телефона можно передать кнопкой ниже.", booking=True)
            else:
                pending_tg.discard(uid)
                draft_tg.pop(uid, None)
                sent = await notify_owner(
                    f"Канал: Telegram\nКлиент: {message.from_user.username or uid}\nМарка/модель: {vehicle_from(draft)}\n"
                    f"Вид обращения: {work_description_from(draft) or 'не определено'}\n"
                    f"Пожелание по времени: {requested_appointment_from(draft) or 'не указано'}\n\n{draft}\n\nCRM: сохранено",
                    lead_id=lead_id,
                )
                await answer_tg(message, "Заявка сохранена в CRM и передана мастеру. Это ещё не подтверждение записи: мастер свяжется с вами по телефону." if sent else f"Заявка сохранена в CRM, но уведомление мастеру не доставлено. Позвоните мастеру: {PHONE}.")
        else:
            await answer_tg(message, booking_prompt(), booking=True)
    elif text == CALL:
        await answer_tg(message, f"Позвонить мастеру: {PHONE}")
    elif text == PRICE:
        await answer_tg(message, PRICE_TEXT)
    elif text == SERVICES:
        await answer_tg(message, SERVICES_TEXT)
    elif text == ADDRESS_BTN:
        await answer_tg(message, f"Адрес: {ADDRESS}\nТелефон: {PHONE}")
    elif uid in pending_tg:
        step = booking_step_tg.get(uid, "details")
        incoming = label_booking_reply(text, step)
        draft = draft_tg.get(uid, "")
        details = "\n".join(part for part in (draft, incoming) if part).strip()
        details = await enrich_booking_details(details)
        phone = phone_from(details) or draft_phone_tg.get(uid)
        if phone and not phone_from(details):
            details = append_phone_to_draft(details, phone)
        draft_tg[uid] = details

        missing = missing_booking_field(details)
        if missing:
            booking_step_tg[uid] = missing
            missing_labels = {
                "complaint": "описание работы/неисправности",
                "name": "имя владельца",
                "vehicle": "марку и модель автомобиля",
                "phone": "номер телефона",
            }
            lead_id = await save_lead("telegram", str(uid), message.from_user.username, details)
            if lead_id is None:
                await answer_tg(message, "Я получил данные, но не смог сохранить черновик в CRM. Проверьте PostgreSQL и отправьте сообщение ещё раз.")
                return
            needed = missing_booking_fields(details)
            await answer_tg(message, f"📝 Заявка №{lead_id} обновлена в CRM, статус: не завершена. Осталось указать: " + ", ".join(needed) + ". Номер телефона можно передать кнопкой ниже.", booking=True)
            return

        final_details = details
        lead_id = await save_lead("telegram", str(uid), message.from_user.username, final_details)
        if lead_id is None:
            log.error(
                "Telegram lead not saved: user_id=%s, db_ready=%s, complaint=%s, name=%s, vehicle=%s, phone=%s",
                uid, pool is not None, bool(complaint_from(final_details)),
                bool(owner_name_from(final_details)), bool(vehicle_from(final_details)), bool(phone_from(final_details)),
            )
            await answer_tg(
                message,
                "Все данные собраны, но сейчас не удалось сохранить заявку в CRM. "
                "Я не буду отмечать её как оформленную. Позвоните мастеру: " + PHONE,
            )
            return

        pending_tg.discard(uid)
        draft_tg.pop(uid, None)
        draft_phone_tg.pop(uid, None)
        booking_step_tg.pop(uid, None)
        who = f"@{message.from_user.username}" if message.from_user.username else str(uid)
        vehicle = vehicle_from(final_details) or "не указан"
        work = work_description_from(final_details) or "не указана"
        sent = await notify_owner(
            f"Канал: Telegram\nКлиент: {who}\nМарка/модель: {vehicle}\nВид обращения: {work}\n"
            f"Пожелание по времени: {requested_appointment_from(final_details) or 'не указано'}\n\n"
            f"{final_details}\n\nCRM: сохранено",
            lead_id=lead_id,
        )
        await answer_tg(
            message,
            "Заявка сохранена в CRM и передана мастеру. Это ещё не подтверждение записи: мастер свяжется с вами по телефону. "
            "После согласования даты вы получите подтверждение в боте." if sent
            else f"Заявка сохранена в CRM, но уведомление мастеру не доставлено. Позвоните мастеру: {PHONE}.",
        )
    else:
        await answer_tg(message, await ask_ai(text, f"tg:{uid}"))


async def max_request(method: str, path: str, *, data: dict | None = None, params: dict | None = None):
    if not MAX_TOKEN or http is None:
        raise RuntimeError("MAX token/session отсутствует")
    async with http.request(method, MAX_API + path, headers={"Authorization": MAX_TOKEN}, json=data, params=params, timeout=25) as r:
        body = await r.text()
        if r.status >= 400:
            raise RuntimeError(f"MAX API {r.status}: {body[:500]}")
        try:
            return json.loads(body) if body else {}
        except json.JSONDecodeError:
            return {}


def max_keyboard(booking: bool = False) -> list[dict[str, Any]]:
    rows = [
        [{"type": "message", "text": BOOK}, {"type": "message", "text": CALL}],
        [{"type": "message", "text": PRICE}, {"type": "message", "text": SERVICES}],
        [{"type": "message", "text": MASTER}, {"type": "message", "text": ADDRESS_BTN}],
        [{"type": "message", "text": CANCEL}],
    ]
    if booking:
        rows.append([{"type": "request_contact", "text": "📱 Поделиться телефоном"}])
    return [{"type": "inline_keyboard", "payload": {"buttons": rows}}]


async def max_send(uid: str, text: str, *, booking: bool = False, with_menu: bool = True):
    """Отправляет в MAX текст и затем пытается отправить его голосовую версию."""
    data: dict[str, Any] = {"text": text}
    if with_menu:
        data["attachments"] = max_keyboard(booking=booking)
    await max_request("POST", "/messages", params={"user_id": uid}, data=data)

    if not VOICE_ENABLED:
        log.warning("MAX voice skipped: VOICE_REPLIES_ENABLED выключен")
        return
    audio = await make_voice(text, "mp3")
    if not audio:
        log.error(
            "MAX voice skipped: SpeechKit не сформировал MP3. Проверьте YANDEX_API_KEY, "
            "YANDEX_FOLDER_ID и ошибки SpeechKit TTS в логах выше."
        )
        return
    sent = await max_send_voice(uid, audio)
    if not sent:
        log.error("MAX voice upload/send failed: MP3 generated (%s bytes), but MAX did not accept it", len(audio))



def max_info(update: dict[str, Any]):
    """Safely extracts sender, body, attachments and message ID from MAX Update."""
    msg = update.get("message") or {}
    if not isinstance(msg, dict):
        msg = {}

    body = msg.get("body") or update.get("body") or {}
    if not isinstance(body, dict):
        body = {}

    sender = msg.get("sender") or update.get("user") or update.get("sender") or {}
    if not isinstance(sender, dict):
        sender = {}

    uid = sender.get("user_id") or sender.get("id") or update.get("user_id")
    raw_text = (
        body.get("text")
        or msg.get("text")
        or msg.get("caption")
        or update.get("text")
        or ""
    )
    text = str(raw_text).strip()

    attachments = (
        body.get("attachments")
        or msg.get("attachments")
        or update.get("attachments")
        or []
    )
    if not isinstance(attachments, list):
        attachments = []

    message_id = body.get("mid") or msg.get("mid") or update.get("message_id")
    username = (
        sender.get("username")
        or sender.get("first_name")
        or sender.get("name")
    )
    return (
        str(uid) if uid is not None else None,
        username,
        text,
        attachments,
        str(message_id) if message_id else None,
    )


MAX_AUDIO_EXTENSIONS = {".aac", ".m4a", ".mp3", ".wav", ".ogg", ".opus", ".amr", ".3gp", ".flac"}


def is_max_audio_attachment(attachment: dict[str, Any]) -> bool:
    """Recognizes native MAX audio attachments and audio files sent via the paperclip."""
    kind = str(attachment.get("type") or "").lower()
    if kind in {"audio", "voice"}:
        return True
    if kind != "file":
        return False
    payload = attachment.get("payload") or {}
    if not isinstance(payload, dict):
        payload = {}
    filename = str(payload.get("filename") or attachment.get("filename") or "").lower()
    mime = str(
        payload.get("mime_type")
        or payload.get("content_type")
        or attachment.get("mime_type")
        or attachment.get("content_type")
        or ""
    ).lower()
    extension = os.path.splitext(filename)[1]
    return mime.startswith("audio/") or extension in MAX_AUDIO_EXTENSIONS


def max_contact_phone(attachments: list[dict[str, Any]]) -> str | None:
    """Возвращает телефон MAX только после проверки подписи request_contact."""
    if not MAX_TOKEN:
        return None
    for attachment in attachments or []:
        if attachment.get("type") != "contact":
            continue
        payload = attachment.get("payload") or {}
        vcf = str(payload.get("vcf_info") or "")
        received_hash = str(payload.get("hash") or "").strip().lower()
        if not vcf or not received_hash:
            log.warning("Контакт MAX без hash: запросим номер вручную")
            continue
        # MAX предписывает считать HMAC по vcf_info с реальными переносами строк.
        vcf = vcf.replace(r"\r\n", "\r\n").replace(r"\n", "\n")
        expected_hash = hmac.new(
            MAX_TOKEN.encode("utf-8"), vcf.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected_hash, received_hash):
            log.warning("Не прошла проверка подписи контакта MAX")
            continue
        phone = phone_from(vcf)
        if phone:
            return phone
    return None


async def process_max(update: dict[str, Any]):
    uid, username, text, attachments, message_id = max_info(update)
    if not uid:
        if update.get("update_type") == "message_created" and not update.get("message"):
            log.error(
                "MAX прислал пустой message_created без message/user_id/chat_id. "
                "Такое событие не содержит аудио и не может быть восстановлено Bot API; "
                "попросите клиента отправить аудио как файл. Поля события: %s",
                sorted(update.keys()),
            )
        else:
            log.warning("MAX update без user_id: %s", str(update)[:400])
        return

    if not any(is_max_audio_attachment(item) for item in attachments) and message_id:
        log.info("MAX message_created без аудиовложений в webhook; проверяю сообщение %s через API", message_id)
        try:
            details = await max_request("GET", f"/messages/{message_id}")
            message_data = details.get("message") or details
            details_body = message_data.get("body") or message_data
            attachments = details_body.get("attachments") or message_data.get("attachments") or attachments
        except Exception:
            log.exception("Не удалось повторно получить вложения MAX")
    if update.get("update_type") == "message_created":
        audio_meta = []
        for item in attachments:
            if is_max_audio_attachment(item):
                payload = item.get("payload") or {}
                if not isinstance(payload, dict):
                    payload = {}
                audio_meta.append({
                    "type": item.get("type"),
                    "url_present": bool(max_audio_attachment_url(item)),
                    "token_present": bool(payload.get("token")),
                    "payload_keys": sorted(payload.keys()),
                    "duration": item.get("duration") or payload.get("duration"),
                    "size": item.get("size") or payload.get("size"),
                })
        log.info(
            "MAX message_created received: user_id=%s, message_id=%s, text_present=%s, audio=%s",
            uid, message_id, bool(text), audio_meta,
        )

    phone_from_contact = max_contact_phone(attachments)
    recognized_from_audio = False
    if not text:
        audio_attachment = next(
            (item for item in (attachments or []) if is_max_audio_attachment(item)),
            None,
        )
        if audio_attachment:
            audio_payload = audio_attachment.get("payload") or {}
            if not isinstance(audio_payload, dict):
                audio_payload = {}
            duration = audio_attachment.get("duration") or audio_payload.get("duration")
            if isinstance(duration, (int, float)) and duration > 30:
                await max_send(uid, "Голосовое сообщение должно быть не длиннее 30 секунд. Отправьте его частями или напишите текстом.")
                return
            # Расшифровка MAX — только дополнительная гипотеза: сначала проверяем само аудио через SpeechKit.
            platform_transcription = str(
                audio_attachment.get("transcription")
                or audio_payload.get("transcription")
                or ""
            ).strip()
            audio = await download_max_voice(attachments, message_id=message_id)
            if audio:
                text = await recognize_speech(
                    audio,
                    "MAX",
                    reference_transcription=platform_transcription or None,
                ) or ""
            else:
                text = await reconcile_voice_transcripts([platform_transcription], "MAX-platform-fallback") if platform_transcription else ""
                if text:
                    log.warning("Для MAX не удалось получить исходное аудио; использована только расшифровка платформы")
            if not text:
                await max_send(
                    uid,
                    "Не получилось прочитать голосовое сообщение. Попробуйте отправить короткую запись ещё раз "
                    "(до 30 секунд и 1 МБ) или прикрепите её через скрепку как аудиофайл. Также можно написать текстом."
                )
                return
            recognized_from_audio = True

    if uid not in pending_max:
        saved_draft = await load_incomplete_lead("max", uid)
        if saved_draft:
            pending_max.add(uid)
            draft_max[uid] = saved_draft
            booking_step_max[uid] = missing_booking_field(saved_draft) or "details"
            log.info("Восстановлен черновик MAX: user_id=%s", uid)

    if text in {"/start", "Начать", "Старт"}:
        await max_send(uid, "Здравствуйте! Это Din Auto RVK 🚗\nВыберите действие или задайте вопрос.")
    elif text in {"Отмена", "0"}:
        await cancel_incomplete_lead("max", uid)
        pending_max.discard(uid)
        draft_max.pop(uid, None)
        draft_phone_max.pop(uid, None)
        booking_step_max.pop(uid, None)
        await max_send(uid, "Заполнение отменено.")
    elif uid not in pending_max and (recognized_from_audio or text in {"1", BOOK, MASTER, "Записаться"} or is_booking_intent(text) or looks_like_service_request(text)):
        log.info("MAX booking flow started: user_id=%s, voice=%s", uid, recognized_from_audio)
        pending_max.add(uid)
        draft_phone_max.pop(uid, None)
        draft = text.strip() if recognized_from_audio or is_booking_intent(text) or looks_like_service_request(text) else ""
        if draft:
            draft = await enrich_booking_details(draft)
        draft_max[uid] = draft
        missing = missing_booking_field(draft)
        booking_step_max[uid] = missing or "details"
        if draft:
            lead_id = await save_lead("max", uid, username, draft)
            if lead_id is None:
                await max_send(uid, "Я распознал сообщение, но не смог сохранить заявку в CRM. Проверьте подключение PostgreSQL. Пока не отмечаю заявку как оформленную.", booking=True)
                return
            if missing:
                await notify_owner(
                    f"Черновая заявка №{lead_id} — требуется уточнение данных\nКанал: MAX\nКлиент: {username or uid}\n"
                    f"Имя: {owner_name_from(draft) or 'не указано'}\nАвтомобиль: {vehicle_from(draft) or 'не указан'}\n"
                    f"Вид обращения: {work_description_from(draft) or 'не определён'}\n"
                    f"Пожелание по времени: {requested_appointment_from(draft) or 'не указано'}\n\n"
                    f"Исходное сообщение: {draft}\n\nCRM: черновик сохранён, подтверждать запись пока нельзя"
                )
                needed = ", ".join(missing_booking_fields(draft))
                await max_send(uid, f"📝 Черновая заявка №{lead_id} уже сохранена в CRM. Для завершения нужны: {needed}. Можно прислать всё одним сообщением или голосом.", booking=True)
            else:
                pending_max.discard(uid)
                draft_max.pop(uid, None)
                sent = await notify_owner(
                    f"Канал: MAX\nКлиент: {username or uid}\nМарка/модель: {vehicle_from(draft)}\n"
                    f"Вид обращения: {work_description_from(draft) or 'не определено'}\n"
                    f"Пожелание по времени: {requested_appointment_from(draft) or 'не указано'}\n\n{draft}\n\nCRM: сохранено",
                    lead_id=lead_id,
                )
                await max_send(uid, "Заявка сохранена в CRM и передана мастеру. Это ещё не подтверждение записи: мастер свяжется с вами по телефону." if sent else f"Заявка сохранена в CRM, но уведомление мастеру не доставлено. Позвоните мастеру: {PHONE}.", booking=True)
        else:
            await max_send(uid, booking_prompt(), booking=True)
    elif text in {"2", CALL, "Позвонить"}:
        await max_send(uid, f"Позвонить мастеру: {PHONE}")
    elif text in {"3", PRICE, "Прайс"}:
        await max_send(uid, PRICE_TEXT)
    elif text in {"4", SERVICES, "Услуги"}:
        await max_send(uid, SERVICES_TEXT)
    elif text in {"5", ADDRESS_BTN, "Адрес"}:
        await max_send(uid, f"Адрес: {ADDRESS}\nТелефон: {PHONE}")
    elif uid in pending_max:
        step = booking_step_max.get(uid, "details")
        incoming = label_booking_reply(text, step)
        if phone_from_contact:
            contact_line = f"Телефон: {phone_from_contact}"
            incoming = "\n".join(part for part in (incoming, contact_line) if part)
        draft = draft_max.get(uid, "")
        details = "\n".join(part for part in (draft, incoming) if part).strip()
        details = await enrich_booking_details(details)
        phone = phone_from(details) or phone_from_contact or draft_phone_max.get(uid)
        if phone and not phone_from(details):
            details = append_phone_to_draft(details, phone)
        draft_max[uid] = details

        missing = missing_booking_field(details)
        if missing:
            booking_step_max[uid] = missing
            missing_labels = {
                "complaint": "описание работы/неисправности",
                "name": "имя владельца",
                "vehicle": "марку и модель автомобиля",
                "phone": "номер телефона",
            }
            lead_id = await save_lead("max", uid, username, details)
            if lead_id is None:
                await max_send(uid, "Я получил данные, но не смог сохранить черновик в CRM. Проверьте PostgreSQL и отправьте сообщение ещё раз.", booking=True)
                return
            needed = missing_booking_fields(details)
            await max_send(
                uid,
                f"📝 Заявка №{lead_id} обновлена в CRM, статус: не завершена. Осталось указать: " + ", ".join(needed) + ". Можно отправить всё одним сообщением или голосом.",
                booking=True,
            )
            return

        final_details = details
        lead_id = await save_lead("max", uid, username, final_details)
        if lead_id is None:
            log.error(
                "MAX lead not saved: user_id=%s, db_ready=%s, complaint=%s, name=%s, vehicle=%s, phone=%s",
                uid, pool is not None, bool(complaint_from(final_details)),
                bool(owner_name_from(final_details)), bool(vehicle_from(final_details)), bool(phone_from(final_details)),
            )
            await max_send(
                uid,
                "Все данные собраны, но сейчас не удалось сохранить заявку в CRM. "
                "Я не буду отмечать её как оформленную. Позвоните мастеру: " + PHONE,
            )
            return

        pending_max.discard(uid)
        draft_max.pop(uid, None)
        draft_phone_max.pop(uid, None)
        booking_step_max.pop(uid, None)
        vehicle = vehicle_from(final_details) or "не указан"
        work = work_description_from(final_details) or "не указана"
        sent = await notify_owner(
            f"Канал: MAX\nКлиент: {username or uid}\nМарка/модель: {vehicle}\nВид обращения: {work}\n"
            f"Пожелание по времени: {requested_appointment_from(final_details) or 'не указано'}\n\n"
            f"{final_details}\n\nCRM: сохранено",
            lead_id=lead_id,
        )
        await max_send(
            uid,
            "Заявка сохранена в CRM и передана мастеру. Это ещё не подтверждение записи: мастер свяжется с вами по телефону. "
            "После согласования даты вы получите подтверждение в боте." if sent
            else f"Заявка сохранена в CRM, но уведомление мастеру не доставлено. Позвоните мастеру: {PHONE}.",
        )
    else:
        answer = await ask_ai(text, f"max:{uid}")
        visible_answer = f"📝 Распознал: {text}\n\n{answer}" if recognized_from_audio else answer
        await max_send(uid, visible_answer)


async def webhook(request: web.Request):
    if MAX_WEBHOOK_SECRET:
        secret = request.headers.get("X-Max-Bot-Api-Secret") or request.headers.get("X-Webhook-Secret") or request.query.get("secret", "")
        if secret != MAX_WEBHOOK_SECRET:
            return web.Response(status=403, text="forbidden")
    try:
        update = await request.json()
        asyncio.create_task(process_max(update))
        return web.json_response({"ok": True})
    except Exception:
        log.exception("Ошибка MAX webhook")
        return web.Response(status=400, text="bad request")


# ========================= WEB CRM PANEL =========================
CRM_COOKIE = "din_auto_rvk_crm"
CRM_SESSION_TTL = 8 * 60 * 60


def crm_e(value: Any) -> str:
    """HTML-escape untrusted database values before rendering them in the CRM."""
    return html.escape("—" if value is None or value == "" else str(value), quote=True)


def crm_input_value(value: Any) -> str:
    """Escape a value for an editable input; unlike crm_e, None becomes an empty field."""
    return html.escape("" if value is None else str(value), quote=True)


def crm_km(value: Any) -> str:
    return crm_e(f"{value} км" if value is not None else "—")


def crm_money(value: Any) -> str:
    return crm_e(f"{value:.2f} ₽" if value is not None else "—")


def crm_date(value: Any) -> str:
    if value is None:
        return "—"
    if hasattr(value, "strftime"):
        return value.strftime("%d.%m.%Y")
    return str(value)


def crm_datetime(value: Any) -> str:
    if value is None:
        return "—"
    if hasattr(value, "strftime"):
        return value.astimezone().strftime("%d.%m.%Y %H:%M") if getattr(value, "tzinfo", None) else value.strftime("%d.%m.%Y %H:%M")
    return str(value)


def crm_appointment(value: Any) -> str:
    """Format appointment date/time while preserving older free-text values."""
    if value is None or value == "":
        return "—"
    raw = str(value).strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(raw, fmt)
            return parsed.strftime("%d.%m.%Y %H:%M" if "%H" in fmt else "%d.%m.%Y")
        except ValueError:
            continue
    return raw


def crm_html_response(body: str, status: int = 200) -> web.Response:
    return web.Response(
        text=body,
        content_type="text/html",
        status=status,
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, private",
            "Pragma": "no-cache",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "same-origin",
        },
    )


def crm_cookie_signature(payload: str) -> str:
    # Password rotation invalidates all existing sessions.
    secret = (os.getenv("CRM_SESSION_SECRET") or os.getenv("CRM_PANEL_PASSWORD") or BOT_TOKEN).encode("utf-8")
    return hmac.new(secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()


def crm_make_session() -> str:
    expires = int(time.time()) + CRM_SESSION_TTL
    payload = f"{expires}.{secrets.token_urlsafe(18)}"
    return f"{payload}.{crm_cookie_signature(payload)}"


def crm_session_valid(request: web.Request) -> bool:
    if not os.getenv("CRM_PANEL_PASSWORD", "").strip():
        return False
    token = request.cookies.get(CRM_COOKIE, "")
    try:
        expires_text, nonce, signature = token.split(".", 2)
        payload = f"{expires_text}.{nonce}"
        if int(expires_text) < int(time.time()):
            return False
        expected = crm_cookie_signature(payload)
        return hmac.compare_digest(signature, expected)
    except (ValueError, TypeError):
        return False


def crm_csrf_token(request: web.Request) -> str:
    """Session-bound CSRF token for every state-changing CRM form."""
    session_cookie = request.cookies.get(CRM_COOKIE, "")
    return crm_cookie_signature("csrf:" + session_cookie)


def crm_csrf_field(request: web.Request) -> str:
    return f'<input type="hidden" name="_csrf" value="{crm_e(crm_csrf_token(request))}">'


def crm_csrf_valid(request: web.Request, data: Any) -> bool:
    supplied = str(data.get("_csrf", ""))
    expected = crm_csrf_token(request)
    return bool(supplied) and hmac.compare_digest(supplied, expected)


def crm_delete_form(request: web.Request, action: str, confirmation: str, label: str = "Удалить") -> str:
    """Render a CSRF-protected POST form with an explicit browser confirmation."""
    safe_confirmation = html.escape(confirmation, quote=True)
    return (
        f'<form class="inline-form" method="post" action="{crm_e(action)}" '
        f"onsubmit='return confirm(&quot;{safe_confirmation}&quot;)'>"
        f'{crm_csrf_field(request)}<button type="submit" class="btn-danger">{crm_e(label)}</button></form>'
    )


def crm_form_error(title: str, message: str, back_url: str, status: int = 400) -> web.Response:
    content = (
        f'<h1>{crm_e(title)}</h1><div class="notice">{crm_e(message)}</div>'
        f'<a class="btn btn-light" href="{crm_e(back_url)}">Вернуться назад</a>'
    )
    return crm_html_response(crm_layout(title, content), status=status)


def crm_date_input(value: Any) -> str:
    if value is None or value == "":
        return ""
    if hasattr(value, "isoformat"):
        return value.isoformat()
    text = str(value).strip()
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        return ""


def crm_parse_optional_date(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError("Выберите корректную дату в календаре.")


def crm_parse_optional_amount(value: Any) -> Decimal | None:
    text = str(value or "").strip().replace("₽", "").replace(" ", "").replace(",", ".")
    if not text:
        return None
    try:
        amount = Decimal(text).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        raise ValueError("Укажите корректную стоимость, например 4500 или 4500,50.")
    if not amount.is_finite() or amount < 0 or amount > Decimal("9999999999.99"):
        raise ValueError("Стоимость должна быть от 0 до 9 999 999 999,99 ₽.")
    return amount


def crm_layout(title: str, content: str, active: str = "") -> str:
    nav_items = [
        ("/crm", "Обзор", "home"),
        ("/crm/clients", "Клиенты", "clients"),
        ("/crm/booking", "➕ Новая запись", "booking"),
        ("/crm/leads", "Заявки", "leads"),
        ("/crm/maintenance", "Следующее ТО", "maintenance"),
    ]
    nav = "".join(
        f'<a class="nav-link {"active" if key == active else ""}" href="{url}">{label}</a>'
        for url, label, key in nav_items
    )
    return f'''<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{crm_e(title)} — Din Auto RVK</title>
<style>
:root{{--bg:#f4f6f8;--card:#fff;--ink:#17212b;--muted:#667482;--line:#e4e9ee;--accent:#183b56;--accent2:#245b7a;--green:#e8f5ed;--amber:#fff3d8;--red:#fdeaea}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 Arial,Helvetica,sans-serif}}
a{{color:var(--accent2);text-decoration:none}}a:hover{{text-decoration:underline}}
.top{{background:#102b40;color:#fff;padding:16px 22px;display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap}}
.brand{{font-size:19px;font-weight:700;letter-spacing:.2px}}.brand small{{display:block;color:#b8c9d5;font-size:12px;font-weight:400}}
.nav{{display:flex;gap:8px;flex-wrap:wrap}}.nav-link{{padding:8px 12px;border-radius:8px;color:#dce7ee}}.nav-link:hover,.nav-link.active{{background:#244b66;color:#fff;text-decoration:none}}
.wrap{{max-width:1180px;margin:26px auto;padding:0 18px 40px}}h1{{font-size:27px;margin:0 0 18px}}h2{{font-size:18px;margin:0 0 14px}}h3{{font-size:16px;margin:0 0 10px}}
.muted{{color:var(--muted)}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px;margin:16px 0 22px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:13px;padding:17px;box-shadow:0 2px 8px #152b3b08}}
.stat{{font-size:30px;font-weight:700;margin-top:4px}}.toolbar{{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin:14px 0}}
input,select,textarea{{font:inherit;padding:10px 11px;border:1px solid #cfd8df;border-radius:8px;background:#fff;color:var(--ink);max-width:100%}}
input:focus,select:focus,textarea:focus{{outline:2px solid #b9d5e5;border-color:#6c9db8}}
button,.btn{{display:inline-block;border:0;border-radius:8px;background:var(--accent);color:#fff;padding:10px 15px;font:inherit;cursor:pointer}}
button:hover,.btn:hover{{background:var(--accent2);text-decoration:none}}.btn-light{{background:#eaf0f4;color:var(--ink)}}.btn-light:hover{{background:#dce6ed}}.btn-danger{{background:#a52b2b;color:#fff}}.btn-danger:hover{{background:#842020}}.btn-booking{{background:#16734a;color:#fff;font-weight:700}}.btn-booking:hover{{background:#105d3b}}.inline-form{{display:inline-block;margin:0 0 0 5px}}
.search{{display:flex;gap:8px;flex:1;min-width:250px}}.search input{{flex:1;min-width:150px}}
table{{width:100%;border-collapse:collapse;font-size:14px}}th,td{{padding:11px 10px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}}th{{font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);background:#f8fafb}}
.table-wrap{{overflow-x:auto}}.pill{{display:inline-block;border-radius:20px;padding:3px 9px;font-size:12px;background:#edf1f4}}.pill.green{{background:var(--green)}}.pill.amber{{background:var(--amber)}}.pill.red{{background:var(--red)}}
.form-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:10px}}.form-grid label{{display:flex;flex-direction:column;gap:5px;font-size:13px;color:var(--muted)}}
.form-actions{{margin-top:12px;display:flex;gap:8px;align-items:center;flex-wrap:wrap}}.section{{margin-top:18px}}.details{{white-space:pre-wrap;overflow-wrap:anywhere}}
.login{{max-width:420px;margin:8vh auto;padding:22px}}.login input{{width:100%;margin:8px 0 14px}}.notice{{padding:12px 14px;border-radius:9px;background:#eef5fa;margin:12px 0}}.empty{{padding:22px;text-align:center;color:var(--muted)}}
@media(max-width:650px){{.wrap{{padding:0 12px 26px;margin:17px auto}}h1{{font-size:23px}}th,td{{padding:9px 7px}}.stat{{font-size:25px}}}}
</style></head><body>
<header class="top"><div class="brand">DIN AUTO RVK<small>CRM · управление автосервисом</small></div><nav class="nav">{nav}<a class="nav-link" href="/crm/logout">Выйти</a></nav></header>
<main class="wrap">{content}</main></body></html>'''


def crm_login_page(error: str = "") -> str:
    if not os.getenv("CRM_PANEL_PASSWORD", "").strip():
        message = '<div class="notice">Панель ещё не настроена. Добавьте в Railway переменную <b>CRM_PANEL_PASSWORD</b> с надёжным паролем, затем перезапустите сервис.</div>'
        form = ""
    else:
        message = f'<div class="notice" style="background:#fdeaea">{crm_e(error)}</div>' if error else ""
        form = '<form method="post" action="/crm/login"><label for="password">Пароль доступа</label><input id="password" name="password" type="password" autocomplete="current-password" required><button type="submit">Войти в CRM</button></form>'
    return f'''<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Вход — Din Auto RVK</title>
<style>body{{margin:0;background:#f1f4f6;color:#17212b;font:16px Arial,sans-serif}}.login{{max-width:420px;margin:9vh auto;background:#fff;padding:28px;border-radius:15px;box-shadow:0 8px 30px #102b4015}}h1{{margin:0 0 5px}}p{{color:#667482}}label{{display:block;margin-top:18px;color:#667482}}input{{width:100%;padding:12px;border:1px solid #ccd6de;border-radius:8px;box-sizing:border-box;margin:7px 0 16px;font-size:16px}}button{{padding:12px 18px;background:#183b56;color:#fff;border:0;border-radius:8px;font-size:16px;cursor:pointer}}.notice{{padding:12px;background:#eef5fa;border-radius:8px;line-height:1.5}}</style></head>
<body><main class="login"><h1>DIN AUTO RVK</h1><p>Вход в панель управления автосервисом</p>{message}{form}</main></body></html>'''


async def crm_require_auth(request: web.Request) -> web.Response | None:
    if not crm_session_valid(request):
        raise web.HTTPFound("/crm/login")
    if pool is None:
        return crm_html_response(crm_layout("CRM недоступна", '<div class="card">Нет подключения к PostgreSQL. Проверьте DATABASE_URL в Railway.</div>'), status=503)
    return None


async def crm_login(request: web.Request) -> web.Response:
    if request.method == "GET":
        if crm_session_valid(request):
            raise web.HTTPFound("/crm")
        return crm_html_response(crm_login_page())
    data = await request.post()
    configured = os.getenv("CRM_PANEL_PASSWORD", "").strip()
    supplied = str(data.get("password", ""))
    if not configured:
        return crm_html_response(crm_login_page(), status=503)
    if not hmac.compare_digest(supplied.encode("utf-8"), configured.encode("utf-8")):
        await asyncio.sleep(0.6)
        return crm_html_response(crm_login_page("Неверный пароль. Попробуйте ещё раз."), status=401)
    response = web.HTTPSeeOther("/crm")
    response.set_cookie(CRM_COOKIE, crm_make_session(), max_age=CRM_SESSION_TTL,
                        httponly=True, secure=True, samesite="Strict", path="/crm")
    raise response


async def crm_logout(request: web.Request) -> web.Response:
    response = web.HTTPSeeOther("/crm/login")
    response.del_cookie(CRM_COOKIE, path="/crm", secure=True, httponly=True, samesite="Strict")
    raise response


async def crm_dashboard(request: web.Request) -> web.Response:
    denied = await crm_require_auth(request)
    if denied:
        return denied
    async with pool.acquire() as c:
        customers_count = await c.fetchval("SELECT COUNT(*) FROM customers")
        vehicles_count = await c.fetchval("SELECT COUNT(*) FROM vehicles")
        leads_count = await c.fetchval("SELECT COUNT(*) FROM leads")
        new_count = await c.fetchval("SELECT COUNT(*) FROM leads WHERE status IN ('new','incomplete')")
        work_count = await c.fetchval("SELECT COUNT(*) FROM work_orders")
        upcoming_count = await c.fetchval("SELECT COUNT(*) FROM vehicles WHERE next_service_date BETWEEN CURRENT_DATE AND CURRENT_DATE + 30")
        recent = await c.fetch("""SELECT l.id,l.platform,l.status,l.complaint,l.service_name,l.created_at,c.id customer_id,c.name,c.phone
            FROM leads l JOIN customers c ON c.id=l.customer_id ORDER BY l.created_at DESC LIMIT 8""")
        upcoming = await c.fetch("""SELECT v.id,v.make_model,v.next_service_date,c.id customer_id,c.name,c.phone
            FROM vehicles v JOIN customers c ON c.id=v.customer_id
            WHERE v.next_service_date IS NOT NULL ORDER BY v.next_service_date ASC LIMIT 8""")
    stats = "".join(f'<div class="card"><div class="muted">{label}</div><div class="stat">{value or 0}</div></div>' for label, value in [
        ("Клиенты", customers_count), ("Автомобили", vehicles_count), ("Заявки", leads_count),
        ("Новые заявки", new_count), ("Выполненные работы", work_count), ("ТО в ближайшие 30 дней", upcoming_count)])
    if recent:
        rows = "".join(
            f'<tr><td><a href="/crm/client/{r["customer_id"]}">#{r["id"]}</a></td><td>{crm_e(r["name"])}</td>'
            f'<td>{crm_e(r["phone"])}</td><td>{crm_e(r["service_name"] or r["complaint"])}</td>'
            f'<td>{crm_e(r["platform"])}</td><td>{crm_datetime(r["created_at"])}</td><td>{crm_e(r["status"])}</td></tr>' for r in recent)
        recent_html = f'<div class="table-wrap"><table><thead><tr><th>Заявка</th><th>Клиент</th><th>Телефон</th><th>Обращение</th><th>Канал</th><th>Дата</th><th>Статус</th></tr></thead><tbody>{rows}</tbody></table></div>'
    else:
        recent_html = '<div class="empty">Заявок пока нет.</div>'
    if upcoming:
        rows = "".join(
            f'<tr><td><a href="/crm/client/{r["customer_id"]}">{crm_e(r["name"])}</a></td><td>{crm_e(r["phone"])}</td>'
            f'<td>{crm_e(r["make_model"])}</td><td>{crm_date(r["next_service_date"])}</td></tr>' for r in upcoming)
        upcoming_html = f'<div class="table-wrap"><table><thead><tr><th>Клиент</th><th>Телефон</th><th>Автомобиль</th><th>Следующее ТО</th></tr></thead><tbody>{rows}</tbody></table></div>'
    else:
        upcoming_html = '<div class="empty">Даты следующего ТО пока не указаны.</div>'
    content = f'''<h1>Обзор автосервиса</h1><form class="toolbar" method="get" action="/crm/clients"><div class="search"><input name="q" placeholder="Найти клиента по имени, телефону или автомобилю"><button>Найти клиента</button></div></form>
    <section class="grid">{stats}</section><section class="card section"><h2>Последние заявки</h2>{recent_html}<div class="form-actions"><a class="btn btn-light" href="/crm/leads">Все заявки</a></div></section>
    <section class="card section"><h2>Ближайшее обслуживание</h2>{upcoming_html}<div class="form-actions"><a class="btn btn-light" href="/crm/maintenance">Все даты ТО</a></div></section>'''
    return crm_html_response(crm_layout("Обзор", content, "home"))


async def crm_clients(request: web.Request) -> web.Response:
    denied = await crm_require_auth(request)
    if denied:
        return denied
    q = (request.query.get("q") or "").strip()[:100]
    pattern = f"%{q}%"
    async with pool.acquire() as c:
        rows = await c.fetch("""SELECT c.id,c.name,c.phone,c.updated_at,v.make_model,v.plate_number,v.mileage_km,v.status,v.next_service_date
            FROM customers c LEFT JOIN LATERAL
            (SELECT make_model,plate_number,mileage_km,status,next_service_date FROM vehicles WHERE customer_id=c.id ORDER BY id DESC LIMIT 1) v ON TRUE
            WHERE ($1='' OR COALESCE(c.name,'') ILIKE $2 OR COALESCE(c.phone,'') ILIKE $2
              OR COALESCE(c.phone_normalized,'') ILIKE $2 OR COALESCE(v.make_model,'') ILIKE $2
              OR COALESCE(v.plate_number,'') ILIKE $2)
            ORDER BY c.updated_at DESC LIMIT 200""", q, pattern)
    rows_html = "".join(
        f'<tr><td><a href="/crm/client/{r["id"]}">#{r["id"]} · {crm_e(r["name"])}</a></td>'
        f'<td>{crm_e(r["phone"])}</td><td>{crm_e(r["make_model"])}</td><td>{crm_e(r["plate_number"] or "—")}</td>'
        f'<td>{crm_km(r["mileage_km"])}</td>'
        f'<td>{crm_e(r["status"])}</td><td>{crm_date(r["next_service_date"])}</td><td>{crm_datetime(r["updated_at"])}</td>'
        f'<td><a class="btn btn-booking" href="/crm/client/{r["id"]}/booking">📅 Записать клиента</a>'
        f'{crm_delete_form(request, f"/crm/client/{r["id"]}/delete", "Удалить карточку клиента вместе с автомобилями, заявками и историей работ? Это действие нельзя отменить.")}</td></tr>' for r in rows)
    if not rows:
        rows_html = '<tr><td colspan="9" class="empty">Клиенты не найдены.</td></tr>'
    deleted_notice = '<div class="notice">Карточка клиента и связанные записи удалены.</div>' if request.query.get("deleted") == "1" else ""
    content = f'''{deleted_notice}<div class="toolbar"><h1>Клиенты</h1><a class="btn btn-booking" href="/crm/booking">➕ Прямая запись клиента</a></div><div class="toolbar"><form class="search" method="get" action="/crm/clients"><input name="q" value="{crm_e(q if q else "")}" placeholder="Имя, телефон, автомобиль или госномер"><button>Поиск</button></form><span class="muted">Показано: {len(rows)} (максимум 200)</span></div>
    <div class="card table-wrap"><table><thead><tr><th>Клиент</th><th>Телефон</th><th>Автомобиль</th><th>Госномер</th><th>Пробег</th><th>Статус авто</th><th>Следующее ТО</th><th>Обновлён</th><th>Действие</th></tr></thead><tbody>{rows_html}</tbody></table></div>'''
    return crm_html_response(crm_layout("Клиенты", content, "clients"))


CRM_VEHICLE_STATUSES = (
    "🟡 Записано",
    "🔵 Принято",
    "🟠 На диагностике",
    "🔧 В ремонте",
    "🟣 Ожидает запчасти",
    "🟢 Готов",
    "⚪ Выдан",
)


def crm_vehicle_status_select(name: str = "status", selected: str | None = None) -> str:
    """Render the fixed vehicle-workflow status selector."""
    current = selected if selected in CRM_VEHICLE_STATUSES else CRM_VEHICLE_STATUSES[0]
    options = "".join(
        f'<option value="{crm_e(value)}"{" selected" if value == current else ""}>{crm_e(value)}</option>'
        for value in CRM_VEHICLE_STATUSES
    )
    return f'<select name="{crm_e(name)}" required>{options}</select>'


CRM_VEHICLE_MODELS = {
    "Lada": ["Granta", "Vesta", "Largus", "Niva Legend", "Niva Travel", "Priora", "Kalina", "XRAY", "2107", "2110", "2112", "2114", "2115"],
    "ВАЗ": ["Granta", "Vesta", "Largus", "Niva", "Priora", "Kalina", "2110", "2112", "2114", "2107"],
    "Лада": ["Granta", "Vesta", "Largus", "Niva", "Priora", "Kalina", "XRAY"],
    "Toyota": ["Camry", "Corolla", "RAV4", "Land Cruiser", "Land Cruiser Prado", "Avensis", "Auris", "Hilux", "Highlander", "Yaris"],
    "Kia": ["Rio", "Ceed", "Cerato", "Optima", "K5", "Sportage", "Sorento", "Soul", "Seltos", "Mohave"],
    "Hyundai": ["Solaris", "Elantra", "i30", "Sonata", "Tucson", "Santa Fe", "Creta", "ix35", "Accent", "Palisade"],
    "Renault": ["Logan", "Sandero", "Duster", "Kaptur", "Megane", "Fluence", "Koleos", "Symbol"],
    "Volkswagen": ["Polo", "Golf", "Passat", "Jetta", "Tiguan", "Touareg", "Transporter", "Caddy"],
    "Nissan": ["Almera", "Qashqai", "X-Trail", "Juke", "Teana", "Terrano", "Pathfinder", "Note"],
    "Chevrolet": ["Niva", "Cruze", "Lacetti", "Aveo", "Cobalt", "Captiva", "Orlando", "Tahoe"],
    "Ford": ["Focus", "Mondeo", "Fusion", "Kuga", "Explorer", "Fiesta", "Transit", "Ecosport"],
    "Mazda": ["3", "6", "CX-5", "CX-7", "CX-9", "Demio", "MPV"],
    "Mitsubishi": ["Lancer", "Outlander", "Pajero", "ASX", "Galant", "L200", "Eclipse Cross"],
    "Honda": ["Civic", "Accord", "CR-V", "Fit", "Pilot", "Jazz", "HR-V"],
    "BMW": ["1 Series", "3 Series", "5 Series", "7 Series", "X1", "X3", "X5", "X6"],
    "Mercedes-Benz": ["A-Class", "C-Class", "E-Class", "S-Class", "GLA", "GLC", "GLE", "GLS", "Sprinter"],
    "Audi": ["A3", "A4", "A6", "A8", "Q3", "Q5", "Q7", "Q8"],
    "Skoda": ["Octavia", "Rapid", "Superb", "Fabia", "Kodiaq", "Karoq", "Yeti"],
    "Chery": ["Tiggo 4", "Tiggo 7", "Tiggo 8", "Arrizo 8", "Tiggo 2", "Tiggo 5"],
    "Haval": ["Jolion", "F7", "F7x", "H6", "H9", "Dargo", "M6"],
    "Geely": ["Coolray", "Atlas", "Atlas Pro", "Monjaro", "Emgrand", "Okavango"],
    "ГАЗ": ["ГАЗель", "Соболь", "Волга", "Next", "Бизнес"],
    "УАЗ": ["Патриот", "Пикап", "Хантер", "Буханка", "Профи"],
    "Opel": ["Astra", "Corsa", "Insignia", "Zafira", "Vectra", "Mokka"],
    "Peugeot": ["206", "207", "208", "301", "308", "408", "4008", "Partner"],
    "Citroen": ["C4", "C5", "Berlingo", "C3", "DS4"],
    "Subaru": ["Forester", "Outback", "Impreza", "Legacy", "XV"],
    "Lexus": ["RX", "NX", "ES", "GX", "LX", "IS"],
    "Volvo": ["S60", "S80", "XC60", "XC90", "V40", "V70"],
    "Suzuki": ["SX4", "Vitara", "Grand Vitara", "Jimny", "Swift"],
    "Daewoo": ["Matiz", "Nexia", "Gentra", "Lanos", "Espero"],
    "Ravon": ["R2", "R3", "R4", "Nexia R3"],
    "Omoda": ["C5", "S5", "C7"],
    "Exeed": ["LX", "TXL", "VX", "RX"],
    "Jaecoo": ["J7", "J8"],
    "Jetour": ["Dashing", "X70", "X90", "T2"],
    "Tank": ["300", "500", "700"],
    "Great Wall": ["Hover H3", "Hover H5", "Poer", "Wingle"],
    "BYD": ["F3", "Song", "Qin", "Han", "Tang", "Yuan"],
    "Dongfeng": ["AX7", "DFM 580", "Rich"],
}
CRM_VEHICLE_MAKES = tuple(CRM_VEHICLE_MODELS.keys())


def crm_split_vehicle_make_model(value: Any) -> tuple[str, str]:
    """Split a legacy combined make/model label for the edit form."""
    text = str(value or "").strip()
    if not text:
        return "", ""
    for make in sorted(CRM_VEHICLE_MAKES, key=len, reverse=True):
        if text.casefold().startswith(make.casefold() + " "):
            return make, text[len(make):].strip()
        if text.casefold() == make.casefold():
            return make, ""
    parts = text.split(maxsplit=1)
    if len(parts) == 1:
        return text, ""
    return parts[0], parts[1]


def crm_vehicle_picker(prefix: str, selected_make: str = "", selected_model: str = "") -> str:
    """Render separate make/model dropdowns with custom values for rare vehicles."""
    make_is_custom = selected_make == "__custom__" or (selected_make and selected_make not in CRM_VEHICLE_MODELS)
    make_value = "__custom__" if make_is_custom else selected_make
    model_value = selected_model
    make_options = '<option value="">— Выберите марку —</option>' + "".join(
        f'<option value="{crm_e(make)}"{" selected" if make == make_value else ""}>{crm_e(make)}</option>'
        for make in CRM_VEHICLE_MAKES
    ) + f'<option value="__custom__"{" selected" if make_is_custom else ""}>Другая марка</option>'
    catalog_json = json.dumps(CRM_VEHICLE_MODELS, ensure_ascii=False).replace("</", "<\\/")
    model_options = '<option value="">— Сначала выберите марку —</option>'
    if selected_make and not make_is_custom:
        known_models = CRM_VEHICLE_MODELS.get(selected_make, [])
        model_options = '<option value="">— Выберите модель —</option>' + "".join(
            f'<option value="{crm_e(model)}"{" selected" if model == model_value else ""}>{crm_e(model)}</option>'
            for model in known_models
        )
        if model_value and model_value not in known_models:
            model_options += '<option value="__custom__" selected>Другая модель</option>'
        else:
            model_options += '<option value="__custom__">Другая модель</option>'
    elif make_is_custom:
        model_options = '<option value="__custom__" selected>Указать модель вручную</option>'
    custom_make_hidden = "" if make_is_custom else " hidden"
    custom_model_selected = make_is_custom or (model_value and model_value not in CRM_VEHICLE_MODELS.get(selected_make, []))
    custom_model_hidden = "" if custom_model_selected else " hidden"
    custom_make_value = selected_make if make_is_custom else ""
    custom_model_value = selected_model if custom_model_selected else ""
    return f"""<label>Марка<select name="{crm_e(prefix)}_make" id="{crm_e(prefix)}_make">{make_options}</select></label>
    <label>Модель<select name="{crm_e(prefix)}_model" id="{crm_e(prefix)}_model">{model_options}</select></label>
    <label id="{crm_e(prefix)}_make_custom_wrap"{custom_make_hidden}>Другая марка<input name="{crm_e(prefix)}_make_custom" id="{crm_e(prefix)}_make_custom" maxlength="80" value="{crm_input_value(custom_make_value)}" placeholder="Введите марку"></label>
    <label id="{crm_e(prefix)}_model_custom_wrap"{custom_model_hidden}>Другая модель<input name="{crm_e(prefix)}_model_custom" id="{crm_e(prefix)}_model_custom" maxlength="80" value="{crm_input_value(custom_model_value)}" placeholder="Введите модель"></label>
    <script>
    (() => {{
      const catalog = {catalog_json};
      const make = document.getElementById({json.dumps(prefix + "_make")});
      const model = document.getElementById({json.dumps(prefix + "_model")});
      const makeWrap = document.getElementById({json.dumps(prefix + "_make_custom_wrap")});
      const modelWrap = document.getElementById({json.dumps(prefix + "_model_custom_wrap")});
      const initialModel = {json.dumps(selected_model)};
      function refreshModels(preserve) {{
        const brand = make.value;
        makeWrap.hidden = brand !== "__custom__";
        const list = catalog[brand] || [];
        model.innerHTML = "";
        const first = document.createElement("option");
        first.value = ""; first.textContent = "— Выберите модель —"; model.appendChild(first);
        list.forEach(item => {{ const option = document.createElement("option"); option.value = item; option.textContent = item; model.appendChild(option); }});
        const oldValue = preserve || initialModel;
        const other = document.createElement("option"); other.value = "__custom__"; other.textContent = "Другая модель"; model.appendChild(other);
        model.disabled = !brand;
        if (brand === "__custom__" || (oldValue && !list.includes(oldValue))) {{ model.value = "__custom__"; model.disabled = false; }}
        else if (oldValue) model.value = oldValue;
        modelWrap.hidden = model.value !== "__custom__";
      }}
      make.addEventListener("change", () => {{ refreshModels(""); document.getElementById({json.dumps(prefix + "_model_custom")}).value = ""; document.getElementById({json.dumps(prefix + "_make_custom")}).value = ""; }});
      model.addEventListener("change", () => {{ modelWrap.hidden = model.value !== "__custom__"; }});
      if (make.value) refreshModels(initialModel);
      else {{ model.disabled = true; modelWrap.hidden = true; makeWrap.hidden = true; }}
    }})();
    </script>"""


def crm_read_vehicle_make_model(data: Any, prefix: str) -> str | None:
    """Validate and combine selected make and model into the existing DB label."""
    make_choice = str(data.get(f"{prefix}_make", "")).strip()
    model_choice = str(data.get(f"{prefix}_model", "")).strip()
    if not make_choice and not model_choice:
        return None
    if make_choice == "__custom__":
        make = str(data.get(f"{prefix}_make_custom", "")).strip()[:80]
    elif make_choice in CRM_VEHICLE_MODELS:
        make = make_choice
    else:
        raise ValueError("Выберите марку автомобиля из списка.")
    if model_choice == "__custom__":
        model = str(data.get(f"{prefix}_model_custom", "")).strip()[:80]
    elif make_choice in CRM_VEHICLE_MODELS and model_choice in CRM_VEHICLE_MODELS[make_choice]:
        model = model_choice
    else:
        raise ValueError("Выберите модель для выбранной марки.")
    if not make or not model:
        raise ValueError("Выберите марку и модель автомобиля.")
    return f"{make} {model}"[:160]


async def crm_client_card(request: web.Request) -> web.Response:
    denied = await crm_require_auth(request)
    if denied:
        return denied
    try:
        customer_id = int(request.match_info["customer_id"])
    except (ValueError, KeyError):
        raise web.HTTPNotFound()
    async with pool.acquire() as c:
        customer = await c.fetchrow("SELECT id,name,phone,created_at,updated_at FROM customers WHERE id=$1", customer_id)
        if not customer:
            raise web.HTTPNotFound()
        vehicles = await c.fetch("SELECT id,make_model,plate_number,vin,mileage_km,status,next_service_date,created_at FROM vehicles WHERE customer_id=$1 ORDER BY id DESC", customer_id)
        channels = await c.fetch("SELECT platform,username,platform_user_id FROM customer_channels WHERE customer_id=$1 ORDER BY id", customer_id)
        leads_rows = await c.fetch("""SELECT l.id,l.vehicle_id,l.platform,l.details,l.complaint,l.service_name,l.request_type,l.status,
            l.appointment_date,l.requested_appointment,l.created_at,v.make_model vehicle_make_model
            FROM leads l LEFT JOIN vehicles v ON v.id=l.vehicle_id
            WHERE l.customer_id=$1 ORDER BY l.created_at DESC LIMIT 50""", customer_id)
        work_rows = await c.fetch("SELECT w.id,w.work_description,w.amount,w.status,w.next_service_date,w.created_at,v.make_model FROM work_orders w LEFT JOIN vehicles v ON v.id=w.vehicle_id WHERE w.customer_id=$1 ORDER BY w.created_at DESC LIMIT 100", customer_id)
    vehicle_html = "".join(
        f'<tr><td>{crm_e(v["make_model"])}</td><td>{crm_e(v["plate_number"] or "—")}</td><td>{crm_e(v["vin"])}</td><td>{crm_km(v["mileage_km"])}</td>'
        f'<td>{crm_e(v["status"])}</td><td>{crm_date(v["next_service_date"])}</td>'
        f'<td><a class="btn btn-light" href="/crm/client/{customer_id}/vehicle/{v["id"]}/edit">Изменить</a>'
        f'{crm_delete_form(request, f"/crm/client/{customer_id}/vehicle/{v["id"]}/delete", "Удалить этот автомобиль? История выполненных работ сохранится, но автомобиль будет отвязан.")}</td></tr>' for v in vehicles)
    if not vehicle_html:
        vehicle_html = '<tr><td colspan="7" class="empty">Автомобили пока не сохранены.</td></tr>'
    work_html = "".join(
        f'<tr><td>{crm_datetime(w["created_at"])}</td><td>{crm_e(w["make_model"])}</td><td>{crm_e(w["work_description"])}</td>'
        f'<td>{crm_money(w["amount"])}</td><td>{crm_e(w["status"])}</td><td>{crm_date(w["next_service_date"])}</td>'
        f'<td><a class="btn btn-light" href="/crm/work/{w["id"]}/edit">Изменить</a>'
        f'{crm_delete_form(request, f"/crm/work/{w["id"]}/delete", "Удалить эту запись о выполненной работе без возможности восстановления?")}</td></tr>' for w in work_rows)
    if not work_html:
        work_html = '<tr><td colspan="7" class="empty">Выполненные работы пока не внесены.</td></tr>'
    lead_html = "".join(
        f'<tr><td>#{l["id"]}</td><td>{crm_datetime(l["created_at"])}</td><td>{crm_e(l["platform"])}</td>'
        f'<td>{crm_e(l["service_name"] or l["complaint"] or l["details"][:280])}</td><td>{crm_e(l["vehicle_make_model"])}</td><td>{crm_e(l["status"])}</td>'
        f'<td>{crm_appointment(l["appointment_date"] or l["requested_appointment"])}</td>'
        f'<td><a class="btn btn-light" href="/crm/lead/{l["id"]}/edit">Изменить</a>'
        f'{crm_delete_form(request, f"/crm/lead/{l["id"]}/delete", "Удалить эту заявку без возможности восстановления?")}</td></tr>' for l in leads_rows)
    if not lead_html:
        lead_html = '<tr><td colspan="8" class="empty">Обращений пока нет.</td></tr>'
    channels_text = " · ".join(f'{crm_e(ch["platform"])}: {crm_e("@" + ch["username"] if ch["username"] else ch["platform_user_id"])}' for ch in channels) or "не указаны"
    vehicle_options = '<option value="">Автомобиль не выбран</option>' + "".join(f'<option value="{v["id"]}">{crm_e(v["make_model"] or "Автомобиль без названия")} (ID {v["id"]})</option>' for v in vehicles)
    if request.query.get("booked") == "1":
        booked_id = crm_e(request.query.get("lead_id", ""))
        notice = f'<div class="notice">Запись #{booked_id} создана и отмечена как подтверждённая. Клиенту автоматически сообщение не отправлялось.</div>'
    elif request.query.get("deleted") == "1":
        notice = '<div class="notice">Запись удалена.</div>'
    elif request.query.get("saved") == "1":
        notice = '<div class="notice">Изменения сохранены.</div>'
    else:
        notice = ""
    customer_edit = f'''<section class="card section"><h2>Редактировать данные клиента</h2>
    <form method="post" action="/crm/client/{customer_id}/update">{crm_csrf_field(request)}
    <div class="form-grid"><label>Имя владельца<input name="name" maxlength="120" value="{crm_input_value(customer["name"])}" required></label>
    <label>Телефон<input name="phone" maxlength="32" value="{crm_input_value(customer["phone"])}" required></label></div>
    <div class="form-actions"><button type="submit">Сохранить данные клиента</button></div></form></section>'''
    customer_delete = crm_delete_form(request, f"/crm/client/{customer_id}/delete", "ВНИМАНИЕ! Удалить клиента вместе со всеми его автомобилями, заявками, выполненными работами и каналами связи? Это действие нельзя отменить.", "Удалить клиента и все его данные")
    content = f'''{notice}<div class="toolbar"><div><h1>{crm_e(customer["name"] or "Клиент")} <span class="muted">#{customer_id}</span></h1><div class="muted">Создан: {crm_datetime(customer["created_at"])} · Обновлён: {crm_datetime(customer["updated_at"])}</div></div><div class="form-actions"><a class="btn btn-booking" href="/crm/client/{customer_id}/booking">📅 Записать клиента</a><a class="btn btn-light" href="/crm/clients">← К списку клиентов</a>{customer_delete}</div></div>
    <section class="grid"><div class="card"><div class="muted">Телефон</div><div style="font-size:21px;font-weight:700">{crm_e(customer["phone"])}</div></div><div class="card"><div class="muted">Каналы связи</div><div>{channels_text}</div></div><div class="card"><div class="muted">Автомобилей</div><div class="stat">{len(vehicles)}</div></div><div class="card"><div class="muted">Обращений</div><div class="stat">{len(leads_rows)}</div></div></section>
    {customer_edit}
    <section class="card section"><h2>Автомобили</h2><div class="table-wrap"><table><thead><tr><th>Марка и модель</th><th>Госномер</th><th>VIN</th><th>Пробег</th><th>Статус</th><th>Следующее ТО</th><th>Действие</th></tr></thead><tbody>{vehicle_html}</tbody></table></div></section>
    <section class="card section"><h2>Добавить выполненную работу</h2><form method="post" action="/crm/client/{customer_id}/work">{crm_csrf_field(request)}<div class="form-grid"><label>Автомобиль<select name="vehicle_id">{vehicle_options}</select></label><label>Выполненная работа<input name="work_description" maxlength="1000" required placeholder="Например, замена масла"></label><label>Стоимость, ₽<input name="amount" inputmode="decimal" placeholder="Например, 4500"></label><label>Статус<select name="status"><option>выполнено</option><option>в работе</option><option>ожидает</option><option>отменено</option></select></label><label>Следующее ТО<input name="next_service_date" type="date"></label></div><div class="form-actions"><button type="submit">Сохранить работу</button><span class="muted">Запись попадёт в историю клиента.</span></div></form></section>
    <section class="card section"><h2>История выполненных работ</h2><div class="table-wrap"><table><thead><tr><th>Дата</th><th>Автомобиль</th><th>Работа</th><th>Стоимость</th><th>Статус</th><th>Следующее ТО</th><th>Действие</th></tr></thead><tbody>{work_html}</tbody></table></div></section>
    <section class="card section"><h2>История обращений и записей</h2><div class="table-wrap"><table><thead><tr><th>№</th><th>Дата</th><th>Канал</th><th>Жалоба / услуга</th><th>Автомобиль</th><th>Статус</th><th>Дата записи</th><th>Действие</th></tr></thead><tbody>{lead_html}</tbody></table></div></section>'''
    return crm_html_response(crm_layout(f"Клиент {customer_id}", content, "clients"))



async def crm_booking_start(request: web.Request) -> web.Response:
    """Manual booking form for a new client, plus a lookup for existing clients."""
    denied = await crm_require_auth(request)
    if denied:
        return denied
    q = (request.query.get("q") or "").strip()[:100]
    pattern = f"%{q}%"
    async with pool.acquire() as c:
        rows = await c.fetch(
            """SELECT c.id,c.name,c.phone,
                      (SELECT v.make_model FROM vehicles v WHERE v.customer_id=c.id ORDER BY v.id DESC LIMIT 1) AS make_model,
                      (SELECT v.plate_number FROM vehicles v WHERE v.customer_id=c.id ORDER BY v.id DESC LIMIT 1) AS plate_number
               FROM customers c
               WHERE ($1='' OR COALESCE(c.name,'') ILIKE $2 OR COALESCE(c.phone,'') ILIKE $2
                      OR EXISTS (SELECT 1 FROM vehicles v WHERE v.customer_id=c.id AND (COALESCE(v.make_model,'') ILIKE $2 OR COALESCE(v.plate_number,'') ILIKE $2)))
               ORDER BY c.updated_at DESC LIMIT 200""",
            q, pattern,
        )
        known_vehicle_models = await c.fetch(
            """SELECT DISTINCT BTRIM(make_model) AS make_model
               FROM vehicles
               WHERE make_model IS NOT NULL AND BTRIM(make_model) <> ''
               ORDER BY BTRIM(make_model) LIMIT 300"""
        )

    # В выпадающем списке сначала показываем реальные модели из базы,
    # а затем популярные марки как варианты для нового автомобиля.
    vehicle_choices = []
    seen_vehicle_choices = set()
    for row in known_vehicle_models:
        model = str(row["make_model"] or "").strip()
        if model and model.casefold() not in seen_vehicle_choices:
            vehicle_choices.append(model)
            seen_vehicle_choices.add(model.casefold())
    common_vehicle_makes = [
        "Lada", "Toyota", "Kia", "Hyundai", "Renault", "Volkswagen",
        "Nissan", "Chevrolet", "Ford", "Mazda", "Mitsubishi", "Honda",
        "BMW", "Mercedes-Benz", "Audi", "Skoda", "Chery", "Haval",
        "Geely", "ГАЗ", "УАЗ"
    ]
    for make in common_vehicle_makes:
        if make.casefold() not in seen_vehicle_choices:
            vehicle_choices.append(make)
            seen_vehicle_choices.add(make.casefold())
    vehicle_model_options = '<option value="">— Выберите автомобиль —</option>' + ''.join(
        f'<option value="{crm_e(model)}">{crm_e(model)}</option>'
        for model in vehicle_choices
    ) + '<option value="__custom__">Другая марка / модель — указать вручную</option>'

    rows_html = "".join(
        f'<tr><td><a href="/crm/client/{r["id"]}">{crm_e(r["name"] or "Клиент без имени")} · #{r["id"]}</a></td>'
        f'<td>{crm_e(r["phone"])}</td><td>{crm_e(r["make_model"] or "—")}</td><td>{crm_e(r["plate_number"] or "—")}</td>'
        f'<td><a class="btn btn-booking" href="/crm/client/{r["id"]}/booking">📅 Записать этого клиента</a></td></tr>'
        for r in rows
    )
    if not rows:
        rows_html = '<tr><td colspan="5" class="empty">В базе пока нет клиентов. Создайте новую запись в форме выше — клиент автоматически появится в базе.</td></tr>'

    content = f'''<div class="toolbar"><div><h1>Новая запись</h1>
    <p class="muted">Вы можете самостоятельно записать нового клиента — ждать обращения через Telegram или MAX не нужно.</p></div>
    <a class="btn btn-light" href="/crm/clients">← К клиентам</a></div>

    <section class="card">
      <h2>➕ Записать нового клиента вручную</h2>
      <p class="muted">Заполните данные клиента и визита. Если телефон уже есть в базе, запись добавится к существующей карточке без создания дубля.</p>
      <form method="post" action="/crm/booking">{crm_csrf_field(request)}
        <div class="form-grid">
          <label>Имя владельца *<input name="name" maxlength="120" required placeholder="Например, Иван Петров"></label>
          <label>Телефон *<input name="phone" type="tel" maxlength="32" required placeholder="+7 937 123-45-67"></label>
          {crm_vehicle_picker("manual_vehicle")}
          <label>Государственный номер<input name="plate_number" maxlength="20" placeholder="Например, А123ВС 102"></label>
          <label>VIN (необязательно)<input name="vin" maxlength="17" placeholder="17 символов"></label>
          <label>Пробег, км<input name="mileage_km" type="number" min="0" max="2000000" step="1" placeholder="Например, 125000"></label>
          <label>Статус автомобиля{crm_vehicle_status_select("vehicle_status")}</label>
          <label>Дата и время визита *<input name="appointment_datetime" type="datetime-local" required></label>
          <label>Вид работ / услуга *<input name="service_name" maxlength="180" required placeholder="Например, диагностика двигателя"></label>
        </div>
        <label>Жалоба или комментарий<textarea name="complaint" rows="3" maxlength="4000" placeholder="Что нужно проверить или сделать? (необязательно)"></textarea></label>
        <div class="form-actions"><button type="submit" class="btn-booking">Создать запись и сохранить клиента</button>
        <span class="muted">Запись получит статус «подтверждена».</span></div>
      </form>
    </section>

    <section class="section">
      <div class="toolbar"><div><h2>Записать клиента, который уже есть в базе</h2><p class="muted">Найдите существующую карточку и добавьте новый визит к ней.</p></div></div>
      <div class="card"><form class="search" method="get" action="/crm/booking">
        <input name="q" value="{crm_e(q)}" placeholder="Поиск по имени, телефону, автомобилю или госномеру"><button type="submit">Найти</button>
      </form></div>
      <div class="card table-wrap section"><table><thead><tr><th>Клиент</th><th>Телефон</th><th>Автомобиль</th><th>Госномер</th><th>Действие</th></tr></thead><tbody>{rows_html}</tbody></table></div>
    </section>'''
    return crm_html_response(crm_layout("Новая запись", content, "booking"))


async def crm_create_manual_booking(request: web.Request) -> web.Response:
    """Create/reuse a customer and vehicle, then save a confirmed appointment."""
    denied = await crm_require_auth(request)
    if denied:
        return denied
    data = await request.post()
    if not crm_csrf_valid(request, data):
        raise web.HTTPForbidden(text="Проверка формы не пройдена. Обновите страницу и повторите.")

    name = str(data.get("name", "")).strip()[:120]
    raw_phone = str(data.get("phone", "")).strip()[:32]
    phone = phone_from(raw_phone)
    try:
        make_model = crm_read_vehicle_make_model(data, "manual_vehicle")
    except ValueError as exc:
        return crm_form_error("Запись не создана", str(exc), "/crm/booking")
    if make_model is None:
        # Backward compatibility with forms opened before this update.
        old_choice = str(data.get("make_model_choice", "")).strip()[:180]
        old_custom = str(data.get("make_model_custom", "")).strip()[:180]
        if old_choice == "__custom__":
            make_model = old_custom or None
        elif old_choice:
            make_model = old_choice
        else:
            make_model = str(data.get("make_model", "")).strip()[:180] or None
    plate_number = re.sub(r"\s+", " ", str(data.get("plate_number", "")).strip().upper())[:20] or None
    vin = str(data.get("vin", "")).strip().upper() or None
    service_name = str(data.get("service_name", "")).strip()[:180]
    complaint = str(data.get("complaint", "")).strip()[:4000] or None
    appointment_raw = str(data.get("appointment_datetime", "")).strip()
    mileage_raw = str(data.get("mileage_km", "")).strip()
    vehicle_status = str(data.get("vehicle_status", CRM_VEHICLE_STATUSES[0])).strip()
    back_url = "/crm/booking"

    if vehicle_status not in CRM_VEHICLE_STATUSES:
        return crm_form_error("Запись не создана", "Выберите статус автомобиля из списка.", back_url)
    if not name:
        return crm_form_error("Запись не создана", "Укажите имя владельца автомобиля.", back_url)
    if not phone:
        return crm_form_error("Запись не создана", "Укажите корректный российский номер телефона, например +7 937 123-45-67.", back_url)
    if not service_name:
        return crm_form_error("Запись не создана", "Укажите вид работ или услугу.", back_url)
    if vin and not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", vin):
        return crm_form_error("Запись не создана", "VIN должен содержать 17 символов (без I, O и Q).", back_url)
    try:
        mileage = int(mileage_raw) if mileage_raw else None
        if mileage is not None and not 0 <= mileage <= 2_000_000:
            raise ValueError
    except ValueError:
        return crm_form_error("Запись не создана", "Пробег должен быть числом от 0 до 2 000 000 км.", back_url)
    try:
        appointment_dt = datetime.fromisoformat(appointment_raw)
        if appointment_dt.tzinfo is not None:
            appointment_dt = appointment_dt.astimezone(ZoneInfo("Asia/Tashkent")).replace(tzinfo=None)
    except (ValueError, TypeError):
        return crm_form_error("Запись не создана", "Выберите корректные дату и время визита.", back_url)

    local_now = datetime.now(ZoneInfo("Asia/Tashkent")).replace(tzinfo=None)
    if appointment_dt < local_now:
        return crm_form_error("Запись не создана", "Дата и время визита не могут быть в прошлом.", back_url)

    appointment_text = appointment_dt.strftime("%Y-%m-%d %H:%M")
    appointment_label = appointment_dt.strftime("%d.%m.%Y %H:%M")
    try:
        async with pool.acquire() as c:
            async with c.transaction():
                # Reuse a customer with this phone instead of creating a duplicate card.
                customer = await c.fetchrow(
                    "SELECT id,name,phone FROM customers WHERE phone_normalized=$1 FOR UPDATE", phone
                )
                if customer:
                    customer_id = int(customer["id"])
                    await c.execute(
                        """UPDATE customers SET
                               name=CASE WHEN name IS NULL OR BTRIM(name)='' THEN $1 ELSE name END,
                               phone=COALESCE(NULLIF(phone,''),$2), updated_at=NOW()
                           WHERE id=$3""",
                        name, phone, customer_id,
                    )
                else:
                    customer_id = await c.fetchval(
                        "INSERT INTO customers(name,phone,phone_normalized) VALUES($1,$2,$3) RETURNING id",
                        name, phone, phone,
                    )

                vehicle_id = None
                vehicle_name = "не указан"
                if any((make_model, plate_number, vin, mileage is not None)):
                    existing_vehicle = None
                    if plate_number:
                        existing_vehicle = await c.fetchrow(
                            """SELECT id,make_model FROM vehicles
                               WHERE customer_id=$1 AND UPPER(BTRIM(COALESCE(plate_number,'')))=UPPER($2)
                               ORDER BY id DESC LIMIT 1 FOR UPDATE""",
                            customer_id, plate_number,
                        )
                    if not existing_vehicle and make_model:
                        existing_vehicle = await c.fetchrow(
                            """SELECT id,make_model FROM vehicles
                               WHERE customer_id=$1 AND LOWER(COALESCE(make_model,''))=LOWER($2)
                               ORDER BY id DESC LIMIT 1 FOR UPDATE""",
                            customer_id, make_model,
                        )
                    if existing_vehicle:
                        vehicle_id = int(existing_vehicle["id"])
                        await c.execute(
                            """UPDATE vehicles SET make_model=COALESCE($1,make_model),
                               vin=COALESCE($2,vin), mileage_km=COALESCE($3,mileage_km),
                               plate_number=COALESCE($4,plate_number), status=$5, updated_at=NOW() WHERE id=$6""",
                            make_model, vin, mileage, plate_number, vehicle_status, vehicle_id,
                        )
                        vehicle_name = existing_vehicle["make_model"] or make_model or plate_number or "не указан"
                    else:
                        vehicle_id = await c.fetchval(
                            """INSERT INTO vehicles(customer_id,make_model,vin,mileage_km,plate_number,status)
                               VALUES($1,$2,$3,$4,$5,$6) RETURNING id""",
                            customer_id, make_model, vin, mileage, plate_number, vehicle_status,
                        )
                        vehicle_name = make_model or plate_number or "не указан"

                details_parts = [
                    "Прямая запись создана владельцем из веб-панели CRM.",
                    f"Клиент: {name}",
                    f"Телефон: {phone}",
                    f"Автомобиль: {vehicle_name}",
                    f"Вид работ: {service_name}",
                    f"Дата и время визита: {appointment_label}",
                ]
                if plate_number:
                    details_parts.append(f"Государственный номер: {plate_number}")
                if vin:
                    details_parts.append(f"VIN: {vin}")
                if mileage is not None:
                    details_parts.append(f"Пробег: {mileage} км")
                if complaint:
                    details_parts.append(f"Жалоба / комментарий: {complaint}")
                details = "\n".join(details_parts)
                lead_id = await c.fetchval(
                    """INSERT INTO leads(
                           customer_id,vehicle_id,platform,details,complaint,status,appointment_date,
                           requested_appointment,request_type,service_name,confirmed_at
                       ) VALUES($1,$2,'crm',$3,$4,'confirmed',$5,$5,'Прямая запись из CRM',$6,NOW())
                       RETURNING id""",
                    customer_id, vehicle_id, details, complaint, appointment_text, service_name,
                )
                await c.execute("UPDATE customers SET updated_at=NOW() WHERE id=$1", customer_id)
    except Exception:
        log.exception("Ошибка создания ручной записи CRM")
        return crm_form_error("Не удалось создать запись", "Не удалось сохранить данные в базе. Проверьте соединение с PostgreSQL и повторите попытку.", back_url, status=500)

    raise web.HTTPSeeOther(f"/crm/client/{customer_id}?booked=1&lead_id={lead_id}")

async def crm_booking_page(request: web.Request) -> web.Response:
    """Show a manual appointment form for an existing customer."""
    denied = await crm_require_auth(request)
    if denied:
        return denied
    customer_id = int(request.match_info["customer_id"])
    async with pool.acquire() as c:
        customer = await c.fetchrow("SELECT id,name,phone FROM customers WHERE id=$1", customer_id)
        if not customer:
            raise web.HTTPNotFound()
        vehicles = await c.fetch("SELECT id,make_model,plate_number,vin FROM vehicles WHERE customer_id=$1 ORDER BY id DESC", customer_id)

    vehicle_options = '<option value="">Автомобиль не выбран</option>' + "".join(
        f'<option value="{v["id"]}">{crm_e(v["make_model"] or "Автомобиль без названия")}'
        f'{(" · " + crm_e(v["plate_number"])) if v["plate_number"] else ""}'
        f'{(" · VIN " + crm_e(v["vin"])) if v["vin"] else ""} (ID {v["id"]})</option>'
        for v in vehicles
    )
    content = f'''<div class="toolbar"><div><h1>Прямая запись клиента</h1>
    <div class="muted">{crm_e(customer["name"])} · {crm_e(customer["phone"])} · карточка #{customer_id}</div></div>
    <a class="btn btn-light" href="/crm/client/{customer_id}">← Карточка клиента</a></div>
    <section class="card"><p class="muted">Запись будет добавлена в историю клиента со статусом «подтверждена». Клиенту сообщение автоматически не отправляется.</p>
    <form method="post" action="/crm/client/{customer_id}/booking">{crm_csrf_field(request)}
    <div class="form-grid">
      <label>Автомобиль<select name="vehicle_id">{vehicle_options}</select></label>
      <label>Статус автомобиля{crm_vehicle_status_select("vehicle_status")}</label>
      <label>Дата и время визита<input type="datetime-local" name="appointment_datetime" required></label>
      <label>Вид работ / услуга<input name="service_name" maxlength="180" required placeholder="Например, компьютерная диагностика"></label>
    </div>
    <label>Жалоба или комментарий клиента<textarea name="complaint" rows="4" maxlength="4000" placeholder="Опишите неисправность или пожелание клиента (необязательно)"></textarea></label>
    <div class="form-actions"><button type="submit">Создать подтверждённую запись</button><a class="btn btn-light" href="/crm/client/{customer_id}">Отмена</a></div>
    </form></section>'''
    return crm_html_response(crm_layout("Прямая запись клиента", content, "clients"))


async def crm_create_booking(request: web.Request) -> web.Response:
    """Create a confirmed booking in the existing leads history."""
    denied = await crm_require_auth(request)
    if denied:
        return denied
    customer_id = int(request.match_info["customer_id"])
    data = await request.post()
    if not crm_csrf_valid(request, data):
        raise web.HTTPForbidden(text="Проверка формы не пройдена. Обновите страницу и повторите.")

    service_name = str(data.get("service_name", "")).strip()[:180]
    complaint = str(data.get("complaint", "")).strip()[:4000] or None
    vehicle_text = str(data.get("vehicle_id", "")).strip()
    vehicle_status = str(data.get("vehicle_status", CRM_VEHICLE_STATUSES[0])).strip()
    appointment_raw = str(data.get("appointment_datetime", "")).strip()
    if vehicle_status not in CRM_VEHICLE_STATUSES:
        return crm_form_error("Запись не создана", "Выберите статус автомобиля из списка.", f"/crm/client/{customer_id}/booking")
    if not service_name:
        return crm_form_error("Запись не создана", "Укажите вид работ или услугу.", f"/crm/client/{customer_id}/booking")
    try:
        appointment_dt = datetime.fromisoformat(appointment_raw)
        if appointment_dt.tzinfo is not None:
            appointment_dt = appointment_dt.astimezone(ZoneInfo("Asia/Tashkent")).replace(tzinfo=None)
    except (ValueError, TypeError):
        return crm_form_error("Запись не создана", "Выберите корректные дату и время визита.", f"/crm/client/{customer_id}/booking")

    local_now = datetime.now(ZoneInfo("Asia/Tashkent")).replace(tzinfo=None)
    if appointment_dt < local_now:
        return crm_form_error("Запись не создана", "Дата и время визита не могут быть в прошлом.", f"/crm/client/{customer_id}/booking")

    appointment_text = appointment_dt.strftime("%Y-%m-%d %H:%M")
    appointment_label = appointment_dt.strftime("%d.%m.%Y %H:%M")
    async with pool.acquire() as c:
        async with c.transaction():
            customer = await c.fetchrow("SELECT id,name,phone FROM customers WHERE id=$1 FOR UPDATE", customer_id)
            if not customer:
                raise web.HTTPNotFound()

            vehicle_id = None
            vehicle_name = "не указан"
            if vehicle_text:
                try:
                    vehicle_id = int(vehicle_text)
                except ValueError:
                    return crm_form_error("Запись не создана", "Некорректно выбран автомобиль.", f"/crm/client/{customer_id}/booking")
                vehicle = await c.fetchrow(
                    "SELECT id,make_model FROM vehicles WHERE id=$1 AND customer_id=$2",
                    vehicle_id, customer_id
                )
                if not vehicle:
                    return crm_form_error("Запись не создана", "Выбранный автомобиль не принадлежит этому клиенту.", f"/crm/client/{customer_id}/booking")
                vehicle_name = vehicle["make_model"] or "не указан"
                await c.execute(
                    "UPDATE vehicles SET status=$1,updated_at=NOW() WHERE id=$2 AND customer_id=$3",
                    vehicle_status, vehicle_id, customer_id,
                )

            details_parts = [
                "Прямая запись создана владельцем из веб-панели CRM.",
                f"Клиент: {customer['name'] or 'не указано'}",
                f"Телефон: {customer['phone'] or 'не указан'}",
                f"Автомобиль: {vehicle_name}",
                f"Вид работ: {service_name}",
                f"Дата и время визита: {appointment_label}",
            ]
            if complaint:
                details_parts.append(f"Жалоба / комментарий: {complaint}")
            details = "\n".join(details_parts)
            lead_id = await c.fetchval(
                """INSERT INTO leads(
                    customer_id,vehicle_id,platform,details,complaint,status,appointment_date,
                    requested_appointment,request_type,service_name,confirmed_at
                ) VALUES($1,$2,'crm',$3,$4,'confirmed',$5,$5,'Прямая запись из CRM',$6,NOW())
                RETURNING id""",
                customer_id, vehicle_id, details, complaint, appointment_text, service_name
            )
            await c.execute("UPDATE customers SET updated_at=NOW() WHERE id=$1", customer_id)

    raise web.HTTPSeeOther(f"/crm/client/{customer_id}?booked=1&lead_id={lead_id}")


async def crm_update_customer(request: web.Request) -> web.Response:
    denied = await crm_require_auth(request)
    if denied:
        return denied
    customer_id = int(request.match_info["customer_id"])
    data = await request.post()
    if not crm_csrf_valid(request, data):
        raise web.HTTPForbidden(text="Проверка формы не пройдена. Обновите страницу и повторите.")
    name = str(data.get("name", "")).strip()[:120]
    raw_phone = str(data.get("phone", "")).strip()
    normalized_phone = phone_from(raw_phone)
    if not name:
        return crm_form_error("Данные клиента не сохранены", "Укажите имя владельца.", f"/crm/client/{customer_id}")
    if not normalized_phone:
        return crm_form_error("Данные клиента не сохранены", "Укажите корректный российский номер телефона, например +7 937 333-33-33.", f"/crm/client/{customer_id}")
    async with pool.acquire() as c:
        exists = await c.fetchval("SELECT EXISTS(SELECT 1 FROM customers WHERE id=$1)", customer_id)
        if not exists:
            raise web.HTTPNotFound()
        try:
            await c.execute("UPDATE customers SET name=$1,phone=$2,phone_normalized=$2,updated_at=NOW() WHERE id=$3", name, normalized_phone, customer_id)
        except asyncpg.UniqueViolationError:
            return crm_form_error("Номер уже используется", "Этот номер телефона уже привязан к другой карточке клиента. Проверьте номер.", f"/crm/client/{customer_id}", 409)
    raise web.HTTPSeeOther(f"/crm/client/{customer_id}?saved=1")


async def crm_vehicle_edit(request: web.Request) -> web.Response:
    denied = await crm_require_auth(request)
    if denied:
        return denied
    customer_id = int(request.match_info["customer_id"])
    vehicle_id = int(request.match_info["vehicle_id"])
    async with pool.acquire() as c:
        vehicle = await c.fetchrow("SELECT id,make_model,plate_number,vin,mileage_km,status,next_service_date FROM vehicles WHERE id=$1 AND customer_id=$2", vehicle_id, customer_id)
    if not vehicle:
        raise web.HTTPNotFound()
    content = f'''<div class="toolbar"><h1>Редактирование автомобиля #{vehicle_id}</h1><a class="btn btn-light" href="/crm/client/{customer_id}">← Карточка клиента</a></div>
    <section class="card"><form method="post" action="/crm/client/{customer_id}/vehicle/{vehicle_id}/update">{crm_csrf_field(request)}
    <div class="form-grid">{crm_vehicle_picker("edit_vehicle", *crm_split_vehicle_make_model(vehicle["make_model"]))}
    <label>Государственный номер<input name="plate_number" maxlength="20" value="{crm_input_value(vehicle["plate_number"])}" placeholder="Например, А123ВС 102"></label>
    <label>VIN<input name="vin" maxlength="17" value="{crm_input_value(vehicle["vin"])}" placeholder="17 символов"></label>
    <label>Пробег, км<input name="mileage_km" type="number" min="0" max="2000000" step="1" value="{crm_input_value(vehicle["mileage_km"])}"></label>
    <label>Статус автомобиля{crm_vehicle_status_select("status", vehicle["status"])}</label>
    <label>Следующее ТО<input name="next_service_date" type="date" value="{crm_date_input(vehicle["next_service_date"])}"></label></div>
    <div class="form-actions"><button type="submit">Сохранить изменения</button><a class="btn btn-light" href="/crm/client/{customer_id}">Отмена</a></div></form>
    {crm_delete_form(request, f"/crm/client/{customer_id}/vehicle/{vehicle_id}/delete", "Удалить этот автомобиль? История выполненных работ сохранится, но автомобиль будет отвязан.")}</section>'''
    return crm_html_response(crm_layout(f"Автомобиль {vehicle_id}", content, "clients"))


async def crm_update_vehicle(request: web.Request) -> web.Response:
    denied = await crm_require_auth(request)
    if denied:
        return denied
    customer_id = int(request.match_info["customer_id"])
    vehicle_id = int(request.match_info["vehicle_id"])
    data = await request.post()
    if not crm_csrf_valid(request, data):
        raise web.HTTPForbidden(text="Проверка формы не пройдена. Обновите страницу и повторите.")
    try:
        make_model = crm_read_vehicle_make_model(data, "edit_vehicle")
    except ValueError as exc:
        return crm_form_error("Автомобиль не сохранён", str(exc), f"/crm/client/{customer_id}/vehicle/{vehicle_id}/edit")
    if make_model is None:
        make_model = str(data.get("make_model", "")).strip()[:160] or None
    vin = str(data.get("vin", "")).strip().upper() or None
    plate_number = re.sub(r"\s+", " ", str(data.get("plate_number", "")).strip().upper())[:20] or None
    mileage_text = str(data.get("mileage_km", "")).strip()
    status = str(data.get("status", "")).strip()
    if status not in CRM_VEHICLE_STATUSES:
        return crm_form_error("Автомобиль не сохранён", "Выберите статус автомобиля из списка.", f"/crm/client/{customer_id}/vehicle/{vehicle_id}/edit")
    try:
        mileage = int(mileage_text) if mileage_text else None
        if mileage is not None and not 0 <= mileage <= 2_000_000:
            raise ValueError
        next_date = crm_parse_optional_date(data.get("next_service_date"))
    except ValueError as exc:
        return crm_form_error("Автомобиль не сохранён", str(exc) or "Некорректный пробег или дата.", f"/crm/client/{customer_id}/vehicle/{vehicle_id}/edit")
    if not make_model:
        return crm_form_error("Автомобиль не сохранён", "Укажите марку и модель.", f"/crm/client/{customer_id}/vehicle/{vehicle_id}/edit")
    if vin and not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", vin):
        return crm_form_error("Автомобиль не сохранён", "VIN должен содержать 17 символов (латинские буквы и цифры).", f"/crm/client/{customer_id}/vehicle/{vehicle_id}/edit")
    async with pool.acquire() as c:
        async with c.transaction():
            result = await c.execute("UPDATE vehicles SET make_model=$1,plate_number=$2,vin=$3,mileage_km=$4,status=$5,next_service_date=$6,updated_at=NOW() WHERE id=$7 AND customer_id=$8", make_model, plate_number, vin, mileage, status, next_date, vehicle_id, customer_id)
            if result.endswith("0"):
                raise web.HTTPNotFound()
            await c.execute("UPDATE customers SET updated_at=NOW() WHERE id=$1", customer_id)
    raise web.HTTPSeeOther(f"/crm/client/{customer_id}?saved=1")


async def crm_lead_edit(request: web.Request) -> web.Response:
    denied = await crm_require_auth(request)
    if denied:
        return denied
    lead_id = int(request.match_info["lead_id"])
    async with pool.acquire() as c:
        lead = await c.fetchrow("SELECT l.*,c.name,c.phone,c.id customer_id FROM leads l JOIN customers c ON c.id=l.customer_id WHERE l.id=$1", lead_id)
        if not lead:
            raise web.HTTPNotFound()
        vehicles = await c.fetch("SELECT id,make_model FROM vehicles WHERE customer_id=$1 ORDER BY id DESC", lead["customer_id"])
    vehicle_options = '<option value="">Автомобиль не выбран</option>' + "".join(
        f'<option value="{v["id"]}"{" selected" if v["id"] == lead["vehicle_id"] else ""}>{crm_e(v["make_model"] or "Автомобиль без названия")} (ID {v["id"]})</option>'
        for v in vehicles
    )
    status_options = ["new", "incomplete", "confirmed", "cancelled"]
    if lead["status"] not in status_options:
        status_options.append(lead["status"])
    options = "".join(f'<option value="{crm_e(x)}"{" selected" if x == lead["status"] else ""}>{crm_e(x)}</option>' for x in status_options)
    content = f'''<div class="toolbar"><div><h1>Заявка #{lead_id}</h1><div class="muted">Клиент: <a href="/crm/client/{lead["customer_id"]}">{crm_e(lead["name"])}</a> · {crm_e(lead["phone"])} · Канал: {crm_e(lead["platform"])}</div></div><a class="btn btn-light" href="/crm/client/{lead["customer_id"]}">← Карточка клиента</a></div>
    <section class="card"><form method="post" action="/crm/lead/{lead_id}/update">{crm_csrf_field(request)}
    <div class="form-grid"><label>Автомобиль<select name="vehicle_id">{vehicle_options}</select></label>
    <label>Услуга<input name="service_name" maxlength="180" value="{crm_input_value(lead["service_name"])}"></label>
    <label>Тип обращения<input name="request_type" maxlength="80" value="{crm_input_value(lead["request_type"])}"></label>
    <label>Статус заявки<select name="status">{options}</select></label>
    <label>Дата подтверждённой записи<input name="appointment_date" maxlength="80" value="{crm_input_value(lead["appointment_date"])}" placeholder="Например, 2026-12-25"></label>
    <label>Пожелание по времени<input name="requested_appointment" maxlength="160" value="{crm_input_value(lead["requested_appointment"])}"></label></div>
    <label>Жалоба клиента<textarea name="complaint" rows="4" maxlength="8000">{crm_input_value(lead["complaint"])}</textarea></label>
    <label>Полный текст обращения<textarea name="details" rows="7" maxlength="8000" required>{crm_input_value(lead["details"])}</textarea></label>
    <div class="form-actions"><button type="submit">Сохранить заявку</button><a class="btn btn-light" href="/crm/client/{lead["customer_id"]}">Отмена</a></div></form>
    {crm_delete_form(request, f"/crm/lead/{lead_id}/delete", "Удалить эту заявку без возможности восстановления?")}</section>'''
    return crm_html_response(crm_layout(f"Заявка {lead_id}", content, "leads"))


async def crm_update_lead(request: web.Request) -> web.Response:
    denied = await crm_require_auth(request)
    if denied:
        return denied
    lead_id = int(request.match_info["lead_id"])
    data = await request.post()
    if not crm_csrf_valid(request, data):
        raise web.HTTPForbidden(text="Проверка формы не пройдена. Обновите страницу и повторите.")
    service_name = str(data.get("service_name", "")).strip()[:180] or None
    request_type = str(data.get("request_type", "")).strip()[:80] or None
    status = str(data.get("status", "new")).strip()
    allowed_statuses = {"new", "incomplete", "confirmed", "cancelled"}
    details = str(data.get("details", "")).strip()[:8000]
    complaint = str(data.get("complaint", "")).strip()[:8000] or None
    appointment_date = str(data.get("appointment_date", "")).strip()[:80] or None
    requested_appointment = str(data.get("requested_appointment", "")).strip()[:160] or None
    vehicle_text = str(data.get("vehicle_id", "")).strip()
    if not details:
        return crm_form_error("Заявка не сохранена", "Полный текст обращения не может быть пустым.", f"/crm/lead/{lead_id}/edit")
    async with pool.acquire() as c:
        async with c.transaction():
            lead = await c.fetchrow("SELECT customer_id,status FROM leads WHERE id=$1", lead_id)
            if not lead:
                raise web.HTTPNotFound()
            if status not in allowed_statuses and status != lead["status"]:
                return crm_form_error("Заявка не сохранена", "Выбран неизвестный статус заявки.", f"/crm/lead/{lead_id}/edit")
            vehicle_id = None
            if vehicle_text:
                try:
                    requested_vehicle_id = int(vehicle_text)
                except ValueError:
                    return crm_form_error("Заявка не сохранена", "Некорректно выбран автомобиль.", f"/crm/lead/{lead_id}/edit")
                vehicle_id = await c.fetchval("SELECT id FROM vehicles WHERE id=$1 AND customer_id=$2", requested_vehicle_id, lead["customer_id"])
                if not vehicle_id:
                    return crm_form_error("Заявка не сохранена", "Выбранный автомобиль не принадлежит этому клиенту.", f"/crm/lead/{lead_id}/edit")
            await c.execute("UPDATE leads SET details=$1,complaint=$2,service_name=$3,request_type=$4,status=$5,appointment_date=$6,requested_appointment=$7,vehicle_id=$8,confirmed_at=CASE WHEN $5='confirmed' THEN COALESCE(confirmed_at,NOW()) ELSE NULL END WHERE id=$9", details, complaint, service_name, request_type, status, appointment_date, requested_appointment, vehicle_id, lead_id)
            await c.execute("UPDATE customers SET updated_at=NOW() WHERE id=$1", lead["customer_id"])
    raise web.HTTPSeeOther(f"/crm/client/{lead['customer_id']}?saved=1")


async def crm_work_edit(request: web.Request) -> web.Response:
    denied = await crm_require_auth(request)
    if denied:
        return denied
    work_id = int(request.match_info["work_id"])
    async with pool.acquire() as c:
        work = await c.fetchrow("SELECT w.*,c.name FROM work_orders w JOIN customers c ON c.id=w.customer_id WHERE w.id=$1", work_id)
        if not work:
            raise web.HTTPNotFound()
        vehicles = await c.fetch("SELECT id,make_model FROM vehicles WHERE customer_id=$1 ORDER BY id DESC", work["customer_id"])
    options = '<option value="">Без привязки к автомобилю</option>' + "".join(
        f'<option value="{v["id"]}"{" selected" if v["id"] == work["vehicle_id"] else ""}>{crm_e(v["make_model"] or "Автомобиль без названия")} (ID {v["id"]})</option>' for v in vehicles)
    content = f'''<div class="toolbar"><div><h1>Редактирование работы #{work_id}</h1><div class="muted">Клиент: <a href="/crm/client/{work["customer_id"]}">{crm_e(work["name"])}</a></div></div><a class="btn btn-light" href="/crm/client/{work["customer_id"]}">← Карточка клиента</a></div>
    <section class="card"><form method="post" action="/crm/work/{work_id}/update">{crm_csrf_field(request)}
    <div class="form-grid"><label>Автомобиль<select name="vehicle_id">{options}</select></label>
    <label>Стоимость, ₽<input name="amount" inputmode="decimal" value="{crm_input_value(work["amount"])}"></label>
    <label>Статус<input name="status" maxlength="80" value="{crm_input_value(work["status"])}" required></label>
    <label>Следующее ТО<input name="next_service_date" type="date" value="{crm_date_input(work["next_service_date"])}"></label></div>
    <label>Выполненная работа<textarea name="work_description" rows="5" maxlength="1000" required>{crm_input_value(work["work_description"])}</textarea></label>
    <div class="form-actions"><button type="submit">Сохранить изменения</button><a class="btn btn-light" href="/crm/client/{work["customer_id"]}">Отмена</a></div></form>
    {crm_delete_form(request, f"/crm/work/{work_id}/delete", "Удалить эту запись о выполненной работе без возможности восстановления?")}</section>'''
    return crm_html_response(crm_layout(f"Работа {work_id}", content, "clients"))


async def crm_update_work(request: web.Request) -> web.Response:
    denied = await crm_require_auth(request)
    if denied:
        return denied
    work_id = int(request.match_info["work_id"])
    data = await request.post()
    if not crm_csrf_valid(request, data):
        raise web.HTTPForbidden(text="Проверка формы не пройдена. Обновите страницу и повторите.")
    description = str(data.get("work_description", "")).strip()[:1000]
    status = str(data.get("status", "")).strip()[:80]
    vehicle_text = str(data.get("vehicle_id", "")).strip()
    try:
        amount = crm_parse_optional_amount(data.get("amount"))
        next_date = crm_parse_optional_date(data.get("next_service_date"))
    except ValueError as exc:
        return crm_form_error("Работа не сохранена", str(exc), f"/crm/work/{work_id}/edit")
    if not description or not status:
        return crm_form_error("Работа не сохранена", "Заполните описание работы и статус.", f"/crm/work/{work_id}/edit")
    async with pool.acquire() as c:
        async with c.transaction():
            work = await c.fetchrow("SELECT customer_id FROM work_orders WHERE id=$1", work_id)
            if not work:
                raise web.HTTPNotFound()
            customer_id = work["customer_id"]
            vehicle_id = None
            if vehicle_text:
                try:
                    requested_vehicle_id = int(vehicle_text)
                except ValueError:
                    return crm_form_error("Работа не сохранена", "Некорректный выбор автомобиля.", f"/crm/work/{work_id}/edit")
                vehicle_id = await c.fetchval("SELECT id FROM vehicles WHERE id=$1 AND customer_id=$2", requested_vehicle_id, customer_id)
                if not vehicle_id:
                    return crm_form_error("Работа не сохранена", "Выбранный автомобиль не принадлежит этому клиенту.", f"/crm/work/{work_id}/edit")
            await c.execute("UPDATE work_orders SET vehicle_id=$1,work_description=$2,amount=$3,status=$4,next_service_date=$5 WHERE id=$6", vehicle_id, description, amount, status, next_date, work_id)
            if vehicle_id:
                await c.execute("UPDATE vehicles SET next_service_date=$1,updated_at=NOW() WHERE id=$2", next_date, vehicle_id)
            await c.execute("UPDATE customers SET updated_at=NOW() WHERE id=$1", customer_id)
    raise web.HTTPSeeOther(f"/crm/client/{customer_id}?saved=1")


async def crm_add_work(request: web.Request) -> web.Response:
    denied = await crm_require_auth(request)
    if denied:
        return denied
    customer_id = int(request.match_info["customer_id"])
    data = await request.post()
    if not crm_csrf_valid(request, data):
        raise web.HTTPForbidden(text="Проверка формы не пройдена. Обновите страницу и повторите.")
    description = str(data.get("work_description", "")).strip()[:1000]
    if not description:
        raise web.HTTPBadRequest(text="Не указано описание работы")
    try:
        amount = crm_parse_optional_amount(data.get("amount"))
    except ValueError as exc:
        return crm_form_error("Работа не сохранена", str(exc), f"/crm/client/{customer_id}")
    status = str(data.get("status", "выполнено")).strip()[:80] or "выполнено"
    next_date_text = str(data.get("next_service_date", "")).strip()
    next_date = None
    if next_date_text:
        try:
            next_date = date.fromisoformat(next_date_text)
        except ValueError:
            raise web.HTTPBadRequest(text="Некорректная дата следующего ТО")
    vehicle_text = str(data.get("vehicle_id", "")).strip()
    async with pool.acquire() as c:
        customer_exists = await c.fetchval("SELECT EXISTS(SELECT 1 FROM customers WHERE id=$1)", customer_id)
        if not customer_exists:
            raise web.HTTPNotFound()
        vehicle_id = None
        if vehicle_text:
            try:
                requested_vehicle_id = int(vehicle_text)
            except ValueError:
                raise web.HTTPBadRequest(text="Некорректный автомобиль")
            vehicle_id = await c.fetchval("SELECT id FROM vehicles WHERE id=$1 AND customer_id=$2", requested_vehicle_id, customer_id)
            if not vehicle_id:
                raise web.HTTPBadRequest(text="Автомобиль не принадлежит этому клиенту")
        else:
            vehicle_id = await c.fetchval("SELECT id FROM vehicles WHERE customer_id=$1 ORDER BY id DESC LIMIT 1", customer_id)
        await c.execute("""INSERT INTO work_orders(customer_id,vehicle_id,work_description,amount,status,next_service_date)
            VALUES($1,$2,$3,$4,$5,$6)""", customer_id, vehicle_id, description, amount, status, next_date)
        if vehicle_id and next_date:
            await c.execute("""UPDATE vehicles SET next_service_date=COALESCE($1,next_service_date),updated_at=NOW() WHERE id=$2""", next_date, vehicle_id)
        await c.execute("UPDATE customers SET updated_at=NOW() WHERE id=$1", customer_id)
    raise web.HTTPSeeOther(f"/crm/client/{customer_id}")


async def crm_leads(request: web.Request) -> web.Response:
    denied = await crm_require_auth(request)
    if denied:
        return denied
    async with pool.acquire() as c:
        rows = await c.fetch("""SELECT l.id,l.platform,l.details,l.complaint,l.service_name,l.status,l.appointment_date,l.requested_appointment,l.created_at,c.id customer_id,c.name,c.phone,v.make_model
            FROM leads l JOIN customers c ON c.id=l.customer_id LEFT JOIN vehicles v ON v.id=l.vehicle_id
            ORDER BY l.created_at DESC LIMIT 300""")
    rows_html = "".join(
        f'<tr><td>#{r["id"]}</td><td>{crm_datetime(r["created_at"])}</td><td><a href="/crm/client/{r["customer_id"]}">{crm_e(r["name"])}</a><br>{crm_e(r["phone"])}</td>'
        f'<td>{crm_e(r["platform"])}</td><td>{crm_e(r["service_name"] or r["complaint"] or r["details"][:300])}</td>'
        f'<td>{crm_e(r["make_model"])}</td>'
        f'<td><span class="pill {"green" if r["status"] == "confirmed" else "amber" if r["status"] in ("new", "incomplete") else ""}">{crm_e(r["status"])}</span></td>'
        f'<td>{crm_appointment(r["appointment_date"] or r["requested_appointment"])}</td>'
        f'<td><a class="btn btn-light" href="/crm/lead/{r["id"]}/edit">Изменить</a>'
        f'{crm_delete_form(request, f"/crm/lead/{r["id"]}/delete", "Удалить эту заявку без возможности восстановления?")}</td></tr>' for r in rows)
    if not rows_html:
        rows_html = '<tr><td colspan="9" class="empty">Заявок пока нет.</td></tr>'
    content = f'''<h1>Заявки и записи</h1><p class="muted">Последние 300 обращений из Telegram, MAX и прямых записей из CRM.</p><div class="card table-wrap"><table><thead><tr><th>№</th><th>Дата</th><th>Клиент</th><th>Канал</th><th>Обращение</th><th>Автомобиль</th><th>Статус</th><th>Время</th><th>Действие</th></tr></thead><tbody>{rows_html}</tbody></table></div>'''
    return crm_html_response(crm_layout("Заявки", content, "leads"))


async def crm_delete_customer(request: web.Request) -> web.Response:
    denied = await crm_require_auth(request)
    if denied:
        return denied
    customer_id = int(request.match_info["customer_id"])
    data = await request.post()
    if not crm_csrf_valid(request, data):
        raise web.HTTPForbidden(text="Проверка формы не пройдена. Обновите страницу и повторите.")
    async with pool.acquire() as c:
        async with c.transaction():
            deleted_id = await c.fetchval("DELETE FROM customers WHERE id=$1 RETURNING id", customer_id)
            if not deleted_id:
                raise web.HTTPNotFound()
    # The database cascades this deletion to the customer's vehicles, leads,
    # work orders and channel records by the declared foreign-key rules.
    raise web.HTTPSeeOther("/crm/clients?deleted=1")


async def crm_delete_vehicle(request: web.Request) -> web.Response:
    denied = await crm_require_auth(request)
    if denied:
        return denied
    customer_id = int(request.match_info["customer_id"])
    vehicle_id = int(request.match_info["vehicle_id"])
    data = await request.post()
    if not crm_csrf_valid(request, data):
        raise web.HTTPForbidden(text="Проверка формы не пройдена. Обновите страницу и повторите.")
    async with pool.acquire() as c:
        async with c.transaction():
            deleted_id = await c.fetchval(
                "DELETE FROM vehicles WHERE id=$1 AND customer_id=$2 RETURNING id", vehicle_id, customer_id
            )
            if not deleted_id:
                raise web.HTTPNotFound()
            # work_orders.vehicle_id is ON DELETE SET NULL, so service history remains.
            await c.execute("UPDATE customers SET updated_at=NOW() WHERE id=$1", customer_id)
    raise web.HTTPSeeOther(f"/crm/client/{customer_id}?deleted=1")


async def crm_delete_lead(request: web.Request) -> web.Response:
    denied = await crm_require_auth(request)
    if denied:
        return denied
    lead_id = int(request.match_info["lead_id"])
    data = await request.post()
    if not crm_csrf_valid(request, data):
        raise web.HTTPForbidden(text="Проверка формы не пройдена. Обновите страницу и повторите.")
    async with pool.acquire() as c:
        async with c.transaction():
            customer_id = await c.fetchval("DELETE FROM leads WHERE id=$1 RETURNING customer_id", lead_id)
            if customer_id is None:
                raise web.HTTPNotFound()
            await c.execute("UPDATE customers SET updated_at=NOW() WHERE id=$1", customer_id)
    raise web.HTTPSeeOther(f"/crm/client/{customer_id}?deleted=1")


async def crm_delete_work(request: web.Request) -> web.Response:
    denied = await crm_require_auth(request)
    if denied:
        return denied
    work_id = int(request.match_info["work_id"])
    data = await request.post()
    if not crm_csrf_valid(request, data):
        raise web.HTTPForbidden(text="Проверка формы не пройдена. Обновите страницу и повторите.")
    async with pool.acquire() as c:
        async with c.transaction():
            customer_id = await c.fetchval("DELETE FROM work_orders WHERE id=$1 RETURNING customer_id", work_id)
            if customer_id is None:
                raise web.HTTPNotFound()
            await c.execute("UPDATE customers SET updated_at=NOW() WHERE id=$1", customer_id)
    raise web.HTTPSeeOther(f"/crm/client/{customer_id}?deleted=1")


async def crm_maintenance(request: web.Request) -> web.Response:
    denied = await crm_require_auth(request)
    if denied:
        return denied
    async with pool.acquire() as c:
        rows = await c.fetch("""SELECT v.id,v.make_model,v.mileage_km,v.next_service_date,v.status,c.id customer_id,c.name,c.phone
            FROM vehicles v JOIN customers c ON c.id=v.customer_id WHERE v.next_service_date IS NOT NULL
            ORDER BY v.next_service_date ASC LIMIT 300""")
    rows_html = "".join(
        f'<tr><td><a href="/crm/client/{r["customer_id"]}">{crm_e(r["name"])}</a></td><td>{crm_e(r["phone"])}</td>'
        f'<td>{crm_e(r["make_model"])}</td><td>{crm_e(str(r["mileage_km"]) + " км" if r["mileage_km"] is not None else "—")}</td>'
        f'<td>{crm_date(r["next_service_date"])}</td><td>{crm_e(r["status"])}</td>'
        f'<td><a class="btn btn-light" href="/crm/client/{r["customer_id"]}/vehicle/{r["id"]}/edit">Изменить</a>'
        f'{crm_delete_form(request, f"/crm/client/{r["customer_id"]}/vehicle/{r["id"]}/delete", "Удалить этот автомобиль? История выполненных работ сохранится, но автомобиль будет отвязан.")}</td></tr>' for r in rows)
    if not rows_html:
        rows_html = '<tr><td colspan="7" class="empty">Даты следующего ТО пока не указаны.</td></tr>'
    content = f'''<h1>Следующее ТО</h1><p class="muted">Список автомобилей с сохранённой датой следующего обслуживания. Ближайшие даты расположены первыми.</p><div class="card table-wrap"><table><thead><tr><th>Клиент</th><th>Телефон</th><th>Автомобиль</th><th>Пробег</th><th>Дата ТО</th><th>Статус</th><th>Действие</th></tr></thead><tbody>{rows_html}</tbody></table></div>'''
    return crm_html_response(crm_layout("Следующее ТО", content, "maintenance"))

# ======================= END WEB CRM PANEL =======================


async def health(request: web.Request):
    return web.json_response({"status": "ok", "service": "Din Auto RVK", "database": pool is not None})


async def startup(app: web.Application):
    global http
    ctx = ssl.create_default_context(cafile=certifi.where())
    ca_file = os.path.join(os.path.dirname(__file__), "russian_trusted_root_ca.pem")
    if os.path.exists(ca_file):
        try:
            ctx.load_verify_locations(cafile=ca_file)
        except Exception:
            log.exception("Не удалось загрузить russian_trusted_root_ca.pem")
    http = aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ctx))
    if shutil.which("ffmpeg"):
        log.info("FFmpeg доступен: MAX MP3/M4A можно конвертировать для SpeechKit")
    else:
        log.warning(
            "FFmpeg не установлен: MAX OggOpus и совместимый WAV будут распознаваться, "
            "но MP3/M4A требуют RAILPACK_DEPLOY_APT_PACKAGES='... ffmpeg'"
        )
    try:
        await init_db()
    except Exception:
        log.exception("PostgreSQL недоступна: бот продолжит работу без CRM")
    if bot:
        asyncio.create_task(dp.start_polling(bot))
    if MAX_TOKEN and MAX_WEBHOOK_URL:
        try:
            result = await max_request("POST", "/subscriptions", data={
                "url": MAX_WEBHOOK_URL, "update_types": ["message_created"],
                **({"secret": MAX_WEBHOOK_SECRET} if MAX_WEBHOOK_SECRET else {})
            })
            log.info("MAX webhook registration: %s", str(result)[:300])
        except Exception:
            log.exception("Ошибка регистрации MAX webhook; Telegram продолжит работу")
    log.info("HTTP-сервер запущен на порту %s", PORT)


async def cleanup(app: web.Application):
    global http, pool
    if bot:
        await bot.session.close()
    if http:
        await http.close()
        http = None
    if pool:
        await pool.close()
        pool = None


def create_app():
    app = web.Application(client_max_size=2 * 1024 * 1024)
    app.router.add_get("/", health)
    app.router.add_get("/crm", crm_dashboard)
    app.router.add_get("/crm/", crm_dashboard)
    app.router.add_get("/crm/login", crm_login)
    app.router.add_post("/crm/login", crm_login)
    app.router.add_get("/crm/logout", crm_logout)
    app.router.add_get("/crm/clients", crm_clients)
    app.router.add_get("/crm/booking", crm_booking_start)
    app.router.add_post("/crm/booking", crm_create_manual_booking)
    app.router.add_get("/crm/client/{customer_id:[0-9]+}", crm_client_card)
    app.router.add_get("/crm/client/{customer_id:[0-9]+}/booking", crm_booking_page)
    app.router.add_post("/crm/client/{customer_id:[0-9]+}/booking", crm_create_booking)
    app.router.add_post("/crm/client/{customer_id:[0-9]+}/update", crm_update_customer)
    app.router.add_post("/crm/client/{customer_id:[0-9]+}/delete", crm_delete_customer)
    app.router.add_get("/crm/client/{customer_id:[0-9]+}/vehicle/{vehicle_id:[0-9]+}/edit", crm_vehicle_edit)
    app.router.add_post("/crm/client/{customer_id:[0-9]+}/vehicle/{vehicle_id:[0-9]+}/update", crm_update_vehicle)
    app.router.add_post("/crm/client/{customer_id:[0-9]+}/vehicle/{vehicle_id:[0-9]+}/delete", crm_delete_vehicle)
    app.router.add_post("/crm/client/{customer_id:[0-9]+}/work", crm_add_work)
    app.router.add_get("/crm/lead/{lead_id:[0-9]+}/edit", crm_lead_edit)
    app.router.add_post("/crm/lead/{lead_id:[0-9]+}/update", crm_update_lead)
    app.router.add_post("/crm/lead/{lead_id:[0-9]+}/delete", crm_delete_lead)
    app.router.add_get("/crm/work/{work_id:[0-9]+}/edit", crm_work_edit)
    app.router.add_post("/crm/work/{work_id:[0-9]+}/update", crm_update_work)
    app.router.add_post("/crm/work/{work_id:[0-9]+}/delete", crm_delete_work)
    app.router.add_get("/crm/leads", crm_leads)
    app.router.add_get("/crm/maintenance", crm_maintenance)
    app.router.add_get("/health", health)
    app.router.add_post(MAX_WEBHOOK_PATH, webhook)
    app.on_startup.append(startup)
    app.on_cleanup.append(cleanup)
    return app


if __name__ == "__main__":
    if not BOT_TOKEN:
        log.warning("BOT_TOKEN не задан: Telegram polling не запустится.")
    web.run_app(create_app(), host="0.0.0.0", port=PORT)
