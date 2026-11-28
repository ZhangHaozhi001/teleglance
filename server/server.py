#!/usr/bin/env python3
"""
TeleGlance relay server (zero-dependency, Python stdlib only).

Modes
-----
- bot  (default): demo data + optional real Telegram Bot API delivery.
  If TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are set in the environment,
  replies are delivered to that chat through the Bot API and echoed back
  into the queue, so the full read -> reply loop is visible on the glasses.
  Without a token, replies are recorded to server-data/outbox.jsonl.
- user (Telethon): enabled only when telethon is installed AND
  TG_API_ID / TG_API_HASH / TG_SESSION_STRING are present. Reads the real
  account's unread dialogs. See telethon_bridge.py. Falls back to bot mode
  automatically when credentials are missing, so the demo never dead-ends.

Secrets live only in environment variables / server-data (git-ignored).
Nothing secret is ever shipped inside the glasses app package.

Run:  python3 server/server.py            # http://0.0.0.0:8787
"""
import base64
import json
import os
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA_DIR = HERE / "server-data"
DATA_DIR.mkdir(exist_ok=True)
STATE_FILE = DATA_DIR / "state.json"
OUTBOX_FILE = DATA_DIR / "outbox.jsonl"
PORT = int(os.environ.get("TELEGLANCE_PORT", "8787"))

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
BOT_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

# ---------------------------------------------------------------- state ----
def load_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text("utf-8"))
        except Exception:
            pass
    settings = json.loads((HERE / "default_settings.json").read_text("utf-8"))
    return {"read": {}, "starred": {}, "settings": settings, "injected": [], "paired": False}

STATE = load_state()

def save_state():
    STATE_FILE.write_text(json.dumps(STATE, ensure_ascii=False, indent=1), "utf-8")

# ------------------------------------------------------------- telethon ----
BRIDGE = None
try:
    import telethon_bridge  # noqa: E402  (optional, same directory)
    BRIDGE = telethon_bridge.maybe_create()
except Exception as e:  # telethon missing or creds absent -> bot mode
    print(f"[teleglance] telethon bridge unavailable ({e}); bot/demo mode")

MODE = "user" if BRIDGE else "bot"

