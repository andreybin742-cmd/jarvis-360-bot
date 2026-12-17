import os
import logging
import requests
from flask import Flask, request

app = Flask(__name__)
logging.basicConfig(level=logging.INFO)

TOKEN = os.environ.get("BOT_TOKEN")
SECRET = os.environ.get("WEBHOOK_SECRET")
BASE_URL = os.environ.get("RENDER_EXTERNAL_URL")

def telegram(method, data):
    return requests.post(
        f"https://api.telegram.org/bot{TOKEN}/{method}",
        json=data,
        timeout=15
    )

def setup_webhook():
    if TOKEN and SECRET and BASE_URL:
        response = telegram("setWebhook", {
            "url": f"{BASE_URL}/webhook",
            "secret_token": SECRET
        })
        logging.info("Webhook setup: %s", response.text)

@app.route("/")
def home():
    return "JARVIS 360 is online!"

@app.route("/health")
def health():
    return "OK", 200

@app.route("/webhook", methods=["POST"])
def webhook():
    if not SECRET or request.headers.get(
        "X-Telegram-Bot-Api-Secret-Token"
    ) != SECRET:
        return "Forbidden", 403

    update = request.get_json(silent=True) or {}
    message = update.get("message", {})
    chat_id = message.get("chat", {}).get("id")
    text = message.get("text", "")

    if not chat_id or not text:
        return "OK", 200

    if text.startswith("/start"):
        answer = (
            "🤖 JARVIS 360 на связи!\n\n"
            "Я твой цифровой помощник.\n"
            "Напиши, что хочешь узнать об Алисе."
        )
    else:
        answer = (
            "Принял! 👌\n\n"
            "Пока я осваиваю базовые функции. "
            "Скоро расширим мои возможности."
        )

    telegram("sendMessage", {
        "chat_id": chat_id,
        "text": answer
    })

    return "OK", 200

setup_webhook()
