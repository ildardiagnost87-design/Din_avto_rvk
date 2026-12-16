import asyncio
import hashlib
import html
import hmac
import json
from io import BytesIO
import logging
import os
import re
import ssl
from typing import Any
from urllib.parse import urlsplit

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
PRICE_TEXT = """ПРАЙС DIN AUTO RVK

Развал-схождение — 2 000 руб.
Компьютерная диагностика — 1 500 руб.
Чип-тюнинг (переход на Euro 2) — от 3 000 руб.
EGR / DPF off на дизельных автомобилях — от 10 000 руб.

Другие работы обговариваются индивидуально.
Для уточнения стоимости и записи свяжитесь с мастером."""
PORT = int(os.getenv("PORT", "8080"))

BOOK, CALL, PRICE, SERVICES, MASTER, ADDRESS_BTN, CANCEL = (
    "📅 Записаться", "📞 Позвонить", "💰 Прайс", "🧰 Услуги",
    "👨‍🔧 Связаться с мастером", "📍 Адрес", "Отмена"
)
SERVICES_TEXT = "Уточните у мастера стоимость диагностики, обслуживания и ремонта. Опишите задачу — поможем сориентироваться."
SYSTEM = f"""Ты — консультант автосервиса Din Auto RVK в Раевском.
Адрес: {ADDRESS}. Телефон: {PHONE}.
Известные цены:
- Развал-схождение — 2 000 рублей.
- Компьютерная диагностика — 1 500 рублей.
- Чип-тюнинг (переход на Euro 2) — от 3 000 рублей.
- EGR / DPF off на дизельных автомобилях — от 10 000 рублей.
Другие работы обговариваются индивидуально.
Отвечай по-русски кратко и понятно (2–5 предложений). Называй только указанные цены,
не придумывай стоимость других работ, свободное время, наличие запчастей и результаты
диагностики. Если цены на нужную работу нет, предложи записаться или позвонить.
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
        "Чтобы оформить заявку, нужны всего две вещи:\n"
        "1. Что случилось с автомобилем — опишите своими словами.\n"
        "2. Номер телефона для связи — обязательно.\n\n"
        "Можно отправить описание и телефон одним сообщением. Если сначала отправите только описание, "
        "я сохраню его и отдельно попрошу номер. Переписывать жалобу по шаблону не нужно.\n\n"
        "Марку и модель, имя, пробег и VIN можно добавить, если удобно.\n"
        "Пример: Lada Vesta, стук спереди на неровностях. Телефон: +7XXXXXXXXXX\n\n"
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


def complaint_from(text: str) -> str | None:
    """Извлекает жалобу или принимает свободное описание клиента без шаблона."""
    raw = (text or "").strip()
    pattern = r"(?:жалоба(?:\s+клиента)?|проблема|неисправность|что\s+случилось|что\s+беспокоит|суть\s+обращения)\s*[:\-]\s*([^\n]+)"
    match = re.search(pattern, raw, re.I)
    if match:
        value = re.sub(r"\+?\d[\d\s().-]{8,}\d", " ", match.group(1))
        value = value.strip(" .;,")
        if len(value) >= 3:
            return value[:1000]

    kept = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        if re.match(r"^(?:имя|меня зовут|зовут|телефон|номер|авто(?:мобиль)?|машина|марка|модель|пробег|одометр|vin)\s*[:\-]", line, re.I):
            continue
        line = re.sub(r"\+?\d[\d\s().-]{8,}\d", " ", line).strip(" .;,")
        if line:
            kept.append(line)
    value = " ".join(kept).strip(" .;,")
    return value[:1000] if len(value) >= 3 else None


def append_phone_to_draft(draft: str, phone: str) -> str:
    """Добавляет телефон к сохранённому сообщению, не требуя повторять жалобу."""
    return f"{draft.rstrip()}\nТелефон: {phone}".strip()


def vin_from(text: str) -> str | None:
    m = re.search(r"\b[A-HJ-NPR-Z0-9]{17}\b", text.upper())
    return m.group() if m else None


def vehicle_from(text: str) -> str | None:
    for line in text.splitlines():
        line = line.strip(" •-\t")
        if re.search(r"(авто|автомобил|машин|марка|модель)", line, re.I):
            return re.sub(r"^(авто(?:мобиль)?|машина|марка(?: и модель)?)\s*[:\-]?\s*", "", line, flags=re.I)[:160]
    return None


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
        ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS status TEXT DEFAULT 'не указан';
        ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS next_service_date DATE;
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
        CREATE INDEX IF NOT EXISTS work_orders_customer_idx ON work_orders(customer_id, created_at DESC);
        """)
    log.info("CRM PostgreSQL подключена, таблицы проверены.")


