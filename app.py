import os
import json
import logging
import hmac
import hashlib
from datetime import date, timedelta, datetime
from zoneinfo import ZoneInfo
from collections import deque
from urllib.parse import urlparse

import requests
from flask import Flask, request, jsonify, Response, send_file

app = Flask(__name__)
logging.basicConfig(level=logging.INFO)
log = logging.getLogger("jarvis360")

TOKEN = os.environ.get("BOT_TOKEN")
SECRET = os.environ.get("WEBHOOK_SECRET")
GITHUB_WEBHOOK_SECRET = os.environ.get("GITHUB_WEBHOOK_SECRET")
BASE_URL = os.environ.get("RENDER_EXTERNAL_URL")
OWNER_CHAT_ID = os.environ.get("JARVIS_OWNER_ID")
JOB_SECRET = os.environ.get("JARVIS_JOB_SECRET")

LAST_CHAT_ID = int(OWNER_CHAT_ID) if OWNER_CHAT_ID and OWNER_CHAT_ID.isdigit() else None
DELIVERED_IDS = set()
DELIVERED_ORDER = deque(maxlen=500)

CALENDAR_RAW_URL = "https://raw.githubusercontent.com/andreybin742-cmd/jarvis-360-bot/main/calendar.json"
BRAND = "JARVIS 360"
WELCOME = (
    "◈ <b>JARVIS 360</b>\n"
    "<i>Персональный цифровой штаб</i>\n\n"
    "На связи. Я принимаю подготовленные для тебя отчёты, документы и файлы.\n\n"
    "Планы, исследования и задачи формируй вместе с ChatGPT. Когда результат будет готов, попроси отправить его сюда — я доставлю его в этот чат.\n\n"
    "Выбери раздел в меню ниже."
)

HELP_TEXT = (
    "◈ <b>КАК РАБОТАТЬ С JARVIS</b>\n\n"
    "1. Поставь задачу ChatGPT в обычном чате.\n"
    "2. Попроси составить план, исследование или подготовить файл.\n"
    "3. Когда результат готов, напиши: «Отправь в JARVIS 360».\n"
    "4. Получишь здесь текст или вложение.\n\n"
    "<b>Команды</b>\n"
    "/start — главное меню\n"
    "/menu — открыть меню\n"
    "/status — состояние канала\n"
    "/help — инструкция\n"
    "/id — показать ID этого чата\n\n"
    "Важно: этот бот пока является защищённым каналом доставки, а не отдельной ИИ-моделью. Содержимое готовит ChatGPT."
)

def telegram(method, data):
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN is not configured")
    response = requests.post(
        f"https://api.telegram.org/bot{TOKEN}/{method}",
        json=data,
        timeout=25
    )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram API error: {payload}")
    return payload.get("result")

def menu_keyboard():
    return {
        "inline_keyboard": [
            [
                {"text": "◈ Как пользоваться", "callback_data": "help"},
                {"text": "⌁ Статус системы", "callback_data": "status"}
            ],
            [
                {"text": "▦ Мой календарь", "callback_data": "calendar"},
                {"text": "✦ О JARVIS 360", "callback_data": "about"}
            ]
        ]
    }

def send_text(chat_id, message, with_menu=False):
    # Telegram messages are limited to 4096 characters.
    chunks = [message[i:i + 3900] for i in range(0, len(message), 3900)] or [""]
    for index, chunk in enumerate(chunks):
        data = {"chat_id": chat_id, "text": chunk, "parse_mode": "HTML",
                "disable_web_page_preview": True}
        if with_menu and index == len(chunks) - 1:
            data["reply_markup"] = menu_keyboard()
        telegram("sendMessage", data)

def send_plain_text(chat_id, message):
    chunks = [message[i:i + 3900] for i in range(0, len(message), 3900)] or [""]
    for chunk in chunks:
        telegram("sendMessage", {
            "chat_id": chat_id,
            "text": chunk,
            "disable_web_page_preview": True
        })

