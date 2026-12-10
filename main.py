import os
import logging
import asyncio
import aiohttp

from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart, Command
from aiogram.types import Message
from dotenv import load_dotenv

load_dotenv()

# Настройки Telegram
BOT_TOKEN = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")

# Настройки YandexGPT
YANDEX_API_KEY = os.getenv("YANDEX_API_KEY")
YANDEX_FOLDER_ID = os.getenv("YANDEX_FOLDER_ID")
YANDEX_MODEL = os.getenv("YANDEX_MODEL", "yandexgpt-5.1")

YANDEX_URL = "https://ai.api.cloud.yandex.net/v1/chat/completions"

logging.basicConfig(level=logging.INFO)

if not BOT_TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN в Railway Variables")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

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
"""

@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "Здравствуйте! Это Din Auto RVK.\n\n"
        "Я виртуальный помощник автосервиса.\n"
        "Могу помочь с вопросами по диагностике "
        "и ремонту автомобиля.\n\n"
        "Напишите марку автомобиля и опишите проблему."
    )


@dp.message(Command("help"))
async def help_command(message: Message):
    await message.answer(
        "Din Auto RVK — помощь по автомобилям.\n\n"
        "Напишите:\n"
        "• Марку и модель автомобиля\n"
        "• Год выпуска\n"
        "• Двигатель\n"
        "• Симптомы неисправности"
    )


@dp.message()
async def handle_message(message: Message):

    if not message.text:
        await message.answer("Пожалуйста, отправьте текстовое сообщение.")
        return

    if not YANDEX_API_KEY or not YANDEX_FOLDER_ID:
        await message.answer(
            "Помощник Din Auto RVK запущен.\n"
            "Для подключения ИИ необходимо настроить "
            "YANDEX_API_KEY и YANDEX_FOLDER_ID в Railway."
        )
        return

    try:
        headers = {
            "Authorization": f"Api-Key {YANDEX_API_KEY}",
            "OpenAI-Project": YANDEX_FOLDER_ID,
            "Content-Type": "application/json"
        }

        payload = {
            "model": f"gpt://{YANDEX_FOLDER_ID}/{YANDEX_MODEL}",
            "messages": [
                {
                    "role": "system",
                    "content": SYSTEM_PROMPT
                },
                {
                    "role": "user",
                    "content": message.text
                }
            ],
            "temperature": 0.4,
            "max_tokens": 1500
        }

        timeout = aiohttp.ClientTimeout(total=60)

        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                YANDEX_URL,
                headers=headers,
                json=payload
            ) as response:

                result = await response.json()

                if response.status != 200:
                    logging.error(
                        "Yandex API error %s: %s",
                        response.status,
                        result
                    )
                    await message.answer(
                        "Не удалось получить ответ от ИИ. "
                        "Попробуйте немного позже."
                    )
                    return

                answer = result["choices"][0]["message"]["content"]

                await message.answer(
                    answer or "Не удалось сформировать ответ."
                )

    except Exception:
        logging.exception("Ошибка обращения к YandexGPT")
        await message.answer(
            "Сервис временно недоступен. "
            "Попробуйте немного позже."
        )


async def main():
    logging.info("Din Auto RVK запускается...")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
