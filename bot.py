import os
import subprocess
import sys
import time
import uuid
import json
import io
import sqlite3
from datetime import datetime, timezone

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

# ==============================
# НАСТРОЙКИ
# ==============================
BOT_TOKEN = os.environ["BOT_TOKEN"]

GUILD_ID = 1448072821623226493  # ID сервера (int)

# Дебаг-канал и админ (как ты попросил)
DEBUG_CHANNEL_ID = 1480284678605770976
ADMIN_USER_ID = 491166494533877762

# Категория, куда создавать тикеты (ПКМ по категории → "Копировать ID")
TICKET_CATEGORY_ID = 1484263409473163374  # int

# Роли после покупки / ручной выдачи (по языку товара)
ROLE_ID_BY_LANG = {
    "ru": 1475165137118953616,
    "en": 1479278799098216458,
}

USDT_TRC20_ADDRESS = "TCRDqk5joVeMiCie6rzUSDWGZ6NBhAdHMy"
USDT_ERC20_ADDRESS = "0x1ed254e407e81562109135415d7bce700bdbbea1"
LTC_ADDRESS = "LWzNcSRJo4du6JqMV1wyyoAYxjmG2gPg3Z"

PAYMENT_TIMEOUT_MIN = 120

MIN_CONFIRMATIONS = {
    "USDT_TRC20": 20,
    "USDT_ERC20": 12,
    "LTC": 3,
}

DB_PATH = "shop.db"

TEXT = {
    "buy": {"ru": "Купить", "en": "Buy"},
    "price": {"ru": "Цена", "en": "Price"},
    "type": {"ru": "Тип", "en": "Type"},
    "stock": {"ru": "Остаток", "en": "Stock"},
    "ticket_after_pay": {"ru": "Тикет после оплаты", "en": "Ticket after payment"},
    "unique": {"ru": "Уникальный", "en": "Unique"},
    "non_unique": {"ru": "Неуникальный", "en": "Non-unique"},
    "yes": {"ru": "Да", "en": "Yes"},
    "no": {"ru": "Нет", "en": "No"},
    "buy_title": {"ru": "Покупка", "en": "Purchase"},
    "dm_pay_title": {"ru": "Оплата", "en": "Payment"},
    "dm_amount": {"ru": "Сумма", "en": "Amount"},
    "dm_address": {"ru": "Адрес", "en": "Address"},
    "dm_important": {"ru": "Важно", "en": "Important"},
    "dm_important_text": {
        "ru": "Отправьте **точную сумму** в течение **{timeout} минут**.\nПосле подтверждения в сети товар придёт сюда автоматически.",
        "en": "Send the **exact amount** within **{timeout} minutes**.\nAfter network confirmation, your product will be delivered here automatically.",
    },
    "pay_confirmed": {"ru": "✅ Оплата подтверждена", "en": "✅ Payment confirmed"},
    "thanks_buy": {"ru": "Спасибо за покупку", "en": "Thank you for purchasing"},
    "order": {"ru": "Заказ", "en": "Order"},
    "manual_give_title": {"ru": "🎁 Выдача товара", "en": "🎁 Product delivery"},
    "you_received": {"ru": "Вы получили", "en": "You received"},
    "quantity": {"ru": "Количество", "en": "Quantity"},
    "ticket_title": {"ru": "🎫 Новый тикет — оплата подтверждена", "en": "🎫 New ticket — payment confirmed"},
    "role_granted": {
        "ru": "🎖️ Вам выдана роль **{role}** на сервере!",
        "en": "🎖️ You have been granted the **{role}** role on the server!",
    },
    "payment_methods": {"ru": "Способы оплаты", "en": "Payment methods"},
    "payment_methods_value": {
        "ru": "**USDT** (TRC20) · **USDT** (ERC20) · **LTC**",
        "en": "**USDT** (TRC20) · **USDT** (ERC20) · **LTC**",
    },
}


def tr(key: str, lang: str = "ru", **kwargs) -> str:
    base = TEXT.get(key, {})
    s = base.get(lang, base.get("ru", key))
    return s.format(**kwargs) if kwargs else s


async def grant_customer_role(user_id: int, language: str, *, member: discord.Member | None = None):
    """
    Выдаёт роль покупателю по языку товара (ru / en).
    member можно передать, если уже есть (ручная выдача).
    """
    lang = "en" if (language or "ru") == "en" else "ru"
    role_id = ROLE_ID_BY_LANG.get(lang)
    if not role_id or int(GUILD_ID) <= 0:
        return

    guild = bot.get_guild(int(GUILD_ID))
    if guild is None:
        try:
            guild = await bot.fetch_guild(int(GUILD_ID))
        except Exception as e:
            await debug_notify(
                "⚠️ Роль не выдана",
                f"Сервер не найден (`GUILD_ID`).\n```{e}```",
                color=0xE74C3C,
            )
            return

    if member is None:
        try:
            member = guild.get_member(user_id) or await guild.fetch_member(user_id)
        except Exception as e:
            await debug_notify(
                "⚠️ Роль не выдана",
                f"Участник не на сервере: <@{user_id}>\n```{e}```",
                color=0xF39C12,
            )
            return

    role = guild.get_role(int(role_id))
    if role is None:
        await debug_notify(
            "⚠️ Роль не выдана",
            f"Роль с ID `{role_id}` не найдена на сервере.",
            color=0xE74C3C,
        )
        return

    if role in member.roles:
        return

    try:
        await member.add_roles(role, reason="Покупка товара / выдача")
    except Exception as e:
        await debug_notify(
            "❌ Ошибка выдачи роли",
            f"Пользователь: <@{user_id}>\nРоль: `{role.name}` (`{role_id}`)\n```{e}```",
            color=0xE74C3C,
        )
        return

    try:
        user = await bot.fetch_user(user_id)
        await user.send(tr("role_granted", lang, role=role.name))
    except Exception:
        pass

    await debug_notify(
        "🎖️ Роль выдана",
        f"Пользователь: <@{user_id}>\nРоль: **{role.name}** (`{role_id}`)\nЯзык товара: `{lang}`",
        color=0x2ECC71,
    )


# ==============================
# DB
# ==============================
def db() -> sqlite3.Connection:
    return sqlite3.connect(DB_PATH)


