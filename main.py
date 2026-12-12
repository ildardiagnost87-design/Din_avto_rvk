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
    return AI_HISTORY.setdefault(conversation_key, deque(maxlen=10))


async def generate_ai_answer(user_text: str, conversation_key: str) -> str:
    """Общая функция ИИ с короткой памятью диалога отдельно для каждого клиента."""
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
            *list(get_ai_history(conversation_key)),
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
        final_answer = str(answer).strip() if answer else "Не удалось сформировать ответ."
        history = get_ai_history(conversation_key)
        history.append({"role": "user", "content": user_text[:2000]})
        history.append({"role": "assistant", "content": final_answer[:2000]})
        return final_answer

    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError):
        logger.exception("Ошибка обращения к YandexGPT")
        return "Сервис временно недоступен. Попробуйте немного позже."
    except Exception:
        logger.exception("Неожиданная ошибка при обработке запроса к YandexGPT")
        return "Сервис временно недоступен. Попробуйте немного позже."


async def synthesize_voice(text: str) -> bytes | None:
    """Convert a short customer-facing answer to OggOpus using Yandex SpeechKit."""
    if not VOICE_REPLIES_ENABLED or not YANDEX_API_KEY:
        return None
    if HTTP_SESSION is None:
        logger.warning("SpeechKit пропущен: HTTP-сессия ещё не создана")
        return None

    # Strip common Markdown symbols so they are not read aloud. Keep the
    # voice answer reasonably short; the full response remains available as text.
    spoken_text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text or "")
    spoken_text = re.sub(r"[`*_#>]+", "", spoken_text)
    spoken_text = re.sub(r"\s+", " ", spoken_text).strip()[:1200]
    if not spoken_text:
        return None

    headers = {"Authorization": f"Api-Key {YANDEX_API_KEY}"}
    # API-key authentication for a service account uses its own folder; do not
    # pass folderId in the request. The service account needs ai.speechkit-tts.user.
    form = {
        "text": spoken_text,
        "lang": "ru-RU",
        "voice": SPEECHKIT_VOICE,
        "format": "oggopus",
        "speed": "1.0",
    }
    try:
        async with HTTP_SESSION.post(
            SPEECHKIT_TTS_URL, headers=headers, data=form
        ) as response:
            if response.status != 200:
                error_text = (await response.text())[:500]
                logger.warning(
                    "SpeechKit TTS вернул HTTP %s: %s", response.status, error_text
                )
                return None
            audio = await response.read()
            if not audio.startswith(b"OggS"):
                logger.warning("SpeechKit вернул данные не в формате Ogg; голосовой ответ пропущен")
                return None
            return audio
    except (aiohttp.ClientError, asyncio.TimeoutError):
        logger.exception("Ошибка синтеза речи SpeechKit")
        return None


async def send_telegram_ai_reply(message: Message, text: str) -> None:
    """Send the readable answer first, then an optional OggOpus voice message."""
    await message.answer(text, reply_markup=telegram_menu())
    audio = await synthesize_voice(text)
    if audio:
        try:
            await message.answer_voice(
                BufferedInputFile(audio, filename="din-auto-rvk.ogg")
            )
        except Exception:
            logger.exception("Не удалось отправить голосовой ответ в Telegram")


# -------------------- Shared customer journey --------------------

MENU_BOOK = "📅 Записаться"
MENU_CALL = "📞 Позвонить"
MENU_PRICE = "💰 Прайс"
MENU_SERVICES = "🧰 Услуги"
MENU_MASTER = "👨‍🔧 Связаться с мастером"
MENU_ADDRESS = "📍 Адрес"
MENU_CANCEL = "Отмена"

PENDING_TELEGRAM: set[int] = set()
PENDING_MAX: set[str] = set()


def clean_choice(value: str) -> str:
    return (value or "").strip().lower().replace("ё", "е")


def contains_phone_number(value: str) -> bool:
    # Accept a common Russian number with or without +7/8 and ordinary separators.
    pattern = re.compile(r"(?<!\d)(?:\+?7|8)?[\s().-]*(?:\d[\s().-]*){10}(?!\d)")
    return bool(pattern.search(value or ""))


def telegram_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=MENU_BOOK), KeyboardButton(text=MENU_CALL)],
            [KeyboardButton(text=MENU_PRICE), KeyboardButton(text=MENU_SERVICES)],
            [KeyboardButton(text=MENU_ADDRESS), KeyboardButton(text=MENU_MASTER)],
        ],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Выберите, чем помочь",
    )


