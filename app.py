import os
import logging
import hmac
import hashlib
import requests
from flask import Flask, request, jsonify

app = Flask(__name__)
logging.basicConfig(level=logging.INFO)

TOKEN = os.environ.get("BOT_TOKEN")
SECRET = os.environ.get("WEBHOOK_SECRET")
GITHUB_WEBHOOK_SECRET = os.environ.get("GITHUB_WEBHOOK_SECRET")
BASE_URL = os.environ.get("RENDER_EXTERNAL_URL")
LAST_CHAT_ID = None

STATION_DOSSIER = """🏠 ЯНДЕКС СТАНЦИЯ И АЛИСА — КРАТКИЙ ОБЗОР

Что умеет штатно:
• Отвечает на вопросы, ищет информацию и помогает с повседневными задачами.
• Управляет совместимыми устройствами умного дома голосом.
• Запускает сценарии и устройства по команде или расписанию.
• Управляет музыкой, радио, таймерами, будильниками и напоминаниями.
• На поддерживаемых моделях доступны дополнительные функции экрана, Zigbee и Matter — состав возможностей зависит от модели и региона.

Умный дом:
• Свет, розетки, выключатели, датчики, климат и другие совместимые устройства.
• Сценарии можно запускать голосом, по расписанию и по условиям датчиков — если это поддерживает устройство и экосистема.
• Перед покупкой проверяй совместимость конкретной модели с Алисой, а также поддержку Zigbee/Matter именно этой Станцией.

Важно:
Возможности отличаются у разных поколений Станций и устройств. Это базовая памятка, а не подтверждение совместимости конкретного гаджета.
Напиши /more — пришлю примеры сценариев.
"""

MORE_DOSSIER = """⚙️ ПРИМЕРЫ СЦЕНАРИЕВ ДЛЯ УМНОГО ДОМА

1. Утро
По расписанию Алиса включает свет, сообщает погоду и запускает музыку.

2. Уход из дома
Одна команда выключает выбранный свет и розетки, если устройства добавлены в умный дом.

3. Возвращение
Датчик открытия двери или ручная команда запускает освещение в прихожей.

4. Ночной режим
Голосовая команда выключает свет и активирует подходящие ночные устройства.

5. Контроль протечки
Совместимый датчик может отправить уведомление или запустить сценарий при обнаружении воды.

6. Климат
При наличии совместимого датчика и климатического устройства можно настроить автоматизацию по температуре.

Для каждого сценария нужно проверить совместимость устройств и доступные условия в приложении «Дом с Алисой».
"""

def telegram(method, data):
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN is not configured")
    response = requests.post(
        f"https://api.telegram.org/bot{TOKEN}/{method}",
        json=data,
        timeout=20
    )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram API error: {payload}")
    return payload

def send_text(chat_id, message):
    chunks = [message[i:i + 3900] for i in range(0, len(message), 3900)]
    for chunk in chunks:
        telegram("sendMessage", {"chat_id": chat_id, "text": chunk})

def setup_webhook():
    if TOKEN and SECRET and BASE_URL:
        try:
            response = telegram("setWebhook", {
                "url": f"{BASE_URL}/webhook",
                "secret_token": SECRET
            })
            logging.info("Webhook setup: %s", response)
        except Exception:
            logging.exception("Webhook setup failed")

@app.route("/")
def home():
    return "JARVIS 360 is online!"

@app.route("/health")
def health():
    return jsonify({
        "status": "ok",
        "github_webhook_configured": bool(GITHUB_WEBHOOK_SECRET),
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

    if request.headers.get("X-GitHub-Event") != "push":
        return jsonify({"ok": True, "ignored": "not a push event"}), 200

    payload = request.get_json(silent=True) or {}
    if payload.get("ref") != "refs/heads/main":
        return jsonify({"ok": True, "ignored": "not main branch"}), 200

    changed = set()
    for commit in payload.get("commits", []):
        changed.update(commit.get("added", []))
        changed.update(commit.get("modified", []))

    if "telegram_outbox.txt" not in changed:
        return jsonify({"ok": True, "ignored": "outbox not changed"}), 200

    if not LAST_CHAT_ID:
        return jsonify({"ok": False, "error": "No Telegram chat yet. Send /start to the bot."}), 409

    try:
        raw_url = "https://raw.githubusercontent.com/andreybin742-cmd/jarvis-360-bot/main/telegram_outbox.txt"
        response = requests.get(raw_url, timeout=20)
        response.raise_for_status()
        message = response.text.strip()
        if not message:
            return jsonify({"ok": True, "ignored": "outbox is empty"}), 200

        send_text(LAST_CHAT_ID, message)
        logging.info("Delivered Telegram outbox to chat")
        return jsonify({"ok": True, "sent": True}), 200
    except Exception:
        logging.exception("GitHub outbox delivery failed")
        return jsonify({"ok": False, "error": "Delivery failed"}), 502

@app.route("/webhook", methods=["POST"])
def webhook():
    global LAST_CHAT_ID

    if not SECRET or request.headers.get(
        "X-Telegram-Bot-Api-Secret-Token"
    ) != SECRET:
        return "Forbidden", 403

    update = request.get_json(silent=True) or {}
    message = update.get("message", {})
    chat_id = message.get("chat", {}).get("id")
    text = message.get("text", "").strip()

    if not chat_id or not text:
        return "OK", 200

    LAST_CHAT_ID = chat_id

    if text.startswith("/start"):
        answer = (
            "🤖 JARVIS 360 на связи!\n\n"
            "Команды:\n"
            "/station — возможности Яндекс Станции и Алисы\n"
            "/more — примеры сценариев умного дома\n"
            "/help — список команд"
        )
    elif text.startswith("/station"):
        answer = STATION_DOSSIER
    elif text.startswith("/more"):
        answer = MORE_DOSSIER
    elif text.startswith("/help"):
        answer = (
            "🤖 Команды JARVIS 360:\n"
            "/station — обзор возможностей Станции и Алисы\n"
            "/more — идеи сценариев умного дома\n"
            "/help — помощь"
        )
    else:
        answer = "Принял! 👌\nПока доступны команды /station, /more и /help."

    try:
        send_text(chat_id, answer)
    except Exception:
        logging.exception("Could not send Telegram reply")

    return "OK", 200

setup_webhook()
