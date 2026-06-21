import logging
import sqlite3
import random
import secrets
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, filters, ContextTypes, ConversationHandler
)

# ===================== НАСТРОЙКИ =====================
BOT_TOKEN = "8651700777:AAFL-CsbBH8Ei-yoAmP7neCwqxYsQUpseLA"
ADMIN_IDS = [8587087808, 7927008832]
SUPPORT_CHAT_ID = 5747874665
DB_PATH = "veltis.db"

COINS = ("VELT", "VION", "AETR", "ZEST")

COIN_CHANNELS = {
    "VELT": "https://t.me/VELT_Kpunta",
    "VION": "https://t.me/VION_kpunta",
    "AETR": "https://t.me/AETR_kpunta",
    "ZEST": "https://t.me/ZEST_kpunta",
}

# Реферальное вознаграждение
REFERRAL_AMOUNT = 1.0

# Цены Stars (за 1 штуку, минимум 50)
STARS_PRICE_PER_ONE = 1.4
STARS_MIN_QTY = 50

# Цены Telegram Premium
PREMIUM_PRICES = {
    "3": 1090,
    "6": 1390,
    "12": 2410,
}

# Контакт для покупки
PURCHASE_CONTACT = "@Veltis_CapitalAD"

# ===================== СОСТОЯНИЯ =====================
WAITING_SUPPORT  = 1
WAIT_RATE_RUB    = 2
WAIT_RATE_STARS  = 3
WAIT_REPLY_TEXT  = 10
WAIT_TRANSFER_COIN   = 30
WAIT_TRANSFER_TARGET = 31
WAIT_TRANSFER_AMOUNT = 32

# Обмен монет на рубли
WAIT_EXCHANGE_COIN   = 40
WAIT_EXCHANGE_AMOUNT = 41

# Чеки
WAIT_CHECK_COIN        = 50
WAIT_CHECK_AMOUNT      = 51
WAIT_CHECK_ACTIVATIONS = 52