def max_menu_attachments() -> list[dict[str, Any]]:
    # MAX message buttons send their visible text as a new user message.
    buttons = [
        [{"type": "message", "text": MENU_BOOK}],
        [{"type": "message", "text": MENU_CALL}],
        [{"type": "message", "text": MENU_PRICE}],
        [{"type": "message", "text": MENU_SERVICES}],
        [{"type": "message", "text": MENU_ADDRESS}],
        [{"type": "message", "text": MENU_MASTER}],
    ]
    return [{"type": "inline_keyboard", "payload": {"buttons": buttons}}]


def welcome_text() -> str:
    return (
        "Здравствуйте! Вы обратились в Din Auto RVK — автосервис в Раевском.\n\n"
        "Помогу быстро сориентироваться и связаться с мастером. "
        "Выберите нужное действие ниже — длинную анкету заполнять не придётся."
    )


def booking_prompt(kind: str = "booking") -> str:
    lead_word = "заявку на запись" if kind == "booking" else "сообщение мастеру"
    return (
        f"Чтобы передать {lead_word}, отправьте всё одним сообщением:\n"
        "• как к вам обращаться;\n"
        "• номер телефона для связи;\n"
        "• марку/модель автомобиля;\n"
        "• что нужно сделать или какая проблема.\n\n"
        "Можно написать только то, что знаете — мастер уточнит остальное. "
        "Отправляя сообщение, вы разрешаете передать указанные данные мастеру Din Auto RVK "
        "для ответа по вашей заявке.\n\n"
        "Для отмены нажмите «Отмена»."
    )


def price_text() -> str:
    if PRICE_LIST_TEXT:
        return "Актуальный прайс Din Auto RVK:\n\n" + PRICE_LIST_TEXT
    return (
        "💰 Прайс Din Auto RVK\n\n"
        "Точная стоимость зависит от автомобиля и объёма работ. Я не называю неподтверждённые суммы.\n\n"
        "Нажмите «Записаться» и одним сообщением укажите автомобиль и нужную услугу — "
        "мастер уточнит цену и дальнейшие действия."
    )


def services_text() -> str:
    return (
        "🧰 Чем поможет Din Auto RVK\n\n"
        "• консультация по автомобильной неисправности;\n"
        "• предварительная заявка на диагностику;\n"
        "• обращение по ремонту автомобиля.\n\n"
        "Опишите задачу одним сообщением через кнопку «Записаться» — мастер подскажет, "
        "какой следующий шаг нужен именно в вашем случае."
    )


def address_text() -> str:
    if BUSINESS_ADDRESS:
        return (
            f"📍 Адрес Din Auto RVK: {BUSINESS_ADDRESS}\n\n"
            "Перед выездом лучше согласовать время с мастером через кнопку «Записаться»."
        )
    return "Адрес пока не добавлен. Нажмите «Связаться с мастером», чтобы уточнить расположение."


def phone_text() -> str:
    if BUSINESS_PHONE:
        return (
            f"📞 Телефон Din Auto RVK: {BUSINESS_PHONE}\n\n"
            "Нажмите на номер, чтобы позвонить, или скопируйте его. "
            "Если удобнее, оставьте заявку через кнопку «Записаться»."
        )
    return (
        "📞 Номер автосервиса пока не добавлен в меню.\n\n"
        "Чтобы не терять время, нажмите «Записаться» и оставьте свой номер одним сообщением — "
        "после настройки уведомлений заявка будет направляться мастеру."
    )


async def notify_owner(
    platform: str,
    customer_name: str,
    username: str,
    customer_id: str,
    lead_kind: str,
    details: str,
) -> bool:
    """Send the lead to the owner's Telegram chat. Never claim delivery if not sent."""
    if not OWNER_TELEGRAM_ID:
        logger.warning("Заявка получена из %s, но OWNER_TELEGRAM_ID не настроен", platform)
        return False

    username_line = f"@{username}" if username else "не указан"
    notification = (
        "🚗 НОВАЯ ЗАЯВКА — DIN AUTO RVK\n\n"
        f"Тип: {lead_kind}\n"
        f"Канал: {platform}\n"
        f"Имя: {customer_name or 'не указано'}\n"
        f"Профиль: {username_line}\n"
        f"ID клиента: {customer_id}\n\n"
        "Сообщение клиента:\n"
        f"{details[:2500]}"
    )
    try:
        await bot.send_message(OWNER_TELEGRAM_ID, notification)
        logger.info("Новая заявка из %s передана владельцу Telegram", platform)
        return True
    except Exception:
        logger.exception("Не удалось передать заявку владельцу Telegram")
        return False


