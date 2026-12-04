"""
Telegram currency price bot.
Send a currency name (e.g. "دلار", "یورو", "بیتکوین") in a chat or group
and the bot replies to that message with the current price in Toman.

Prices are provided by the chand CLI with automatic source fallback.
"""
import asyncio
import json
import logging
import os
import re
import time

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
CACHE_SECONDS = 30

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("currency_bot")

ALIASES = {
    "دلار": "USD", "دلار آمریکا": "USD", "usd": "USD", "dollar": "USD",
    "یورو": "EUR", "eur": "EUR", "euro": "EUR",
    "پوند": "GBP", "پوند انگلیس": "GBP", "gbp": "GBP",
    "درهم": "AED", "درهم امارات": "AED", "aed": "AED",
    "لیر": "TRY", "لیر ترکیه": "TRY", "lira": "TRY",
    "یوان": "CNY", "یوان چین": "CNY", "cny": "CNY",
    "ین": "JPY", "ین ژاپن": "JPY", "jpy": "JPY",
    "فرانک": "CHF", "فرانک سوئیس": "CHF", "chf": "CHF",
    "دلار کانادا": "CAD", "cad": "CAD",
    "دلار استرالیا": "AUD", "aud": "AUD",
    "روبل": "RUB", "روبل روسیه": "RUB", "rub": "RUB",
    "دینار عراق": "IQD", "iqd": "IQD",
    "ریال عربستان": "SAR", "ریال سعودی": "SAR", "sar": "SAR",
    "دینار کویت": "KWD", "kwd": "KWD",
    "ریال عمان": "OMR", "omr": "OMR",
    "دینار بحرین": "BHD", "bhd": "BHD",
    "ریال قطر": "QAR", "qar": "QAR",
    "روپیه": "INR", "روپیه هند": "INR", "inr": "INR",
    "وون": "KRW", "وون کره": "KRW", "krw": "KRW",
    "دلار سنگاپور": "SGD", "sgd": "SGD",
    "دلار هنگ کنگ": "HKD", "hkd": "HKD",
    "کرون سوئد": "SEK", "sek": "SEK",
    "کرون نروژ": "NOK", "nok": "NOK",
    "کرون دانمارک": "DKK", "dkk": "DKK",
    "رینگیت": "MYR", "myr": "MYR",
    "بات تایلند": "THB", "thb": "THB",
    "افغانی": "AFN", "afn": "AFN",
    "منات": "AZN", "manat": "AZN", "azn": "AZN",
    "دینار اردن": "JOD", "jod": "JOD",
    "رند": "ZAR", "zar": "ZAR",
    "بیتکوین": "BTC", "بیت کوین": "BTC", "bitcoin": "BTC",
    "اتریوم": "ETH", "ethereum": "ETH",
    "تتر": "USDT", "tether": "USDT",
    "ترون": "TRX", "tron": "TRX",
    "ریپل": "XRP", "ripple": "XRP",
    "دوج": "DOGE", "دوج کوین": "DOGE", "dogecoin": "DOGE",
    "تون": "TON", "تون کوین": "TON", "toncoin": "TON",
    "سولانا": "SOL", "solana": "SOL",
    "بایننس کوین": "BNB", "بی ان بی": "BNB",
    "کاردانو": "ADA", "cardano": "ADA",
    "لایت کوین": "LTC", "litecoin": "LTC",
    "شیبا": "SHIB", "شیبا اینو": "SHIB",
    "پپه": "PEPE", "pepe": "PEPE",
    "پولکادات": "DOT", "polkadot": "DOT",
    "آوالانچ": "AVAX", "avalanche": "AVAX",
    "چین لینک": "LINK", "chainlink": "LINK",
    "یونی سواپ": "UNI", "uniswap": "UNI",
    "مونرو": "XMR", "monero": "XMR",
    "استلار": "XLM", "stellar": "XLM",
    "بیت کوین کش": "BCH",
    "نات کوین": "NOT", "notcoin": "NOT",
    "همستر": "HMSTR",
}

PERSIAN_NAME: dict[str, str] = {}
for _key, _symbol in ALIASES.items():
    if re.search(r"[\u0600-\u06FF]", _key):
        if _symbol not in PERSIAN_NAME or len(_key) < len(PERSIAN_NAME[_symbol]):
            PERSIAN_NAME[_symbol] = _key

AMBIGUOUS = {
    "TRY", "ONE", "NEAR", "NOT", "LINK", "SUN", "GAS", "OP", "ARB",
    "ENS", "LUNA", "SAND", "MINA", "TIA", "ME", "AI", "ID", "FUN", "ACE",
}

SUPPORTED: dict[str, str] = {}
NAME_TO_SYMBOL: dict[str, str] = {}
_supported_loaded_at = 0.0
SUPPORTED_REFRESH = 6 * 3600
_cache: dict[str, tuple[float, dict]] = {}