# Копилка
WAIT_PIGGY_COIN   = 60
WAIT_PIGGY_AMOUNT = 61

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler("bot.log", encoding="utf-8"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


# ===================== БАЗА ДАННЫХ =====================

def db_connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def db_init():
    with db_connect() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                user_id      INTEGER PRIMARY KEY,
                username     TEXT DEFAULT '',
                full_name    TEXT DEFAULT '',
                referred_by  INTEGER DEFAULT NULL,
                created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS wallets (
                user_id INTEGER PRIMARY KEY REFERENCES users(user_id),
                velt    REAL DEFAULT 0.0,
                vion    REAL DEFAULT 0.0,
                aetr    REAL DEFAULT 0.0,
                zest    REAL DEFAULT 0.0
            );

            CREATE TABLE IF NOT EXISTS rates (
                coin  TEXT PRIMARY KEY,
                rub   TEXT NOT NULL DEFAULT '0.00 ₽',
                stars TEXT NOT NULL DEFAULT '0 ⭐'
            );

            CREATE TABLE IF NOT EXISTS support_log (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    INTEGER,
                username   TEXT,
                message    TEXT,
                replied    INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS referrals (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                referrer_id  INTEGER,
                referred_id  INTEGER,
                coin_awarded TEXT,
                created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS rub_wallets (
                user_id INTEGER PRIMARY KEY REFERENCES users(user_id),
                balance REAL DEFAULT 0.0
            );

            CREATE TABLE IF NOT EXISTS checks (
                check_id         TEXT PRIMARY KEY,
                creator_id       INTEGER NOT NULL,
                coin             TEXT NOT NULL,
                amount_per_use   REAL NOT NULL,
                max_activations  INTEGER NOT NULL DEFAULT 1,
                activations_used INTEGER NOT NULL DEFAULT 0,
                created_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS check_activations (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                check_id     TEXT NOT NULL,
                activator_id INTEGER NOT NULL,
                activated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(check_id, activator_id)
            );

            CREATE TABLE IF NOT EXISTS piggy_bank (
                user_id     INTEGER NOT NULL,
                coin        TEXT NOT NULL,
                balance     REAL DEFAULT 0.0,
                last_reward TIMESTAMP DEFAULT NULL,
                PRIMARY KEY (user_id, coin)
            );

            CREATE TABLE IF NOT EXISTS transactions (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL,
                type        TEXT NOT NULL,
                coin        TEXT NOT NULL,
                amount      REAL NOT NULL,
                description TEXT DEFAULT '',
                created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        conn.executemany(
            "INSERT OR IGNORE INTO rates (coin, rub, stars) VALUES (?, ?, ?)",
            [(c, "0.00 ₽", "0 ⭐") for c in COINS]
        )
        conn.commit()
    logger.info("БД инициализирована: %s", DB_PATH)
    db_migrate_checks()


def db_user_exists(user_id):
    with db_connect() as conn:
        return conn.execute("SELECT 1 FROM users WHERE user_id=?", (user_id,)).fetchone() is not None


def db_get_or_create_user(user_id, username, full_name, referred_by=None):
    is_new = not db_user_exists(user_id)
    with db_connect() as conn:
        if is_new:
            conn.execute(
                "INSERT OR IGNORE INTO users (user_id, username, full_name, referred_by) VALUES (?,?,?,?)",
                (user_id, username, full_name, referred_by)
            )
            conn.execute(
                "INSERT OR IGNORE INTO wallets (user_id) VALUES (?)", (user_id,)
            )
            conn.execute(
                "INSERT OR IGNORE INTO rub_wallets (user_id) VALUES (?)", (user_id,)
            )
        else:
            conn.execute(
                "UPDATE users SET username=?, full_name=? WHERE user_id=?",
                (username, full_name, user_id)
            )
        conn.commit()
    return is_new


def db_get_wallet(user_id):
    with db_connect() as conn:
        row = conn.execute("SELECT * FROM wallets WHERE user_id=?", (user_id,)).fetchone()
        return dict(row) if row else {c.lower(): 0.0 for c in COINS}


def db_get_rates():
    with db_connect() as conn:
        rows = conn.execute("SELECT coin, rub, stars FROM rates").fetchall()
        return {r["coin"]: {"rub": r["rub"], "stars": r["stars"]} for r in rows}


def db_set_rate_rub(coin, value):
    with db_connect() as conn:
        conn.execute("UPDATE rates SET rub=? WHERE coin=?", (value, coin))
        conn.commit()


def db_set_rate_stars(coin, value):
    with db_connect() as conn:
        conn.execute("UPDATE rates SET stars=? WHERE coin=?", (value, coin))
        conn.commit()


def db_add_coins(user_id, coin, amount):
    col = coin.lower()
    with db_connect() as conn:
        conn.execute(
            f"UPDATE wallets SET {col}={col}+? WHERE user_id=?", (amount, user_id)
        )
        conn.commit()
        row = conn.execute(f"SELECT {col} FROM wallets WHERE user_id=?", (user_id,)).fetchone()
        return row[col] if row else 0.0


def db_log_support(user_id, username, message):
    with db_connect() as conn:
        cur = conn.execute(
            "INSERT INTO support_log (user_id, username, message) VALUES (?,?,?)",
            (user_id, username, message)
        )
        conn.commit()
        return cur.lastrowid


def db_count_users():
    with db_connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def db_get_all_users(limit=20):
    with db_connect() as conn:
        rows = conn.execute("""
            SELECT u.user_id, u.username, u.full_name,
                   w.velt, w.vion, w.aetr, w.zest
            FROM users u LEFT JOIN wallets w ON u.user_id=w.user_id
            ORDER BY u.created_at DESC LIMIT ?
        """, (limit,)).fetchall()
        return [dict(r) for r in rows]


def db_count_referrals(user_id):
    with db_connect() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM referrals WHERE referrer_id=?", (user_id,)
        ).fetchone()[0]


def db_add_referral(referrer_id, referred_id, coin):
    with db_connect() as conn:
        conn.execute(
            "INSERT INTO referrals (referrer_id, referred_id, coin_awarded) VALUES (?,?,?)",
            (referrer_id, referred_id, coin)
        )
        conn.commit()




def db_subtract_coins(user_id, coin, amount):
    col = coin.lower()
    with db_connect() as conn:
        row = conn.execute(f"SELECT {col} FROM wallets WHERE user_id=?", (user_id,)).fetchone()
        if not row or row[col] < amount:
            return False, 0.0
        conn.execute(f"UPDATE wallets SET {col}={col}-? WHERE user_id=?", (amount, user_id))
        conn.commit()
        new_bal = conn.execute(f"SELECT {col} FROM wallets WHERE user_id=?", (user_id,)).fetchone()[col]
        return True, new_bal

def db_get_referred_by(user_id):
    with db_connect() as conn:
        row = conn.execute("SELECT referred_by FROM users WHERE user_id=?", (user_id,)).fetchone()
        return row["referred_by"] if row else None


# ===== Рублёвый кошелёк =====

def db_get_rub_balance(user_id):
    with db_connect() as conn:
        # Создать запись если не существует
        conn.execute("INSERT OR IGNORE INTO rub_wallets (user_id) VALUES (?)", (user_id,))
        conn.commit()
        row = conn.execute("SELECT balance FROM rub_wallets WHERE user_id=?", (user_id,)).fetchone()
        return row["balance"] if row else 0.0


def db_add_rub(user_id, amount):
    with db_connect() as conn:
        conn.execute("INSERT OR IGNORE INTO rub_wallets (user_id) VALUES (?)", (user_id,))
        conn.execute("UPDATE rub_wallets SET balance=balance+? WHERE user_id=?", (amount, user_id))
        conn.commit()
        row = conn.execute("SELECT balance FROM rub_wallets WHERE user_id=?", (user_id,)).fetchone()
        return row["balance"] if row else 0.0


def db_subtract_rub(user_id, amount):
    with db_connect() as conn:
        conn.execute("INSERT OR IGNORE INTO rub_wallets (user_id) VALUES (?)", (user_id,))
        row = conn.execute("SELECT balance FROM rub_wallets WHERE user_id=?", (user_id,)).fetchone()
        if not row or row["balance"] < amount:
            return False, row["balance"] if row else 0.0
        conn.execute("UPDATE rub_wallets SET balance=balance-? WHERE user_id=?", (amount, user_id))
        conn.commit()
        new_bal = conn.execute("SELECT balance FROM rub_wallets WHERE user_id=?", (user_id,)).fetchone()["balance"]
        return True, new_bal


# ===== Чеки =====

def db_migrate_checks():
    """Миграция старой таблицы checks на новую схему."""
    with db_connect() as conn:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(checks)").fetchall()]
        if "amount_per_use" not in cols:
            try:
                # Переименовываем старую таблицу
                conn.executescript("""
                    ALTER TABLE checks RENAME TO checks_old;

                    CREATE TABLE IF NOT EXISTS checks (
                        check_id         TEXT PRIMARY KEY,
                        creator_id       INTEGER NOT NULL,
                        coin             TEXT NOT NULL,
                        amount_per_use   REAL NOT NULL,
                        max_activations  INTEGER NOT NULL DEFAULT 1,
                        activations_used INTEGER NOT NULL DEFAULT 0,
                        created_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );

                    CREATE TABLE IF NOT EXISTS check_activations (
                        id           INTEGER PRIMARY KEY AUTOINCREMENT,
                        check_id     TEXT NOT NULL,
                        activator_id INTEGER NOT NULL,
                        activated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE(check_id, activator_id)
                    );

                    INSERT INTO checks (check_id, creator_id, coin, amount_per_use, max_activations, activations_used, created_at)
                    SELECT check_id, creator_id, coin, amount, 1,
                           CASE WHEN activated=1 THEN 1 ELSE 0 END,
                           created_at
                    FROM checks_old;

                    INSERT OR IGNORE INTO check_activations (check_id, activator_id, activated_at)
                    SELECT check_id, activator_id, activated_at
                    FROM checks_old
                    WHERE activated=1 AND activator_id IS NOT NULL;

                    DROP TABLE checks_old;
                """)
                conn.commit()
                logger.info("Миграция таблицы checks выполнена успешно")
            except Exception as e:
                logger.error("Ошибка миграции checks: %s", e)


def db_create_check(creator_id, coin, amount_per_use, max_activations=1):
    """Создаёт чек, списывает монеты (amount_per_use * max_activations). Возвращает check_id или None."""
    total = amount_per_use * max_activations
    ok, _ = db_subtract_coins(creator_id, coin, total)
    if not ok:
        return None
    check_id = secrets.token_urlsafe(12)
    with db_connect() as conn:
        conn.execute(
            "INSERT INTO checks (check_id, creator_id, coin, amount_per_use, max_activations, activations_used) "
            "VALUES (?,?,?,?,?,0)",
            (check_id, creator_id, coin, amount_per_use, max_activations)
        )
        conn.commit()
    return check_id


def db_get_check(check_id):
    with db_connect() as conn:
        row = conn.execute("SELECT * FROM checks WHERE check_id=?", (check_id,)).fetchone()
        return dict(row) if row else None


def db_activate_check(check_id, activator_id):
    """Активирует чек. Возвращает (ok, coin, amount, reason)."""
    with db_connect() as conn:
        row = conn.execute("SELECT * FROM checks WHERE check_id=?", (check_id,)).fetchone()
        if not row:
            return False, None, None, "not_found"
        if row["creator_id"] == activator_id:
            return False, None, None, "own_check"
        if row["activations_used"] >= row["max_activations"]:
            return False, None, None, "already_used"
        # Проверить не активировал ли уже этот пользователь
        already = conn.execute(
            "SELECT 1 FROM check_activations WHERE check_id=? AND activator_id=?",
            (check_id, activator_id)
        ).fetchone()
        if already:
            return False, None, None, "already_used"
        conn.execute(
            "INSERT INTO check_activations (check_id, activator_id) VALUES (?,?)",
            (check_id, activator_id)
        )
        conn.execute(
            "UPDATE checks SET activations_used=activations_used+1 WHERE check_id=?",
            (check_id,)
        )
        conn.commit()
    db_add_coins(activator_id, row["coin"], row["amount_per_use"])
    return True, row["coin"], row["amount_per_use"], "ok"


def db_get_user_checks(user_id, limit=10):
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT * FROM checks WHERE creator_id=? ORDER BY created_at DESC LIMIT ?",
            (user_id, limit)
        ).fetchall()
        return [dict(r) for r in rows]


# ===== Копилка =====

def db_get_piggy(user_id):
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT coin, balance, last_reward FROM piggy_bank WHERE user_id=?", (user_id,)
        ).fetchall()
        result = {c: {"balance": 0.0, "last_reward": None} for c in COINS}
        for r in rows:
            result[r["coin"]] = {"balance": r["balance"], "last_reward": r["last_reward"]}
        return result


def db_deposit_piggy(user_id, coin, amount):
    """Вкладывает монеты в копилку, списывая их с кошелька. Возвращает (ok, new_wallet_bal, new_piggy_bal)."""
    ok, new_wallet = db_subtract_coins(user_id, coin, amount)
    if not ok:
        return False, 0.0, 0.0
    with db_connect() as conn:
        conn.execute(
            "INSERT INTO piggy_bank (user_id, coin, balance) VALUES (?,?,?) "
            "ON CONFLICT(user_id, coin) DO UPDATE SET balance=balance+?",
            (user_id, coin, amount, amount)
        )
        conn.commit()
        row = conn.execute(
            "SELECT balance FROM piggy_bank WHERE user_id=? AND coin=?", (user_id, coin)
        ).fetchone()
        new_piggy = row["balance"] if row else 0.0
    db_log_transaction(user_id, "piggy_deposit", coin, amount, "Вклад в копилку")
    return True, new_wallet, new_piggy


def db_withdraw_piggy(user_id, coin, amount):
    """Выводит монеты из копилки на кошелёк. Возвращает (ok, new_wallet_bal, new_piggy_bal)."""
    with db_connect() as conn:
        row = conn.execute(
            "SELECT balance FROM piggy_bank WHERE user_id=? AND coin=?", (user_id, coin)
        ).fetchone()
        if not row or row["balance"] < amount:
            return False, 0.0, row["balance"] if row else 0.0
        conn.execute(
            "UPDATE piggy_bank SET balance=balance-? WHERE user_id=? AND coin=?",
            (amount, user_id, coin)
        )
        conn.commit()
        new_piggy = conn.execute(
            "SELECT balance FROM piggy_bank WHERE user_id=? AND coin=?", (user_id, coin)
        ).fetchone()["balance"]
    new_wallet = db_add_coins(user_id, coin, amount)
    db_log_transaction(user_id, "piggy_withdraw", coin, amount, "Снятие с копилки")
    return True, new_wallet, new_piggy


def db_piggy_daily_reward(user_id, coin):
    """Начисляет ежедневный доход по копилке. Возвращает (reward, new_piggy_bal) или (0, bal) если уже получил."""
    from datetime import datetime, timedelta
    with db_connect() as conn:
        row = conn.execute(
            "SELECT balance, last_reward FROM piggy_bank WHERE user_id=? AND coin=?", (user_id, coin)
        ).fetchone()
        if not row or row["balance"] <= 0:
            return 0.0, 0.0
        last = row["last_reward"]
        now = datetime.utcnow()
        if last:
            last_dt = datetime.fromisoformat(last)
            if now - last_dt < timedelta(hours=20):
                return 0.0, row["balance"]
        reward = round(random.uniform(0.1, 0.5), 2)
        conn.execute(
            "UPDATE piggy_bank SET balance=balance+?, last_reward=? WHERE user_id=? AND coin=?",
            (reward, now.isoformat(), user_id, coin)
        )
        conn.commit()
        new_bal = conn.execute(
            "SELECT balance FROM piggy_bank WHERE user_id=? AND coin=?", (user_id, coin)
        ).fetchone()["balance"]
    db_log_transaction(user_id, "piggy_reward", coin, reward, "Ежедневный доход копилки")
    return reward, new_bal


# ===== История транзакций =====

def db_log_transaction(user_id, type_, coin, amount, description=""):
    with db_connect() as conn:
        conn.execute(
            "INSERT INTO transactions (user_id, type, coin, amount, description) VALUES (?,?,?,?,?)",
            (user_id, type_, coin, amount, description)
        )
        conn.commit()


def db_get_all_transactions(limit=50):
    with db_connect() as conn:
        rows = conn.execute(
            """SELECT t.*, u.username FROM transactions t
               LEFT JOIN users u ON t.user_id=u.user_id
               ORDER BY t.created_at DESC LIMIT ?""",
            (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def db_get_user_transactions(user_id, limit=20):
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT * FROM transactions WHERE user_id=? ORDER BY created_at DESC LIMIT ?",
            (user_id, limit)
        ).fetchall()
        return [dict(r) for r in rows]


# ===================== ВСПОМОГАТЕЛЬНЫЕ =====================

def is_admin(user_id):
    return user_id in ADMIN_IDS


def parse_rub_rate(rub_str: str) -> float:
    """Извлекает числовое значение курса рубля из строки типа '150 ₽' или '150.5'."""
    import re
    match = re.search(r"[\d]+(?:[.,]\d+)?", rub_str)
    if match:
        return float(match.group().replace(",", "."))
    return 0.0


def random_coin():
    return random.choice(COINS)


def main_menu_keyboard(user_id):
    """Главное меню — inline под приветственным сообщением."""
    rows = [
        [
            InlineKeyboardButton("👤 Профиль", callback_data="menu_profile"),
            InlineKeyboardButton("📊 Информация", callback_data="menu_info"),
        ],
        [
            InlineKeyboardButton("💳 Покупка", callback_data="menu_buy"),
            InlineKeyboardButton("💰 Вывод", callback_data="menu_withdraw"),
        ],
        [
            InlineKeyboardButton("👥 Рефералы", callback_data="menu_referrals"),
        ],
        [
            InlineKeyboardButton("💸 Перевод монет", callback_data="menu_transfer"),
            InlineKeyboardButton("🔄 Обмен → ₽", callback_data="menu_exchange"),
        ],
        [
            InlineKeyboardButton("💵 Баланс рублей", callback_data="menu_rub_balance"),
        ],
        [
            InlineKeyboardButton("🧾 Чеки", callback_data="menu_checks"),
            InlineKeyboardButton("✍️ Поддержка", callback_data="menu_support"),
        ],
        [
            InlineKeyboardButton("🐷 Копилка", callback_data="menu_piggy"),
        ],
    ]
    if is_admin(user_id):
        rows.append([InlineKeyboardButton("⚙️ Панель администратора", callback_data="menu_admin")])
    return InlineKeyboardMarkup(rows)


def back_to_menu_btn():
    return InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Главное меню", callback_data="menu_main")]])


# ===================== /start =====================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user

    ref_id = None
    check_id = None
    if context.args:
        arg = context.args[0]
        if arg.startswith("ref_"):
            try:
                ref_id = int(arg.split("_")[1])
                if ref_id == user.id:
                    ref_id = None
            except (ValueError, IndexError):
                ref_id = None
        elif arg.startswith("check_"):
            check_id = arg[6:]  # убираем префикс "check_"

    is_new = db_get_or_create_user(user.id, user.username or "", user.full_name or "", referred_by=ref_id)

    # Активация чека через deep link
    if check_id:
        ok, coin, amount, reason = db_activate_check(check_id, user.id)
        if ok:
            check = db_get_check(check_id)
            remaining = ""
            if check:
                left = check["max_activations"] - check["activations_used"]
                if left > 0:
                    remaining = f"\n\n🔁 В чеке ещё осталось <b>{left}</b> активаций!"
            await update.message.reply_text(
                f"🎉 <b>Чек успешно активирован!</b>\n\n"
                f"🪙 Вам начислено: <b>+{amount:.2f} {coin}</b>\n\n"
                f"Монеты уже на вашем балансе 💰{remaining}",
                parse_mode="HTML",
                reply_markup=main_menu_keyboard(user.id)
            )
            return
        elif reason == "already_used":
            await update.message.reply_text(
                "❌ <b>Чек уже был активирован ранее.</b>\n\nКаждый чек можно использовать только один раз.",
                parse_mode="HTML",
                reply_markup=main_menu_keyboard(user.id)
            )
            return
        elif reason == "own_check":
            await update.message.reply_text(
                "❌ <b>Нельзя активировать собственный чек.</b>\n\nОтправьте ссылку другому пользователю.",
                parse_mode="HTML",
                reply_markup=main_menu_keyboard(user.id)
            )
            return
        elif reason == "not_found":
            await update.message.reply_text(
                "❌ <b>Чек не найден.</b>\n\nВозможно, ссылка неверна.",
                parse_mode="HTML",
                reply_markup=main_menu_keyboard(user.id)
            )
            return

    if is_new and ref_id and db_user_exists(ref_id):
        coin = random_coin()
        new_bal = db_add_coins(ref_id, coin, REFERRAL_AMOUNT)
        db_add_referral(ref_id, user.id, coin)
        try:
            await context.bot.send_message(
                chat_id=ref_id,
                text=(
                    f"🎉 <b>По вашей реферальной ссылке зарегистрировался новый пользователь!</b>\n\n"
                    f"🪙 Вам начислено: <b>+{REFERRAL_AMOUNT:.0f} {coin}</b>\n"
                    f"💰 Новый баланс {coin}: <b>{new_bal:.2f}</b>"
                ),
                parse_mode="HTML"
            )
        except Exception:
            pass

    await update.message.reply_text(
        "💎 <b>Добро пожаловать в Veltis Capital!</b>\n\n"
        "Быстрый и удобный способ управлять своими активами прямо в Telegram. "
        "Покупайте, продавайте и обменивайте токены VELT, VION, AETR и ZEST — "
        "без сложных бирж и верификации.\n\n"
        "💼 Используйте монеты для внутренних расчётов, инвестиций и взаимодействия "
        "внутри нашего Telegram-канала.\n\n"
        "👥 Приглашайте друзей и получайте <b>+1 рандомную монету</b> за каждого нового пользователя!\n\n"
        "Выберите раздел 👇",
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(user.id)
    )


# ===================== ГЛАВНЫЙ МЕНЮ-КОЛБЭК =====================

async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user = query.from_user
    data = query.data

    if data == "menu_main":
        await query.edit_message_text(
            "💎 <b>Veltis Capital</b>\n\nВыберите раздел 👇",
            parse_mode="HTML",
            reply_markup=main_menu_keyboard(user.id)
        )

    elif data == "menu_profile":
        await show_profile(query, user)

    elif data == "menu_info":
        await show_info(query)

    elif data == "menu_buy":
        await show_buy(query)

    elif data == "menu_buy_stars":
        await show_buy_stars(query)

    elif data == "menu_buy_premium":
        await show_buy_premium(query)

    elif data == "menu_withdraw":
        await show_withdraw(query)

    elif data == "menu_referrals":
        await show_referrals(query, user, context)

    elif data == "menu_support":
        await query.edit_message_text(
            "🤝 <b>Обратная связь</b>\n\n"
            "Возникли вопросы? Напишите администратору напрямую:\n\n"
            '👨‍💻 <a href="https://t.me/Veltis_CapitalAD">@Veltis_CapitalAD</a>\n\n'
            "Или воспользуйтесь встроенной формой — нажмите кнопку ниже.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✍️ Написать в поддержку", callback_data="support_start")],
                [InlineKeyboardButton("🏠 Главное меню", callback_data="menu_main")],
            ])
        )

    elif data == "support_start":
        await query.edit_message_text(
            "✏️ <b>Напишите ваш вопрос</b> — он будет передан администратору.\n\n"
            "Для отмены: /cancel",
            parse_mode="HTML"
        )
        context.user_data["support_msg_id"] = query.message.message_id
        return WAITING_SUPPORT


    elif data == "menu_transfer":
        await show_transfer_menu(query, user)

    elif data == "menu_exchange":
        await show_exchange_menu(query, user)

    elif data == "menu_rub_balance":
        await show_rub_balance(query, user)

    elif data == "menu_checks":
        await show_checks_menu(query, user)

    elif data == "checks_my":
        await show_my_checks(query, user)

    elif data == "menu_piggy":
        await show_piggy_menu(query, user)

    elif data.startswith("piggy_collect_"):
        coin = data.split("_")[2]
        await process_piggy_collect(query, user, coin)

    elif data.startswith("piggy_withdraw_select_"):
        coin = data.split("_")[3]
        context.user_data["piggy_withdraw_coin"] = coin
        piggy = db_get_piggy(user.id)
        bal = piggy[coin]["balance"]
        await query.edit_message_text(
            f"🐷 <b>Снятие с копилки — {coin}</b>\n\n"
            f"💰 В копилке: <b>{bal:.2f} {coin}</b>\n\n"
            "Введите сумму для снятия:\n\nДля отмены: /cancel",
            parse_mode="HTML"
        )
        return WAIT_PIGGY_AMOUNT

    elif data.startswith("piggy_deposit_select_"):
        coin = data.split("_")[3]
        context.user_data["piggy_coin"] = coin
        w = db_get_wallet(user.id)
        bal = w.get(coin.lower(), 0.0)
        await query.edit_message_text(
            f"🐷 <b>Вклад в копилку — {coin}</b>\n\n"
            f"💰 Ваш баланс: <b>{bal:.2f} {coin}</b>\n\n"
            "Введите сумму для вклада:\n\nДля отмены: /cancel",
            parse_mode="HTML"
        )
        return WAIT_PIGGY_AMOUNT

    elif data == "menu_admin":
        if not is_admin(user.id):
            await query.answer("⛔ Нет доступа.", show_alert=True)
            return
        await show_admin_panel(query)


