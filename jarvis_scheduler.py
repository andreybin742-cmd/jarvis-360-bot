import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parent
CALENDAR_PATH = ROOT / "calendar.json"
OUTBOX_PATH = ROOT / "telegram_outbox.json"
LEGACY_PATH = ROOT / "telegram_outbox.txt"
STATE_PATH = ROOT / "jarvis_state.json"
BOT_TOKEN = os.environ.get("JARVIS_BOT_TOKEN", "").strip()
OWNER_ID = os.environ.get("JARVIS_OWNER_ID", "").strip()
API = f"https://api.telegram.org/bot{BOT_TOKEN}"

def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default

def save_state(state):
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

def telegram(method, data):
    if not BOT_TOKEN or not OWNER_ID:
        raise RuntimeError("JARVIS_BOT_TOKEN and JARVIS_OWNER_ID must be configured as GitHub Actions secrets")
    response = requests.post(f"{API}/{method}", json=data, timeout=30)
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram API rejected {method}: {payload}")
    return payload.get("result")

def send_text(text):
    text = str(text).strip()
    if not text:
        return
    for offset in range(0, len(text), 3900):
        telegram("sendMessage", {
            "chat_id": OWNER_ID,
            "text": text[offset:offset + 3900],
            "disable_web_page_preview": True
        })

def send_file(item):
    url = str(item.get("file_url", "")).strip()
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in {"raw.githubusercontent.com", "github.com"}:
        raise ValueError("Only HTTPS GitHub file links are allowed")
    data = {"chat_id": OWNER_ID, "document": url}
    if item.get("caption"):
        data["caption"] = str(item["caption"])[:900]
    telegram("sendDocument", data)

def main():
    if not BOT_TOKEN or not OWNER_ID:
        raise RuntimeError("Missing GitHub Actions secrets: JARVIS_BOT_TOKEN / JARVIS_OWNER_ID")

    state = load_json(STATE_PATH, {"outbox_sent": [], "reminders_sent": [], "morning_sent": []})
    state.setdefault("outbox_sent", [])
    state.setdefault("reminders_sent", [])
    state.setdefault("morning_sent", [])
    outbox_sent = set(state["outbox_sent"])
    reminders_sent = set(state["reminders_sent"])
    morning_sent = set(state["morning_sent"])
    errors = []

    # Process the current outbox idempotently. The state file is committed by
    # the workflow after this process exits successfully.
    if OUTBOX_PATH.exists():
        outbox = load_json(OUTBOX_PATH, {})
        if outbox.get("enabled", True):
            items = outbox.get("items")
            if items is None:
                items = [outbox]
            if isinstance(items, list):
                for index, item in enumerate(items):
                    if not isinstance(item, dict) or not item.get("enabled", True):
                        continue
                    item_id = str(item.get("id") or f"legacy-{index}")
                    if item_id in outbox_sent:
                        continue
                    try:
                        if item.get("type", "text") == "file":
                            send_file(item)
                        else:
                            message = str(item.get("text", "")).strip()
                            if not message:
                                continue
                            send_text(message)
                        outbox_sent.add(item_id)
                        state["outbox_sent"] = sorted(outbox_sent)
                        save_state(state)
                        print(f"Delivered outbox item: {item_id}")
                    except Exception as exc:
                        errors.append(f"outbox {item_id}: {exc}")
                        print(f"ERROR outbox {item_id}: {exc}")
            else:
                errors.append("telegram_outbox.json: items must be an array")
    elif LEGACY_PATH.exists():
        legacy_text = LEGACY_PATH.read_text(encoding="utf-8").strip()
        if legacy_text and "legacy-file" not in outbox_sent:
            try:
                send_text(legacy_text)
                outbox_sent.add("legacy-file")
                state["outbox_sent"] = sorted(outbox_sent)
                save_state(state)
            except Exception as exc:
                errors.append(f"legacy outbox: {exc}")

    calendar = load_json(CALENDAR_PATH, {"timezone": "Asia/Novosibirsk", "events": []})
    timezone = ZoneInfo(calendar.get("timezone", "Asia/Novosibirsk"))
    now = datetime.now(timezone)
    offsets = calendar.get("reminder_offsets_minutes", [1440, 60])
    events = calendar.get("events", [])

    for event in events:
        if not isinstance(event, dict) or event.get("status") == "cancelled" or not event.get("reminders", True):
            continue
        try:
            event_dt = datetime.fromisoformat(f'{event["date"]}T{event.get("time", "09:00")}').replace(tzinfo=timezone)
        except (KeyError, ValueError):
            continue
        if event_dt <= now:
            continue
        for offset in offsets:
            target = event_dt - timedelta(minutes=int(offset))
            age = (now - target).total_seconds()
            # Runs every five minutes; the wider window tolerates GitHub queue delays.
            if 0 <= age <= 20 * 60:
                key = f'{event.get("id", event["date"] + event.get("time", ""))}:{offset}'
                if key in reminders_sent:
                    continue
                label = "за сутки" if int(offset) == 1440 else ("за час" if int(offset) == 60 else f'за {offset} мин.')
                message = (
                    f'⏰ JARVIS 360 · Напоминание {label}\n\n'
                    f'{event.get("title", "Событие")}\n'
                    f'{event.get("date")} · {event.get("time", "Весь день")}'
                )
                if event.get("place"):
                    message += f'\nМесто: {event["place"]}'
                try:
                    send_text(message)
                    reminders_sent.add(key)
                    state["reminders_sent"] = sorted(reminders_sent)
                    save_state(state)
                    print(f"Sent reminder: {key}")
                except Exception as exc:
                    errors.append(f"reminder {key}: {exc}")
                    print(f"ERROR reminder {key}: {exc}")

    # Daily digest: sent once after 07:00 Novosibirsk time, on the first
    # scheduled run that reaches the morning window.
    today_key = now.date().isoformat()
    if now.strftime("%H:%M") >= calendar.get("morning_summary_time", "07:00") and today_key not in morning_sent:
        upcoming = []
        for event in events:
            if not isinstance(event, dict) or event.get("status") == "cancelled":
                continue
            try:
                event_date = datetime.fromisoformat(f'{event["date"]}T{event.get("time", "09:00")}').replace(tzinfo=timezone)
            except (KeyError, ValueError):
                continue
            if now.date() <= event_date.date() <= (now + timedelta(days=7)).date() and event_date >= now:
                upcoming.append(event)
        upcoming.sort(key=lambda e: (e.get("date", ""), e.get("time", "23:59")))
        lines = ["☀️ JARVIS 360 · Доброе утро", "", "Планы на ближайшие 7 дней:"]
        if upcoming:
            for event in upcoming:
                lines.append(f'• {event.get("date")} {event.get("time", "")} — {event.get("title", "Событие")}')
        else:
            lines.append("Пока нет запланированных событий.")
        lines.extend(["", "Календарь: https://jarvis-360-bot.onrender.com/calendar"])
        try:
            send_text("\n".join(lines))
            morning_sent.add(today_key)
            state["morning_sent"] = sorted(morning_sent)
            save_state(state)
            print(f"Sent morning digest: {today_key}")
        except Exception as exc:
            errors.append(f"morning digest {today_key}: {exc}")
            print(f"ERROR morning digest {today_key}: {exc}")

    save_state(state)
    if errors:
        print("Completed with delivery errors:")
        for error in errors:
            print(error)
        # Exit nonzero so the Actions run visibly reports partial failure.
        sys.exit(1)
    print("JARVIS scheduler completed successfully")

if __name__ == "__main__":
    main()