def send_document(chat_id, file_url, filename=None, caption=None):
    parsed = urlparse(file_url)
    if parsed.scheme != "https" or parsed.hostname not in {
        "raw.githubusercontent.com", "github.com"
    }:
        raise ValueError("Only HTTPS GitHub file links are allowed")
    data = {"chat_id": chat_id, "document": file_url}
    if caption:
        data["caption"] = caption[:900]
        data["parse_mode"] = "HTML"
    if filename:
        data["disable_content_type_detection"] = False
    telegram("sendDocument", data)

def remember_delivery(delivery_id):
    if not delivery_id or delivery_id in DELIVERED_IDS:
        return False
    if len(DELIVERED_ORDER) == DELIVERED_ORDER.maxlen:
        oldest = DELIVERED_ORDER[0]
        DELIVERED_IDS.discard(oldest)
    DELIVERED_ORDER.append(delivery_id)
    DELIVERED_IDS.add(delivery_id)
    return True

def load_calendar():
    response = requests.get(CALENDAR_RAW_URL, timeout=15)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or not isinstance(data.get('events', []), list):
        raise ValueError('Invalid calendar data')
    return data

def calendar_text(days=7):
    today = datetime.now(ZoneInfo('Asia/Novosibirsk')).date()
    end = today + timedelta(days=days)
    data = load_calendar()
    events = []
    for event in data.get('events', []):
        try:
            event_date = date.fromisoformat(str(event.get('date', '')))
        except ValueError:
            continue
        if today <= event_date < end and event.get('status') != 'cancelled':
            events.append(event)
    events.sort(key=lambda e: (e.get('date', ''), e.get('time', '23:59')))
    if not events:
        return '▦ <b>JARVIS · ПЛАНЫ</b>\n\nНа этот период пока ничего не запланировано.'
    lines = ['▦ <b>JARVIS · ПЛАНЫ</b>', '']
    previous = None
    for event in events:
        if event.get('date') != previous:
            previous = event.get('date')
            try:
                label = date.fromisoformat(previous).strftime('%d.%m.%Y')
            except ValueError:
                label = previous
            lines.append('\n<b>' + label + '</b>')
        item = '• <b>' + str(event.get('time', 'Весь день')) + '</b> — ' + str(event.get('title', 'Без названия'))
        if event.get('place'): item += ' · ' + str(event['place'])
        lines.append(item)
    lines.extend(['', 'Полный календарь: https://jarvis-360-bot.onrender.com/calendar'])
    return '\n'.join(lines)

def status_text():
    return (
        "◈ <b>СОСТОЯНИЕ JARVIS 360</b>\n\n"
        f"Сервер: {'🟢 онлайн' if BASE_URL else '🟡 адрес не определён'}\n"
        f"Telegram API: {'🟢 настроен' if TOKEN else '🔴 нет токена'}\n"
        f"GitHub канал: {'🟢 защищённый webhook настроен' if GITHUB_WEBHOOK_SECRET else '🔴 не настроен'}\n"
        f"Чат доставки: {'🟢 подключён' if LAST_CHAT_ID else '🟡 ожидает /start'}\n\n"
        "Режим: доставка подготовленных ChatGPT материалов."
    )

def setup_webhook():
    if TOKEN and SECRET and BASE_URL:
        try:
            result = telegram("setWebhook", {
                "url": f"{BASE_URL}/webhook",
                "secret_token": SECRET,
                "allowed_updates": ["message", "callback_query"]
            })
            telegram("setMyCommands", {"commands": [
                {"command": "start", "description": "Открыть главное меню"},
                {"command": "menu", "description": "Показать меню JARVIS"},
                {"command": "status", "description": "Проверить состояние системы"},
                {"command": "calendar", "description": "Планы на неделю"},
                {"command": "today", "description": "Планы на сегодня"},
                {"command": "help", "description": "Как пользоваться JARVIS"},
                {"command": "id", "description": "Показать ID этого чата"}
            ]})
            log.info("Telegram webhook and command menu configured: %s", bool(result))
        except Exception:
            log.exception("Telegram webhook setup failed")

@app.route("/")
def home():
    html = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>JARVIS 360</title>