# ===================== ОБМЕН МОНЕТ НА РУБЛИ =====================

async def show_exchange_menu(query, user):
    w = db_get_wallet(user.id)
    r = db_get_rates()
    buttons = []
    for coin in COINS:
        bal = w.get(coin.lower(), 0.0)
        rub_rate = parse_rub_rate(r.get(coin, {}).get("rub", "0"))
        rub_val = bal * rub_rate
        buttons.append([InlineKeyboardButton(
            f"🔹 {coin} ({bal:.2f}) ≈ {rub_val:.2f} ₽",
            callback_data=f"exchange_coin_{coin}"
        )])
    buttons.append([InlineKeyboardButton("🏠 Главное меню", callback_data="menu_main")])
    await query.edit_message_text(
        "🔄 <b>Обмен монет на рубли</b>\n\n"
        "Выберите монету для обмена:\n\n"
        "<i>Рубли зачисляются на внутренний рублёвый счёт.\n"
        "Вывод — через раздел «Вывод».</i>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(buttons)
    )


async def show_exchange_coin(query, user, coin, context):
    w = db_get_wallet(user.id)
    r = db_get_rates()
    bal = w.get(coin.lower(), 0.0)
    rub_rate_str = r.get(coin, {}).get("rub", "0")
    rub_rate = parse_rub_rate(rub_rate_str)

    if rub_rate <= 0:
        await query.answer("❌ Курс рублей для этой монеты не установлен!", show_alert=True)
        return

    context.user_data["exchange_coin"] = coin
    context.user_data["exchange_rate"] = rub_rate

    await query.edit_message_text(
        f"🔄 <b>Обмен {coin} → ₽</b>\n\n"
        f"💰 Ваш баланс: <b>{bal:.2f} {coin}</b>\n"
        f"💵 Курс: <b>1 {coin} = {rub_rate:.2f} ₽</b>\n\n"
        f"Введите количество <b>{coin}</b> для обмена:\n\n"
        "Для отмены: /cancel",
        parse_mode="HTML"
    )
    return WAIT_EXCHANGE_AMOUNT


