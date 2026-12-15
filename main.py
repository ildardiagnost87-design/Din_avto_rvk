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
    """Извлекает отдельное поле жалобы из заявки клиента."""
    patterns = [
        r"(?:жалоба(?:\s+клиента)?|проблема|неисправность|что\s+случилось|что\s+беспокоит|суть\s+обращения)\s*[:\-]\s*([^\n]+)",
    ]
    for pattern in patterns:
        m = re.search(pattern, text or "", re.I)
        if m:
            value = m.group(1).strip(" .;,")
            if value and len(value) >= 3:
                return value[:1000]
    return None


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
    if pool is None:
        return False
    phone = phone_from(details)
    if not phone:
        return False
    nm = re.search(r"(?:имя|меня зовут|зовут)\s*[:\-]?\s*([^\n,;]{2,60})", details, re.I)
    name = nm.group(1).strip() if nm else None
    vehicle, mileage, vin = vehicle_from(details), mileage_from(details), vin_from(details)
    # Если клиент не выделил жалобу отдельной строкой, сохраняем его сообщение как есть.
    complaint = complaint_from(details) or details.strip()[:1000]
    try:
        async with pool.acquire() as c:
            async with c.transaction():
                cid = await c.fetchval("""
                  INSERT INTO customers(name,phone,phone_normalized) VALUES($1,$2,$2)
                  ON CONFLICT(phone_normalized) DO UPDATE SET
                    name=COALESCE(EXCLUDED.name,customers.name), phone=EXCLUDED.phone, updated_at=NOW()
                  RETURNING id
                """, name, phone)
                await c.execute("""
                  INSERT INTO customer_channels(customer_id,platform,platform_user_id,username)
                  VALUES($1,$2,$3,$4)
                  ON CONFLICT(platform,platform_user_id) DO UPDATE SET
                    customer_id=EXCLUDED.customer_id, username=COALESCE(EXCLUDED.username,customer_channels.username)
                """, cid, platform, str(user_id), username)
                if vehicle or mileage is not None or vin:
                    await c.execute(
                        "INSERT INTO vehicles(customer_id,make_model,vin,mileage_km) VALUES($1,$2,$3,$4)",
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
    payload = {
        "modelUri": f"gpt://{YANDEX_FOLDER_ID}/{YANDEX_MODEL}/latest",
        "completionOptions": {"stream": False, "temperature": 0.3, "maxTokens": 700},
        "messages": [{"role": "system", "text": SYSTEM}, *h[-10:], {"role": "user", "text": text}],
    }
    try:
        async with http.post(YANDEX_URL, headers={"Authorization": f"Api-Key {YANDEX_API_KEY}"}, json=payload, timeout=35) as r:
            data = await r.json(content_type=None)
            if r.status >= 400:
                log.error("Yandex API %s: %s", r.status, str(data)[:500])
                return f"Не удалось получить ответ. Позвоните: {PHONE}."
            answer = data.get("result", {}).get("alternatives", [{}])[0].get("message", {}).get("text", "")
            if not answer:
                return f"Не удалось сформировать ответ. Позвоните: {PHONE}."
            h.extend([{"role": "user", "text": text}, {"role": "assistant", "text": answer}])
            history[key] = h[-12:]
            return answer
    except Exception:
        log.exception("Ошибка YandexGPT")
        return f"Консультант временно недоступен. Позвоните: {PHONE}."


async def make_voice(text: str) -> bytes | None:
    if not VOICE_ENABLED or not YANDEX_API_KEY or not YANDEX_FOLDER_ID or http is None:
        return None
    try:
        form = aiohttp.FormData()
        for k, v in {"text": text[:900], "lang": "ru-RU", "voice": TTS_VOICE, "format": "oggopus", "folderId": YANDEX_FOLDER_ID}.items():
            form.add_field(k, v)
        async with http.post(TTS_URL, data=form, headers={"Authorization": f"Api-Key {YANDEX_API_KEY}"}, timeout=35) as r:
            audio = await r.read()
            if r.status < 400 and audio.startswith(b"OggS"):
                return audio
            log.warning("SpeechKit TTS ответ %s: %s", r.status, audio[:250])
    except Exception:
        log.exception("Ошибка SpeechKit TTS")
    return None


async def answer_tg(message: Message, text: str):
    await message.answer(text, reply_markup=keyboard())
    audio = await make_voice(text)
    if audio:
        try:
            await message.answer_voice(BufferedInputFile(audio, filename="din-auto-rvk.ogg"))
        except Exception:
            log.exception("Не удалось отправить голосовой ответ")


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
    await message.answer("Здравствуйте! Это Din Auto RVK 🚗\nВыберите действие или задайте вопрос.", reply_markup=keyboard())


@dp.message()
async def handle_tg(message: Message):
    if not message.from_user:
        return
    text = (message.text or message.caption or "").strip()
    if not text:
        if message.voice or message.audio:
            await message.answer("Пока не могу распознать голосовое сообщение. Напишите вопрос текстом или оставьте заявку.")
        else:
            await message.answer("Пожалуйста, отправьте текст или выберите действие в меню.")
        return
    uid = message.from_user.id
    if text == CANCEL:
        pending_tg.discard(uid)
        await message.answer("Заполнение отменено.", reply_markup=keyboard())
    elif text in {BOOK, MASTER}:
        pending_tg.add(uid)
        await message.answer(booking_prompt(), reply_markup=keyboard())
    elif text == CALL:
        await message.answer(f"Позвонить мастеру: {PHONE}", reply_markup=keyboard())
    elif text == PRICE:
        await message.answer(PRICE_TEXT, reply_markup=keyboard())
    elif text == SERVICES:
        await message.answer(SERVICES_TEXT, reply_markup=keyboard())
    elif text == ADDRESS_BTN:
        await message.answer(f"Адрес: {ADDRESS}\nТелефон: {PHONE}", reply_markup=keyboard())
    elif uid in pending_tg:
        if not phone_from(text):
            await message.answer("Не нашёл номер телефона. Добавьте номер в формате +7XXXXXXXXXX.")
            return
        pending_tg.discard(uid)
        saved = await save_lead("telegram", str(uid), message.from_user.username, text)
        who = f"@{message.from_user.username}" if message.from_user.username else str(uid)
        sent = await notify_owner(f"Канал: Telegram\nКлиент: {who}\n\n{text}\n\nCRM: {'сохранено' if saved else 'не сохранено'}")
        await message.answer("Заявка отправлена мастеру. Мы свяжемся с вами." if sent else f"Не удалось передать заявку мастеру автоматически. Позвоните: {PHONE}.", reply_markup=keyboard())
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


async def max_send(uid: str, text: str):
    await max_request("POST", "/messages", params={"user_id": uid}, data={"text": text})


def max_info(update: dict[str, Any]):
    msg = update.get("message") or update.get("body") or {}
    sender = msg.get("sender") or msg.get("from") or update.get("user") or update.get("sender") or {}
    uid = sender.get("user_id") or sender.get("id")
    text = msg.get("text") or msg.get("caption") or (msg.get("body") or {}).get("text") or ""
    return (str(uid) if uid is not None else None, sender.get("username") or sender.get("name"), str(text).strip())


async def process_max(update: dict[str, Any]):
    uid, username, text = max_info(update)
    if not uid:
        log.warning("MAX update без user_id: %s", str(update)[:400])
        return
    if text in {"/start", "Начать", "Старт"}:
        await max_send(uid, "Din Auto RVK 🚗\n1 — Записаться\n2 — Позвонить\n3 — Прайс\n4 — Услуги\n5 — Адрес")
    elif text in {"Отмена", "0"}:
        pending_max.discard(uid)
        await max_send(uid, "Заполнение отменено. Напишите /start для меню.")
    elif text in {"1", BOOK, MASTER, "Записаться"}:
        pending_max.add(uid)
        await max_send(uid, booking_prompt())
    elif text in {"2", CALL, "Позвонить"}:
        await max_send(uid, f"Позвонить мастеру: {PHONE}")
    elif text in {"3", PRICE, "Прайс"}:
        await max_send(uid, PRICE_TEXT)
    elif text in {"4", SERVICES, "Услуги"}:
        await max_send(uid, SERVICES_TEXT)
    elif text in {"5", ADDRESS_BTN, "Адрес"}:
        await max_send(uid, f"Адрес: {ADDRESS}\nТелефон: {PHONE}")
    elif uid in pending_max:
        if not phone_from(text):
            await max_send(uid, "Не нашёл номер телефона. Добавьте номер в формате +7XXXXXXXXXX.")
            return
        pending_max.discard(uid)
        saved = await save_lead("max", uid, username, text)
        sent = await notify_owner(f"Канал: MAX\nКлиент: {username or uid}\n\n{text}\n\nCRM: {'сохранено' if saved else 'не сохранено'}")
        await max_send(uid, "Заявка отправлена мастеру. Мы свяжемся с вами." if sent else f"Не удалось передать заявку автоматически. Позвоните: {PHONE}.")
    else:
        await max_send(uid, await ask_ai(text, f"max:{uid}"))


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
