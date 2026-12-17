import os
import logging
import requests
from flask import Flask, request, jsonify

app = Flask(__name__)
logging.basicConfig(level=logging.INFO)

TOKEN = os.environ.get("BOT_TOKEN")
SECRET = os.environ.get("WEBHOOK_SECRET")
PUSH_SECRET = os.environ.get("PUSH_SECRET")
BASE_URL = os.environ.get("RENDER_EXTERNAL_URL")

# The latest chat that has started the bot. Re-establishes after each restart
# when the user sends /start.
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
    # Telegram text message limit is 4096 characters; split safely.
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
        "push_configured": bool(PUSH_SECRET),
        "chat_connected": LAST_CHAT_ID is not None
    }), 200

@app.route("/push", methods=["POST"])
def push():
    # This endpoint is for an authenticated external sender.
    if not PUSH_SECRET or request.headers.get("X-Jarvis-Secret") != PUSH_SECRET:
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    if not LAST_CHAT_ID:
        return jsonify({"ok": False, "error": "No Telegram chat yet. Send /start to the bot."}), 409

    body = request.get_json(silent=True) or {}
    message = body.get("text", "")
    if not isinstance(message, str) or not message.strip():
        return jsonify({"ok": False, "error": "Provide non-empty text"}), 400

    try:
        send_text(LAST_CHAT_ID, message.strip())
        return jsonify({"ok": True, "sent": True}), 200
    except Exception as exc:
        logging.exception("Push delivery failed")
        return jsonify({"ok": False, "error": str(exc)}), 502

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
        answer = (
            "Принял! 👌\n"
            "Пока доступны команды /station, /more и /help."
        )

    try:
        send_text(chat_id, answer)
    except Exception:
        logging.exception("Could not send Telegram reply")

    return "OK", 200

setup_webhook()
