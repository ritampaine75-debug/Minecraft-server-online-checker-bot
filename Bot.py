import os
import time
import threading
import requests
from flask import Flask

BOT_TOKEN = os.environ.get("BOT_TOKEN", "9214643696:AAFInK0PvNHvgdKCxubKl0XmNGR_thaYoFg")
DEFAULT_IP = "OsxGang.aternos.me"
DEFAULT_PORT = "19132"
CHECK_INTERVAL = 45  # Seconds between automatic online checks

TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"
STATUS_API = "https://api.mcsrvstat.us/bedrock/3"
HEADERS = {"User-Agent": "OsxGangBedrockBot/3.0"}

# Temporary RAM-only session state
users = {}          # chat_id -> {"ip": str, "port": str, "alert": bool}
last_online = {}    # "ip:port" -> bool
online_since = {}   # "ip:port" -> float
last_checked = {}   # "ip:port" -> str
user_states = {}    # chat_id -> "WAIT_IP" | "WAIT_PORT"
temp_ip = {}        # chat_id -> str

app = Flask(__name__)


@app.route("/")
def home():
    return "Minecraft Bedrock Telegram Bot is running 24/7!"


def get_user_config(chat_id):
    if chat_id not in users:
        users[chat_id] = {
            "ip": DEFAULT_IP,
            "port": DEFAULT_PORT,
            "alert": True,
        }
    return users[chat_id]


def format_uptime(seconds):
    total_seconds = max(0, int(seconds))
    days, rem = divmod(total_seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)

    if days > 0:
        return f"{days}d {hours}h {minutes}m"
    if hours > 0:
        return f"{hours}h {minutes}m"
    if minutes > 0:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def send_telegram(chat_id, text, reply_markup=None):
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        requests.post(f"{TELEGRAM_API}/sendMessage", json=payload, timeout=10)
    except Exception as e:
        print("Send error:", e)


def edit_telegram(chat_id, message_id, text, reply_markup=None):
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        requests.post(f"{TELEGRAM_API}/editMessageText", json=payload, timeout=10)
    except Exception as e:
        print("Edit error:", e)


def answer_callback(callback_id, text=""):
    try:
        requests.post(
            f"{TELEGRAM_API}/answerCallbackQuery",
            json={"callback_query_id": callback_id, "text": text},
            timeout=5,
        )
    except Exception:
        pass


def main_keyboard(alert_enabled):
    alert_label = "🔔 Auto-Alert: ON" if alert_enabled else "🔕 Auto-Alert: OFF"
    return {
        "inline_keyboard": [
            [
                {"text": "🔄 Refresh Status", "callback_data": "refresh"},
                {"text": "🌐 Change Server (IP/Port)", "callback_data": "change_server"},
            ],
            [
                {"text": f"🏠 Default ({DEFAULT_IP})", "callback_data": "use_default"},
                {"text": alert_label, "callback_data": "toggle_alert"},
            ],
            [
                {"text": "🧪 Test Bot", "callback_data": "test_bot"},
            ],
        ]
    }


def port_keyboard():
    return {
        "inline_keyboard": [
            [{"text": f"✅ Use Default Port ({DEFAULT_PORT})", "callback_data": "default_port"}],
            [{"text": "❌ Cancel", "callback_data": "cancel"}],
        ]
    }


def fetch_bedrock_status(ip, port):
    address = f"{ip}:{port}"
    try:
        start_time = time.perf_counter()
        response = requests.get(f"{STATUS_API}/{address}", headers=HEADERS, timeout=10)
        ping_ms = max(1, round((time.perf_counter() - start_time) * 1000))
        res = response.json()

        now_ts = time.time()
        checked_str = time.strftime("%I:%M %p", time.localtime(now_ts))
        last_checked[address] = checked_str

        motd_lines = res.get("motd", {}).get("clean", [])
        motd_text = " | ".join([line.strip() for line in motd_lines if line.strip()])
        motd_lower = motd_text.lower()

        is_offline = (
            not res.get("online")
            or "offline" in motd_lower
            or ("aternos" in motd_lower and "preparing" in motd_lower)
        )

        if is_offline:
            online_since.pop(address, None)
            return {
                "online": False,
                "ip": ip,
                "port": port,
                "ping_ms": ping_ms,
                "uptime_str": "0s",
                "last_checked": checked_str,
                "players_online": 0,
                "players_max": 0,
                "player_names": [],
                "version": "N/A",
                "gamemode": "N/A",
                "motd": motd_text or "Server is currently offline",
            }

        if address not in online_since or last_online.get(address) is False:
            online_since[address] = now_ts

        uptime_str = format_uptime(now_ts - online_since[address])
        players = res.get("players", {})
        names = [p.get("name", "") for p in players.get("list", []) if p.get("name")]

        return {
            "online": True,
            "ip": ip,
            "port": port,
            "ping_ms": ping_ms,
            "uptime_str": uptime_str,
            "last_checked": checked_str,
            "players_online": players.get("online", 0),
            "players_max": players.get("max", "?"),
            "player_names": names,
            "version": res.get("version", "Unknown"),
            "gamemode": res.get("gamemode", "Survival"),
            "motd": motd_text or "Minecraft Bedrock Server",
        }
    except Exception as e:
        print(f"API error for {address}:", e)
        return None