async def save_lead(platform: str, user_id: str, username: str | None, details: str) -> bool:
    """Сохраняет заявку только с телефоном; повторные обращения связывает с карточкой клиента."""
    if pool is None:
        return False

    phone = phone_from(details)
    if not phone:
        log.info("Заявка не сохранена: обязательный телефон отсутствует.")
        return False

    nm = re.search(r"(?:имя|меня зовут|зовут)\s*[:\-]?\s*([^\n,;]{2,60})", details, re.I)
    name = nm.group(1).strip() if nm else None
    vehicle, mileage, vin = vehicle_from(details), mileage_from(details), vin_from(details)
    complaint = complaint_from(details) or details.strip()[:1000]

    try:
        async with pool.acquire() as c:
            async with c.transaction():
                # Сначала ищем клиента по постоянному ID аккаунта в Telegram/MAX.
                # Это позволяет сохранить историю, даже если клиент обращается повторно.
                channel_customer_id = await c.fetchval(
                    """SELECT customer_id FROM customer_channels
                       WHERE platform=$1 AND platform_user_id=$2 FOR UPDATE""",
                    platform, str(user_id)
                )

                # Затем проверяем, не зарегистрирован ли этот номер у другого клиента.
                phone_customer_id = await c.fetchval(
                    "SELECT id FROM customers WHERE phone_normalized=$1 FOR UPDATE", phone
                )

                if channel_customer_id:
                    cid = channel_customer_id
                    if phone_customer_id and phone_customer_id != channel_customer_id:
                        # Не объединяем две карточки автоматически: сохраняем существующую
                        # привязку аккаунта, чтобы случайно не смешать данные разных людей.
                        log.warning(
                            "Номер %s уже привязан к customer_id=%s, аккаунт связан с customer_id=%s",
                            phone, phone_customer_id, channel_customer_id
                        )
                        await c.execute(
                            "UPDATE customers SET name=COALESCE($1,name), updated_at=NOW() WHERE id=$2",
                            name, cid
                        )
                    else:
                        await c.execute(
                            """UPDATE customers
                               SET name=COALESCE($1,name), phone=$2, phone_normalized=$2, updated_at=NOW()
                               WHERE id=$3""",
                            name, phone, cid
                        )
                elif phone_customer_id:
                    cid = phone_customer_id
                    await c.execute(
                        "UPDATE customers SET name=COALESCE($1,name), phone=$2, updated_at=NOW() WHERE id=$3",
                        name, phone, cid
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
                    if existing_vehicle_id:
                        await c.execute(
                            """UPDATE vehicles SET
                               make_model=COALESCE($1,make_model),
                               mileage_km=COALESCE($2,mileage_km),
                               updated_at=NOW()
                               WHERE id=$3""",
                            vehicle, mileage, existing_vehicle_id
                        )
                    else:
                        await c.execute(
                            """INSERT INTO vehicles(customer_id,make_model,vin,mileage_km)
                               VALUES($1,$2,$3,$4)""",
                            cid, vehicle, vin, mileage
                        )

                await c.execute(
                    "INSERT INTO leads(customer_id,platform,details,complaint) VALUES($1,$2,$3,$4)",
                    cid, platform, details[:8000], complaint
                )
        return True
    except Exception:
        log.exception("Ошибка сохранения заявки в PostgreSQL")
        return False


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
        rows = await c.fetch("""SELECT l.id,l.platform,l.details,l.created_at,c.name,c.phone
          FROM leads l JOIN customers c ON c.id=l.customer_id ORDER BY l.created_at DESC LIMIT 10""")
    if not rows:
        await message.answer("Заявок пока нет.")
        return
    out = ["Последние заявки:"]
    for r in rows:
        out.append(f"\n#{r['id']} {r['created_at'].astimezone().strftime('%d.%m %H:%M')} · {r['platform']}\n{r['name'] or 'Имя не указано'} · {r['phone']}\n{r['details'][:500]}")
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
        if vehicle_id:
            await c.execute("UPDATE vehicles SET status=$1, next_service_date=$2, updated_at=NOW() WHERE id=$3",
                            status, next_date, vehicle_id)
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


async def recognize_speech(audio: bytes, platform: str) -> str | None:
    """Распознаёт короткое русское Ogg/Opus-аудио через Yandex SpeechKit."""
    if not YANDEX_API_KEY or http is None:
        log.warning("SpeechKit STT недоступен: нет API-ключа или HTTP-сессии")
        return None
    if not audio or len(audio) > 1024 * 1024:
        log.warning("Аудио из %s пустое или больше 1 МБ", platform)
        return None
    if not audio.startswith(b"OggS"):
        log.warning("Аудио из %s не в формате Ogg/Opus", platform)
        return None
    try:
        async with http.post(
            STT_URL,
            params={"lang": "ru-RU", "topic": "general", "format": "oggopus"},
            headers={"Authorization": f"Api-Key {YANDEX_API_KEY}"},
            data=audio,
            timeout=35,
        ) as response:
            data = await response.json(content_type=None)
            if response.status >= 400:
                log.warning("SpeechKit STT HTTP %s для %s: %s", response.status, platform, str(data)[:500])
                return None
        result = str(data.get("result") or "").strip()
        return result[:4000] or None
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        log.exception("Ошибка распознавания речи из %s", platform)
        return None


async def download_max_voice(attachments: list[dict[str, Any]]) -> bytes | None:
    """Скачивает аудиовложение MAX с официальных CDN-доменов."""
    if http is None:
        return None
    for attachment in attachments or []:
        if attachment.get("type") != "audio":
            continue
        payload = attachment.get("payload") or {}
        url = str(payload.get("url") or "").strip()
        if not url:
            continue
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower()
        allowed = host == "okcdn.ru" or host.endswith(".okcdn.ru") or host == "oneme.ru" or host.endswith(".oneme.ru")
        if parsed.scheme != "https" or not allowed:
            log.warning("Отклонена ссылка на MAX-аудио с недоверенного адреса")
            return None
        try:
            async with http.get(url, allow_redirects=False, timeout=25) as response:
                if response.status != 200:
                    log.warning("Скачивание MAX-аудио завершилось HTTP %s", response.status)
                    return None
                audio = await response.content.read(1024 * 1024 + 1)
                if len(audio) > 1024 * 1024:
                    log.warning("MAX-аудио больше лимита SpeechKit 1 МБ")
                    return None
                return audio
        except (aiohttp.ClientError, asyncio.TimeoutError):
            log.exception("Не удалось скачать входящее аудио MAX")
            return None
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
    if not VOICE_ENABLED or not YANDEX_API_KEY or not YANDEX_FOLDER_ID or http is None:
        return None
    try:
        form = aiohttp.FormData()
        # SSML <sub> закрепляет нужное русское произношение названия бренда,
        # не меняя текстовое сообщение, которое видит клиент.
        fields = {
            "ssml": make_tts_ssml(text),
            "lang": "ru-RU",
            "voice": TTS_VOICE,
            "format": audio_format,
        }
        # Для ключа сервисного аккаунта folderId в SpeechKit не передаётся.
        if SPEECHKIT_FOLDER_ID:
            fields["folderId"] = SPEECHKIT_FOLDER_ID
        for key, value in fields.items():
            form.add_field(key, value)
        async with http.post(
            TTS_URL,
            data=form,
            headers={"Authorization": f"Api-Key {YANDEX_API_KEY}"},
            timeout=35,
        ) as r:
            audio = await r.read()
            if r.status < 400 and audio and (audio_format != "oggopus" or audio.startswith(b"OggS")):
                return audio
            log.warning("SpeechKit TTS ответ %s: %s", r.status, audio[:250])
    except Exception:
        log.exception("Ошибка SpeechKit TTS")
    return None


async def answer_tg(message: Message, text: str, *, with_menu: bool = True):
    """Отправляет клиенту текстовый и голосовой ответ Telegram."""
    await message.answer(text, reply_markup=keyboard() if with_menu else None)
    audio = await make_voice(text)
    if audio:
        try:
            await message.answer_voice(BufferedInputFile(audio, filename="din-auto-rvk.ogg"))
        except Exception:
            log.exception("Не удалось отправить голосовой ответ Telegram")


async def max_send_voice(uid: str, audio: bytes) -> bool:
    """Загружает аудио в MAX и отправляет его как аудиовложение."""
    if not MAX_TOKEN or http is None or not audio:
        return False
    try:
        upload_info = await max_request("POST", "/uploads", params={"type": "audio"})
        upload_url = str(upload_info.get("url") or "")
        token = upload_info.get("token")
        parsed = urlsplit(upload_url)
        host = (parsed.hostname or "").lower()
        allowed = host == "okcdn.ru" or host.endswith(".okcdn.ru") or host == "oneme.ru" or host.endswith(".oneme.ru")
        if parsed.scheme != "https" or not allowed or not token:
            log.warning("MAX вернул некорректный URL/токен для загрузки аудио")
            return False

        form = aiohttp.FormData()
        form.add_field("data", audio, filename="din-auto-rvk.mp3", content_type="audio/mpeg")
        async with http.post(upload_url, data=form, allow_redirects=False, timeout=40) as response:
            upload_result = await response.text()
            if response.status >= 400 or "<retval>1</retval>" not in upload_result:
                log.warning("Не удалось загрузить аудио в MAX: HTTP %s: %s", response.status, upload_result[:300])
                return False

        await max_request(
            "POST", "/messages", params={"user_id": uid},
            data={"attachments": [{"type": "audio", "payload": {"token": token}}]},
        )
        return True
    except Exception:
        log.exception("Не удалось отправить голосовой ответ в MAX")
        return False


async def notify_owner(text: str) -> bool:
    if not bot or not OWNER_ID:
        return False
    try:
        await bot.send_message(int(OWNER_ID), ("🚗 НОВАЯ ЗАЯВКА — DIN AUTO RVK\n\n" + text)[:3900])
        return True
    except Exception:
        log.exception("Не удалось уведомить владельца")
        return False


@dp.message(CommandStart())
async def start(message: Message):
    await answer_tg(message, "Здравствуйте! Это Din Auto RVK 🚗\nВыберите действие или задайте вопрос.")


@dp.message()
async def handle_tg(message: Message):
    if not message.from_user:
        return
    text = (message.text or message.caption or "").strip()
    if not text and message.voice:
        if message.voice.duration > 30 or (message.voice.file_size and message.voice.file_size > 1024 * 1024):
            await answer_tg(message, "Голосовое сообщение должно быть не длиннее 30 секунд и не больше 1 МБ. Можно отправить его частями или написать текстом.")
            return
        await message.answer("🎧 Получил голосовое сообщение. Распознаю речь…")
        try:
            audio_buffer = BytesIO()
            await bot.download(message.voice.file_id, destination=audio_buffer)
            text = await recognize_speech(audio_buffer.getvalue(), "Telegram") or ""
        except Exception:
            log.exception("Не удалось получить голосовое сообщение Telegram")
            text = ""
        if not text:
            await answer_tg(message, "Не получилось разобрать голосовое сообщение. Попробуйте ещё раз или отправьте текстом.")
            return
        await message.answer(f"📝 Я распознал: {text}")
    if not text:
        await answer_tg(message, "Пожалуйста, отправьте текст или выберите действие в меню.")
        return

    uid = message.from_user.id
    if text == CANCEL:
        pending_tg.discard(uid)
        draft_tg.pop(uid, None)
        draft_phone_tg.pop(uid, None)
        await answer_tg(message, "Заполнение отменено.")
    elif text in {BOOK, MASTER}:
        pending_tg.add(uid)
        draft_tg.pop(uid, None)
        draft_phone_tg.pop(uid, None)
        await answer_tg(message, booking_prompt())
    elif text == CALL:
        await answer_tg(message, f"Позвонить мастеру: {PHONE}")
    elif text == PRICE:
        await answer_tg(message, PRICE_TEXT)
    elif text == SERVICES:
        await answer_tg(message, SERVICES_TEXT)
    elif text == ADDRESS_BTN:
        await answer_tg(message, f"Адрес: {ADDRESS}\nТелефон: {PHONE}")
    elif uid in pending_tg:
        draft = draft_tg.get(uid, "")
        phone = phone_from(text) or draft_phone_tg.get(uid)
        complaint = complaint_from(text)

        if not draft and complaint:
            draft_tg[uid] = text.strip()
            draft = draft_tg[uid]
        elif not draft and phone and not complaint:
            draft_phone_tg[uid] = phone
            await answer_tg(message, "Номер сохранил. Теперь опишите, что случилось с автомобилем — своими словами.")
            return
        elif not draft:
            await answer_tg(message, "Опишите, что случилось с автомобилем. Можно своими словами, переписывать по шаблону не нужно.")
            return
        elif complaint and not phone:
            # Сохраняем дополнительные сведения клиента, пока ждём номер.
            draft_tg[uid] = f"{draft}\n{text.strip()}"
            await answer_tg(message, "Описание дополнил. Для завершения заявки отправьте номер телефона в формате +7XXXXXXXXXX.")
            return

        if not phone:
            await answer_tg(message, "Описание сохранил. Для завершения заявки нужен номер телефона: +7XXXXXXXXXX.")
            return

        final_details = draft
        if not phone_from(final_details):
            final_details = append_phone_to_draft(final_details, phone)
        pending_tg.discard(uid)
        draft_tg.pop(uid, None)
        draft_phone_tg.pop(uid, None)
        saved = await save_lead("telegram", str(uid), message.from_user.username, final_details)
        who = f"@{message.from_user.username}" if message.from_user.username else str(uid)
        sent = await notify_owner(f"Канал: Telegram\nКлиент: {who}\n\n{final_details}\n\nCRM: {'сохранено' if saved else 'не сохранено'}")
        await answer_tg(message, "Заявка передана мастеру. Мы свяжемся с вами." if sent else f"Не удалось передать заявку мастеру автоматически. Позвоните: {PHONE}.")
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
    """Отправляет в MAX текстовый ответ и следом его голосовую версию."""
    data: dict[str, Any] = {"text": text}
    if with_menu:
        data["attachments"] = max_keyboard(booking=booking)
    await max_request("POST", "/messages", params={"user_id": uid}, data=data)

    audio = await make_voice(text, "mp3")
    if audio:
        await max_send_voice(uid, audio)


def max_info(update: dict[str, Any]):
    msg = update.get("message") or {}
    body = msg.get("body") or {}
    sender = msg.get("sender") or update.get("user") or {}
    uid = sender.get("user_id") or sender.get("id")
    text = (body.get("text") or msg.get("text") or msg.get("caption") or "").strip()
    attachments = body.get("attachments") or msg.get("attachments") or []
    return (str(uid) if uid is not None else None, sender.get("username") or sender.get("first_name") or sender.get("name"), str(text), attachments)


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
    uid, username, text, attachments = max_info(update)
    if not uid:
        log.warning("MAX update без user_id: %s", str(update)[:400])
        return

    phone_from_contact = max_contact_phone(attachments)
    recognized_from_audio = False
    if not text:
        audio_attachment = next(
            (item for item in (attachments or []) if item.get("type") == "audio"),
            None,
        )
        if audio_attachment:
            # Если MAX уже приложил распознанный текст к аудио, используем его.
            payload = audio_attachment.get("payload") or {}
            platform_transcription = str(
                audio_attachment.get("transcription") or payload.get("transcription") or ""
            ).strip()
            if platform_transcription:
                text = platform_transcription[:4000]
            else:
                audio = await download_max_voice(attachments)
                text = await recognize_speech(audio, "MAX") if audio else ""
            if not text:
                await max_send(uid, "Не получилось распознать аудио. Отправьте короткое голосовое сообщение до 30 секунд или напишите текстом.")
                return
            recognized_from_audio = True

    if text in {"/start", "Начать", "Старт"}:
        await max_send(uid, "Здравствуйте! Это Din Auto RVK 🚗\nВыберите действие или задайте вопрос.")
    elif text in {"Отмена", "0"}:
        pending_max.discard(uid)
        draft_max.pop(uid, None)
        draft_phone_max.pop(uid, None)
        await max_send(uid, "Заполнение отменено.")
    elif text in {"1", BOOK, MASTER, "Записаться"}:
        pending_max.add(uid)
        draft_max.pop(uid, None)
        draft_phone_max.pop(uid, None)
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
        draft = draft_max.get(uid, "")
        phone = phone_from(text) or phone_from_contact or draft_phone_max.get(uid)
        complaint = complaint_from(text)

        if phone_from_contact:
            draft_phone_max[uid] = phone_from_contact
        if not draft and complaint:
            draft_max[uid] = text.strip()
            draft = draft_max[uid]
        elif not draft and phone and not complaint:
            draft_phone_max[uid] = phone
            await max_send(uid, "Номер сохранил. Теперь опишите, что случилось с автомобилем — своими словами.")
            return
        elif not draft:
            await max_send(uid, "Опишите, что случилось с автомобилем. Можно своими словами, переписывать по шаблону не нужно.")
            return
        elif complaint and not phone:
            draft_max[uid] = f"{draft}\n{text.strip()}"
            await max_send(uid, "Описание дополнил. Для завершения заявки отправьте номер телефона или нажмите «Поделиться телефоном».", booking=True)
            return

        if not phone:
            await max_send(uid, "Описание сохранил. Для завершения заявки нужен номер телефона или кнопка «Поделиться телефоном».", booking=True)
            return

        final_details = draft
        if not phone_from(final_details):
            final_details = append_phone_to_draft(final_details, phone)
        pending_max.discard(uid)
        draft_max.pop(uid, None)
        draft_phone_max.pop(uid, None)
        saved = await save_lead("max", uid, username, final_details)
        sent = await notify_owner(f"Канал: MAX\nКлиент: {username or uid}\n\n{final_details}\n\nCRM: {'сохранено' if saved else 'не сохранено'}")
        await max_send(uid, "Заявка передана мастеру. Мы свяжемся с вами." if sent else f"Не удалось передать заявку автоматически. Позвоните: {PHONE}.")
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
    app.router.add_get("/health", health)
    app.router.add_post(MAX_WEBHOOK_PATH, webhook)
    app.on_startup.append(startup)
    app.on_cleanup.append(cleanup)
    return app


if __name__ == "__main__":
    if not BOT_TOKEN:
        log.warning("BOT_TOKEN не задан: Telegram polling не запустится.")
    web.run_app(create_app(), host="0.0.0.0", port=PORT)