async def exchange_receive_amount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip().replace(",", ".")
    try:
        amount = float(text)
        if amount <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("❌ Введите корректное положительное число:")
        return WAIT_EXCHANGE_AMOUNT

    user_id = update.effective_user.id
    coin = context.user_data.get("exchange_coin", "")
    rub_rate = context.user_data.get("exchange_rate", 0.0)

    ok, new_coin_bal = db_subtract_coins(user_id, coin, amount)
    if not ok:
        w = db_get_wallet(user_id)
        bal = w.get(coin.lower(), 0.0)
        await update.message.reply_text(
            f"❌ Недостаточно средств!\n"
            f"Ваш баланс {coin}: <b>{bal:.2f}</b>",
            parse_mode="HTML"
        )
        return WAIT_EXCHANGE_AMOUNT

    rub_amount = amount * rub_rate
    new_rub_bal = db_add_rub(user_id, rub_amount)

    await update.message.reply_text(
        f"✅ <b>Обмен выполнен!</b>\n\n"
        f"🪙 Обменяно: <b>{amount:.2f} {coin}</b>\n"
        f"💵 Начислено: <b>{rub_amount:.2f} ₽</b>\n\n"
        f"💰 Остаток {coin}: <b>{new_coin_bal:.2f}</b>\n"
        f"💵 Баланс рублей: <b>{new_rub_bal:.2f} ₽</b>\n\n"
        "<i>Для вывода рублей — используйте раздел «Вывод».</i>",
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(user_id)
    )
    return ConversationHandler.END


# ===================== ЧЕКИ =====================

async def show_checks_menu(query, user):
    w = db_get_wallet(user.id)
    buttons = []
    for coin in COINS:
        bal = w.get(coin.lower(), 0.0)
        buttons.append([InlineKeyboardButton(
            f"🔹 {coin} (баланс: {bal:.2f})",
            callback_data=f"check_coin_{coin}"
        )])
    buttons.append([InlineKeyboardButton("📋 Мои чеки", callback_data="checks_my")])
    buttons.append([InlineKeyboardButton("🏠 Главное меню", callback_data="menu_main")])
    await query.edit_message_text(
        "🧾 <b>Чеки Veltis Capital</b>\n\n"
        "Создайте чек — получите ссылку, которую можно переслать пользователям.\n"
        "Каждый получатель активирует её и монеты зачислятся ему на баланс.\n\n"
        "💡 <i>Можно создать чек на несколько активаций — как групповой подарок!</i>\n\n"
        "Выберите монету для создания чека:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(buttons)
    )


async def show_my_checks(query, user):
    checks = db_get_user_checks(user.id, limit=10)
    if not checks:
        await query.edit_message_text(
            "📋 <b>Мои чеки</b>\n\nВы ещё не создавали чеков.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🧾 Создать чек", callback_data="menu_checks")],
                [InlineKeyboardButton("🏠 Главное меню", callback_data="menu_main")],
            ])
        )
        return

    lines = ["📋 <b>Мои последние чеки:</b>\n"]
    for ch in checks:
        used = ch.get("activations_used", 0)
        max_a = ch.get("max_activations", 1)
        amount = ch.get("amount_per_use", ch.get("amount", 0))
        full = used >= max_a
        status = f"✅ {used}/{max_a}" if full else f"⏳ {used}/{max_a} активаций"
        lines.append(
            f"🔹 <b>{amount:.2f} {ch['coin']}</b> × {max_a} — {status}\n"
            f"   🗓 {ch['created_at'][:16]}"
        )

    await query.edit_message_text(
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🧾 Создать новый чек", callback_data="menu_checks")],
            [InlineKeyboardButton("🏠 Главное меню", callback_data="menu_main")],
        ])
    )


async def check_coin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    coin = query.data.split("_")[2]
    context.user_data["check_coin"] = coin
    w = db_get_wallet(query.from_user.id)
    bal = w.get(coin.lower(), 0.0)
    await query.edit_message_text(
        f"🧾 <b>Создание чека — {coin}</b>\n\n"
        f"💰 Ваш баланс: <b>{bal:.2f} {coin}</b>\n\n"
        f"Введите количество <b>{coin}</b> на <u>одну активацию</u>:\n\n"
        "Для отмены: /cancel",
        parse_mode="HTML"
    )
    return WAIT_CHECK_AMOUNT


async def check_receive_amount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip().replace(",", ".")
    try:
        amount = float(text)
        if amount <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("❌ Введите корректное положительное число:")
        return WAIT_CHECK_AMOUNT

    context.user_data["check_amount"] = amount
    coin = context.user_data.get("check_coin", "")

    await update.message.reply_text(
        f"🧾 <b>Создание чека — {coin}</b>\n\n"
        f"💰 На одну активацию: <b>{amount:.2f} {coin}</b>\n\n"
        "Сколько раз можно активировать этот чек?\n"
        "<i>Введите число от 1 до 100.\n"
        "Пример: 1 — одноразовый, 10 — для 10 человек.</i>\n\n"
        "Для отмены: /cancel",
        parse_mode="HTML"
    )
    return WAIT_CHECK_ACTIVATIONS


async def check_receive_activations(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    try:
        max_activations = int(text)
        if max_activations < 1 or max_activations > 100:
            raise ValueError
    except ValueError:
        await update.message.reply_text("❌ Введите целое число от 1 до 100:")
        return WAIT_CHECK_ACTIVATIONS

    user_id = update.effective_user.id
    coin = context.user_data.get("check_coin", "")
    amount = context.user_data.get("check_amount", 0.0)
    total = amount * max_activations

    w = db_get_wallet(user_id)
    bal = w.get(coin.lower(), 0.0)
    if bal < total:
        await update.message.reply_text(
            f"❌ Недостаточно средств!\n\n"
            f"Нужно: <b>{total:.2f} {coin}</b> ({amount:.2f} × {max_activations})\n"
            f"Ваш баланс: <b>{bal:.2f} {coin}</b>",
            parse_mode="HTML"
        )
        return WAIT_CHECK_ACTIVATIONS

    check_id = db_create_check(user_id, coin, amount, max_activations)
    if not check_id:
        await update.message.reply_text("❌ Ошибка при создании чека. Попробуйте ещё раз.")
        return ConversationHandler.END

    bot = await context.bot.get_me()
    check_link = f"https://t.me/{bot.username}?start=check_{check_id}"
    plural = "активацию" if max_activations == 1 else f"{max_activations} активации" if max_activations < 5 else f"{max_activations} активаций"

    await update.message.reply_text(
        f"✅ <b>Чек создан!</b>\n\n"
        f"🪙 Монета: <b>{coin}</b>\n"
        f"💰 За активацию: <b>{amount:.2f} {coin}</b>\n"
        f"👥 Активаций: <b>{plural}</b>\n"
        f"💸 Списано всего: <b>{total:.2f} {coin}</b>\n\n"
        f"🔗 <b>Ссылка для активации:</b>\n"
        f"<code>{check_link}</code>\n\n"
        f"Перешлите эту ссылку {'получателю' if max_activations == 1 else 'получателям'}.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("📤 Поделиться чеком", url=f"https://t.me/share/url?url={check_link}&text=🧾+Чек+Veltis+Capital+на+{amount:.2f}+{coin}")],
            [InlineKeyboardButton("📋 Мои чеки", callback_data="checks_my")],
            [InlineKeyboardButton("🏠 Главное меню", callback_data="menu_main")],
        ])
    )
    return ConversationHandler.END


