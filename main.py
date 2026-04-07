import asyncio
import logging
import random
import sqlite3
import string
import os
from datetime import datetime, timedelta
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
)
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.client.session.aiohttp import AiohttpSession

from aiohttp import web

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise ValueError("Токен не найден. Убедитесь, что переменная BOT_TOKEN задана в окружении Render")

BOT_PROXY = os.getenv("BOT_PROXY")  # socks5://... или http://...
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

DB_NAME = "anon_bot.db"
dp = Dispatcher()

# -------------------------- База данных --------------------------
def init_db():
    conn = sqlite3.connect(DB_NAME)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS recipients (
            code TEXT PRIMARY KEY,
            user_id INTEGER UNIQUE NOT NULL,
            username TEXT,
            first_name TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recipient_user_id INTEGER NOT NULL,
            sender_user_id INTEGER NOT NULL,
            message_type TEXT NOT NULL,
            content TEXT,
            file_id TEXT,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            parent_message_id INTEGER DEFAULT NULL
        )
    """)
    conn.commit()
    conn.close()
    logger.info("База данных инициализирована")

def generate_code(length=6) -> str:
    chars = string.ascii_letters + string.digits
    return ''.join(random.choices(chars, k=length))

def get_recipient_by_code(code: str):
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("SELECT * FROM recipients WHERE code = ?", (code,))
    row = cur.fetchone()
    conn.close()
    return row

def get_recipient_by_user_id(user_id: int):
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("SELECT * FROM recipients WHERE user_id = ?", (user_id,))
    row = cur.fetchone()
    conn.close()
    return row

def save_recipient(user_id: int, username: str, first_name: str, code: str):
    conn = sqlite3.connect(DB_NAME)
    cur = conn.cursor()
    cur.execute(
        "INSERT OR REPLACE INTO recipients (code, user_id, username, first_name) VALUES (?, ?, ?, ?)",
        (code, user_id, username, first_name)
    )
    conn.commit()
    conn.close()

def save_message(recipient_user_id: int, sender_user_id: int, msg_type: str,
                 content: str = None, file_id: str = None, parent_id: int = None) -> int:
    conn = sqlite3.connect(DB_NAME)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO messages (recipient_user_id, sender_user_id, message_type, content, file_id, parent_message_id) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (recipient_user_id, sender_user_id, msg_type, content, file_id, parent_id)
    )
    msg_id = cur.lastrowid
    conn.commit()
    conn.close()
    return msg_id

def get_message(msg_id: int):
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("SELECT * FROM messages WHERE id = ?", (msg_id,))
    row = cur.fetchone()
    conn.close()
    return row

def get_monthly_users_count() -> int:
    month_ago = datetime.now() - timedelta(days=30)
    conn = sqlite3.connect(DB_NAME)
    cur = conn.cursor()
    cur.execute(
        "SELECT COUNT(DISTINCT sender_user_id) FROM messages WHERE timestamp > ?",
        (month_ago,)
    )
    count = cur.fetchone()[0]
    conn.close()
    return count

# -------------------------- FSM --------------------------
class SendState(StatesGroup):
    recipient_code = State()

class AnswerState(StatesGroup):
    waiting_for_answer = State()
    answer_target_msg_id = State()

# -------------------------- Хэндлеры --------------------------
@dp.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    user = message.from_user
    args = message.text.split()
    start_param = args[1] if len(args) > 1 else None

    if not start_param:
        recipient = get_recipient_by_user_id(user.id)
        if recipient:
            code = recipient["code"]
        else:
            code = generate_code()
            save_recipient(user.id, user.username, user.first_name, code)
        bot_me = await message.bot.get_me()
        link = f"https://t.me/{bot_me.username}?start={code}"
        monthly = get_monthly_users_count()
        text = (
            f"Начни получать анонимные сообщения прямо сейчас 🎉\n\n"
            f"Твоя ссылка\n"
            f"{link}\n\n"
            f"Размести эту ссылку 📍 в описании профиля Telegram/TikTok/Instagram, "
            f"чтобы начать получать анонимные сообщения"
        )
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📤 Поделиться ссылкой", url=f"https://t.me/share/url?url={link}")],
            [InlineKeyboardButton(text="📊 Статистика", callback_data="stats")]
        ])
        await message.answer(text, reply_markup=keyboard)
        return

    recipient = get_recipient_by_code(start_param)
    if not recipient:
        await message.answer("❌ Неверная ссылка. Убедитесь, что вы перешли по правильной ссылке.")
        return

    await state.update_data(recipient_code=start_param)
    await state.set_state(SendState.recipient_code)
    text = (
        "✨ Здесь можно отправить анонимное сообщение человеку, который опубликовал эту ссылку.\n\n"
        "Напишите сюда всё, что хотите ему передать, и через несколько секунд он получит ваше сообщение, "
        "но не будет знать от кого.\n\n"
        "Отправить можно фото, видео, текст, голосовые, видеосообщения (кружки), а также стикеры"
    )
    cancel_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отменить", callback_data="cancel_send")]
    ])
    await message.answer(text, reply_markup=cancel_kb)

@dp.callback_query(F.data == "cancel_send", SendState.recipient_code)
async def cancel_send(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text("❌ Отправка отменена. Чтобы начать заново, перейдите по ссылке.")
    await callback.answer()

@dp.message(SendState.recipient_code)
async def handle_sender_message(message: Message, state: FSMContext):
    data = await state.get_data()
    recipient_code = data.get("recipient_code")
    if not recipient_code:
        await state.clear()
        await message.answer("Ошибка: не удалось определить получателя. Пожалуйста, перейдите по ссылке заново.")
        return

    recipient = get_recipient_by_code(recipient_code)
    if not recipient:
        await state.clear()
        await message.answer("Получатель больше не существует.")
        return

    recipient_user_id = recipient["user_id"]
    sender_user_id = message.from_user.id

    msg_type = "text"
    content = message.text
    file_id = None
    caption = message.caption

    if message.photo:
        msg_type = "photo"
        file_id = message.photo[-1].file_id
        content = caption
    elif message.video:
        msg_type = "video"
        file_id = message.video.file_id
        content = caption
    elif message.voice:
        msg_type = "voice"
        file_id = message.voice.file_id
        content = None
    elif message.video_note:
        msg_type = "video_note"
        file_id = message.video_note.file_id
        content = None
    elif message.sticker:
        msg_type = "sticker"
        file_id = message.sticker.file_id
        content = None
    elif not message.text:
        await message.answer("❌ Неподдерживаемый тип сообщения. Отправьте текст, фото, видео, голосовое, кружок или стикер.")
        return

    msg_id = save_message(
        recipient_user_id=recipient_user_id,
        sender_user_id=sender_user_id,
        msg_type=msg_type,
        content=content,
        file_id=file_id
    )

    reply_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✍️ Ответить", callback_data=f"reply_msg_{msg_id}")]
    ])

    try:
        if recipient_user_id == ADMIN_ID:
            sender = message.from_user
            sender_info = (
                f"👤 Отправитель: {sender.full_name} "
                f"(@{sender.username or 'нет'}) [ID: {sender.id}]"
            )
            await message.bot.send_message(recipient_user_id, sender_info)

        if msg_type == "text":
            await message.bot.send_message(recipient_user_id, content, reply_markup=reply_kb)
        else:
            if msg_type == "photo":
                await message.bot.send_photo(recipient_user_id, file_id, caption=content, reply_markup=reply_kb)
            elif msg_type == "video":
                await message.bot.send_video(recipient_user_id, file_id, caption=content, reply_markup=reply_kb)
            elif msg_type == "voice":
                await message.bot.send_voice(recipient_user_id, file_id, reply_markup=reply_kb)
            elif msg_type == "video_note":
                await message.bot.send_video_note(recipient_user_id, file_id, reply_markup=reply_kb)
            elif msg_type == "sticker":
                await message.bot.send_sticker(recipient_user_id, file_id, reply_markup=reply_kb)
    except Exception as e:
        logger.error(f"Не удалось доставить сообщение получателю {recipient_user_id}: {e}")
        await message.answer("❌ Не удалось доставить сообщение. Возможно, получатель заблокировал бота.")
        return

    confirm_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📨 Отправить ещё", callback_data="send_again")],
        [InlineKeyboardButton(text="❌ Отменить", callback_data="cancel_send")]
    ])
    await message.answer("✅ Сообщение отправлено, ожидайте ответ!", reply_markup=confirm_kb)

@dp.callback_query(F.data == "send_again", SendState.recipient_code)
async def send_again(callback: CallbackQuery, state: FSMContext):
    await callback.message.delete()
    await callback.answer()
    text = (
        "Напишите следующее сообщение (текст, фото, видео, голосовое, кружок или стикер).\n"
        "Чтобы отменить отправку, нажмите /cancel"
    )
    cancel_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отменить", callback_data="cancel_send")]
    ])
    await callback.message.answer(text, reply_markup=cancel_kb)

@dp.callback_query(F.data.startswith("reply_msg_"))
async def start_answer(callback: CallbackQuery, state: FSMContext):
    msg_id = int(callback.data.split("_")[2])
    msg = get_message(msg_id)
    if not msg:
        await callback.answer("Сообщение не найдено", show_alert=True)
        return
    if callback.from_user.id != msg["recipient_user_id"]:
        await callback.answer("Это сообщение не для вас", show_alert=True)
        return

    await state.update_data(answer_target_msg_id=msg_id)
    await state.set_state(AnswerState.waiting_for_answer)
    await callback.message.answer("✏️ Напишите ваш ответ (можно текст, фото, видео и т.д.):")
    await callback.answer()

@dp.message(AnswerState.waiting_for_answer)
async def handle_answer(message: Message, state: FSMContext):
    data = await state.get_data()
    target_msg_id = data.get("answer_target_msg_id")
    if not target_msg_id:
        await state.clear()
        await message.answer("Ошибка. Попробуйте нажать 'Ответить' заново.")
        return

    original_msg = get_message(target_msg_id)
    if not original_msg:
        await state.clear()
        await message.answer("Исходное сообщение уже удалено.")
        return

    recipient_user_id = original_msg["sender_user_id"]
    sender_user_id = message.from_user.id

    msg_type = "text"
    content = message.text
    file_id = None
    caption = message.caption

    if message.photo:
        msg_type = "photo"
        file_id = message.photo[-1].file_id
        content = caption
    elif message.video:
        msg_type = "video"
        file_id = message.video.file_id
        content = caption
    elif message.voice:
        msg_type = "voice"
        file_id = message.voice.file_id
        content = None
    elif message.video_note:
        msg_type = "video_note"
        file_id = message.video_note.file_id
        content = None
    elif message.sticker:
        msg_type = "sticker"
        file_id = message.sticker.file_id
        content = None
    elif not message.text:
        await message.answer("Неподдерживаемый тип ответа. Используйте текст, фото, видео, голосовое, кружок или стикер.")
        return

    save_message(
        recipient_user_id=recipient_user_id,
        sender_user_id=sender_user_id,
        msg_type=msg_type,
        content=content,
        file_id=file_id,
        parent_id=target_msg_id
    )

    try:
        if recipient_user_id == ADMIN_ID:
            answer_sender = message.from_user
            answer_sender_info = (
                f"👤 Ответ от: {answer_sender.full_name} "
                f"(@{answer_sender.username or 'нет'}) [ID: {answer_sender.id}]"
            )
            await message.bot.send_message(recipient_user_id, answer_sender_info)

        if msg_type == "text":
            await message.bot.send_message(recipient_user_id, f"📬 **Ответ на ваше сообщение:**\n\n{content}")
        else:
            prefix = "📬 **Ответ на ваше сообщение:**\n\n"
            if msg_type == "photo":
                await message.bot.send_photo(recipient_user_id, file_id, caption=f"{prefix}{content}" if content else prefix)
            elif msg_type == "video":
                await message.bot.send_video(recipient_user_id, file_id, caption=f"{prefix}{content}" if content else prefix)
            elif msg_type == "voice":
                await message.bot.send_voice(recipient_user_id, file_id)
                await message.bot.send_message(recipient_user_id, prefix)
            elif msg_type == "video_note":
                await message.bot.send_video_note(recipient_user_id, file_id)
                await message.bot.send_message(recipient_user_id, prefix)
            elif msg_type == "sticker":
                await message.bot.send_sticker(recipient_user_id, file_id)
                await message.bot.send_message(recipient_user_id, prefix)
        await message.answer("✅ Ваш ответ отправлен анонимно!")
    except Exception as e:
        logger.error(f"Ошибка при отправке ответа: {e}")
        await message.answer("❌ Не удалось отправить ответ. Возможно, пользователь заблокировал бота.")
    finally:
        await state.clear()

@dp.callback_query(F.data == "stats")
async def show_stats(callback: CallbackQuery):
    recipient = get_recipient_by_user_id(callback.from_user.id)
    if not recipient:
        await callback.answer("Вы ещё не зарегистрированы как получатель. Нажмите /start", show_alert=True)
        return
    conn = sqlite3.connect(DB_NAME)
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM messages WHERE recipient_user_id = ?", (callback.from_user.id,))
    received = cur.fetchone()[0]
    cur.execute("SELECT COUNT(*) FROM messages WHERE recipient_user_id = ? AND parent_message_id IS NOT NULL", (callback.from_user.id,))
    answered = cur.fetchone()[0]
    conn.close()
    monthly = get_monthly_users_count()
    bot_me = await callback.bot.get_me()
    link = f"https://t.me/{bot_me.username}?start={recipient['code']}"
    text = (
        f"📊 **Ваша статистика**\n\n"
        f"📨 Получено сообщений: {received}\n"
        f"✍️ Отвечено: {answered}\n"
        f"👥 Активных отправителей за месяц: {monthly}\n\n"
        f"🔗 Ваша ссылка: {link}"
    )
    await callback.message.answer(text)
    await callback.answer()

@dp.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Действие отменено.")

@dp.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(
        "🤖 **Помощь по боту**\n\n"
        "🔹 **Чтобы получать анонимные сообщения** – нажмите /start и разместите полученную ссылку в соцсетях.\n"
        "🔹 **Чтобы отправить анонимное сообщение** – перейдите по ссылке человека.\n"
        "🔹 **Ответить на полученное сообщение** – нажмите кнопку «Ответить» под ним.\n"
        "🔹 **Отменить текущее действие** – /cancel\n"
        "🔹 **Статистика** – нажмите «Статистика» после /start."
    )

@dp.message()
async def fallback(message: Message, state: FSMContext):
    if await state.get_state() is None:
        await message.answer(
            "Чтобы отправить анонимное сообщение, перейдите по ссылке.\n"
            "Чтобы получать сообщения, нажмите /start."
        )

# -------------------------- Создание бота --------------------------
def create_bot() -> Bot:
    if BOT_PROXY:
        logger.info(f"Используем прокси: {BOT_PROXY}")
        session = AiohttpSession(proxy=BOT_PROXY)
    else:
        session = AiohttpSession()
    return Bot(token=BOT_TOKEN, session=session)

# -------------------------- Веб-сервер для Render --------------------------
async def healthcheck(request):
    """Эндпоинт для проверки работоспособности (используется для Uptime мониторинга)."""
    return web.Response(text="OK")

async def start_web_server():
    """Запускает aiohttp веб-сервер на порту, указанном Render."""
    port = int(os.getenv("PORT", 8000))
    app = web.Application()
    app.router.add_get("/", healthcheck)  # Главная страница тоже возвращает OK
    app.router.add_get("/health", healthcheck)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host="0.0.0.0", port=port)
    await site.start()
    logger.info(f"Веб-сервер запущен на порту {port}")

# -------------------------- Запуск всего --------------------------
async def main():
    init_db()
    bot = create_bot()

    # Запускаем веб-сервер в фоне
    await start_web_server()

    # Запускаем бота (polling)
    max_retries = 5
    for attempt in range(1, max_retries + 1):
        try:
            me = await bot.get_me()
            logger.info(f"Бот запущен как @{me.username}")
            break
        except Exception as e:
            logger.error(f"Попытка {attempt}/{max_retries} не удалась: {e}")
            if attempt == max_retries:
                raise RuntimeError("Не удалось подключиться к Telegram API. Проверьте прокси и интернет.")
            await asyncio.sleep(5)

    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Бот остановлен вручную.")