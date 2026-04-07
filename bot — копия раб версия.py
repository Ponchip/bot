import asyncio
import sqlite3
import logging
import os
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

load_dotenv()
BOT_TOKEN = os.getenv('BOT_TOKEN')
if not BOT_TOKEN:
    raise ValueError("Токен не найден. Создай .env файл с BOT_TOKEN=...")

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

dp = Dispatcher()

class AnswerState(StatesGroup):
    waiting_for_answer = State()

DB_NAME = 'questions.db'

def init_db():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS questions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            username TEXT,
            first_name TEXT,
            question_text TEXT NOT NULL,
            asked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            is_answered BOOLEAN DEFAULT 0,
            answer_text TEXT
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            first_name TEXT,
            last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    conn.commit()
    conn.close()
    logger.info("База данных готова.")

def save_user(user_id, username, first_name):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('INSERT OR REPLACE INTO users (user_id, username, first_name, last_seen) VALUES (?, ?, ?, CURRENT_TIMESTAMP)',
                   (user_id, username, first_name))
    conn.commit()
    conn.close()

def save_question(user_id, username, first_name, question_text):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('INSERT INTO questions (user_id, username, first_name, question_text) VALUES (?, ?, ?, ?)',
                   (user_id, username, first_name, question_text))
    conn.commit()
    qid = cursor.lastrowid
    conn.close()
    return qid

def get_question(question_id):
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM questions WHERE id = ?', (question_id,))
    q = cursor.fetchone()
    conn.close()
    return q

def update_answer(question_id, answer_text):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('UPDATE questions SET answer_text = ?, is_answered = 1 WHERE id = ?', (answer_text, question_id))
    conn.commit()
    conn.close()

ADMIN_IDS = [8308209140]  # твой Telegram ID

def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS

def get_answer_keyboard(question_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✍️ Ответить", callback_data=f"answer_{question_id}")
    ]])

@dp.message(Command("start"))
async def cmd_start(message: Message):
    user = message.from_user
    save_user(user.id, user.username, user.first_name)
    logger.info(f"Пользователь {user.id} ({user.first_name}) запустил бота.")
    await message.answer(
        f"Привет, {user.first_name}! 👋\n\n"
        "Напиши свой вопрос, я передам админу.\n\n"
        "⚠️ Администратор видит, кто задал вопрос!"
    )

@dp.message()
async def handle_all_messages(message: Message, state: FSMContext):
    global bot
    user_id = message.from_user.id
    current_state = await state.get_state()
    logger.info(f"Сообщение от {user_id}, состояние: {current_state}, текст: {message.text[:50]}")
    
    # Если админ и состояние "ожидание ответа" -> обрабатываем ответ
    if is_admin(user_id) and current_state == AnswerState.waiting_for_answer.state:
        logger.info("🔁 Обработка ответа админа")
        data = await state.get_data()
        qid = data.get('question_id')
        if not qid:
            await state.clear()
            await message.answer("Ошибка: ID вопроса не найден. Нажмите 'Ответить' заново.")
            return
        
        qdata = get_question(qid)
        if not qdata:
            await state.clear()
            await message.answer(f"Вопрос #{qid} не найден в БД.")
            return
        
        answer_text = message.text
        user_id_target = qdata['user_id']
        user_question = qdata['question_text']
        
        try:
            await bot.send_message(
                user_id_target,
                f"📬 **Ответ на ваш вопрос:**\n\n"
                f"Вы спросили: {user_question}\n\n"
                f"Ответ: {answer_text}\n\n"
                f"Спасибо!",
                parse_mode="Markdown"
            )
            update_answer(qid, answer_text)
            await message.answer(f"✅ Ответ на вопрос #{qid} отправлен пользователю!")
            logger.info(f"Ответ на #{qid} доставлен пользователю {user_id_target}")
        except Exception as e:
            logger.error(f"Ошибка отправки: {e}")
            await message.answer(f"❌ Ошибка: {e}\nУбедитесь, что пользователь начал диалог с ботом.")
        finally:
            await state.clear()
        return
    
    # Если не админ -> сохраняем вопрос
    if not is_admin(user_id):
        qid = save_question(user_id, message.from_user.username, message.from_user.first_name, message.text)
        logger.info(f"Вопрос #{qid} от {user_id}")
        admin_msg = (
            f"📩 **Новый вопрос!**\n"
            f"ID: `{qid}`\n"
            f"От: `{user_id}` | {message.from_user.first_name}\n"
            f"Username: @{message.from_user.username if message.from_user.username else 'Нет'}\n"
            f"Текст: {message.text}"
        )
        keyboard = get_answer_keyboard(qid)
        for admin_id in ADMIN_IDS:
            try:
                await bot.send_message(admin_id, admin_msg, parse_mode="Markdown", reply_markup=keyboard)
            except Exception as e:
                logger.error(f"Не отправилось админу {admin_id}: {e}")
        await message.answer("✅ Вопрос отправлен! Ответ придёт сюда.")
        return
    
    # Если админ, но не в состоянии ответа
    if is_admin(user_id) and current_state != AnswerState.waiting_for_answer.state:
        await message.answer("Вы не в режиме ответа. Нажмите 'Ответить' под вопросом.")

@dp.callback_query(F.data.startswith("answer_"))
async def answer_button(callback: CallbackQuery, state: FSMContext):
    qid = int(callback.data.split("_")[1])
    await state.update_data(question_id=qid)
    await state.set_state(AnswerState.waiting_for_answer)
    await callback.answer()
    await callback.message.answer(f"✏️ Введите ваш ответ на вопрос #{qid}:")
    logger.info(f"Админ нажал 'Ответить' на вопрос {qid}, состояние установлено.")

async def main():
    global bot
    init_db()
    bot = Bot(token=BOT_TOKEN, request_timeout=60)
    logger.info("Бот запущен")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())