# ===================== БАЛАНС РУБЛЕЙ =====================

async def show_rub_balance(query, user):
    rub_bal = db_get_rub_balance(user.id)
    r = db_get_rates()
    w = db_get_wallet(user.id)

    # Подсчитаем суммарную стоимость всех монет в рублях
    total_rub = rub_bal
    coin_lines = []
    for coin in COINS:
        bal = w.get(coin.lower(), 0.0)
        rate = parse_rub_rate(r.get(coin, {}).get("rub", "0"))
        coin_rub = bal * rate
        total_rub += coin_rub
        if rate > 0:
            coin_lines.append(f"🔹 {coin}: {bal:.2f} × {rate:.2f} ₽ = <b>{coin_rub:.2f} ₽</b>")
        else:
            coin_lines.append(f"🔹 {coin}: {bal:.2f} (курс не установлен)")

    lines_text = "\n".join(coin_lines)

    await query.edit_message_text(
        "💵 <b>Баланс в рублях</b>\n\n"
        f"💰 <b>Рублёвый счёт: {rub_bal:.2f} ₽</b>\n\n"
        "📊 <b>Стоимость монет по текущему курсу:</b>\n"
        f"{lines_text}\n\n"
        f"📈 <b>Итого активов: {total_rub:.2f} ₽</b>\n\n"
        "<i>Чтобы пополнить рублёвый счёт — обменяйте монеты\n"
        "в разделе «Обмен → ₽».</i>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🔄 Обменять монеты", callback_data="menu_exchange")],
            [InlineKeyboardButton("💰 Вывод рублей", callback_data="menu_withdraw")],
            [InlineKeyboardButton("🏠 Главное меню", callback_data="menu_main")],
        ])
    )


# ===================== КОПИЛКА =====================

async def show_piggy_menu(query, user):
    piggy = db_get_piggy(user.id)
    w = db_get_wallet(user.id)
    from datetime import datetime, timedelta

    lines = ["🐷 <b>Копилка Veltis Capital</b>\n\n"
             "Вложи монеты и получай <b>+0.1–0.5 монет ежедневно</b>!\n\n"
             "📊 <b>Ваши вклады:</b>\n"]

    buttons = []
    for coin in COINS:
        p = piggy[coin]
        bal = p["balance"]
        wallet_bal = w.get(coin.lower(), 0.0)
        last = p["last_reward"]
        can_collect = False
        if bal > 0:
            if last:
                try:
                    last_dt = datetime.fromisoformat(last)
                    can_collect = (datetime.utcnow() - last_dt).total_seconds() >= 72000  # 20 часов
                except Exception:
                    can_collect = True
            else:
                can_collect = True

        status = "✅ Можно собрать!" if (bal > 0 and can_collect) else ("⏳ Уже собрано сегодня" if bal > 0 else "—")
        lines.append(f"🔹 <b>{coin}</b>: в копилке <b>{bal:.2f}</b> | кошелёк <b>{wallet_bal:.2f}</b> — {status}")

        row = []
        if wallet_bal > 0:
            row.append(InlineKeyboardButton(f"📥 Вложить {coin}", callback_data=f"piggy_deposit_select_{coin}"))
        if bal > 0:
            row.append(InlineKeyboardButton(f"📤 Снять {coin}", callback_data=f"piggy_withdraw_select_{coin}"))
        if bal > 0 and can_collect:
            row.append(InlineKeyboardButton(f"🎁 Доход {coin}", callback_data=f"piggy_collect_{coin}"))
        if row:
            buttons.append(row)

    buttons.append([InlineKeyboardButton("🏠 Главное меню", callback_data="menu_main")])

    await query.edit_message_text(
        "\n".join(lines) + "\n\n💡 <i>Доход начисляется раз в 24 часа автоматически при нажатии кнопки.</i>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(buttons)
    )


async def process_piggy_collect(query, user, coin):
    reward, new_bal = db_piggy_daily_reward(user.id, coin)
    if reward > 0:
        await query.answer(f"🎉 +{reward:.2f} {coin} начислено в копилку!", show_alert=True)
    else:
        await query.answer("⏳ Доход уже был получен сегодня. Возвращайтесь завтра!", show_alert=True)
    await show_piggy_menu(query, user)


async def piggy_deposit_receive(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip().replace(",", ".")
    try:
        amount = float(text)
        if amount <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("❌ Введите корректное положительное число:")
        return WAIT_PIGGY_AMOUNT

    user_id = update.effective_user.id
    coin = context.user_data.get("piggy_coin", "")

    ok, new_wallet, new_piggy = db_deposit_piggy(user_id, coin, amount)
    if not ok:
        w = db_get_wallet(user_id)
        bal = w.get(coin.lower(), 0.0)
        await update.message.reply_text(
            f"❌ Недостаточно средств!\nВаш баланс {coin}: <b>{bal:.2f}</b>",
            parse_mode="HTML"
        )
        return WAIT_PIGGY_AMOUNT

    await update.message.reply_text(
        f"✅ <b>Вложено в копилку!</b>\n\n"
        f"🐷 В копилке {coin}: <b>{new_piggy:.2f}</b>\n"
        f"💰 Баланс кошелька: <b>{new_wallet:.2f}</b>\n\n"
        f"💡 Каждый день вы будете получать <b>+0.1–0.5 {coin}</b>!",
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(user_id)
    )
    return ConversationHandler.END


async def piggy_withdraw_receive(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip().replace(",", ".")
    try:
        amount = float(text)
        if amount <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("❌ Введите корректное положительное число:")
        return WAIT_PIGGY_AMOUNT

    user_id = update.effective_user.id
    coin = context.user_data.get("piggy_withdraw_coin", "")

    ok, new_wallet, new_piggy = db_withdraw_piggy(user_id, coin, amount)
    if not ok:
        await update.message.reply_text(
            f"❌ Недостаточно монет в копилке!\nВ копилке {coin}: <b>{new_piggy:.2f}</b>",
            parse_mode="HTML"
        )
        return WAIT_PIGGY_AMOUNT

    await update.message.reply_text(
        f"✅ <b>Снято с копилки!</b>\n\n"
        f"🐷 Осталось в копилке {coin}: <b>{new_piggy:.2f}</b>\n"
        f"💰 Баланс кошелька: <b>{new_wallet:.2f}</b>",
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(user_id)
    )
    return ConversationHandler.END


# ===================== ПЕРЕВОД МОНЕТ =====================

async def show_transfer_menu(query, user):
    w = db_get_wallet(user.id)
    buttons = []
    for coin in COINS:
        bal = w.get(coin.lower(), 0.0)
        buttons.append([InlineKeyboardButton(
            f"🔹 {coin} (баланс: {bal:.2f})",
            callback_data=f"transfer_coin_{coin}"
        )])
    buttons.append([InlineKeyboardButton("🏠 Главное меню", callback_data="menu_main")])
    await query.edit_message_text(
        "💸 <b>Перевод монет</b>\n\n"
        "Выберите монету, которую хотите отправить другому пользователю:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(buttons)
    )


# ===================== ПРОФИЛЬ =====================

async def show_profile(query, user):
    db_get_or_create_user(user.id, user.username or "", user.full_name or "")
    w = db_get_wallet(user.id)
    ref_count = db_count_referrals(user.id)

    await query.edit_message_text(
        "💼 <b>Личный кабинет Veltis Capital</b>\n\n"
        f"🆔 Ваш ID: <code>{user.id}</code>\n\n"
        "💰 <b>Ваши кошельки:</b>\n"
        f"🔹 VELT: <code>{w['velt']:.2f}</code>\n"
        f"🔹 VION: <code>{w['vion']:.2f}</code>\n"
        f"🔹 AETR: <code>{w['aetr']:.2f}</code>\n"
        f"🔹 ZEST: <code>{w['zest']:.2f}</code>\n\n"
        f"👥 Рефералов: <b>{ref_count}</b>\n\n"
        "<i>(Для пополнения баланса используйте раздел «Покупка»)</i>",
        parse_mode="HTML",
        reply_markup=back_to_menu_btn()
    )


# ===================== ИНФОРМАЦИЯ =====================

async def show_info(query):
    r = db_get_rates()
    lines = []
    for coin in COINS:
        rub   = r.get(coin, {}).get("rub", "—")
        stars = r.get(coin, {}).get("stars", "—")
        ch    = COIN_CHANNELS.get(coin, "")
        lines.append(f"🪙 1 {coin} = <b>{rub}</b> | <b>{stars}</b>\n   📌 <a href=\"{ch}\">Точный курс {coin}</a>")

    await query.edit_message_text(
        "📈 <b>Актуальные курсы монет</b>\n\n"
        "Все монеты имеют два курса — в рублях и в Telegram Stars:\n\n"
        + "\n\n".join(lines) +
        "\n\n📌 Курсы обновляются. Следите за каналами выше!",
        parse_mode="HTML",
        disable_web_page_preview=True,
        reply_markup=back_to_menu_btn()
    )


# ===================== ПОКУПКА (главная) =====================

async def show_buy(query):
    await query.edit_message_text(
        "🛒 <b>Покупка</b>\n\n"
        "Выберите, что хотите приобрести:\n\n"
        '💬 Группа для покупки и продажи: <a href="https://t.me/VeltisCapital">@VeltisCapital</a>',
        parse_mode="HTML",
        disable_web_page_preview=True,
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("⭐ Купить Telegram Stars", callback_data="menu_buy_stars")],
            [InlineKeyboardButton("💎 Купить Telegram Premium", callback_data="menu_buy_premium")],
            [InlineKeyboardButton("🪙 Купить монеты (VELT/VION/AETR/ZEST)", callback_data="menu_buy_coins")],
            [InlineKeyboardButton("👥 Группа покупки/продажи", url="https://t.me/VeltisCapital")],
            [InlineKeyboardButton("🏠 Главное меню", callback_data="menu_main")],
        ])
    )