def build_ui_card(info, alert_enabled, title="🎮 <b>MINECRAFT BEDROCK MONITOR</b>"):
    if not info:
        return (
            f"{title}\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"⚠️ <b>Connection Error</b>\n"
            f"Could not reach status API. Tap <b>Refresh Status</b> to retry."
        )

    alert_status = "Active (Notifies when online)" if alert_enabled else "Paused"

    if not info["online"]:
        return (
            f"{title}\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"🔴 <b>STATUS:</b> <code>OFFLINE</code>\n\n"
            f"🌐 <b>Server IP:</b> <code>{info['ip']}</code>\n"
            f"🔌 <b>Port:</b> <code>{info['port']}</code>\n"
            f"🕒 <b>Last Checked:</b> {info['last_checked']}\n"
            f"🔔 <b>Auto-Alert:</b> {alert_status}\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"💡 <i>Tap <b>Change Server</b> to test any Bedrock IP & Port.</i>"
        )

    online_count = info["players_online"]
    max_count = info["players_max"]
    names_str = (
        ", ".join(info["player_names"])
        if info["player_names"]
        else ("No players online" if online_count == 0 else "Hidden by Bedrock server")
    )

    return (
        f"{title}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🟢 <b>STATUS:</b> <code>ONLINE</code>\n\n"
        f"🌐 <b>Server IP:</b> <code>{info['ip']}</code>\n"
        f"🔌 <b>Port:</b> <code>{info['port']}</code>\n"
        f"📡 <b>Ping:</b> {info['ping_ms']} ms\n"
        f"⏱️ <b>Uptime:</b> {info['uptime_str']}\n"
        f"👥 <b>Players:</b> <b>{online_count}</b> / {max_count}\n"
        f"🧾 <b>Player List:</b> {names_str}\n"
        f"🕹️ <b>Version:</b> {info['version']}\n"
        f"⚔️ <b>Gamemode:</b> {info['gamemode']}\n"
        f"📝 <b>MOTD:</b> <i>{info['motd']}</i>\n"
        f"🕒 <b>Last Checked:</b> {info['last_checked']}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🔔 <b>Auto-Alert:</b> {alert_status}"
    )


def send_server_card(chat_id, message_id=None, title="🎮 <b>MINECRAFT BEDROCK MONITOR</b>"):
    cfg = get_user_config(chat_id)
    addr = f"{cfg['ip']}:{cfg['port']}"
    info = fetch_bedrock_status(cfg["ip"], cfg["port"])
    if info is not None:
        last_online[addr] = info["online"]
    text = build_ui_card(info, cfg["alert"], title=title)
    kb = main_keyboard(cfg["alert"])
    if message_id:
        edit_telegram(chat_id, message_id, text, reply_markup=kb)
    else:
        send_telegram(chat_id, text, reply_markup=kb)


def run_bot_test(chat_id):
    try:
        res = requests.get(f"{TELEGRAM_API}/getMe", timeout=5).json()
        current_time = time.strftime("%I:%M:%S %p", time.localtime())
        if res.get("ok"):
            bot_user = res.get("result", {}).get("username", "Bot")
            msg = (
                f"🟢 <b>BOT IS ONLINE</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"Your Telegram bot is running perfectly!\n\n"
                f"🤖 <b>Bot:</b> @{bot_user}\n"
                f"🕒 <b>Server Time:</b> <code>{current_time}</code>\n"
                f"👥 <b>Active Watchers:</b> {len(users)}"
            )
            send_telegram(chat_id, msg)
        else:
            send_telegram(
                chat_id,
                "⚠️ <b>Bot Health Check Warning</b>\n"
                "Telegram API returned an unexpected response. Please try again.",
            )
    except Exception as e:
        print("Test bot error:", e)
        send_telegram(
            chat_id,
            "❌ <b>Bot Health Check Failed</b>\n"
            "Could not reach Telegram API right now. Check your internet connection and retry.",
        )