async def customer_lead_result(send_func, sent: bool, platform: str) -> None:
    if sent:
        text = (
            "Спасибо! Ваша заявка передана мастеру Din Auto RVK. "
            "С вами свяжутся по указанному номеру.\n\n"
            "Пока можете посмотреть услуги или прайс в меню."
        )
    else:
        phone_note = f"\nТелефон автосервиса: {BUSINESS_PHONE}" if BUSINESS_PHONE else ""
        text = (
            "Сообщение получено ботом, но автоматическое уведомление мастеру пока не настроено. "
            "Не хочу обещать, что мастер уже получил заявку. "
            "Свяжитесь с сервисом по телефону или напишите позже." + phone_note
        )
    await send_func(text)


# -------------------- Telegram --------------------

@dp.message(Command("myid"))
async def show_telegram_id(message: Message) -> None:
    await message.answer(
        f"Ваш Telegram ID: {message.chat.id}\n\n"
        "Чтобы бот присылал вам заявки клиентов, добавьте это число в Railway "
        "как переменную OWNER_TELEGRAM_ID.",
        reply_markup=telegram_menu(),
    )


@dp.message(CommandStart())
async def start(message: Message) -> None:
    PENDING_TELEGRAM.discard(message.chat.id)
    await message.answer(welcome_text(), reply_markup=telegram_menu())


@dp.message(Command("help"))
async def help_command(message: Message) -> None:
    await message.answer(
        "Я могу помочь с записью, услугами, прайсом и вопросами по автомобилю. "
        "Для связи с мастером выберите кнопку в меню.",
        reply_markup=telegram_menu(),
    )


@dp.message()
async def handle_telegram_message(message: Message) -> None:
    text = (message.text or "").strip()
    choice = clean_choice(text)
    chat_id = message.chat.id

    if not text:
        await message.answer("Напишите сообщение текстом или выберите действие в меню.", reply_markup=telegram_menu())
        return

    if choice in {clean_choice(MENU_BOOK), "записаться", "запись", "записаться на диагностику"}:
        PENDING_TELEGRAM.add(chat_id)
        await message.answer(booking_prompt("booking"), reply_markup=telegram_menu())
        return

    if choice in {clean_choice(MENU_MASTER), "связаться с мастером", "мастер", "оператор"}:
        PENDING_TELEGRAM.add(chat_id)
        await message.answer(booking_prompt("question"), reply_markup=telegram_menu())
        return

    if choice in {clean_choice(MENU_CALL), "позвонить", "телефон", "номер телефона"}:
        PENDING_TELEGRAM.discard(chat_id)
        await message.answer(phone_text(), reply_markup=telegram_menu())
        return

    if choice in {clean_choice(MENU_ADDRESS), "адрес", "где находитесь", "как добраться"}:
        PENDING_TELEGRAM.discard(chat_id)
        await message.answer(address_text(), reply_markup=telegram_menu())
        return

    if choice in {clean_choice(MENU_PRICE), "прайс", "цены", "стоимость"}:
        PENDING_TELEGRAM.discard(chat_id)
        await message.answer(price_text(), reply_markup=telegram_menu())
        return

    if choice in {clean_choice(MENU_SERVICES), "услуги", "что делаете"}:
        PENDING_TELEGRAM.discard(chat_id)
        await message.answer(services_text(), reply_markup=telegram_menu())
        return

    if choice in {clean_choice(MENU_CANCEL), "отмена", "назад", "в меню"}:
        PENDING_TELEGRAM.discard(chat_id)
        await message.answer("Хорошо, вернул главное меню. Чем помочь?", reply_markup=telegram_menu())
        return

    if chat_id in PENDING_TELEGRAM:
        if not contains_phone_number(text):
            await message.answer(
                "Добавьте в это же сообщение номер телефона для связи "
                "(например, +7 900 000-00-00). Остальные данные повторять не нужно.",
                reply_markup=telegram_menu(),
            )
            return
        PENDING_TELEGRAM.discard(chat_id)
        sent = await notify_owner(
            platform="Telegram",
            customer_name=(message.from_user.full_name if message.from_user else ""),
            username=(message.from_user.username if message.from_user else ""),
            customer_id=str(chat_id),
            lead_kind="Запись / связь с мастером",
            details=text,
        )
        await customer_lead_result(
            lambda response: message.answer(response, reply_markup=telegram_menu()),
            sent,
            "Telegram",
        )
        return

    answer = await generate_ai_answer(text, f"telegram:{chat_id}")
    reply_text = answer + "\n\nЧтобы записаться или поговорить с мастером, выберите действие в меню."
    await send_telegram_ai_reply(message, reply_text)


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