# ===================== ПОКУПКА ЗВЁЗД =====================

async def show_buy_stars(query):
    min_price = STARS_MIN_QTY * STARS_PRICE_PER_ONE

    await query.edit_message_text(
        "⭐ <b>Покупка Telegram Stars</b>\n\n"
        f"💰 Цена: <b>{STARS_PRICE_PER_ONE} ₽ за 1 звезду</b>\n"
        f"📦 Минимальная покупка: <b>{STARS_MIN_QTY} звёзд</b>\n"
        f"   (минимальная сумма: <b>{min_price:.0f} ₽</b>)\n\n"
        "📝 <b>Как купить:</b>\n"
        "1️⃣ Напишите администратору количество звёзд.\n"
        "2️⃣ Укажите свой Telegram ID (из раздела «Профиль»).\n"
        "3️⃣ Оплатите и получите Stars на счёт!\n\n"
        f'👨‍💻 Написать: <a href="https://t.me/Veltis_CapitalAD">@Veltis_CapitalAD</a>',
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton(f"💬 Написать @Veltis_CapitalAD", url="https://t.me/Veltis_CapitalAD")],
            [InlineKeyboardButton("← Назад", callback_data="menu_buy")],
            [InlineKeyboardButton("🏠 Главное меню", callback_data="menu_main")],
        ])
    )


# ===================== ПОКУПКА ПРЕМИУМА =====================

async def show_buy_premium(query):
    await query.edit_message_text(
        "💎 <b>Покупка Telegram Premium</b>\n\n"
        "Выберите срок подписки:\n\n"
        f"📅 3 месяца — <b>{PREMIUM_PRICES['3']} ₽</b>\n"
        f"📅 6 месяцев — <b>{PREMIUM_PRICES['6']} ₽</b>\n"
        f"📅 12 месяцев — <b>{PREMIUM_PRICES['12']} ₽</b>\n\n"
        "📝 <b>Как купить:</b>\n"
        "1️⃣ Напишите администратору выбранный срок.\n"
        "2️⃣ Укажите username аккаунта, на который нужен Premium.\n"
        "3️⃣ Оплатите — Premium активируется в течение нескольких минут!\n\n"
        f'👨‍💻 Написать: <a href="https://t.me/Veltis_CapitalAD">@Veltis_CapitalAD</a>',
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton(f"3 месяца — {PREMIUM_PRICES['3']} ₽", url="https://t.me/Veltis_CapitalAD")],
            [InlineKeyboardButton(f"6 месяцев — {PREMIUM_PRICES['6']} ₽", url="https://t.me/Veltis_CapitalAD")],
            [InlineKeyboardButton(f"12 месяцев — {PREMIUM_PRICES['12']} ₽", url="https://t.me/Veltis_CapitalAD")],
            [InlineKeyboardButton("← Назад", callback_data="menu_buy")],
            [InlineKeyboardButton("🏠 Главное меню", callback_data="menu_main")],
        ])
    )


# ===================== ПОКУПКА МОНЕТ =====================

async def show_buy_coins(query):
    r = db_get_rates()
    coin_lines = []
    for coin in COINS:
        rub   = r.get(coin, {}).get("rub", "—")
        stars = r.get(coin, {}).get("stars", "—")
        ch    = COIN_CHANNELS.get(coin, "")
        coin_lines.append(f"🔹 <b>{coin}</b>: {rub} | {stars} — <a href=\"{ch}\">курс</a>")

    await query.edit_message_text(
        "🪙 <b>Покупка монет Veltis Capital</b>\n\n"
        "Вы можете приобрести токены напрямую через администрацию.\n\n"
        "💱 <b>Текущие курсы (₽ | ⭐):</b>\n"
        + "\n".join(coin_lines) +
        "\n\n<b>Как оформить:</b>\n"
        "1️⃣ Уточните курс в разделе «Информация».\n"
        "2️⃣ Укажите монету, количество и способ оплаты (₽ или ⭐).\n"
        "3️⃣ Скопируйте свой ID из «Профиля» и отправьте администратору.\n\n"
        f'👨‍💻 Написать: <a href="https://t.me/Veltis_CapitalAD">@Veltis_CapitalAD</a>',
        parse_mode="HTML",
        disable_web_page_preview=True,
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("💬 Написать @Veltis_CapitalAD", url="https://t.me/Veltis_CapitalAD")],
            [InlineKeyboardButton("← Назад", callback_data="menu_buy")],
            [InlineKeyboardButton("🏠 Главное меню", callback_data="menu_main")],
        ])
    )


# ===================== ВЫВОД =====================

async def show_withdraw(query):
    await query.edit_message_text(
        "💸 <b>Продажа и Вывод</b>\n\n"
        "Обменяйте монеты на рубли или Telegram Stars.\n\n"
        "<b>Как зафиксировать прибыль:</b>\n"
        "1️⃣ Напишите в поддержку монету и количество для продажи.\n"
        "2️⃣ Укажите способ выплаты: рубли или ⭐ Stars.\n"
        "3️⃣ Укажите реквизиты для получения.\n\n"
        "⚠️ Все заявки обрабатываются вручную в течение 24 часов.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("✍️ Написать в поддержку", callback_data="support_start")],
            [InlineKeyboardButton("🏠 Главное меню", callback_data="menu_main")],
        ])
    )


# ===================== РЕФЕРАЛЫ =====================

async def show_referrals(query, user, context):
    ref_count = db_count_referrals(user.id)
    bot = await context.bot.get_me()
    ref_link = f"https://t.me/{bot.username}?start=ref_{user.id}"

    await query.edit_message_text(
        "👥 <b>Реферальная программа Veltis Capital</b>\n\n"
        "Приглашайте друзей — за каждого нового пользователя вы получаете "
        "<b>+1 рандомную монету</b> (VELT, VION, AETR или ZEST)!\n\n"
        f"📊 Ваших рефералов: <b>{ref_count}</b>\n\n"
        f"🔗 <b>Ваша реферальная ссылка:</b>\n<code>{ref_link}</code>\n\n"
        "Поделитесь ссылкой — монета появится автоматически после регистрации друга 🎉",
        parse_mode="HTML",
        disable_web_page_preview=True,
        reply_markup=back_to_menu_btn()
    )


# ===================== ПОДДЕРЖКА (ConversationHandler) =====================

async def support_receive(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    msg  = update.message.text
    uname = f"@{user.username}" if user.username else "без username"

    db_log_support(user.id, user.username or "", msg)

    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton(
            "✍️ Ответить пользователю",
            callback_data=f"reply_{user.id}_{user.username or 'noname'}"
        )
    ]])

    try:
        await context.bot.send_message(
            chat_id=SUPPORT_CHAT_ID,
            text=(
                "📩 <b>Новое обращение в поддержку</b>\n\n"
                f"👤 Пользователь: {uname}\n"
                f"🆔 ID: <code>{user.id}</code>\n"
                f"💬 Имя: {user.full_name}\n\n"
                f"<b>Сообщение:</b>\n{msg}"
            ),
            parse_mode="HTML",
            reply_markup=kb
        )
    except Exception as e:
        logger.error("Ошибка отправки в поддержку: %s", e)

    await update.message.reply_text(
        "✅ Сообщение отправлено администратору!\n"
        "Ответим в ближайшее время 🚀\n\n"
        'Или напишите напрямую: <a href="https://t.me/Veltis_CapitalAD">@Veltis_CapitalAD</a>',
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(user.id)
    )
    return ConversationHandler.END


async def conv_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "❌ Действие отменено.",
        reply_markup=main_menu_keyboard(update.effective_user.id)
    )
    return ConversationHandler.END


# ===================== ОТВЕТ НА ПОДДЕРЖКУ =====================

async def reply_support_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if not is_admin(query.from_user.id):
        await query.answer("⛔ Нет доступа.", show_alert=True)
        return ConversationHandler.END

    parts = query.data.split("_", 2)
    target_id   = int(parts[1])
    target_name = parts[2] if len(parts) > 2 else "noname"

    context.user_data["reply_to_id"]   = target_id
    context.user_data["reply_to_name"] = target_name

    await query.edit_message_reply_markup(reply_markup=None)
    await context.bot.send_message(
        chat_id=query.from_user.id,
        text=(
            f"✍️ <b>Ответ пользователю @{target_name} (<code>{target_id}</code>)</b>\n\n"
            "Введите текст ответа:\n\nДля отмены: /cancel"
        ),
        parse_mode="HTML"
    )
    return WAIT_REPLY_TEXT