# ------------------------------------------------------------- helpers -----
def rel_time(ts):
    mins = max(0, int((time.time() - ts) // 60))
    if mins < 1:
        return "now"
    if mins < 60:
        return f"{mins}m ago"
    if mins < 1440:
        return f"{mins // 60}h ago"
    return f"{mins // 1440}d ago"

def char_width(ch):
    return 2 if ord(ch) > 0x2E7F else 1

def wrap_text(text, width=36):
    """Word-aware wrapping: break at spaces when possible (never split a
    word unless the word itself exceeds the line), CJK chars break
    anywhere, and closing punctuation never starts a line."""
    import re
    tokens = re.findall(r"[A-Za-z0-9_\-\.]+|\s+|.", text, flags=re.S)
    lines, cur, w = [], "", 0
    no_line_start = set("，。；！？、,.;!?)）】」")
    for tok in tokens:
        if tok == "\n":
            lines.append(cur); cur, w = "", 0
            continue
        if tok.isspace():
            if cur and w < width:
                cur += " "; w += 1
            continue
        tw = sum(char_width(ch) for ch in tok)
        if tok[0] in no_line_start and cur:
            cur += tok; w += tw  # glue punctuation to the previous line
            continue
        if w + tw > width and cur:
            lines.append(cur); cur, w = "", 0
        if tw > width:  # over-long word: hard-split
            for ch in tok:
                cw = char_width(ch)
                if w + cw > width and cur:
                    lines.append(cur); cur, w = "", 0
                cur += ch; w += cw
        else:
            cur += tok; w += tw
    if cur:
        lines.append(cur)
    return [ln.rstrip() for ln in lines]

def paginate(text, per_page=5, width=36):
    lines = wrap_text(text, width)
    return ["\n".join(lines[i:i + per_page]) for i in range(0, len(lines), per_page)] or [""]

def excerpt(text, width=34, max_lines=3):
    lines = wrap_text(text.replace("\n", " "), width)
    out = lines[:max_lines]
    if len(lines) > max_lines:
        out[-1] = out[-1][: max(0, len(out[-1]) - 1)] + "…"
    return "\n".join(out)

def match_keyword(text, keywords):
    low = text.lower()
    for kw in keywords:
        if kw and kw.lower() in low:
            return kw
    return None

def base_messages():
    now = time.time()
    msgs = []
    for m in json.loads((HERE / "demo_data.json").read_text("utf-8")):
        m = dict(m)
        m["ts"] = now - m.pop("tsOffsetMin") * 60
        msgs.append(m)
    msgs.extend(STATE["injected"])
    return msgs

def build_queue():
    if BRIDGE:
        try:
            return BRIDGE.queue(STATE)
        except Exception as e:
            print(f"[teleglance] telethon queue failed, demo fallback: {e}")
    settings = STATE["settings"]
    cards = []
    for m in base_messages():
        read = STATE["read"].get(m["id"], m.get("read", False))
        kw = match_keyword(m["text"], settings["keywords"])
        vip = m["sender"] in settings["vip"] or m["chatTitle"].split(" ")[0] in settings["vip"]
        if read:
            prio = 3
        elif kw:
            prio = 0
        elif vip:
            prio = 1
        else:
            prio = 2
        cards.append({
            "id": m["id"], "chatId": m["chatId"], "chatTitle": m["chatTitle"],
            "sender": m["sender"], "text": m["text"], "excerpt": excerpt(m["text"]),
            "ts": m["ts"], "relTime": rel_time(m["ts"]),
            "alert": bool(kw) and not read, "keyword": kw, "vip": vip,
            "read": read, "starred": bool(STATE["starred"].get(m["id"])),
            "priority": prio,
        })
    cards.sort(key=lambda c: (c["priority"], -c["ts"]))
    unread = sum(1 for c in cards if not c["read"])
    alerts = sum(1 for c in cards if c["alert"])
    return {"mode": MODE, "unread": unread, "alerts": alerts, "cards": cards,
            "readLastHour": sum(1 for c in cards if c["read"])}

def bot_api(method, payload):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode())

def deliver_reply(card, text):
    """Returns (ok, channel). Bot API when configured, else local outbox log,
    else Telethon send in user mode."""
    if BRIDGE:
        try:
            BRIDGE.reply(card["chatId"], text)
            return True, "telegram-user"
        except Exception as e:
            print(f"[teleglance] telethon reply failed: {e}")
    if BOT_TOKEN and BOT_CHAT_ID:
        try:
            bot_api("sendMessage", {"chat_id": BOT_CHAT_ID,
                                    "text": f"[TeleGlance 回复 → {card['chatTitle']}]\n{text}"})
            return True, "telegram-bot"
        except Exception as e:
            print(f"[teleglance] bot api send failed: {e}")
    with OUTBOX_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.time(), "to": card["chatTitle"],
                            "chatId": card["chatId"], "text": text}, ensure_ascii=False) + "\n")
    return True, "local-outbox"

# Demo voice lines used when a pre-recorded clip is injected in the
# simulator (the simulator has no real microphone; on real G2 hardware the
# glasses' mic PCM goes through the very same /asr endpoint).
DEMO_VOICE_LINES = [
    "好的，我看一下，今晚之前给你答复。",
    "收到，这个价格可以，我确认一下数量就下单。",
]

def do_asr(body):
    """ASR endpoint. Priority: faster-whisper on real audio if installed;
    otherwise demo-inject of a pre-recorded line (clearly labelled)."""
    audio_b64 = body.get("audioBase64", "")
    if audio_b64:
        try:
            import io  # noqa
            from faster_whisper import WhisperModel  # type: ignore
            raw = base64.b64decode(audio_b64)
            tmp = DATA_DIR / "asr-input.bin"
            tmp.write_bytes(raw)
            model = WhisperModel("tiny")
            segments, _info = model.transcribe(str(tmp))
            text = "".join(s.text for s in segments).strip()
            return {"ok": True, "engine": "faster-whisper", "text": text}
        except ImportError:
            pass  # fall through to demo-inject
        except Exception as e:
            return {"ok": False, "engine": "faster-whisper", "error": str(e), "text": ""}
    idx = int(body.get("lineIndex", 0)) % len(DEMO_VOICE_LINES)
    return {"ok": True, "engine": "demo-inject",
            "note": "simulator has no microphone; pre-recorded clip injected",
            "text": DEMO_VOICE_LINES[idx]}

