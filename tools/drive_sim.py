#!/usr/bin/env python3
"""
TeleGlance simulator end-to-end driver.

Drives the Even Hub simulator automation API through the full user flow
and saves a screenshot at each step into ../evidence/:

  queue (alert first) -> flip cards -> detail -> mark read & jump next
  -> long message paging -> quick reply -> voice reply (ASR inject)
  -> mark all read -> empty state -> injected alert jumps the queue

Usage: python3 tools/drive_sim.py [base_url]   (default http://127.0.0.1:9898)
Requires the relay server on :8787 and the vite dev server on :5173.
"""
import json
import sys
import time
import urllib.request
from pathlib import Path

SIM = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:9898"
RELAY = "http://127.0.0.1:8787"
OUT = Path(__file__).resolve().parent.parent / "evidence"
OUT.mkdir(exist_ok=True)


def req(method, url, body=None, binary=False):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method,
                               headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=15) as resp:
        raw = resp.read()
    return raw if binary else json.loads(raw or b"{}")


def shot(name, delay=0.7):
    time.sleep(delay)
    raw = req("GET", f"{SIM}/api/screenshot/glasses", binary=True)
    (OUT / name).write_bytes(raw)
    print(f"shot {name} ({len(raw)} bytes)")


def act(action, delay=0.7):
    req("POST", f"{SIM}/api/input", {"action": action})
    time.sleep(delay)
    print(f"input {action}")


def console_tail():
    try:
        entries = req("GET", f"{SIM}/api/console")
        if isinstance(entries, dict):
            entries = entries.get("entries", [])
        for e in entries[-6:]:
            print("  console:", e)
    except Exception as e:
        print("  console read failed:", e)


def main():
    assert req("GET", f"{SIM}/api/ping", binary=True) == b"pong"
    print("simulator up; waiting for app boot…")
    time.sleep(4)
    console_tail()

    # 1. Queue: first card must be the BTC keyword alert.
    shot("01-queue-alert.png", 0.5)
    # 2. Flip to the next card (keyword alert from Alice: "Demo Day").
    act("down")
    shot("02-queue-next.png", 0.3)
    # 3. Back up, open detail of the alert card.
    act("up")
    act("click", 1.0)
    shot("03-detail.png", 0.3)
    # 4. Tap in detail = mark read, jump to next unread detail.
    act("click", 1.0)
    shot("04-detail-after-read.png", 0.3)
    # 5. Back to queue; qi sits on Alice (index 1), one flip down reaches
    #    the long Kenji message (index 2) for the paging demo.
    act("double_click")
    act("down")
    act("click", 1.0)
    shot("05-detail-page1.png", 0.3)
    act("down")
    shot("06-detail-page2.png", 0.3)
    act("double_click")
    # 6. Quick reply on the Alice card (queue index 1).
    act("up")
    act("long_press", 1.0)
    shot("07-reply-menu.png", 0.3)
    act("click", 0.45)  # send first template; toast is brief
    shot("08-reply-sent.png", 0.1)
    time.sleep(1.6)
    # 7. Voice reply: reply menu -> scroll to voice entry -> voice page
    #    -> tap injects the pre-recorded clip -> transcript confirm -> send.
    act("long_press", 1.0)
    for _ in range(5):
        act("down", 0.35)
    act("click", 0.9)
    shot("09-voice-page.png", 0.3)
    act("click", 1.2)  # inject + ASR
    shot("10-voice-confirm.png", 0.3)
    act("click", 0.45)  # confirm send
    shot("11-voice-sent.png", 0.1)
    time.sleep(1.6)
    # 8. Mark everything read: in detail view each tap reads the current
    #    message and auto-opens the next unread detail, so repeated taps
    #    sweep the whole queue; the final tap lands on the empty state.
    act("click", 0.9)  # queue -> detail of first unread
    for _ in range(12):
        q = req("GET", f"{RELAY}/queue")
        if q["unread"] == 0:
            break
        act("click", 0.9)
    q = req("GET", f"{RELAY}/queue")
    print("unread after sweep:", q["unread"])
    shot("12-empty-state.png", 0.4)
    # 9. Inject a fresh alert message: it must jump the queue.
    req("POST", f"{RELAY}/demo/inject",
        {"sender": "@cryptowatch", "chatTitle": "Crypto Watch",
         "text": "BTC 再创新高，突破 99,000 美元，SOL 跟涨。"})
    act("click", 1.0)  # empty state tap = refresh
    shot("13-alert-injected.png", 0.3)
    console_tail()
    outbox = Path(__file__).resolve().parent.parent / "server" / "server-data" / "outbox.jsonl"
    if outbox.exists():
        print("outbox lines:", len(outbox.read_text("utf-8").strip().splitlines()))
    print("DONE")


if __name__ == "__main__":
    main()
