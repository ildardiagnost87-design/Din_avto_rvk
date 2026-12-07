
import os
import logging
import asyncio

from aiogram import Bot, Dispatcher, types
from aiogram.filters import CommandStart, Command
from aiogram.types import Message
from dotenv import load_dotenv
from openai import AsyncOpenAI

load_dotenv()

# Настройки
BOT_TOKEN = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")

logging.basicConfig(level=logging.INFO)

if not BOT_TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN в Railway Variables")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

ai = AsyncOpenAI(api_key=OPENAI_API_KEY) if OPENAI_API_KEY else None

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

    if not ai:
        await message.answer(
            "Помощник Din Auto RVK запущен.\n"
            "Для подключения ИИ-консультанта "
            "необходимо настроить OPENAI_API_KEY."
        )
        return

    try:
        response = await ai.chat.completions.create(
            model=OPENAI_MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": message.text}
            ],
            temperature=0.4
        )

        answer = response.choices[0].message.content

        await message.answer(
            answer or "Не удалось сформировать ответ."
        )

    except Exception:
        logging.exception("Ошибка обращения к OpenAI")
        await message.answer(
            "Сервис временно недоступен. "
            "Попробуйте немного позже."
        )

async def main():
    logging.info("Din Auto RVK запускается...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