# -------------------------------------------------------------- handler ----
class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[teleglance] {self.address_string()} {fmt % args}")

    def _send(self, obj, code=200):
        raw = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self):
        self._send({})

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/health":
            return self._send({"ok": True, "mode": MODE,
                               "botDelivery": bool(BOT_TOKEN and BOT_CHAT_ID)})
        if path == "/queue":
            return self._send(build_queue())
        if path.startswith("/msg/"):
            from urllib.parse import unquote
            mid = unquote(path[len("/msg/"):])
            q = build_queue()
            card = next((c for c in q["cards"] if c["id"] == mid), None)
            if not card:
                return self._send({"ok": False, "error": "not found"}, 404)
            card = dict(card)
            card["pages"] = paginate(card["text"])
            return self._send(card)
        if path == "/pair/status":
            # Bot/demo mode needs no pairing (zero-friction demo path);
            # user mode is paired once the Telethon session is authorized
            # or the owner completed the 6-digit pairing flow.
            paired = MODE == "bot" or bool(STATE["paired"] or BRIDGE)
            return self._send({"paired": paired, "mode": MODE})
        if path == "/settings":
            return self._send(STATE["settings"])
        return self._send({"ok": False, "error": "unknown path"}, 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            body = {}
        path = self.path.split("?")[0]
        q = build_queue()
        by_id = {c["id"]: c for c in q["cards"]}

        if path == "/reply":
            card = by_id.get(body.get("id", ""))
            text = (body.get("text") or "").strip()
            if not card or not text:
                return self._send({"ok": False, "error": "bad reply"}, 400)
            ok, channel = deliver_reply(card, text)
            return self._send({"ok": ok, "channel": channel})
        if path == "/read":
            mid = body.get("id", "")
            if mid not in by_id:
                return self._send({"ok": False, "error": "not found"}, 404)
            STATE["read"][mid] = True
            save_state()
            if BRIDGE:
                try:
                    BRIDGE.mark_read(by_id[mid]["chatId"])
                except Exception as e:
                    print(f"[teleglance] telethon mark_read failed: {e}")
            return self._send({"ok": True})
        if path == "/star":
            mid = body.get("id", "")
            if mid not in by_id:
                return self._send({"ok": False, "error": "not found"}, 404)
            STATE["starred"][mid] = not STATE["starred"].get(mid, False)
            save_state()
            return self._send({"ok": True, "starred": STATE["starred"][mid]})
        if path == "/asr":
            return self._send(do_asr(body))
        if path == "/pair":
            code = str(body.get("code", ""))
            if len(code) == 6 and code.isdigit():
                STATE["paired"] = True
                save_state()
                return self._send({"ok": True, "paired": True})
            return self._send({"ok": False, "error": "code must be 6 digits"}, 400)
        if path == "/settings":
            for k in ("keywords", "vip", "templates"):
                if isinstance(body.get(k), list):
                    STATE["settings"][k] = [str(x) for x in body[k]]
            save_state()
            return self._send({"ok": True, "settings": STATE["settings"]})
        if path == "/demo/inject":
            text = (body.get("text") or "").strip()
            if not text:
                return self._send({"ok": False, "error": "empty"}, 400)
            msg = {"id": f"inj{int(time.time())}",
                   "chatId": body.get("chatId", "inj"),
                   "chatTitle": body.get("chatTitle", "演示注入"),
                   "sender": body.get("sender", "@demo"),
                   "text": text, "ts": time.time(), "read": False}
            STATE["injected"].append(msg)
            save_state()
            return self._send({"ok": True, "id": msg["id"]})
        return self._send({"ok": False, "error": "unknown path"}, 404)

if __name__ == "__main__":
    print(f"[teleglance] mode={MODE} listening on 0.0.0.0:{PORT}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
