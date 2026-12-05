import asyncio, os, re, shutil, tempfile, threading, uuid, logging
from http.server import BaseHTTPRequestHandler, HTTPServer
import yt_dlp
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)  # не писать токен в логи
TOKEN = os.environ["BOT_TOKEN"]
LIMIT = 49 * 1024 * 1024          # лимит Telegram Bot API — 50 МБ
URL_RE = re.compile(r"https?://\S+")
links: dict[str, str] = {}
COOKIES = "/tmp/cookies.txt"
if os.environ.get("COOKIES"):
    open(COOKIES, "w").write(os.environ["COOKIES"])

# Для запуска без вебхука (локально): отвечаем на порту, чтобы хостинг видел, что бот жив
class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write("WW Save bot работает".encode())
    def log_message(self, *a): pass

def opts(folder, audio, fmt):
    o = {"outtmpl": f"{folder}/%(title).60s.%(ext)s", "noplaylist": True, "quiet": True,
         "max_filesize": 300 * 1024 * 1024, "format": fmt, "merge_output_format": "mp4"}
    if os.path.exists(COOKIES): o["cookiefile"] = COOKIES
    if audio:
        o["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]
        o.pop("merge_output_format")
    return o

VIDEO_FORMATS = [
    "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080][ext=mp4]/bv*[height<=1080]+ba/b[height<=1080]/b",
    "bv*[height<=720]+ba/b[height<=720]/b",
    "bv*[height<=480]+ba/b[height<=480]/b",
    "worst",
]

def download(url, audio):
    """Скачивает и возвращает (путь, название, папка). Если файл больше 50 МБ — пробует качество ниже."""
    formats = ["ba/b"] if audio else VIDEO_FORMATS
    last = None
    for fmt in formats:
        folder = tempfile.mkdtemp()
        try:
            with yt_dlp.YoutubeDL(opts(folder, audio, fmt)) as ydl:
                info = ydl.extract_info(url, download=True)
            files = [os.path.join(folder, f) for f in os.listdir(folder)]
            files = [f for f in files if not f.endswith((".part", ".ytdl"))]
            if files:
                path = max(files, key=os.path.getsize)
                if os.path.getsize(path) <= LIMIT:
                    return path, info.get("title") or "", folder
                last = "big"
        except Exception as e:
            shutil.rmtree(folder, ignore_errors=True)
            raise e  # ошибка сайта — качество ниже не поможет
        shutil.rmtree(folder, ignore_errors=True)
    if last == "big":
        raise ValueError("big")
    raise last or ValueError("nofile")

async def start(update: Update, _):
    await update.message.reply_text(
        "Привет! 👋 Пришли ссылку на видео — YouTube, TikTok, Instagram, X, VK, Facebook, Pinterest, Reddit и другие сайты.\n\n"
        "Я пришлю видео или только звук (MP3).")

async def on_text(update: Update, _):
    m = URL_RE.search(update.message.text or "")
    if not m:
        await update.message.reply_text("Пришли ссылку на видео 🙂"); return
    key = uuid.uuid4().hex[:10]
    links[key] = m.group(0)
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("🎬 Видео", callback_data=f"v:{key}"),
                                InlineKeyboardButton("🎵 MP3", callback_data=f"a:{key}")]])
    await update.message.reply_text("Что скачать?", reply_markup=kb)

async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    kind, key = q.data.split(":", 1)
    url = links.get(key)
    if not url:
        await q.edit_message_text("Ссылка устарела, пришли её ещё раз."); return
    audio = kind == "a"
    await q.edit_message_text("⏳ Скачиваю…")
    chat = q.message.chat_id
    await ctx.bot.send_chat_action(chat, "upload_voice" if audio else "upload_video")
    folder = None
    try:
        path, title, folder = await asyncio.to_thread(download, url, audio)
        with open(path, "rb") as f:
            if audio:
                await ctx.bot.send_audio(chat, f, title=title[:60] or None, read_timeout=300, write_timeout=300)
            else:
                await ctx.bot.send_video(chat, f, caption=title[:200] or None, supports_streaming=True,
                                         read_timeout=300, write_timeout=300)
        await q.delete_message()
    except Exception as e:
        logging.warning("fail %s: %s", url, e)
        text = str(e)
        if text == "big":
            msg = "😔 Видео слишком большое: Telegram позволяет ботам отправлять файлы до 50 МБ. Попробуй MP3 или ролик покороче."
        elif "youtube" in text.lower() and ("bot" in text.lower() or "player response" in text.lower()):
            msg = "😔 YouTube сейчас не отдаёт это видео серверу бота. Попробуй чуть позже или другую ссылку."
        elif "login" in text.lower() or "private" in text.lower() or "cookies" in text.lower():
            msg = "🔒 Это видео закрыто или сайт требует вход — скачать не получилось."
        else:
            msg = "😔 Не получилось скачать по этой ссылке. Проверь, что видео открыто для всех, и попробуй ещё раз."
        await q.edit_message_text(msg)
    finally:
        if folder: shutil.rmtree(folder, ignore_errors=True)

app = Application.builder().token(TOKEN).concurrent_updates(True).build()
app.add_handler(CommandHandler("start", start))
app.add_handler(CallbackQueryHandler(on_button))
app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
PUBLIC_URL = os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("PUBLIC_URL")
PORT = int(os.environ.get("PORT", "10000"))
if PUBLIC_URL:
    # Render (бесплатный тариф засыпает): Telegram сам «будит» бота запросом на вебхук
    path = "tg-" + TOKEN.split(":")[0]
    app.run_webhook(listen="0.0.0.0", port=PORT, url_path=path,
                    webhook_url=f"{PUBLIC_URL.rstrip('/')}/{path}",
                    secret_token=uuid.uuid5(uuid.NAMESPACE_URL, TOKEN).hex)
else:
    threading.Thread(target=lambda: HTTPServer(("0.0.0.0", PORT), Health).serve_forever(), daemon=True).start()
    app.run_polling(drop_pending_updates=True)