async def send_max_message(
    target: dict[str, str],
    text: str,
    with_menu: bool = True,
) -> None:
    if not MAX_BOT_TOKEN:
        logger.warning("MAX_BOT_TOKEN не задан; ответ в MAX не отправлен")
        return
    if HTTP_SESSION is None:
        raise RuntimeError("HTTP-сессия ещё не создана")

    headers = {
        "Authorization": MAX_BOT_TOKEN,
        "Content-Type": "application/json",
    }
    chunks = split_max_text(text)
    for index, chunk in enumerate(chunks):
        if index:
            await asyncio.sleep(0.55)
        payload: dict[str, Any] = {"text": chunk}
        if with_menu and index == len(chunks) - 1:
            payload["attachments"] = max_menu_attachments()
        async with HTTP_SESSION.post(
            f"{MAX_API_BASE}/messages",
            params=target,
            headers=headers,
            json=payload,
        ) as response:
            result = await response.json(content_type=None)
            if response.status >= 400 or result.get("success") is False:
                raise RuntimeError(f"MAX API error {response.status}: {result}")


async def send_max_audio(target: dict[str, str], audio: bytes) -> None:
    """Upload Ogg audio and send it as a MAX audio attachment."""
    if not MAX_BOT_TOKEN or HTTP_SESSION is None:
        return

    headers = {"Authorization": MAX_BOT_TOKEN}
    try:
        # 1. Ask MAX for a one-time upload URL and media token.
        async with HTTP_SESSION.post(
            f"{MAX_API_BASE}/uploads", params={"type": "audio"}, headers=headers
        ) as response:
            upload_info = await response.json(content_type=None)
            if response.status >= 400 or not upload_info.get("url") or not upload_info.get("token"):
                logger.warning("MAX не выдал URL для аудио (HTTP %s): %s", response.status, upload_info)
                return

        # 2. Upload the audio to the returned media host.
        form = aiohttp.FormData()
        form.add_field(
            "data", audio, filename="din-auto-rvk.ogg", content_type="audio/ogg"
        )
        async with HTTP_SESSION.post(upload_info["url"], data=form) as response:
            upload_result = await response.text()
            if response.status >= 400:
                logger.warning("MAX не принял аудио (HTTP %s): %s", response.status, upload_result[:500])
                return

        # MAX may need time to process the uploaded file. Retry only the
        # documented not-ready / transient HTTP failure cases with backoff.
        audio_payload = {
            "attachments": [
                {
                    "type": "audio",
                    "text": "Голосовой ответ Din Auto RVK",
                    "payload": {"token": upload_info["token"]},
                }
            ]
        }
        delays = (1.0, 2.0, 4.0, 7.0)
        for attempt, delay in enumerate(delays, start=1):
            await asyncio.sleep(delay)
            async with HTTP_SESSION.post(
                f"{MAX_API_BASE}/messages",
                params=target,
                headers={**headers, "Content-Type": "application/json"},
                json=audio_payload,
            ) as response:
                result = await response.json(content_type=None)
                if response.status < 400 and result.get("success") is not False:
                    logger.info("Голосовой ответ отправлен в MAX")
                    return
                error_text = str(result)[:700]
                is_not_ready = (
                    "attachment.not.ready" in error_text
                    or "file.not.processed" in error_text
                )
                if not is_not_ready and response.status < 500:
                    logger.warning(
                        "MAX отклонил голосовой ответ (HTTP %s): %s",
                        response.status, error_text
                    )
                    return
                logger.warning(
                    "MAX ещё обрабатывает аудио или временно недоступен "
                    "(попытка %s/%s, HTTP %s): %s",
                    attempt, len(delays), response.status, error_text
                )
        logger.error("MAX не отправил голосовой ответ после повторных попыток")
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        logger.exception("Не удалось загрузить или отправить аудио в MAX")


async def send_max_ai_reply(target: dict[str, str], text: str) -> None:
    """Send a text answer with its menu, followed by a voice version when enabled."""
    await send_max_message(target, text)
    audio = await synthesize_voice(text)
    if audio:
        await send_max_audio(target, audio)