def db_init():
    con = db()
    cur = con.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS products (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            name          TEXT NOT NULL,
            description   TEXT NOT NULL,
            price_rub     REAL NOT NULL,
            price_usd     REAL NOT NULL,
            thread_id     INTEGER NOT NULL,
            language      TEXT NOT NULL DEFAULT 'ru',
            product_type  TEXT NOT NULL DEFAULT 'non_unique',
            create_ticket INTEGER NOT NULL DEFAULT 1,
            is_deleted    INTEGER NOT NULL DEFAULT 0,
            deliver_text  TEXT NOT NULL,
            created_at    INTEGER NOT NULL
        )
    """)
    # Миграция для старой БД: добавляем колонку product_type, если её нет.
    cols = [r[1] for r in cur.execute("PRAGMA table_info(products)").fetchall()]
    if "product_type" not in cols:
        cur.execute("ALTER TABLE products ADD COLUMN product_type TEXT NOT NULL DEFAULT 'non_unique'")
    if "language" not in cols:
        cur.execute("ALTER TABLE products ADD COLUMN language TEXT NOT NULL DEFAULT 'ru'")
    if "create_ticket" not in cols:
        cur.execute("ALTER TABLE products ADD COLUMN create_ticket INTEGER NOT NULL DEFAULT 1")
    if "is_deleted" not in cols:
        cur.execute("ALTER TABLE products ADD COLUMN is_deleted INTEGER NOT NULL DEFAULT 0")

    cur.execute("""
        CREATE TABLE IF NOT EXISTS product_units (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id    INTEGER NOT NULL,
            unit_text     TEXT NOT NULL,
            is_taken      INTEGER NOT NULL DEFAULT 0,
            taken_by_order TEXT,
            taken_at      INTEGER
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS product_posts (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id  INTEGER NOT NULL,
            channel_id  INTEGER NOT NULL,
            message_id  INTEGER NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            order_id      TEXT PRIMARY KEY,
            user_id       INTEGER NOT NULL,
            username      TEXT NOT NULL,
            product_id    INTEGER NOT NULL,
            product_name  TEXT NOT NULL,
            coin          TEXT NOT NULL,
            amount        REAL NOT NULL,
            address       TEXT NOT NULL,
            status        TEXT NOT NULL,  -- pending | paid | expired | manual
            created_at    INTEGER NOT NULL,
            expires_at    INTEGER NOT NULL,
            finished_at   INTEGER
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS active_orders (
            order_id  TEXT PRIMARY KEY,
            data      TEXT NOT NULL
        )
    """)
    con.commit()
    con.close()


def db_add_product(
    name: str,
    description: str,
    price_rub: float,
    price_usd: float,
    thread_id: int,
    language: str,
    product_type: str,
    create_ticket: bool,
    deliver_text: str,
    unique_items: list[str] | None = None,
) -> int:
    con = db()
    cur = con.cursor()
    cur.execute(
        "INSERT INTO products (name, description, price_rub, price_usd, thread_id, language, product_type, create_ticket, deliver_text, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            name,
            description,
            float(price_rub),
            float(price_usd),
            int(thread_id),
            language,
            product_type,
            1 if create_ticket else 0,
            deliver_text,
            int(time.time()),
        ),
    )
    pid = cur.lastrowid

    if product_type == "unique" and unique_items:
        for item in unique_items:
            cur.execute(
                "INSERT INTO product_units (product_id, unit_text, is_taken) VALUES (?,?,0)",
                (int(pid), item),
            )

    con.commit()
    con.close()
    return int(pid)


def db_get_product(product_id: int) -> dict | None:
    con = db()
    cur = con.cursor()
    cur.execute(
        "SELECT id, name, description, price_rub, price_usd, thread_id, language, product_type, create_ticket, deliver_text, created_at "
        "FROM products WHERE id = ? AND is_deleted = 0",
        (int(product_id),),
    )
    row = cur.fetchone()
    con.close()
    if not row:
        return None
    keys = ["id", "name", "description", "price_rub", "price_usd", "thread_id", "language", "product_type", "create_ticket", "deliver_text", "created_at"]
    return dict(zip(keys, row))


def db_list_products() -> list[dict]:
    con = db()
    cur = con.cursor()
    cur.execute(
        "SELECT id, name, description, price_rub, price_usd, thread_id, language, product_type, create_ticket, deliver_text, created_at "
        "FROM products WHERE is_deleted = 0 ORDER BY id DESC"
    )
    rows = cur.fetchall()
    con.close()
    keys = ["id", "name", "description", "price_rub", "price_usd", "thread_id", "language", "product_type", "create_ticket", "deliver_text", "created_at"]
    return [dict(zip(keys, r)) for r in rows]


def db_count_available_units(product_id: int) -> int:
    con = db()
    cur = con.cursor()
    row = cur.execute(
        "SELECT COUNT(*) FROM product_units WHERE product_id = ? AND is_taken = 0",
        (int(product_id),),
    ).fetchone()
    con.close()
    return int(row[0] or 0)


def db_add_product_post(product_id: int, channel_id: int, message_id: int):
    con = db()
    cur = con.cursor()
    cur.execute(
        "INSERT INTO product_posts (product_id, channel_id, message_id) VALUES (?,?,?)",
        (int(product_id), int(channel_id), int(message_id)),
    )
    con.commit()
    con.close()


def db_get_product_posts(product_id: int) -> list[tuple[int, int]]:
    con = db()
    cur = con.cursor()
    rows = cur.execute(
        "SELECT channel_id, message_id FROM product_posts WHERE product_id = ?",
        (int(product_id),),
    ).fetchall()
    con.close()
    return [(int(c), int(m)) for c, m in rows]


def db_mark_product_deleted(product_id: int):
    con = db()
    cur = con.cursor()
    cur.execute("UPDATE products SET is_deleted = 1 WHERE id = ?", (int(product_id),))
    con.commit()
    con.close()


def db_delete_product_posts(product_id: int):
    con = db()
    cur = con.cursor()
    cur.execute("DELETE FROM product_posts WHERE product_id = ?", (int(product_id),))
    con.commit()
    con.close()


def db_take_unique_unit(product_id: int, order_id: str) -> str | None:
    """
    Атомарно забирает 1 свободную единицу уникального товара.
    Возвращает unit_text или None, если закончились.
    """
    con = db()
    cur = con.cursor()
    cur.execute("BEGIN IMMEDIATE")
    row = cur.execute(
        "SELECT id, unit_text FROM product_units WHERE product_id = ? AND is_taken = 0 ORDER BY id ASC LIMIT 1",
        (int(product_id),),
    ).fetchone()
    if not row:
        con.commit()
        con.close()
        return None

    unit_id, unit_text = int(row[0]), str(row[1])
    cur.execute(
        "UPDATE product_units SET is_taken = 1, taken_by_order = ?, taken_at = ? WHERE id = ?",
        (order_id, int(time.time()), unit_id),
    )
    con.commit()
    con.close()
    return unit_text


def db_take_unique_units(product_id: int, order_id_prefix: str, qty: int) -> list[str]:
    """
    Атомарно забирает до qty свободных единиц уникального товара.
    Возвращает список unit_text.
    """
    qty = max(1, int(qty))
    con = db()
    cur = con.cursor()
    cur.execute("BEGIN IMMEDIATE")
    rows = cur.execute(
        "SELECT id, unit_text FROM product_units WHERE product_id = ? AND is_taken = 0 ORDER BY id ASC LIMIT ?",
        (int(product_id), qty),
    ).fetchall()
    if not rows:
        con.commit()
        con.close()
        return []

    out: list[str] = []
    now = int(time.time())
    for unit_id, unit_text in rows:
        token = f"{order_id_prefix}-{unit_id}"
        cur.execute(
            "UPDATE product_units SET is_taken = 1, taken_by_order = ?, taken_at = ? WHERE id = ?",
            (token, now, int(unit_id)),
        )
        out.append(str(unit_text))

    con.commit()
    con.close()
    return out


def db_add_unique_units(product_id: int, items: list[str]) -> int:
    """
    Добавляет единицы (строки) в наличие unique-товара.
    Возвращает количество добавленных строк.
    """
    cleaned = [x.strip() for x in items if x and x.strip()]
    if not cleaned:
        return 0

    con = db()
    cur = con.cursor()
    cur.executemany(
        "INSERT INTO product_units (product_id, unit_text, is_taken) VALUES (?,?,0)",
        [(int(product_id), item) for item in cleaned],
    )
    added = cur.rowcount if cur.rowcount is not None else len(cleaned)
    con.commit()
    con.close()
    return int(added)


def db_insert_order(order_id: str, user_id: int, username: str, product: dict, coin: str, amount: float, address: str, expires_at: int):
    con = db()
    cur = con.cursor()
    cur.execute("""
        INSERT INTO orders (
            order_id, user_id, username, product_id, product_name,
            coin, amount, address, status,
            created_at, expires_at, finished_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)
    """, (
        order_id, int(user_id), str(username), int(product["id"]), str(product["name"]),
        str(coin), float(amount), str(address), "pending",
        int(time.time()), int(expires_at)
    ))
    con.commit()
    con.close()


def db_finish_order(order_id: str, status: str):
    con = db()
    cur = con.cursor()
    cur.execute(
        "UPDATE orders SET status = ?, finished_at = ? WHERE order_id = ?",
        (status, int(time.time()), order_id),
    )
    con.commit()
    con.close()


def db_insert_manual_order(user_id: int, username: str, product: dict, *, note: str | None = None) -> str:
    """
    Записывает "ручную выдачу" как отдельный order со статусом manual.
    """
    order_id = "MANUAL-" + str(uuid.uuid4())[:8].upper()
    con = db()
    cur = con.cursor()
    # expires_at для manual не важен, но поле NOT NULL — ставим created_at
    now = int(time.time())
    address = note or ""
    cur.execute("""
        INSERT INTO orders (
            order_id, user_id, username, product_id, product_name,
            coin, amount, address, status,
            created_at, expires_at, finished_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
    """, (
        order_id, int(user_id), str(username), int(product["id"]), str(product["name"]),
        "MANUAL", 0.0, address, "manual",
        now, now, now
    ))
    con.commit()
    con.close()
    return order_id


def db_save_active_orders(active: dict[str, dict]):
    con = db()
    cur = con.cursor()
    cur.execute("DELETE FROM active_orders")
    for oid, data in active.items():
        cur.execute(
            "INSERT INTO active_orders (order_id, data) VALUES (?,?)",
            (oid, json.dumps(data)),
        )
    con.commit()
    con.close()


def db_load_active_orders() -> dict[str, dict]:
    con = db()
    cur = con.cursor()
    cur.execute("SELECT order_id, data FROM active_orders")
    rows = cur.fetchall()
    con.close()
    now = int(time.time())
    out: dict[str, dict] = {}
    for oid, data in rows:
        try:
            order = json.loads(data)
            if int(order.get("expires_at", 0)) > now:
                out[str(oid)] = order
        except Exception:
            continue
    return out


def db_stats_paid_since(ts_from: int) -> dict:
    con = db()
    cur = con.cursor()
    total_paid = cur.execute(
        "SELECT COUNT(*), COALESCE(SUM(price_usd),0) FROM ("
        "SELECT o.order_id, p.price_usd as price_usd "
        "FROM orders o JOIN products p ON p.id = o.product_id "
        "WHERE o.status IN ('paid','manual') AND o.finished_at IS NOT NULL AND o.finished_at >= ?"
        ")",
        (int(ts_from),),
    ).fetchone()
    by_coin = cur.execute(
        "SELECT coin, COUNT(*) FROM orders WHERE status IN ('paid','manual') AND finished_at IS NOT NULL AND finished_at >= ? GROUP BY coin",
        (int(ts_from),),
    ).fetchall()
    by_product = cur.execute(
        "SELECT product_name, COUNT(*) FROM orders WHERE status IN ('paid','manual') AND finished_at IS NOT NULL AND finished_at >= ? GROUP BY product_name ORDER BY COUNT(*) DESC",
        (int(ts_from),),
    ).fetchall()
    con.close()
    cnt, usd = int(total_paid[0] or 0), float(total_paid[1] or 0.0)
    return {
        "paid_count": cnt,
        "paid_usd": round(usd, 2),
        "by_coin": dict((c, int(n)) for c, n in by_coin),
        "by_product": by_product,
    }


# ==============================
# DEBUG
# ==============================
async def debug_notify(title: str, description: str, *, color: int = 0x2f3136):
    try:
        ch = bot.get_channel(DEBUG_CHANNEL_ID)
        if ch is None:
            ch = await bot.fetch_channel(DEBUG_CHANNEL_ID)
        embed = discord.Embed(
            title=title,
            description=description,
            color=color,
            timestamp=datetime.now(timezone.utc),
        )
        await ch.send(content=f"<@{ADMIN_USER_ID}>", embed=embed)
    except Exception as e:
        print("[DEBUG] failed:", e)


def is_admin(interaction: discord.Interaction) -> bool:
    perms = getattr(interaction.user, "guild_permissions", None)
    return (perms and perms.administrator) or interaction.user.id == ADMIN_USER_ID


def fmt_seconds_left(seconds: int) -> str:
    if seconds <= 0:
        return "0m"
    m, s = divmod(seconds, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h}h {m}m"
    return f"{m}m"


# ==============================
# CRYPTO
# ==============================
async def get_crypto_amount(usd: float, coin: str) -> float:
    ids = {"USDT": "tether", "LTC": "litecoin"}
    cg_id = ids.get(coin, "tether")
    url = f"https://api.coingecko.com/api/v3/simple/price?ids={cg_id}&vs_currencies=usd"
    async with aiohttp.ClientSession() as s:
        async with s.get(url, timeout=aiohttp.ClientTimeout(total=10)) as r:
            data = await r.json()
            price = data[cg_id]["usd"]
            return round(float(usd) / float(price), 6)


async def tron_latest_block() -> int:
    url = "https://api.trongrid.io/wallet/getnowblock"
    async with aiohttp.ClientSession() as s:
        async with s.get(url, timeout=aiohttp.ClientTimeout(total=10)) as r:
            data = await r.json()
            return int(data["block_header"]["raw_data"]["number"])


async def check_trc20(address: str, expected_usdt: float, since_ts: int) -> tuple[bool, bool]:
    """
    returns (paid, detected)
    - detected: tx found but not enough confirmations
    - paid: enough confirmations
    """
    url = (
        f"https://api.trongrid.io/v1/accounts/{address}/transactions/trc20"
        f"?limit=20&contract_address=TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"
    )
    min_conf = MIN_CONFIRMATIONS["USDT_TRC20"]
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(url, timeout=aiohttp.ClientTimeout(total=10)) as r:
                data = await r.json()
        latest = await tron_latest_block()
        detected = False
        for tx in data.get("data", []):
            if int(tx.get("block_timestamp", 0)) // 1000 < since_ts:
                continue
            if tx.get("to", "").lower() != address.lower():
                continue
            if float(tx.get("value", 0)) / 1_000_000 < expected_usdt * 0.99:
                continue
            detected = True
            tx_block = int(tx.get("block", 0))
            if (latest - tx_block if tx_block else 0) >= min_conf:
                return True, True
        return False, detected
    except Exception:
        return False, False


async def check_erc20(address: str, expected_usdt: float, since_ts: int) -> tuple[bool, bool]:
    min_conf = MIN_CONFIRMATIONS["USDT_ERC20"]
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://api.etherscan.io/api?module=proxy&action=eth_blockNumber",
                timeout=aiohttp.ClientTimeout(total=10),
            ) as r:
                latest_block = int((await r.json()).get("result", "0x0"), 16)
            async with s.get(
                f"https://api.etherscan.io/api?module=account&action=tokentx"
                f"&address={address}&contractaddress=0xdAC17F958D2ee523a2206206994597C13D831ec7"
                f"&sort=desc&page=1&offset=20",
                timeout=aiohttp.ClientTimeout(total=10),
            ) as r:
                data = await r.json()
        detected = False
        for tx in data.get("result", []):
            if int(tx.get("timeStamp", 0)) < since_ts:
                continue
            if tx.get("to", "").lower() != address.lower():
                continue
            if float(tx.get("value", 0)) / 1_000_000 < expected_usdt * 0.99:
                continue
            detected = True
            tx_block = int(tx.get("blockNumber", 0))
            if (latest_block - tx_block if tx_block else 0) >= min_conf:
                return True, True
        return False, detected
    except Exception:
        return False, False


async def check_ltc(address: str, expected_ltc: float, since_ts: int) -> tuple[bool, bool]:
    min_conf = MIN_CONFIRMATIONS["LTC"]
    url = f"https://api.blockcypher.com/v1/ltc/main/addrs/{address}/full?limit=10"
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(url, timeout=aiohttp.ClientTimeout(total=10)) as r:
                data = await r.json()
        detected = False
        for tx in data.get("txs", []):
            confirmed = tx.get("confirmed") or ""
            if confirmed:
                ts = int(datetime.fromisoformat(confirmed.replace("Z", "+00:00")).timestamp())
                if ts < since_ts:
                    continue
            for out in tx.get("outputs", []):
                if address in out.get("addresses", []) and out["value"] / 1e8 >= expected_ltc * 0.99:
                    detected = True
                    if tx.get("confirmations", 0) >= min_conf:
                        return True, True
        return False, detected
    except Exception:
        return False, False


# ==============================
# DISCORD
# ==============================
intents = discord.Intents.default()
intents.members = True
bot = commands.Bot(command_prefix="!", intents=intents)
tree = bot.tree

active_orders: dict[str, dict] = {}


def build_product_embed(product: dict) -> discord.Embed:
    lang = product.get("language", "ru")
    embed = discord.Embed(
        title=product["name"],
        description=product["description"],
        color=0x5865F2,
    )
    if lang == "en":
        price_value = f"${product['price_usd']}"
    else:
        price_value = f"{product['price_rub']} ₽ / ${product['price_usd']}"
    embed.add_field(name=tr("price", lang), value=price_value, inline=False)
    embed.add_field(
        name=tr("payment_methods", lang),
        value=tr("payment_methods_value", lang),
        inline=False,
    )
    return embed


async def refresh_product_posts(product_id: int):
    product = db_get_product(int(product_id))
    if not product:
        return
    posts = db_get_product_posts(int(product_id))
    if not posts:
        return

    embed = build_product_embed(product)
    for channel_id, message_id in posts:
        try:
            channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
            msg = await channel.fetch_message(message_id)
            await msg.edit(embed=embed, view=BuyView(int(product_id)))
        except Exception:
            # Сообщение/канал мог быть удалён — просто пропускаем.
            continue


async def remove_product_posts(product_id: int):
    posts = db_get_product_posts(int(product_id))
    for channel_id, message_id in posts:
        try:
            channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
            msg = await channel.fetch_message(message_id)
            await msg.delete()
        except Exception:
            continue
    db_delete_product_posts(int(product_id))


class CloseTicketView(discord.ui.View):
    """Кнопка закрытия тикета — только для администратора."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="🔒 Закрыть тикет", style=discord.ButtonStyle.danger)
    async def close_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_admin(interaction):
            await interaction.response.send_message("❌ Только администратор может закрыть тикет.", ephemeral=True)
            return

        await interaction.response.send_message("🔒 Тикет закрывается...", ephemeral=True)
        try:
            await interaction.channel.delete(reason=f"Тикет закрыт администратором {interaction.user}")
        except Exception:
            pass


async def create_ticket(*, order_id: str, order: dict, product: dict):
    """
    Создаёт приватный тикет с участием покупателя и администратора.
    """
    if int(TICKET_CATEGORY_ID) <= 0:
        await debug_notify(
            "⚠️ Ticket не создан",
            f"TICKET_CATEGORY_ID не задан.\nOrder: `{order_id}`",
            color=0x95A5A6,
        )
        return

    try:
        if int(GUILD_ID) > 0:
            guild = bot.get_guild(int(GUILD_ID))
        else:
            guild = None
    except Exception:
        guild = None

    if guild is None:
        try:
            guild = await bot.fetch_guild(int(GUILD_ID))
        except Exception:
            guild = None

    if guild is None:
        await debug_notify(
            "❌ Ticket: guild не найден",
            f"GUILD_ID={GUILD_ID}\nOrder: `{order_id}`",
            color=0xE74C3C,
        )
        return

    category = guild.get_channel(int(TICKET_CATEGORY_ID))
    if category is None:
        try:
            category = await guild.fetch_channel(int(TICKET_CATEGORY_ID))
        except Exception:
            category = None

    if category is None:
        await debug_notify(
            "❌ Ticket: категория не найдена",
            f"TICKET_CATEGORY_ID={TICKET_CATEGORY_ID}\nOrder: `{order_id}`",
            color=0xE74C3C,
        )
        return

    buyer_id = int(order["user_id"])
    try:
        buyer_member = guild.get_member(buyer_id) or await guild.fetch_member(buyer_id)
    except Exception:
        buyer_member = None

    try:
        admin_member = guild.get_member(int(ADMIN_USER_ID)) or await guild.fetch_member(int(ADMIN_USER_ID))
    except Exception:
        admin_member = None

    buyer_slug = (buyer_member.name if buyer_member else "user").lower().replace(" ", "-")[:20]
    channel_name = f"ticket-{buyer_slug}-{order_id.lower()}"

    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True),
    }
    if buyer_member:
        overwrites[buyer_member] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
    if admin_member:
        overwrites[admin_member] = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            manage_channels=True,
        )

    try:
        channel = await guild.create_text_channel(
            name=channel_name,
            category=category,
            overwrites=overwrites,
            reason=f"Тикет после оплаты заказа {order_id}",
        )
    except Exception as e:
        await debug_notify(
            "❌ Ticket: не удалось создать канал",
            f"Order: `{order_id}`\nError: ```{e}```",
            color=0xE74C3C,
        )
        return

    embed = discord.Embed(
        title=tr("ticket_title", product.get("language", "ru")),
        color=discord.Color.green(),
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(name="🧾 Заказ", value=f"`{order_id}`", inline=False)
    embed.add_field(name="📦 Товар", value=product.get("name", "?"), inline=False)
    embed.add_field(name="🪙 Монета", value=str(order.get("coin", "?")), inline=False)
    embed.add_field(name="💰 Сумма", value=str(order.get("amount", "?")), inline=False)
    if product.get("product_type") == "unique":
        deliver_preview = "1 единица из наличия (выдано в ЛС)" if product.get("language", "ru") == "ru" else "1 unit from stock (sent in DM)"
    else:
        deliver_preview = product.get("deliver_text", "")
    embed.add_field(name="📩 Что выдаём" if product.get("language", "ru") == "ru" else "📩 Delivery", value=deliver_preview, inline=False)
    embed.set_footer(text="Администратор решит вопрос в этом тикете.")

    try:
        mentions = []
        if buyer_member:
            mentions.append(buyer_member.mention)
        mentions.append(f"<@{ADMIN_USER_ID}>")
        await channel.send(
            content=" ".join(mentions),
            embed=embed,
            view=CloseTicketView(),
        )
    except Exception:
        pass

    await debug_notify(
        "🎫 Ticket создан",
        f"Order: `{order_id}`\nКанал: `{channel_name}`",
        color=0x2ECC71,
    )


class BuyView(discord.ui.View):
    def __init__(self, product_id: int):
        super().__init__(timeout=None)
        self.add_item(BuyButton(product_id))


class BuyButton(discord.ui.Button):
    def __init__(self, product_id: int):
        product = db_get_product(int(product_id))
        lang = product.get("language", "ru") if product else "ru"
        super().__init__(label=tr("buy", lang), style=discord.ButtonStyle.success, custom_id=f"buy_{product_id}")
        self.product_id = int(product_id)

    async def callback(self, interaction: discord.Interaction):
        product = db_get_product(self.product_id)
        if not product:
            await interaction.response.send_message("Товар не найден.", ephemeral=True)
            return
        lang = product.get("language", "ru")

        if product.get("product_type") == "unique":
            available = db_count_available_units(int(product["id"]))
            if available <= 0:
                await interaction.response.send_message("❌ Товар закончился (нет в наличии).", ephemeral=True)
                return

        for o in active_orders.values():
            if int(o.get("user_id")) == interaction.user.id:
                await interaction.response.send_message("У вас уже есть активный заказ. Проверьте ЛС.", ephemeral=True)
                return

        embed = discord.Embed(
            title=f"{tr('buy_title', lang)} — {product['name']}",
            description=(
                f"{product['description']}\n\n"
                + (
                    f"{tr('price', lang)}: **${product['price_usd']}**"
                    if lang == "en"
                    else f"{tr('price', lang)}: **{product['price_rub']} ₽** / **${product['price_usd']}**"
                )
            ),
            color=0x5865F2,
        )
        await interaction.response.send_message(embed=embed, view=CoinSelectView(self.product_id), ephemeral=True)


class CoinSelectView(discord.ui.View):
    def __init__(self, product_id: int):
        super().__init__(timeout=120)
        self.add_item(CoinButton(product_id, "USDT_TRC20", "USDT TRC20"))
        self.add_item(CoinButton(product_id, "USDT_ERC20", "USDT ERC20"))
        self.add_item(CoinButton(product_id, "LTC", "LTC"))


class CoinButton(discord.ui.Button):
    def __init__(self, product_id: int, coin: str, label: str):
        super().__init__(label=label, style=discord.ButtonStyle.primary)
        self.product_id = int(product_id)
        self.coin = str(coin)

    async def callback(self, interaction: discord.Interaction):
        await create_order(interaction, self.product_id, self.coin)


async def create_order(interaction: discord.Interaction, product_id: int, coin: str):
    await interaction.response.defer(ephemeral=True)

    product = db_get_product(product_id)
    if not product:
        await interaction.followup.send("Товар не найден.", ephemeral=True)
        return
    lang = product.get("language", "ru")

    if product.get("product_type") == "unique":
        available = db_count_available_units(int(product["id"]))
        if available <= 0:
            await interaction.followup.send("❌ Этот уникальный товар закончился.", ephemeral=True)
            return

    expires_at = int(time.time() + PAYMENT_TIMEOUT_MIN * 60)
    if coin in ("USDT_TRC20", "USDT_ERC20"):
        amount = await get_crypto_amount(product["price_usd"], "USDT")
        address = USDT_TRC20_ADDRESS if coin == "USDT_TRC20" else USDT_ERC20_ADDRESS
        coin_label = "USDT"
    else:
        amount = await get_crypto_amount(product["price_usd"], "LTC")
        address = LTC_ADDRESS
        coin_label = "LTC"

    order_id = str(uuid.uuid4())[:8].upper()
    order = {
        "user_id": interaction.user.id,
        "username": str(interaction.user),
        "product_id": int(product_id),
        "product_name": product["name"],
        "coin": coin,
        "amount": float(amount),
        "address": address,
        "created_at": int(time.time()),
        "expires_at": int(expires_at),
        "notified_pending": False,
    }
    active_orders[order_id] = order

    db_insert_order(
        order_id=order_id,
        user_id=interaction.user.id,
        username=str(interaction.user),
        product=product,
        coin=coin,
        amount=float(amount),
        address=address,
        expires_at=expires_at,
    )
    db_save_active_orders(active_orders)

    await debug_notify(
        "🛒 Создан заказ",
        f"Пользователь: <@{interaction.user.id}> (`{interaction.user.id}`)\n"
        f"Заказ: `{order_id}`\n"
        f"Товар: **{product['name']}** (ID `{product_id}`)\n"
        f"Тип: `{product.get('product_type','non_unique')}`\n"
        f"Монета: `{coin}`\n"
        f"Сумма: `{amount}` {coin_label}\n"
        f"Истекает: <t:{expires_at}:R>",
        color=0x5865F2,
    )

    embed = discord.Embed(
        title=f"{tr('dm_pay_title', lang)} — {product['name']}",
        color=0x2ecc71,
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(name=tr("dm_amount", lang), value=f"`{amount}` {coin_label} (~${product['price_usd']})", inline=False)
    embed.add_field(name=tr("dm_address", lang), value=f"```{address}```", inline=False)
    embed.add_field(
        name=tr("dm_important", lang),
        value=tr("dm_important_text", lang, timeout=PAYMENT_TIMEOUT_MIN),
        inline=False,
    )
    embed.set_footer(text=f"{tr('order', lang)}: {order_id}")

    try:
        await interaction.user.send(embed=embed)
        await interaction.followup.send("Инструкция по оплате отправлена в ЛС.", ephemeral=True)
    except discord.Forbidden:
        active_orders.pop(order_id, None)
        db_finish_order(order_id, "expired")
        db_save_active_orders(active_orders)
        await interaction.followup.send("Не могу отправить ЛС. Включи личные сообщения и попробуй снова.", ephemeral=True)
        await debug_notify(
            "❌ Не удалось отправить ЛС",
            f"Пользователь: <@{interaction.user.id}> (`{interaction.user.id}`)\nЗаказ: `{order_id}`",
            color=0xE74C3C,
        )


@tasks.loop(seconds=30)
async def monitor_payments():
    if not active_orders:
        return

    now = int(time.time())
    to_remove: list[str] = []

    for oid, order in list(active_orders.items()):
        if now >= int(order["expires_at"]):
            to_remove.append(oid)
            db_finish_order(oid, "expired")
            try:
                user = await bot.fetch_user(int(order["user_id"]))
                await user.send(f"⏰ Время оплаты по заказу `{oid}` истекло.")
            except Exception:
                pass
            await debug_notify(
                "⏰ Заказ истёк",
                f"Пользователь: <@{order['user_id']}> (`{order['user_id']}`)\n"
                f"Заказ: `{oid}`\n"
                f"Товар: **{order.get('product_name','?')}**\n"
                f"Монета: `{order.get('coin')}`\n"
                f"Сумма: `{order.get('amount')}`",
                color=0x95A5A6,
            )
            continue

        paid = False
        detected = False
        if order["coin"] == "USDT_TRC20":
            paid, detected = await check_trc20(USDT_TRC20_ADDRESS, float(order["amount"]), int(order["created_at"]))
        elif order["coin"] == "USDT_ERC20":
            paid, detected = await check_erc20(USDT_ERC20_ADDRESS, float(order["amount"]), int(order["created_at"]))
        elif order["coin"] == "LTC":
            paid, detected = await check_ltc(LTC_ADDRESS, float(order["amount"]), int(order["created_at"]))

        if detected and not paid and not order.get("notified_pending"):
            order["notified_pending"] = True
            await debug_notify(
                "🔎 Транзакция обнаружена (ждём подтверждения)",
                f"Пользователь: <@{order['user_id']}> (`{order['user_id']}`)\n"
                f"Заказ: `{oid}`\n"
                f"Монета: `{order['coin']}`\n"
                f"Сумма: `{order['amount']}`\n"
                f"Подтверждений нужно: `{MIN_CONFIRMATIONS[order['coin']]}`",
                color=0xF39C12,
            )
            db_save_active_orders(active_orders)

        if not paid:
            continue

        to_remove.append(oid)
        product = db_get_product(int(order["product_id"]))
        delivery_text = None
        if product:
            if product.get("product_type") == "unique":
                delivery_text = db_take_unique_unit(int(product["id"]), oid)
            else:
                delivery_text = product.get("deliver_text", "")

        db_finish_order(oid, "paid")

        try:
            user = await bot.fetch_user(int(order["user_id"]))
            lang = product.get("language", "ru") if product else "ru"
            if product and delivery_text:
                dm = discord.Embed(
                    title=tr("pay_confirmed", lang),
                    description=f"{tr('thanks_buy', lang)} **{product['name']}**!\n\n{delivery_text}",
                    color=0x2ecc71,
                    timestamp=datetime.now(timezone.utc),
                )
            elif product and product.get("product_type") == "unique":
                dm = discord.Embed(
                    title=tr("pay_confirmed", lang),
                    description=(
                        "Уникальный товар закончился в момент выдачи. Админ свяжется с вами."
                        if lang == "ru"
                        else "Unique stock ran out at delivery time. Admin will contact you."
                    ),
                    color=0xE74C3C,
                    timestamp=datetime.now(timezone.utc),
                )
            else:
                dm = discord.Embed(
                    title=tr("pay_confirmed", lang),
                    description=(
                        "Оплата подтверждена, но товар не найден. Напишите администратору."
                        if lang == "ru"
                        else "Payment confirmed, but product was not found. Please contact the administrator."
                    ),
                    color=0xE74C3C,
                    timestamp=datetime.now(timezone.utc),
                )
            dm.set_footer(text=f"{tr('order', lang)}: {oid}")
            await user.send(embed=dm)
        except Exception:
            pass

        await grant_customer_role(
            int(order["user_id"]),
            product.get("language", "ru") if product else "ru",
        )

        if product and product.get("product_type") == "unique":
            await refresh_product_posts(int(product["id"]))

        # Открываем тикет после подтверждения оплаты
        try:
            if product and int(product.get("create_ticket", 1)) == 1:
                await create_ticket(order_id=oid, order=order, product=product)
        except Exception as e:
            await debug_notify(
                "❌ Ticket ошибка",
                f"Order: `{oid}`\nError: ```{e}```",
                color=0xE74C3C,
            )

        await debug_notify(
            "✅ Оплата подтверждена",
            f"Пользователь: <@{order['user_id']}> (`{order['user_id']}`)\n"
            f"Заказ: `{oid}`\n"
            f"Товар: **{order.get('product_name','?')}**\n"
            f"Тип: `{product.get('product_type','?') if product else '?'}`\n"
            f"Монета: `{order['coin']}`\n"
            f"Сумма: `{order['amount']}`\n"
            f"Выдача успешна: `{bool(delivery_text)}`",
            color=0x2ecc71,
        )

    for oid in to_remove:
        active_orders.pop(oid, None)
    if to_remove:
        db_save_active_orders(active_orders)


# ==============================
# SLASH COMMANDS
# ==============================
@tree.command(name="create_product", description="Создать товар (админ)")
@app_commands.describe(
    name="Название товара",
    description="Описание товара",
    language="Язык товара: русский или английский",
    product_type="Категория товара: неуникальный или уникальный",
    create_ticket="Создавать тикет после успешной оплаты?",
    price_rub="Цена в рублях",
    price_usd="Цена в долларах",
    thread_id="ID ветки/канала, куда постить кнопку покупки",
    deliver_text="Только для НЕуникального: текст/ссылка, что получит покупатель",
    unique_items="Только для УНИКАЛЬНОГО: список единиц (1 строка = 1 товар)",
)
@app_commands.choices(
    language=[
        app_commands.Choice(name="Русская", value="ru"),
        app_commands.Choice(name="Английская", value="en"),
    ],
    product_type=[
        app_commands.Choice(name="Неуникальный", value="non_unique"),
        app_commands.Choice(name="Уникальный", value="unique"),
    ]
)
async def create_product_cmd(
    interaction: discord.Interaction,
    name: str,
    description: str,
    language: app_commands.Choice[str],
    product_type: app_commands.Choice[str],
    create_ticket: bool,
    price_rub: float,
    price_usd: float,
    thread_id: str,
    deliver_text: str | None = None,
    unique_items: str | None = None,
):
    if not is_admin(interaction):
        await interaction.response.send_message("Только для администратора.", ephemeral=True)
        return

    try:
        thread_id_int = int(thread_id)
    except ValueError:
        await interaction.response.send_message("thread_id должен быть числом (ID канала/ветки).", ephemeral=True)
        return

    selected_type = product_type.value
    selected_lang = language.value
    parsed_unique_items: list[str] = []
    final_deliver_text: str

    if selected_type == "unique":
        if not unique_items or not unique_items.strip():
            await interaction.response.send_message(
                "Для уникального товара укажи `unique_items` — список единиц (каждая строка = 1 товар).",
                ephemeral=True,
            )
            return
        parsed_unique_items = [line.strip() for line in unique_items.strip().splitlines() if line.strip()]
        if not parsed_unique_items:
            await interaction.response.send_message(
                "В `unique_items` нет ни одной строки. Добавь минимум одну.",
                ephemeral=True,
            )
            return
        final_deliver_text = "—"  # Для unique выдача идёт из product_units

    else:
        if not deliver_text or not deliver_text.strip():
            await interaction.response.send_message(
                "Для неуникального товара укажи `deliver_text` — что получит покупатель (текст или ссылка).",
                ephemeral=True,
            )
            return
        final_deliver_text = deliver_text.strip()

    pid = db_add_product(
        name=name,
        description=description,
        price_rub=price_rub,
        price_usd=price_usd,
        thread_id=thread_id_int,
        language=selected_lang,
        product_type=selected_type,
        create_ticket=create_ticket,
        deliver_text=final_deliver_text,
        unique_items=parsed_unique_items if selected_type == "unique" else None,
    )

    channel = interaction.client.get_channel(thread_id_int)
    if channel is None:
        try:
            channel = await interaction.client.fetch_channel(thread_id_int)
        except Exception:
            channel = None

    posted = False
    if channel:
        sent = await channel.send(embed=build_product_embed(db_get_product(pid)), view=BuyView(pid))
        db_add_product_post(pid, int(channel.id), int(sent.id))
        posted = True

    await debug_notify(
        "🧩 Создан товар",
        f"Админ: <@{interaction.user.id}> (`{interaction.user.id}`)\n"
        f"Товар: **{name}** (ID `{pid}`)\n"
        f"Язык: `{selected_lang}`\n"
        f"Тип: `{selected_type}`\n"
        f"Создавать тикет: `{create_ticket}`\n"
        f"Остаток unique: `{len(parsed_unique_items) if selected_type == 'unique' else 'unlimited'}`\n"
        f"Цена: `{price_rub}` RUB / `${price_usd}`\n"
        f"Ветка/канал: <#{thread_id_int}>\n"
        f"Карточка отправлена: `{posted}`",
        color=0x9B59B6,
    )

    await interaction.response.send_message(
        f"✅ Товар создан с ID `{pid}`." + (f" Карточка отправлена в <#{thread_id_int}>." if posted else " Канал не найден, карточка не отправлена."),
        ephemeral=True,
    )


@tree.command(name="delete_product", description="Удалить товар из магазина (админ)")
@app_commands.describe(product_id="ID товара")
async def delete_product_cmd(interaction: discord.Interaction, product_id: int):
    if not is_admin(interaction):
        await interaction.response.send_message("Только для администратора.", ephemeral=True)
        return

    product = db_get_product(int(product_id))
    if not product:
        await interaction.response.send_message("Товар не найден или уже удалён.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)

    # Удаляем активные карточки товара из каналов
    await remove_product_posts(int(product_id))
    # Мягко удаляем товар из магазина (для истории заказов запись остаётся в БД)
    db_mark_product_deleted(int(product_id))

    await debug_notify(
        "🗑️ Товар удалён",
        f"Админ: <@{interaction.user.id}> (`{interaction.user.id}`)\n"
        f"Товар: **{product['name']}** (ID `{product_id}`)",
        color=0xE74C3C,
    )
    await interaction.followup.send(f"✅ Товар `{product['name']}` (ID `{product_id}`) удалён из магазина.", ephemeral=True)


@tree.command(name="restart_bot", description="Перезапустить бота (админ)")
async def restart_bot_cmd(interaction: discord.Interaction):
    """Закрывает сессию Discord и поднимает новый процесс с тем же скриптом."""
    if not is_admin(interaction):
        await interaction.response.send_message("Только для администратора.", ephemeral=True)
        return

    await interaction.response.send_message("♻️ Перезапускаю бота…", ephemeral=True)
    await debug_notify(
        "♻️ Перезапуск по команде",
        f"Инициатор: <@{interaction.user.id}> (`{interaction.user.id}`)",
        color=0x3498DB,
    )

    try:
        monitor_payments.cancel()
    except Exception:
        pass

    await bot.close()

    script = os.path.abspath(__file__)
    cwd = os.path.dirname(script)
    args = [sys.executable, script] + sys.argv[1:]

    # Новый процесс; текущий сразу завершается — удобно под Windows.
    try:
        subprocess.Popen(
            args,
            cwd=cwd,
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if sys.platform == "win32" else 0,
        )
    except Exception as e:
        # Fallback: замена процесса (часто ок на Linux/macOS)
        try:
            os.chdir(cwd)
            os.execv(sys.executable, [sys.executable, script] + sys.argv[1:])
        except OSError:
            print(f"[restart_bot] failed: {e}")
            return

    os._exit(0)


@tree.command(name="orders", description="Активные заказы (админ)")
async def orders_cmd(interaction: discord.Interaction):
    if not is_admin(interaction):
        await interaction.response.send_message("Только для администратора.", ephemeral=True)
        return

    now = int(time.time())
    if not active_orders:
        await interaction.response.send_message("Активных заказов нет.", ephemeral=True)
        return

    embed = discord.Embed(
        title=f"🧾 Активные заказы ({len(active_orders)})",
        color=0x3498DB,
        timestamp=datetime.now(timezone.utc),
    )
    # показываем до 15, чтобы не упираться в лимиты embed
    items = list(active_orders.items())[:15]
    for oid, o in items:
        left = int(o["expires_at"]) - now
        user_id = int(o["user_id"])
        p = db_get_product(int(o.get("product_id", 0))) if o.get("product_id") else None
        ptype = p.get("product_type", "?") if p else "?"
        stock = db_count_available_units(int(p["id"])) if p and p.get("product_type") == "unique" else None
        embed.add_field(
            name=f"Заказ `{oid}` — {fmt_seconds_left(left)}",
            value=(
                f"Покупатель: <@{user_id}> (`{user_id}`)\n"
                f"Товар: **{o.get('product_name','?')}** (ID `{o.get('product_id')}`)\n"
                f"Тип: `{ptype}`"
                + (f" | Остаток: `{stock}`\n" if stock is not None else "\n")
                + f"Монета: `{o.get('coin')}`\n"
                f"Сумма: `{o.get('amount')}`\n"
                f"Создан: <t:{int(o.get('created_at', now))}:R>"
            ),
            inline=False,
        )

    if len(active_orders) > len(items):
        embed.set_footer(text=f"Показаны первые {len(items)} заказов (всего {len(active_orders)})")

    await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.command(name="stats", description="Статистика продаж (день/неделя/месяц) (админ)")
async def stats_cmd(interaction: discord.Interaction):
    if not is_admin(interaction):
        await interaction.response.send_message("Только для администратора.", ephemeral=True)
        return

    now = int(time.time())
    day = now - 86400
    week = now - 7 * 86400
    month = now - 30 * 86400

    s_day = db_stats_paid_since(day)
    s_week = db_stats_paid_since(week)
    s_month = db_stats_paid_since(month)

    embed = discord.Embed(
        title="📊 Статистика продаж",
        color=0x2ECC71,
        timestamp=datetime.now(timezone.utc),
    )

    def fmt_block(s: dict) -> str:
        coin = ", ".join(f"{k}:{v}" for k, v in s["by_coin"].items()) or "нет"
        top_products = s["by_product"][:5]
        top = "\n".join(f"- {name}: {cnt}" for name, cnt in top_products) if top_products else "нет"
        return f"Продаж: **{s['paid_count']}**\nВыручка (USD): **${s['paid_usd']}**\nПо монетам: `{coin}`\nТоп товаров:\n{top}"

    embed.add_field(name="За 24 часа", value=fmt_block(s_day), inline=False)
    embed.add_field(name="За 7 дней", value=fmt_block(s_week), inline=False)
    embed.add_field(name="За 30 дней", value=fmt_block(s_month), inline=False)
    embed.set_footer(text=f"Активных заказов сейчас: {len(active_orders)}")

    await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.command(name="manual_give", description="Выдать товар вручную (админ)")
@app_commands.describe(
    member="Кому выдать товар",
    product_id="ID товара из базы",
    quantity="Количество (для unique: сколько единиц списать и выдать)",
    delivery_mode="Как выдать: сообщением или файлом",
    custom_text="Текст выдачи (опционально, если хочешь вручную задать сообщение)",
    note="Заметка (опционально), попадёт в дебаг и в запись заказа",
)
@app_commands.choices(
    delivery_mode=[
        app_commands.Choice(name="Выдача сообщением", value="message"),
        app_commands.Choice(name="Выдача файлом", value="file"),
    ]
)
async def manual_give_cmd(
    interaction: discord.Interaction,
    member: discord.Member,
    product_id: int,
    quantity: app_commands.Range[int, 1, 100] = 1,
    delivery_mode: app_commands.Choice[str] | None = None,
    custom_text: str | None = None,
    note: str | None = None,
):
    if not is_admin(interaction):
        await interaction.response.send_message("Только для администратора.", ephemeral=True)
        return

    product = db_get_product(int(product_id))
    if not product:
        await interaction.response.send_message("Товар с таким ID не найден.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)

    mode = (delivery_mode.value if delivery_mode else "message")
    qty = int(quantity)
    delivery_lines: list[str] = []
    lang = product.get("language", "ru")

    if product.get("product_type") == "unique":
        delivery_lines = db_take_unique_units(int(product["id"]), f"MANUAL-{member.id}-{int(time.time())}", qty)
        if not delivery_lines:
            await interaction.followup.send("❌ Уникальный товар закончился, выдача невозможна.", ephemeral=True)
            await debug_notify(
                "❌ Ручная выдача не выполнена",
                f"Причина: уникальный товар закончился.\nТовар: **{product['name']}** (ID `{product_id}`)",
                color=0xE74C3C,
            )
            return
    else:
        text_for_non_unique = (custom_text.strip() if custom_text else product.get("deliver_text", ""))
        # Для неуникального дублируем выдачу quantity раз.
        delivery_lines = [text_for_non_unique for _ in range(qty)]

    if custom_text and product.get("product_type") == "unique":
        # Для unique custom_text не подменяет сами единицы, а выступает как префикс.
        delivery_lines = [f"{custom_text}\n{line}" for line in delivery_lines]

    delivered_count = len(delivery_lines)
    delivery_text = "\n".join(delivery_lines)

    dm_ok = True
    try:
        if mode == "file":
            data = io.BytesIO(delivery_text.encode("utf-8"))
            file_name = f"{product['name']}_delivery_{int(time.time())}.txt".replace(" ", "_")
            await member.send(
                content=f"🎁 {tr('you_received', lang)} **{product['name']}**.\n{tr('quantity', lang)}: **{delivered_count}**",
                file=discord.File(fp=data, filename=file_name),
            )
        else:
            embed = discord.Embed(
                title=tr("manual_give_title", lang),
                description=f"{tr('you_received', lang)} **{product['name']}**.\n{tr('quantity', lang)}: **{delivered_count}**\n\n{delivery_text}",
                color=0x9B59B6,
                timestamp=datetime.now(timezone.utc),
            )
            await member.send(embed=embed)
    except discord.Forbidden:
        dm_ok = False

    first_manual_order = ""
    for i in range(delivered_count):
        oid = db_insert_manual_order(
            user_id=member.id,
            username=str(member),
            product=product,
            note=(note or "") + (f" | qty_index={i+1}/{delivered_count} | mode={mode}"),
        )
        if i == 0:
            first_manual_order = oid

    if product.get("product_type") == "unique":
        await refresh_product_posts(int(product["id"]))

    await grant_customer_role(member.id, product.get("language", "ru"), member=member)

    await debug_notify(
        "🎁 Ручная выдача товара",
        f"Админ: <@{interaction.user.id}> (`{interaction.user.id}`)\n"
        f"Получатель: <@{member.id}> (`{member.id}`)\n"
        f"Товар: **{product['name']}** (ID `{product_id}`)\n"
        f"Тип: `{product.get('product_type','non_unique')}`\n"
        f"Режим: `{mode}`\n"
        f"Количество выдано: `{delivered_count}`\n"
        f"Первый Order ID: `{first_manual_order}`\n"
        f"DM отправлено: `{dm_ok}`\n"
        + (f"Заметка: {note}" if note else ""),
        color=0x9B59B6,
    )

    msg = f"✅ Выдано: `{delivered_count}` шт. Первый Order: `{first_manual_order}`."
    if not dm_ok:
        msg += " ⚠️ Не удалось отправить ЛС (у пользователя закрыты)."
    await interaction.followup.send(msg, ephemeral=True)


@tree.command(name="restock_from_file", description="Пополнить unique-товар из .txt файла (админ)")
@app_commands.describe(
    product_id="ID unique-товара",
    file="TXT-файл: 1 строка = 1 единица товара",
)
async def restock_from_file_cmd(
    interaction: discord.Interaction,
    product_id: int,
    file: discord.Attachment,
):
    if not is_admin(interaction):
        await interaction.response.send_message("Только для администратора.", ephemeral=True)
        return

    product = db_get_product(int(product_id))
    if not product:
        await interaction.response.send_message("Товар с таким ID не найден.", ephemeral=True)
        return
    if product.get("product_type") != "unique":
        await interaction.response.send_message("Этот товар не unique. Пополнение из файла доступно только для unique.", ephemeral=True)
        return

    if not (file.filename or "").lower().endswith(".txt"):
        await interaction.response.send_message("Нужен файл .txt (1 строка = 1 единица товара).", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)

    try:
        raw = await file.read()
        text = raw.decode("utf-8", errors="ignore")
    except Exception as e:
        await interaction.followup.send(f"Не удалось прочитать файл: {e}", ephemeral=True)
        return

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        await interaction.followup.send("В файле нет валидных строк для добавления.", ephemeral=True)
        return

    added = db_add_unique_units(int(product_id), lines)
    stock_now = db_count_available_units(int(product_id))
    await refresh_product_posts(int(product_id))

    await debug_notify(
        "📦 Пополнение unique-товара",
        f"Админ: <@{interaction.user.id}> (`{interaction.user.id}`)\n"
        f"Товар: **{product['name']}** (ID `{product_id}`)\n"
        f"Файл: `{file.filename}`\n"
        f"Добавлено строк: `{added}`\n"
        f"Остаток после пополнения: `{stock_now}`",
        color=0x3498DB,
    )

    await interaction.followup.send(
        f"✅ Пополнено: `{added}` шт.\nТекущий остаток: `{stock_now}`.",
        ephemeral=True,
    )


# ==============================
# READY
# ==============================
@bot.event
async def on_ready():
    print(f"✅ Logged in as {bot.user} ({bot.user.id})")
    db_init()
    print(f"Loaded app commands in tree: {len(tree.get_commands())}")

    global active_orders
    active_orders = db_load_active_orders()
    print(f"♻️ Restored active orders: {len(active_orders)}")

    # регистрируем persistent views для всех товаров (чтобы кнопки жили после рестартов)
    for p in db_list_products():
        bot.add_view(BuyView(int(p["id"])))

    try:
        if int(GUILD_ID) > 0:
            guild = discord.Object(id=int(GUILD_ID))
            # Важно: копируем глобальные команды в guild перед sync,
            # иначе при sync(guild=...) список может быть пустым.
            tree.copy_global_to(guild=guild)
            synced = await tree.sync(guild=guild)
            print(f"✅ Slash commands synced to guild {GUILD_ID}: {len(synced)}")
            await debug_notify(
                "✅ Slash-команды синхронизированы",
                f"Guild: `{GUILD_ID}`\nКоманд: `{len(synced)}`",
                color=0x2ECC71,
            )
        else:
            synced = await tree.sync()
            print(f"✅ Slash commands synced globally: {len(synced)}")
            await debug_notify(
                "✅ Slash-команды синхронизированы",
                f"Глобальная синхронизация.\nКоманд: `{len(synced)}`\n"
                f"Внимание: глобальные команды могут появляться до ~60 минут.",
                color=0xF1C40F,
            )
    except Exception as e:
        print("❌ Slash sync failed:", e)
        await debug_notify(
            "❌ Ошибка синхронизации slash-команд",
            f"Ошибка: ```{e}```\n"
            f"Проверь: `GUILD_ID`, что бот приглашён со scope `applications.commands`, и что он онлайн.",
            color=0xE74C3C,
        )

    await debug_notify("✅ Бот запущен", f"Активных заказов восстановлено: **{len(active_orders)}**", color=0x2ECC71)
    monitor_payments.start()


if __name__ == "__main__":
    bot.run(BOT_TOKEN)

