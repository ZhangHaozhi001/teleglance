"""
Optional Telethon (MTProto user-account) bridge for TeleGlance.

Enabled only when ALL of these hold:
  - the `telethon` package is installed (pip install telethon),
  - env TG_API_ID and TG_API_HASH are set (from my.telegram.org),
  - env TG_SESSION_STRING holds a logged-in StringSession
    (generate once with tools/make_session.py on a machine where the
    account owner can enter the login code — never commit it).

The session string is a credential: it lives only in the server
environment, never in this repo and never in the glasses app package.

If anything is missing, maybe_create() returns None and the relay stays
in bot/demo mode — by design, so the demo path can never dead-end on the
user-account login.
"""
import asyncio
import os
import threading
import time

_lock = threading.Lock()
_loop = None
_client = None


def _run(coro):
    with _lock:
        return _loop.run_until_complete(coro)


def maybe_create():
    global _loop, _client
    api_id = os.environ.get("TG_API_ID")
    api_hash = os.environ.get("TG_API_HASH")
    session = os.environ.get("TG_SESSION_STRING")
    if not (api_id and api_hash and session):
        return None
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    _loop = asyncio.new_event_loop()
    _client = TelegramClient(StringSession(session), int(api_id), api_hash, loop=_loop)
    _run(_client.connect())
    if not _run(_client.is_user_authorized()):
        raise RuntimeError("TG_SESSION_STRING not authorized")
    return Bridge()


class Bridge:
    """Minimal read/reply surface the relay needs."""

    def queue(self, state):
        from telethon.utils import get_display_name

        async def fetch():
            cards = []
            settings = state["settings"]
            async for dialog in _client.iter_dialogs(limit=30):
                if dialog.unread_count <= 0:
                    continue
                msg = dialog.message
                if msg is None:
                    continue
                text = msg.message or ""
                sender = get_display_name(msg.sender) if msg.sender else dialog.name
                mid = f"tg{dialog.id}:{msg.id}"
                kw = None
                low = text.lower()
                for k in settings["keywords"]:
                    if k and k.lower() in low:
                        kw = k
                        break
                vip = sender in settings["vip"]
                prio = 0 if kw else (1 if vip else 2)
                cards.append({
                    "id": mid, "chatId": str(dialog.id), "chatTitle": dialog.name,
                    "sender": sender, "text": text, "ts": msg.date.timestamp(),
                    "alert": bool(kw), "keyword": kw, "vip": vip,
                    "read": False, "starred": bool(state["starred"].get(mid)),
                    "priority": prio,
                })
            return cards

        cards = _run(fetch())
        now = time.time()
        for c in cards:
            mins = max(0, int((now - c["ts"]) // 60))
            c["relTime"] = "now" if mins < 1 else (f"{mins}m ago" if mins < 60 else f"{mins // 60}h ago")
            c["excerpt"] = c["text"][:110]
        cards.sort(key=lambda c: (c["priority"], -c["ts"]))
        return {"mode": "user", "unread": len(cards),
                "alerts": sum(1 for c in cards if c["alert"]),
                "cards": cards, "readLastHour": 0}

    def reply(self, chat_id, text):
        async def send():
            await _client.send_message(int(chat_id), text)
        _run(send())

    def mark_read(self, chat_id):
        async def mark():
            await _client.send_read_acknowledge(int(chat_id))
        _run(mark())