def normalize(value: str) -> str:
    value = value.strip().lower()
    value = value.replace("ي", "ی").replace("ك", "ک")
    value = re.sub(r"[\u200c\u200f\u200e]", " ", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip(" .!؟?،")


async def run_chand(*args: str, timeout: int = 60):
    try:
        proc = await asyncio.create_subprocess_exec(
            "chand", *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        log.exception("The 'chand' command is not installed or not on PATH")
        return None

    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.communicate()
        log.warning("chand command timed out: %s", args)
        return None

    if proc.returncode != 0:
        log.warning("chand %s failed: %s", args, err.decode(errors="ignore"))
        return None
    try:
        return json.loads(out.decode())
    except (json.JSONDecodeError, UnicodeDecodeError):
        log.warning("chand returned invalid JSON for: %s", args)
        return None


async def load_supported(force: bool = False):
    global _supported_loaded_at
    if not force and SUPPORTED and time.time() - _supported_loaded_at < SUPPORTED_REFRESH:
        return
    data = await run_chand("price", "--all", "--format", "json", timeout=120)
    if not isinstance(data, list):
        return

    for item in data:
        if not isinstance(item, dict):
            continue
        symbol = str(item.get("symbol", "")).upper()
        if not symbol:
            continue
        name = str(item.get("name", ""))
        SUPPORTED[symbol] = name
        if name:
            NAME_TO_SYMBOL[normalize(name)] = symbol
        _cache[symbol] = (time.time(), item)

    _supported_loaded_at = time.time()
    log.info("Loaded %d supported assets", len(SUPPORTED))


def resolve_symbol(raw: str) -> str | None:
    text = normalize(raw)
    if text in ALIASES:
        return ALIASES[text]
    if text in NAME_TO_SYMBOL:
        return NAME_TO_SYMBOL[text]

    match = re.fullmatch(r"(?:قیمت|price)\s+(.+)", text)
    if match:
        inner = match.group(1).strip()
        if inner in ALIASES:
            return ALIASES[inner]
        if inner.upper() in SUPPORTED:
            return inner.upper()
        return inner.upper() if re.fullmatch(r"[a-z0-9]{2,10}", inner) else None

    stripped = raw.strip()
    symbol = stripped.upper()
    if re.fullmatch(r"[A-Za-z0-9]{2,10}", stripped) and symbol in SUPPORTED:
        if symbol in AMBIGUOUS and stripped != symbol:
            return None
        return symbol
    return None


async def fetch_price(symbol: str) -> dict | None:
    now = time.time()
    cached = _cache.get(symbol)
    if cached and now - cached[0] < CACHE_SECONDS:
        return cached[1]

    data = await run_chand("price", symbol, "--format", "json", timeout=40)
    item = data[0] if isinstance(data, list) and data else data
    if not isinstance(item, dict):
        return None
    if item.get("price") is None and item.get("price_toman") is None:
        return None

    _cache[symbol] = (now, item)
    return item


def format_reply(item: dict) -> str:
    symbol = str(item.get("symbol", "")).upper()
    english_name = item.get("name") or symbol
    persian_name = PERSIAN_NAME.get(symbol)
    title = (
        f"💰 {persian_name} | {symbol} ({english_name})"
        if persian_name else f"💰 {english_name} | {symbol}"
    )
    lines = [title]

    price = item.get("price_toman")
    if price is None:
        price = item.get("price")
    if price is not None:
        try:
            lines.append(f"قیمت: {float(price):,.0f} تومان")
        except (TypeError, ValueError):
            lines.append(f"قیمت: {price} تومان")

    usd = item.get("price_usd")
    if usd is not None and item.get("kind") == "crypto":
        try:
            lines.append(f"قیمت دلاری: {float(usd):,.2f} $")
        except (TypeError, ValueError):
            lines.append(f"قیمت دلاری: {usd} $")

    change = item.get("change_24h")
    if change is not None:
        try:
            change_value = float(change)
            arrow = "🟢" if change_value >= 0 else "🔴"
            lines.append(f"{arrow} تغییر ۲۴ ساعته: {change_value:+.2f}٪")
        except (TypeError, ValueError):
            pass
    return "\n".join(lines)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_message:
        await update.effective_message.reply_text(
            "سلام! 👋\n"
            "اسم هر ارز رو بفرست تا قیمتش رو بگم.\n"
            "مثال: دلار، یورو، بیتکوین، اتریوم، تتر\n"
            "اسم فارسی یا انگلیسی/نماد هر دو جواب می‌ده: دلار یا USD\n"
            "برای هر ارز دیگه هم /price ADA رو امتحان کن\n"
            "داخل گروه هم کار می‌کنه؛ کافیه اسم ارز رو بنویسی."
        )


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    if not message or not message.text:
        return

    await load_supported()
    symbol = resolve_symbol(message.text)
    if not symbol:
        return

    item = await fetch_price(symbol)
    if item is None:
        await message.reply_text(
            "⚠️ الان نتونستم قیمت رو بگیرم، چند لحظه بعد دوباره امتحان کن."
        )
        return
    await message.reply_text(format_reply(item))


async def price_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.effective_message:
        return
    if not context.args:
        await update.effective_message.reply_text("مثال: /price ADA")
        return

    query = normalize(" ".join(context.args))
    symbol = ALIASES.get(query, context.args[0].upper())
    item = await fetch_price(symbol)
    if item is None:
        await update.effective_message.reply_text("❌ این ارز پیدا نشد.")
        return
    await update.effective_message.reply_text(format_reply(item))


async def post_init(app: Application):
    await load_supported(force=True)


def main():
    if not BOT_TOKEN or BOT_TOKEN == "PUT_YOUR_TOKEN_HERE":
        raise RuntimeError(
            "BOT_TOKEN is missing. Set it in Railway Variables before starting the bot."
        )

    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("price", price_cmd))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    log.info("Currency price bot started")
    app.run_polling()


if __name__ == "__main__":
    main()