async def reply_support_send(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return ConversationHandler.END

    target_id   = context.user_data.get("reply_to_id")
    target_name = context.user_data.get("reply_to_name", "")
    reply_text  = update.message.text

    if not target_id:
        await update.message.reply_text("❌ Ошибка: ID пользователя не найден.")
        return ConversationHandler.END

    try:
        await context.bot.send_message(
            chat_id=target_id,
            text="📬 <b>Ответ от администратора Veltis Capital:</b>\n\n" + reply_text,
            parse_mode="HTML"
        )
        await update.message.reply_text(
            f"✅ Ответ отправлен @{target_name} (<code>{target_id}</code>)!",
            parse_mode="HTML",
            reply_markup=main_menu_keyboard(update.effective_user.id)
        )
    except Exception as e:
        await update.message.reply_text(f"❌ Не удалось отправить: {e}")

    return ConversationHandler.END


# ===================== АДМИН-ПАНЕЛЬ =====================

def admin_panel_keyboard():
    rows = []
    for coin in COINS:
        rows.append([InlineKeyboardButton(f"🔹 {coin}", callback_data=f"edit_{coin}")])
    rows.append([
        InlineKeyboardButton("👥 Пользователи", callback_data="users_list"),
        InlineKeyboardButton("📊 Статистика",   callback_data="stats"),
    ])
    rows.append([InlineKeyboardButton("💰 Начислить → /add", callback_data="help_add")])
    rows.append([InlineKeyboardButton("📜 История транзакций", callback_data="admin_transactions")])
    rows.append([InlineKeyboardButton("🏠 Главное меню", callback_data="menu_main")])
    return InlineKeyboardMarkup(rows)


async def show_admin_panel(query):
    r     = db_get_rates()
    count = db_count_users()
    lines = []
    for coin in COINS:
        rub   = r.get(coin, {}).get("rub", "—")
        stars = r.get(coin, {}).get("stars", "—")
        lines.append(f"🔹 {coin}: {rub} | {stars}")

    await query.edit_message_text(
        "⚙️ <b>Панель администратора Veltis Capital</b>\n\n"
        "📊 <b>Текущие курсы (₽ | ⭐):</b>\n"
        + "\n".join(lines) +
        f"\n\n👥 Пользователей: <b>{count}</b>\n\n"
        "Выберите раздел:",
        parse_mode="HTML",
        reply_markup=admin_panel_keyboard()
    )


async def admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if not is_admin(query.from_user.id):
        await query.edit_message_text("⛔ Нет доступа.")
        return ConversationHandler.END

    data = query.data

    # ---- Редактирование монеты ----
    if data.startswith("edit_"):
        coin = data.split("_")[1]
        r = db_get_rates()
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("💵 Изменить курс в рублях",  callback_data=f"setrub_{coin}")],
            [InlineKeyboardButton("⭐ Изменить курс в Stars",    callback_data=f"setstars_{coin}")],
            [InlineKeyboardButton("← Назад к панели",           callback_data="back_panel")],
        ])
        rub   = r.get(coin, {}).get("rub", "—")
        stars = r.get(coin, {}).get("stars", "—")
        await query.edit_message_text(
            f"🔹 <b>Редактирование курса {coin}</b>\n\n"
            f"💵 В рублях: <b>{rub}</b>\n"
            f"⭐ В Stars:  <b>{stars}</b>\n\n"
            "Что изменить?",
            parse_mode="HTML",
            reply_markup=kb
        )
        return ConversationHandler.END

    elif data.startswith("setrub_"):
        coin = data.split("_")[1]
        context.user_data["editing_coin"] = coin
        r = db_get_rates()
        await query.edit_message_text(
            f"💵 <b>Новый курс {coin} в рублях</b>\n\n"
            f"Текущий: <b>{r.get(coin, {}).get('rub', '—')}</b>\n\n"
            "Введите значение (например: <code>150 ₽</code>):\n\nДля отмены: /cancel",
            parse_mode="HTML"
        )
        return WAIT_RATE_RUB

    elif data.startswith("setstars_"):
        coin = data.split("_")[1]
        context.user_data["editing_coin"] = coin
        r = db_get_rates()
        await query.edit_message_text(
            f"⭐ <b>Новый курс {coin} в Telegram Stars</b>\n\n"
            f"Текущий: <b>{r.get(coin, {}).get('stars', '—')}</b>\n\n"
            "Введите значение (например: <code>50 ⭐</code>):\n\nДля отмены: /cancel",
            parse_mode="HTML"
        )
        return WAIT_RATE_STARS

    elif data == "back_panel":
        await show_admin_panel(query)
        return ConversationHandler.END

    elif data == "users_list":
        users = db_get_all_users(20)
        if not users:
            await query.edit_message_text("👥 Пользователей пока нет.",
                                           reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("← Назад", callback_data="back_panel")]]))
        else:
            lines = [f"👥 <b>Последние пользователи ({len(users)}):</b>\n"]
            for u in users:
                uname = f"@{u['username']}" if u.get("username") else f"ID:{u['user_id']}"
                lines.append(
                    f"• {uname} (<code>{u['user_id']}</code>)\n"
                    f"  VELT:{u['velt']:.2f} VION:{u['vion']:.2f} "
                    f"AETR:{u['aetr']:.2f} ZEST:{u['zest']:.2f}"
                )
            await query.edit_message_text(
                "\n".join(lines),
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("← Назад", callback_data="back_panel")]])
            )
        return ConversationHandler.END

    elif data == "stats":
        count = db_count_users()
        r = db_get_rates()
        lines = []
        for coin in COINS:
            rub   = r.get(coin, {}).get("rub", "—")
            stars = r.get(coin, {}).get("stars", "—")
            lines.append(f"🔹 {coin}: {rub} | {stars}")
        await query.edit_message_text(
            f"📊 <b>Статистика Veltis Capital</b>\n\n"
            f"👥 Всего пользователей: <b>{count}</b>\n\n"
            "💱 <b>Текущие курсы (₽ | ⭐):</b>\n" + "\n".join(lines),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("← Назад", callback_data="back_panel")]])
        )
        return ConversationHandler.END

    elif data == "help_add":
        await query.edit_message_text(
            "💰 <b>Начисление монет</b>\n\n"
            "Используйте команду:\n"
            "<code>/add ID МОНЕТА КОЛИЧЕСТВО</code>\n\n"
            "Пример: <code>/add 123456789 VELT 100</code>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("← Назад", callback_data="back_panel")]])
        )
        return ConversationHandler.END

    elif data == "admin_transactions":
        txs = db_get_all_transactions(50)
        if not txs:
            await query.edit_message_text(
                "📜 <b>История транзакций</b>\n\nТранзакций пока нет.",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("← Назад", callback_data="back_panel")]])
            )
            return ConversationHandler.END

        TYPE_LABELS = {
            "piggy_deposit": "📥 Вклад в копилку",
            "piggy_withdraw": "📤 Снятие с копилки",
            "piggy_reward": "🎁 Доход копилки",
            "transfer_out": "💸 Перевод (отправка)",
            "transfer_in": "💰 Перевод (получение)",
        }

        lines = [f"📜 <b>Последние транзакции ({len(txs)}):</b>\n"]
        for tx in txs[:30]:
            uname = f"@{tx['username']}" if tx.get("username") else f"ID:{tx['user_id']}"
            label = TYPE_LABELS.get(tx["type"], tx["type"])
            sign = "+" if tx["type"] != "piggy_withdraw" else "-"
            lines.append(
                f"• {uname} | {label}\n"
                f"  {sign}{tx['amount']:.2f} {tx['coin']} — {tx['created_at'][:16]}"
            )

        await query.edit_message_text(
            "\n".join(lines),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("← Назад", callback_data="back_panel")]])
        )
        return ConversationHandler.END

    return ConversationHandler.END


# ===================== Изменение курсов =====================