def bot_polling_loop():
    print("Bedrock UI Bot background worker started...")
    last_update_id = None
    last_check_time = 0

    while True:
        try:
            params = {"timeout": 5}
            if last_update_id is not None:
                params["offset"] = last_update_id + 1

            updates = requests.get(f"{TELEGRAM_API}/getUpdates", params=params, timeout=10).json()
            for item in updates.get("result", []):
                last_update_id = item["update_id"]

                if "callback_query" in item:
                    cb = item["callback_query"]
                    cb_id = cb["id"]
                    chat_id = cb["message"]["chat"]["id"]
                    msg_id = cb["message"]["message_id"]
                    action = cb.get("data", "")
                    cfg = get_user_config(chat_id)

                    if action == "refresh":
                        answer_callback(cb_id, "Checking live server status...")
                        send_server_card(chat_id, message_id=msg_id)

                    elif action == "change_server":
                        answer_callback(cb_id)
                        user_states[chat_id] = "WAIT_IP"
                        send_telegram(
                            chat_id,
                            "🌐 <b>Step 1 of 2 — Enter Server IP / Domain</b>\n\n"
                            "Paste any Bedrock server IP below:\n"
                            "<i>Example: <code>play.lbsg.net</code> or <code>OsxGang.aternos.me</code></i>",
                        )

                    elif action == "default_port":
                        answer_callback(cb_id, f"Port set to {DEFAULT_PORT}")
                        ip = temp_ip.pop(chat_id, DEFAULT_IP)
                        user_states.pop(chat_id, None)
                        cfg["ip"] = ip
                        cfg["port"] = DEFAULT_PORT
                        send_server_card(chat_id)

                    elif action == "use_default":
                        answer_callback(cb_id, "Switched to default server!")
                        user_states.pop(chat_id, None)
                        cfg["ip"] = DEFAULT_IP
                        cfg["port"] = DEFAULT_PORT
                        send_server_card(chat_id, message_id=msg_id)

                    elif action == "toggle_alert":
                        cfg["alert"] = not cfg["alert"]
                        state_msg = "Auto-alerts ON" if cfg["alert"] else "Auto-alerts OFF"
                        answer_callback(cb_id, state_msg)
                        send_server_card(chat_id, message_id=msg_id)

                    elif action == "test_bot":
                        answer_callback(cb_id, "Running bot check...")
                        run_bot_test(chat_id)

                    elif action == "cancel":
                        answer_callback(cb_id, "Cancelled")
                        user_states.pop(chat_id, None)
                        temp_ip.pop(chat_id, None)
                        send_server_card(chat_id, message_id=msg_id)

                    continue

                msg = item.get("message")
                if not msg or "chat" not in msg:
                    continue

                chat_id = msg["chat"]["id"]
                text = msg.get("text", "").strip()
                cfg = get_user_config(chat_id)
                state = user_states.get(chat_id)

                if text.lower().startswith("/start"):
                    user_states.pop(chat_id, None)
                    temp_ip.pop(chat_id, None)
                    send_telegram(
                        chat_id,
                        "👋 <b>Welcome to Minecraft Bedrock Monitor!</b>\n\n"
                        "Track live server status, player count, ping, uptime, and receive instant alerts when your server comes online.",
                    )
                    send_server_card(chat_id)

                elif text.lower().startswith("/status"):
                    user_states.pop(chat_id, None)
                    send_server_card(chat_id)

                elif state == "WAIT_IP":
                    if ":" in text:
                        parts = text.split(":", 1)
                        ip_val, port_val = parts[0].strip(), parts[1].strip()
                        if ip_val and port_val.isdigit():
                            user_states.pop(chat_id, None)
                            cfg["ip"] = ip_val
                            cfg["port"] = port_val
                            send_server_card(chat_id)
                            continue

                    temp_ip[chat_id] = text
                    user_states[chat_id] = "WAIT_PORT"
                    send_telegram(
                        chat_id,
                        f"🔌 <b>Step 2 of 2 — Enter Port Number</b>\n\n"
                        f"Server IP: <code>{text}</code>\n"
                        f"Type a custom port number or tap the button below for default port <code>{DEFAULT_PORT}</code>:",
                        reply_markup=port_keyboard(),
                    )

                elif state == "WAIT_PORT":
                    if not text.isdigit() or not (1 <= int(text) <= 65535):
                        send_telegram(
                            chat_id,
                            "⚠️ Please enter a valid port number (1–65535) or tap <b>Use Default Port</b>:",
                            reply_markup=port_keyboard(),
                        )
                    else:
                        ip = temp_ip.pop(chat_id, DEFAULT_IP)
                        user_states.pop(chat_id, None)
                        cfg["ip"] = ip
                        cfg["port"] = text
                        send_server_card(chat_id)

                else:
                    send_server_card(chat_id)

        except Exception as e:
            print("Polling error:", e)
            time.sleep(3)

        now = time.time()
        if now - last_check_time >= CHECK_INTERVAL:
            last_check_time = now
            servers_to_check = {}
            for cid, cfg in users.items():
                if cfg.get("alert", True):
                    addr = f"{cfg['ip']}:{cfg['port']}"
                    servers_to_check.setdefault(addr, []).append(cid)

            for addr, chat_ids in servers_to_check.items():
                ip, port = addr.split(":", 1)
                prev = last_online.get(addr)
                info = fetch_bedrock_status(ip, port)
                if info is None:
                    continue

                online = info["online"]
                if online and prev is False:
                    alert_text = build_ui_card(info, True, title="🚨 <b>SERVER IS NOW ONLINE!</b>")
                    for cid in chat_ids:
                        send_telegram(cid, alert_text, reply_markup=main_keyboard(True))

                last_online[addr] = online


if __name__ == "__main__":
    threading.Thread(target=bot_polling_loop, daemon=True).start()
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