<style>
:root{color-scheme:dark;--bg:#070b14;--panel:#101827;--line:#24344b;--cyan:#65e5ff;--muted:#91a4ba}
*{box-sizing:border-box}body{margin:0;min-height:100vh;background:radial-gradient(ellipse at 50% 0%,#142b43 0,#070b14 55%);font:16px system-ui,-apple-system,Segoe UI,sans-serif;color:#eaf7ff;display:grid;place-items:center;padding:24px}
main{width:min(760px,100%);border:1px solid var(--line);border-radius:26px;background:linear-gradient(145deg,#111d2d,#0b111d);padding:clamp(24px,6vw,54px);box-shadow:0 30px 100px #0009}
.mark{width:76px;height:76px;border:1px solid #65e5ff88;border-radius:22px;display:grid;place-items:center;color:var(--cyan);font-size:36px;box-shadow:0 0 36px #65e5ff22;margin-bottom:26px}
.kicker{color:var(--cyan);letter-spacing:.22em;text-transform:uppercase;font-size:11px;font-weight:700}h1{font-size:clamp(34px,8vw,58px);line-height:1;margin:12px 0}p{color:var(--muted);line-height:1.7}.status{display:inline-flex;align-items:center;gap:9px;border:1px solid #285d55;background:#102b2a;color:#9ff5d8;border-radius:999px;padding:9px 14px;font-size:13px;margin:16px 0 28px}.dot{width:8px;height:8px;border-radius:50%;background:#5af0b5;box-shadow:0 0 12px #5af0b5}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin-top:26px}.tile{border:1px solid var(--line);border-radius:16px;padding:17px;background:#0b1421}.tile b{display:block;margin-bottom:7px;color:#dff8ff}.tile span{font-size:13px;color:var(--muted);line-height:1.5}footer{margin-top:28px;color:#60748b;font-size:12px}
</style></head><body><main><div class="mark">◈</div><div class="kicker">Personal digital headquarters</div><h1>JARVIS 360</h1><p>Персональный цифровой штаб. Канал доставки подготовленных отчётов, планов и файлов из ChatGPT в Telegram.</p><div class="status"><i class="dot"></i> СЕРВЕР В СЕТИ</div><div class="grid"><div class="tile"><b>01 / Информация</b><span>Исследования, подборки и аналитические материалы.</span></div><div class="tile"><b>02 / Планирование</b><span>Планы, задачи, инструкции и рабочие документы.</span></div><div class="tile"><b>03 / Доставка</b><span>Текстовые сообщения и файлы прямо в Telegram.</span></div></div><footer>JARVIS 360 · Secure delivery channel</footer></main></body></html>"""
    return Response(html, mimetype="text/html")

@app.route("/calendar")
def calendar_page():
    return send_file("calendar.html")

@app.route("/api/calendar")
def calendar_api():
    try:
        return jsonify(load_calendar()), 200
    except Exception:
        log.exception("Calendar data unavailable")
        return jsonify({"error": "Calendar data unavailable", "events": []}), 503

@app.route("/internal/notify", methods=["POST"])
def internal_notify():
    if not JOB_SECRET:
        return jsonify({"ok": False, "error": "Scheduler secret is not configured"}), 503
    supplied = request.headers.get("X-Jarvis-Job-Secret", "")
    if not hmac.compare_digest(supplied, JOB_SECRET):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    if not LAST_CHAT_ID:
        return jsonify({"ok": False, "error": "Owner chat is not configured"}), 503
    payload = request.get_json(silent=True) or {}
    message = str(payload.get("text", "")).strip()
    if not message or len(message) > 3900:
        return jsonify({"ok": False, "error": "Message must be 1-3900 characters"}), 400
    try:
        send_plain_text(LAST_CHAT_ID, message)
        return jsonify({"ok": True, "sent": True}), 200
    except Exception:
        log.exception("Scheduled Telegram notification failed")
        return jsonify({"ok": False, "error": "Telegram delivery failed"}), 502

@app.route("/health")
def health():
    return jsonify({
        "status": "ok",
        "service": BRAND,
        "github_webhook_configured": bool(GITHUB_WEBHOOK_SECRET),
        "telegram_configured": bool(TOKEN and SECRET),
        "chat_connected": LAST_CHAT_ID is not None
    }), 200

@app.route("/github-webhook", methods=["POST"])
def github_webhook():
    if not GITHUB_WEBHOOK_SECRET:
        return jsonify({"ok": False, "error": "Webhook secret is not configured"}), 503

    signature = request.headers.get("X-Hub-Signature-256", "")
    expected = "sha256=" + hmac.new(
        GITHUB_WEBHOOK_SECRET.encode("utf-8"),
        request.get_data(),
        hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(signature, expected):
        return jsonify({"ok": False, "error": "Invalid signature"}), 401

    event = request.headers.get("X-GitHub-Event")
    if event == "ping":
        return jsonify({"ok": True, "message": "JARVIS webhook is alive"}), 200
    if event != "push":
        return jsonify({"ok": True, "ignored": "unsupported event"}), 200

    payload = request.get_json(silent=True) or {}
    if payload.get("ref") != "refs/heads/main":
        return jsonify({"ok": True, "ignored": "not main branch"}), 200

    changed = set()
    for commit in payload.get("commits", []):
        changed.update(commit.get("added", []))
        changed.update(commit.get("modified", []))
    relevant = {"telegram_outbox.json", "telegram_outbox.txt"}
    if not changed.intersection(relevant):
        return jsonify({"ok": True, "ignored": "no outbox change"}), 200
    if not LAST_CHAT_ID:
        # A missing Telegram chat is a configuration state, not a failed GitHub delivery.
        # Acknowledge the webhook to prevent GitHub retry storms; configure JARVIS_OWNER_ID
        # in Render after sending /id to the bot, then redeliver any pending outbox commit.
        log.warning("GitHub push received but Telegram chat is not registered; skipping delivery")
        return jsonify({"ok": True, "deferred": True,
                        "reason": "Telegram chat is not registered; send /start and configure JARVIS_OWNER_ID"}), 200

    delivery_id = payload.get("after") or payload.get("head_commit", {}).get("id")
    if delivery_id and delivery_id in DELIVERED_IDS:
        return jsonify({"ok": True, "duplicate": True}), 200

    try:
        if "telegram_outbox.json" in changed:
            raw_url = f"https://raw.githubusercontent.com/andreybin742-cmd/jarvis-360-bot/{delivery_id}/telegram_outbox.json"
            response = requests.get(raw_url, timeout=20)
            response.raise_for_status()
            payload_data = response.json()
            if not payload_data.get("enabled", True):
                return jsonify({"ok": True, "ignored": "outbox disabled"}), 200
            items = payload_data.get("items")
            if items is None:
                items = [payload_data]
            if not isinstance(items, list):
                return jsonify({"ok": False, "error": "items must be an array"}), 400

            sent = []
            skipped = []
            for index, item in enumerate(items):
                if not isinstance(item, dict) or not item.get("enabled", True):
                    continue
                item_id = str(item.get("id") or f"{delivery_id or 'push'}-{index}")
                if item_id in DELIVERED_IDS:
                    skipped.append(item_id)
                    continue
                kind = item.get("type", "text")
                if kind == "file":
                    file_url = item.get("file_url", "")
                    send_document(LAST_CHAT_ID, file_url, item.get("filename"), item.get("caption"))
                else:
                    message = str(item.get("text", "")).strip()
                    if not message:
                        continue
                    send_plain_text(LAST_CHAT_ID, message)
                remember_delivery(item_id)
                sent.append(item_id)

            log.info("Outbox delivery complete: sent=%s skipped=%s", len(sent), len(skipped))
            return jsonify({"ok": True, "sent": sent, "duplicates_skipped": skipped}), 200

        raw_url = "https://raw.githubusercontent.com/andreybin742-cmd/jarvis-360-bot/main/telegram_outbox.txt"
        response = requests.get(raw_url, timeout=20)
        response.raise_for_status()
        message = response.text.strip()
        if not message:
            return jsonify({"ok": True, "ignored": "empty legacy outbox"}), 200
        send_plain_text(LAST_CHAT_ID, message)
        remember_delivery(delivery_id)
        return jsonify({"ok": True, "sent": True, "legacy": True}), 200
    except Exception:
        log.exception("GitHub outbox delivery failed")
        return jsonify({"ok": False, "error": "Delivery failed"}), 502

@app.route("/webhook", methods=["POST"])
def webhook():
    global LAST_CHAT_ID
    if not SECRET or request.headers.get("X-Telegram-Bot-Api-Secret-Token") != SECRET:
        return "Forbidden", 403

    update = request.get_json(silent=True) or {}
    callback = update.get("callback_query")
    if callback:
        chat_id = callback.get("message", {}).get("chat", {}).get("id")
        data = callback.get("data", "")
        if chat_id:
            if LAST_CHAT_ID is None:
                LAST_CHAT_ID = chat_id
            try:
                telegram("answerCallbackQuery", {"callback_query_id": callback["id"]})
                if data == "help":
                    send_text(chat_id, HELP_TEXT, with_menu=True)
                elif data == "status":
                    send_text(chat_id, status_text(), with_menu=True)
                elif data == "calendar":
                    send_text(chat_id, calendar_text(7), with_menu=True)
                elif data == "about":
                    send_text(chat_id,
                        "◈ <b>JARVIS 360</b>\n\n"
                        "Твой цифровой штаб для информации, планирования и готовых материалов.\n"
                        "ChatGPT готовит содержимое, JARVIS доставляет его в Telegram.\n\n"
                        "Следующий этап развития — задачи, проекты, архив доставок и расширенное управление.",
                        with_menu=True)
            except Exception:
                log.exception("Callback handling failed")
        return "OK", 200

    message = update.get("message", {})
    chat_id = message.get("chat", {}).get("id")
    text = (message.get("text") or "").strip()
    if not chat_id:
        return "OK", 200

    # Keep the first registered chat unless an owner ID is explicitly configured.
    if LAST_CHAT_ID is None:
        LAST_CHAT_ID = chat_id
    if OWNER_CHAT_ID and str(chat_id) != OWNER_CHAT_ID:
        send_text(chat_id, "⛔ Этот экземпляр JARVIS настроен для другого владельца.")
        return "OK", 200
    if LAST_CHAT_ID and chat_id != LAST_CHAT_ID:
        send_text(chat_id, "⛔ Чат доставки уже закреплён за владельцем.")
        return "OK", 200

    if text.startswith("/start"):
        answer = WELCOME
        send_text(chat_id, answer, with_menu=True)
    elif text.startswith("/menu"):
        send_text(chat_id, WELCOME, with_menu=True)
    elif text.startswith("/help"):
        send_text(chat_id, HELP_TEXT, with_menu=True)
    elif text.startswith("/status"):
        send_text(chat_id, status_text(), with_menu=True)
    elif text.startswith("/calendar"):
        try:
            send_text(chat_id, calendar_text(7), with_menu=True)
        except Exception:
            log.exception("Calendar command failed")
            send_text(chat_id, "Календарь временно недоступен. Попробуй позже.")
    elif text.startswith("/today"):
        try:
            send_text(chat_id, calendar_text(1), with_menu=True)
        except Exception:
            log.exception("Today command failed")
            send_text(chat_id, "Расписание временно недоступно.")
    elif text.startswith("/id"):
        send_text(chat_id, f"ID этого чата: <code>{chat_id}</code>\nСохрани его в Render как JARVIS_OWNER_ID для закрепления владельца.")
    elif text.startswith("/"):
        send_text(chat_id, "Неизвестная команда. Открой /menu или используй /help.", with_menu=True)
    else:
        send_text(chat_id,
            "Принял сообщение.\n\n"
            "Я пока не выполняю ИИ-задачи самостоятельно. Отправь задачу ChatGPT, попроси подготовить результат и доставить его в JARVIS 360.",
            with_menu=True)

    return "OK", 200

setup_webhook()