async def receive_rate_rub(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return ConversationHandler.END
    coin    = context.user_data.get("editing_coin")
    new_val = update.message.text.strip()
    if coin in COINS:
        old = db_get_rates().get(coin, {}).get("rub", "—")
        db_set_rate_rub(coin, new_val)
        await update.message.reply_text(
            f"✅ Курс <b>{coin}</b> в рублях обновлён!\n\nБыло: <code>{old}</code>\nСтало: <b>{new_val}</b>",
            parse_mode="HTML",
            reply_markup=main_menu_keyboard(update.effective_user.id)
        )
    else:
        await update.message.reply_text("❌ Ошибка.")
    return ConversationHandler.END


async def receive_rate_stars(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return ConversationHandler.END
    coin    = context.user_data.get("editing_coin")
    new_val = update.message.text.strip()
    if coin in COINS:
        old = db_get_rates().get(coin, {}).get("stars", "—")
        db_set_rate_stars(coin, new_val)
        await update.message.reply_text(
            f"✅ Курс <b>{coin}</b> в Stars обновлён!\n\nБыло: <code>{old}</code>\nСтало: <b>{new_val}</b>",
            parse_mode="HTML",
            reply_markup=main_menu_keyboard(update.effective_user.id)
        )
    else:
        await update.message.reply_text("❌ Ошибка.")
    return ConversationHandler.END


# ===================== /add =====================

async def add_coins_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ Нет доступа.")
        return
    args = context.args
    if len(args) != 3:
        await update.message.reply_text(
            "❌ Формат: <code>/add ID МОНЕТА КОЛИЧЕСТВО</code>\nПример: <code>/add 123456789 VELT 50</code>",
            parse_mode="HTML"
        )
        return
    try:
        target_id = int(args[0])
        coin      = args[1].upper()
        amount    = float(args[2])
    except ValueError:
        await update.message.reply_text("❌ Неверный формат.")
        return
    if coin not in COINS:
        await update.message.reply_text(f"❌ Неизвестная монета. Доступны: {', '.join(COINS)}")
        return
    if not db_user_exists(target_id):
        await update.message.reply_text(f"❌ Пользователь <code>{target_id}</code> не найден.", parse_mode="HTML")
        return
    new_balance = db_add_coins(target_id, coin, amount)
    await update.message.reply_text(
        f"✅ <b>Начислено!</b>\n\n🆔 ID: <code>{target_id}</code>\n🪙 <b>{coin}</b>: +{amount:.2f}\n💰 Баланс: <b>{new_balance:.2f}</b>",
        parse_mode="HTML"
    )
    try:
        await context.bot.send_message(
            chat_id=target_id,
            text=f"🎉 <b>Вам начислены монеты!</b>\n\n🪙 +{amount:.2f} <b>{coin}</b>\n💰 Баланс {coin}: <b>{new_balance:.2f}</b>",
            parse_mode="HTML"
        )
    except Exception:
        pass



# ===================== ПЕРЕВОД — ШАГИ ДИАЛОГА =====================

async def transfer_coin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    coin = query.data.split("_")[2]
    context.user_data["transfer_coin"] = coin
    w = db_get_wallet(query.from_user.id)
    bal = w.get(coin.lower(), 0.0)
    await query.edit_message_text(
        f"💸 <b>Перевод {coin}</b>\n\n"
        f"Ваш баланс: <b>{bal:.2f} {coin}</b>\n\n"
        "Введите <b>Telegram ID</b> получателя\n"
        "(ID можно узнать из раздела «Профиль»):\n\nДля отмены: /cancel",
        parse_mode="HTML"
    )
    return WAIT_TRANSFER_TARGET


async def transfer_receive_target(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    try:
        target_id = int(text)
    except ValueError:
        await update.message.reply_text("❌ Введите числовой Telegram ID. Попробуйте ещё раз:")
        return WAIT_TRANSFER_TARGET

    if target_id == update.effective_user.id:
        await update.message.reply_text("❌ Нельзя переводить монеты самому себе. Введите другой ID:")
        return WAIT_TRANSFER_TARGET

    if not db_user_exists(target_id):
        await update.message.reply_text(
            "❌ Пользователь с таким ID не найден в системе.\n"
            "Попробуйте другой ID или /cancel для отмены:"
        )
        return WAIT_TRANSFER_TARGET

    context.user_data["transfer_target"] = target_id
    coin = context.user_data.get("transfer_coin", "")
    w = db_get_wallet(update.effective_user.id)
    bal = w.get(coin.lower(), 0.0)

    await update.message.reply_text(
        f"💸 <b>Перевод {coin}</b>\n\n"
        f"Получатель: <code>{target_id}</code>\n"
        f"Ваш баланс: <b>{bal:.2f} {coin}</b>\n\n"
        "Введите <b>количество</b> для перевода:",
        parse_mode="HTML"
    )
    return WAIT_TRANSFER_AMOUNT


async def transfer_receive_amount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip().replace(",", ".")
    try:
        amount = float(text)
        if amount <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("❌ Введите корректное положительное число:")
        return WAIT_TRANSFER_AMOUNT

    sender_id = update.effective_user.id
    target_id = context.user_data.get("transfer_target")
    coin      = context.user_data.get("transfer_coin", "")

    ok, new_sender_bal = db_subtract_coins(sender_id, coin, amount)
    if not ok:
        w = db_get_wallet(sender_id)
        bal = w.get(coin.lower(), 0.0)
        await update.message.reply_text(
            f"❌ Недостаточно средств!\n"
            f"Ваш баланс {coin}: <b>{bal:.2f}</b>",
            parse_mode="HTML"
        )
        return WAIT_TRANSFER_AMOUNT

    new_target_bal = db_add_coins(target_id, coin, amount)
    db_log_transaction(sender_id, "transfer_out", coin, amount, f"Перевод → {target_id}")
    db_log_transaction(target_id, "transfer_in", coin, amount, f"Получен от {sender_id}")

    # Уведомление отправителю
    await update.message.reply_text(
        f"✅ <b>Перевод выполнен!</b>\n\n"
        f"🪙 Отправлено: <b>{amount:.2f} {coin}</b>\n"
        f"👤 Получатель: <code>{target_id}</code>\n"
        f"💰 Ваш остаток {coin}: <b>{new_sender_bal:.2f}</b>",
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(sender_id)
    )

    # Уведомление получателю
    sender = update.effective_user
    sender_name = f"@{sender.username}" if sender.username else f"ID {sender.id}"
    try:
        await update.get_bot().send_message(
            chat_id=target_id,
            text=(
                f"💸 <b>Вам перевели монеты!</b>\n\n"
                f"🪙 Получено: <b>+{amount:.2f} {coin}</b>\n"
                f"👤 От: {sender_name}\n"
                f"💰 Ваш баланс {coin}: <b>{new_target_bal:.2f}</b>"
            ),
            parse_mode="HTML"
        )
    except Exception:
        pass

    return ConversationHandler.END


# ===================== ЗАПУСК =====================

def main():
    db_init()
    app = Application.builder().token(BOT_TOKEN).build()

    # Поддержка
    support_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(menu_callback, pattern="^support_start$")],
        states={
            WAITING_SUPPORT: [MessageHandler(filters.TEXT & ~filters.COMMAND, support_receive)],
        },
        fallbacks=[CommandHandler("cancel", conv_cancel)],
    )

    # Ответ администратора
    reply_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(reply_support_callback, pattern="^reply_")],
        states={
            WAIT_REPLY_TEXT: [MessageHandler(filters.TEXT & ~filters.COMMAND, reply_support_send)],
        },
        fallbacks=[CommandHandler("cancel", conv_cancel)],
    )

    # Изменение курсов
    rate_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(admin_callback, pattern="^setrub_"),
            CallbackQueryHandler(admin_callback, pattern="^setstars_"),
        ],
        states={
            WAIT_RATE_RUB:   [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_rate_rub)],
            WAIT_RATE_STARS: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_rate_stars)],
        },
        fallbacks=[CommandHandler("cancel", conv_cancel)],
    )

    # Добавление канала-подарка
    # Перевод монет
    transfer_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(transfer_coin_callback, pattern="^transfer_coin_")],
        states={
            WAIT_TRANSFER_TARGET: [MessageHandler(filters.TEXT & ~filters.COMMAND, transfer_receive_target)],
            WAIT_TRANSFER_AMOUNT: [MessageHandler(filters.TEXT & ~filters.COMMAND, transfer_receive_amount)],
        },
        fallbacks=[CommandHandler("cancel", conv_cancel)],
        per_message=False,
    )

    # Чеки
    check_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(check_coin_callback, pattern="^check_coin_")],
        states={
            WAIT_CHECK_AMOUNT:      [MessageHandler(filters.TEXT & ~filters.COMMAND, check_receive_amount)],
            WAIT_CHECK_ACTIVATIONS: [MessageHandler(filters.TEXT & ~filters.COMMAND, check_receive_activations)],
        },
        fallbacks=[CommandHandler("cancel", conv_cancel)],
        per_message=False,
    )

    # Копилка — вклад
    piggy_deposit_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(menu_callback, pattern="^piggy_deposit_select_")],
        states={
            WAIT_PIGGY_AMOUNT: [MessageHandler(filters.TEXT & ~filters.COMMAND, piggy_deposit_receive)],
        },
        fallbacks=[CommandHandler("cancel", conv_cancel)],
        per_message=False,
    )

    # Копилка — снятие
    piggy_withdraw_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(menu_callback, pattern="^piggy_withdraw_select_")],
        states={
            WAIT_PIGGY_AMOUNT: [MessageHandler(filters.TEXT & ~filters.COMMAND, piggy_withdraw_receive)],
        },
        fallbacks=[CommandHandler("cancel", conv_cancel)],
        per_message=False,
    )

    # Обмен монет на рубли
    exchange_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(
            lambda u, c: show_exchange_coin(u.callback_query, u.callback_query.from_user,
                                            u.callback_query.data.split("_")[2], c),
            pattern="^exchange_coin_"
        )],
        states={
            WAIT_EXCHANGE_AMOUNT: [MessageHandler(filters.TEXT & ~filters.COMMAND, exchange_receive_amount)],
        },
        fallbacks=[CommandHandler("cancel", conv_cancel)],
        per_message=False,
    )

    # Покупка монет (отдельный обработчик колбэка)
    app.add_handler(CallbackQueryHandler(
        lambda u, c: show_buy_coins(u.callback_query),
        pattern="^menu_buy_coins$"
    ))

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("add", add_coins_command))
    app.add_handler(support_conv)
    app.add_handler(reply_conv)
    app.add_handler(rate_conv)
    app.add_handler(transfer_conv)
    app.add_handler(exchange_conv)
    app.add_handler(check_conv)
    app.add_handler(piggy_deposit_conv)
    app.add_handler(piggy_withdraw_conv)
    app.add_handler(CallbackQueryHandler(admin_callback, pattern="^(edit_|back_panel|users_list|stats|help_add|admin_transactions)"))
    app.add_handler(CallbackQueryHandler(menu_callback, pattern="^(menu_|support_start|piggy_)"))

    logger.info("Бот Veltis Capital запущен!")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