def max_customer_identity(update: dict[str, Any], message: dict[str, Any] | None = None) -> tuple[str, str, str]:
    message = message or {}
    sender = message.get("sender") or update.get("user") or {}
    user_id = str(sender.get("user_id") or "")
    full_name = " ".join(
        part for part in [sender.get("first_name", ""), sender.get("last_name", "")] if part
    ).strip()
    username = str(sender.get("username") or "")
    return user_id, full_name, username


async def process_max_update(update: dict[str, Any]) -> None:
    update_type = update.get("update_type")

    if update_type == "bot_started":
        target = max_target(update)
        if target:
            await send_max_message(target, welcome_text())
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
        await send_max_message(target, "Пожалуйста, отправьте сообщение текстом или выберите действие в меню.")
        return

    choice = clean_choice(text)
    user_id, full_name, username = max_customer_identity(update, message)
    key = user_id or str(target.get("chat_id") or "")

    if choice in {"/start", "start"}:
        await send_max_message(target, welcome_text())
        return

    if choice in {"/help", "help"}:
        await send_max_message(target, "Выберите действие в меню: записаться, позвонить, посмотреть прайс или связаться с мастером.")
        return

    if choice in {clean_choice(MENU_BOOK), "записаться", "запись", "записаться на диагностику"}:
        if key:
            PENDING_MAX.add(key)
        await send_max_message(target, booking_prompt("booking"))
        return

    if choice in {clean_choice(MENU_MASTER), "связаться с мастером", "мастер", "оператор"}:
        if key:
            PENDING_MAX.add(key)
        await send_max_message(target, booking_prompt("question"))
        return

    if choice in {clean_choice(MENU_CALL), "позвонить", "телефон", "номер телефона"}:
        if key:
            PENDING_MAX.discard(key)
        await send_max_message(target, phone_text())
        return

    if choice in {clean_choice(MENU_ADDRESS), "адрес", "где находитесь", "как добраться"}:
        if key:
            PENDING_MAX.discard(key)
        await send_max_message(target, address_text())
        return

    if choice in {clean_choice(MENU_PRICE), "прайс", "цены", "стоимость"}:
        if key:
            PENDING_MAX.discard(key)
        await send_max_message(target, price_text())
        return

    if choice in {clean_choice(MENU_SERVICES), "услуги", "что делаете"}:
        if key:
            PENDING_MAX.discard(key)
        await send_max_message(target, services_text())
        return

    if choice in {clean_choice(MENU_CANCEL), "отмена", "назад", "в меню"}:
        if key:
            PENDING_MAX.discard(key)
        await send_max_message(target, "Хорошо, вернул главное меню. Чем помочь?")
        return

    if key and key in PENDING_MAX:
        if not contains_phone_number(text):
            await send_max_message(
                target,
                "Добавьте в это же сообщение номер телефона для связи "
                "(например, +7 900 000-00-00). Остальные данные повторять не нужно.",
            )
            return
        PENDING_MAX.discard(key)
        sent = await notify_owner(
            platform="MAX",
            customer_name=full_name,
            username=username,
            customer_id=user_id or key,
            lead_kind="Запись / связь с мастером",
            details=text,
        )
        if sent:
            result_text = (
                "Спасибо! Ваша заявка передана мастеру Din Auto RVK. "
                "С вами свяжутся по указанному номеру."
            )
        else:
            result_text = (
                "Сообщение получено ботом, но автоматическое уведомление мастеру пока не настроено. "
                "Не хочу обещать, что мастер уже получил заявку. "
                + (f"Позвоните в сервис: {BUSINESS_PHONE}." if BUSINESS_PHONE else "Позвоните в сервис или напишите позже.")
            )
        await send_max_message(target, result_text)
        return

    answer = await generate_ai_answer(text, f"max:{key}")
    reply_text = answer + "\n\nЧтобы записаться или поговорить с мастером, выберите действие в меню."
    await send_max_ai_reply(target, reply_text)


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
            if OWNER_TELEGRAM_ID:
                logger.info("Уведомления о заявках включены: OWNER_TELEGRAM_ID задан")
            else:
                logger.warning("Уведомления о заявках не настроены: добавьте OWNER_TELEGRAM_ID в Railway Variables")
            if not BUSINESS_PHONE:
                logger.warning("BUSINESS_PHONE не задан: кнопка «Позвонить» покажет инструкцию вместо номера")
            await register_max_webhook()
            logger.info("Din Auto RVK запускается: Telegram polling + MAX webhook")
            await dp.start_polling(bot)
        finally:
            await runner.cleanup()
            await bot.session.close()
            HTTP_SESSION = None


if __name__ == "__main__":
    asyncio.run(main())
