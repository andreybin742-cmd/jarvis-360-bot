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
JOB_SECRET = os.environ.get("JARVIS_JOB_SECRET", "").strip()
NOTIFY_URL = "https://jarvis-360-bot.onrender.com/internal/notify"

def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default

def save_state(state):
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

def notify(payload):
    if not JOB_SECRET:
        raise RuntimeError("JARVIS_JOB_SECRET must be configured as a GitHub Actions secret")

    # Retry temporary Render gateway/server failures. Do not retry network timeouts:
    # in that case Telegram may already have accepted the message and a retry could duplicate it.
    delays = (0, 10, 25, 45)
    last_error = None
    for attempt, delay in enumerate(delays, start=1):
        if delay:
            import time
            time.sleep(delay)
        try:
            response = requests.post(
                NOTIFY_URL,
                json=payload,
                headers={"X-Jarvis-Job-Secret": JOB_SECRET},
                timeout=(8, 35)
            )
            if response.status_code in (502, 503, 504) and attempt < len(delays):
                last_error = RuntimeError(
                    f"Temporary JARVIS gateway error {response.status_code}; retry {attempt}/{len(delays)-1}"
                )
                print(str(last_error), flush=True)
                continue
            response.raise_for_status()
            result = response.json()
            if not result.get("ok"):
                raise RuntimeError(f"JARVIS notification endpoint rejected delivery: {result}")
            return result
        except requests.HTTPError as exc:
            last_error = exc
            if exc.response is None or exc.response.status_code not in (502, 503, 504) or attempt == len(delays):
                raise
            print(f"Temporary JARVIS HTTP error: {exc}; retry {attempt}/{len(delays)-1}", flush=True)
    raise RuntimeError(f"JARVIS notification failed after retries: {last_error}")

def send_text(text):
    text = str(text).strip()
    if not text:
        return
    for offset in range(0, len(text), 3900):
        notify({"text": text[offset:offset + 3900]})

def send_file(item):
    url = str(item.get("file_url", "")).strip()
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("File links must use a public HTTPS address")
    notify({
        "type": "file",
        "file_url": url,
        "filename": item.get("filename"),
        "caption": item.get("caption")
    })

def weather_report(city):
    response = None
    last_error = None
    for attempt, delay in enumerate((0, 5, 15), start=1):
        if delay:
            import time
            time.sleep(delay)
        try:
            response = requests.get(
                f'https://wttr.in/{city}?format=j1',
                headers={'User-Agent': 'JARVIS360/1.0'},
                timeout=(8, 25)
            )
            response.raise_for_status()
            break
        except requests.RequestException as exc:
            last_error = exc
            if attempt == 3:
                raise
            print(f"Weather provider temporary error; retry {attempt}/2: {exc}", flush=True)
    if response is None:
        raise RuntimeError(f"Weather provider unavailable: {last_error}")
    payload = response.json()
    current = payload['current_condition'][0]
    today = payload['weather'][0]
    description = current.get('weatherDesc', [{}])[0].get('value', 'Погодные условия')
    low, high = today.get('mintempC', '—'), today.get('maxtempC', '—')
    temp, feels = current.get('temp_C', '—'), current.get('FeelsLikeC', '—')
    wind, humidity = current.get('windspeedKmph', '—'), current.get('humidity', '—')
    rain = max([int(x.get('chanceofrain', 0) or 0) for x in today.get('hourly', [])] or [0])
    desc = description.lower()
    icon = '🌧️' if any(w in desc for w in ('rain', 'drizzle', 'shower')) else ('❄️' if any(w in desc for w in ('snow', 'sleet', 'blizzard')) else ('⛈️' if 'thunder' in desc else ('☀️' if 'sun' in desc or 'clear' in desc else ('☁️' if 'cloud' in desc or 'overcast' in desc else '🌤️'))))
    return (f'☀️ JARVIS 360 · ПОГОДА\n📍 Новосибирск · {datetime.now(ZoneInfo("Asia/Novosibirsk")).strftime("%d.%m.%Y")}\n\n{icon} {description}\n🌡 Сейчас: {temp}°C · ощущается как {feels}°C\n↕️ За день: {low}…{high}°C\n💨 Ветер: {wind} км/ч · влажность: {humidity}%\n🌧 Вероятность дождя сегодня: {rain}%')


def main():
    if not JOB_SECRET:
        raise RuntimeError("Missing GitHub Actions secret: JARVIS_JOB_SECRET")

    state = load_json(STATE_PATH, {"outbox_sent": [], "reminders_sent": [], "morning_sent": []})
    state.setdefault("outbox_sent", [])
    state.setdefault("reminders_sent", [])
    state.setdefault("morning_sent", [])
    state.setdefault("weather_sent", [])
    outbox_sent = set(state["outbox_sent"])
    reminders_sent = set(state["reminders_sent"])
    weather_sent = set(state["weather_sent"])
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
            # GitHub scheduled workflows can be delayed or skipped. Catch up while
            # the event is still in the future instead of silently losing reminders.
            grace_seconds = 3 * 60 * 60 if int(offset) >= 1440 else 6 * 60 * 60
            if 0 <= age <= grace_seconds:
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

    # Send actual weather once per day, not a generic morning agenda.
    today_key = now.date().isoformat()
    weather_time = calendar.get('weather_delivery_time', '07:00')
    if now.strftime('%H:%M') >= weather_time and today_key not in weather_sent:
        try:
            send_text(weather_report(calendar.get('weather_city', 'Novosibirsk')))
            weather_sent.add(today_key)
            state['weather_sent'] = sorted(weather_sent)
            save_state(state)
            print(f'Sent morning weather: {today_key}')
        except Exception as exc:
            errors.append(f'morning weather {today_key}: {exc}')
            print(f'ERROR morning weather {today_key}: {exc}')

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
