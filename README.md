# TeleGlance

**Your Telegram unread queue, on your glasses.** TeleGlance sorts your unread
Telegram messages by importance and presses them into glanceable cards on the
Even Realities G2 (576×288): read with a glance, reply by voice or one tap —
no phone in hand.

- **Track:** 01 · Messaging & News (Telegram) — also competing for
  **Best Telegram Integration**
- **Event:** Heads Up: Even Realities Hackathon (DoraHacks), build week
  Nov 23–29, 2026

## What it does

1. **Unread-first queue** — cards sorted server-side: keyword alerts first,
   then VIP contacts, then normal unread; read cards sink and dim.
2. **Keyword alerts** — messages hitting your watch-words (e.g. a coin name,
   a project, "Demo Day") jump the queue, render at max brightness with a
   `★ ALERT` header. They never pop up and interrupt; they simply lead the
   next card you flip to.
3. **Full-message detail pages** — long messages are paginated server-side
   to fit the 576×288 canvas (5 lines/page).
4. **Read / star sync** — tap in detail view marks the message read in
   Telegram and jumps to the next unread; star from the phone settings page.
5. **Replies without the phone**
   - *Quick replies*: pick a template with scroll gestures, tap to send.
   - *Voice replies*: hold to talk; the relay transcribes (faster-whisper),
     the transcript is shown on the glasses first, and **only a confirming
     tap sends it** — no accidental sends.
6. **Status bar everywhere** — `TeleGlance · unread N · alerts M` on every
   queue card, so you always know what's left.

Gestures: tap / double-tap / scroll up / scroll down / long-press, per the
G2 input model (temple touchpad or R1 ring).

## Architecture

```
G2 glasses ⇄ BLE ⇄ Even App WebView (this repo's src/, display+input only)
                        │ HTTPS (relay URL baked at build time)
                        ▼
              Relay server (server/, zero-dependency Python)
                ├─ Queue engine: fetch unread → keyword match → rank → excerpt/paginate
                ├─ Telegram user mode (Telethon, optional): your account's real unread
                ├─ Telegram bot mode (default demo): Bot API delivery to a demo chat
                └─ ASR: faster-whisper when installed; demo-inject fallback
```

**Security:** API keys, bot tokens and the Telethon session live only in the
relay server's environment — never in this repo, never inside the glasses app
package. The glasses app holds no credentials at all; it only talks to your
relay. Replies are never sent without an on-glasses confirmation.

### Modes

| Mode | How | What you get |
|---|---|---|
| **Bot / demo** (default) | `python3 server/server.py` | Full flow on built-in demo data. Set `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` and replies are really delivered via the Bot API. |
| **User (Telethon)** | `pip install telethon`, set `TG_API_ID`, `TG_API_HASH`, `TG_SESSION_STRING` | Your real account's unread dialogs, replies sent as you, read state written back. Falls back to demo mode automatically if credentials are absent. |

The simulator has no microphone, so in the simulator a tap on the voice
page injects a pre-recorded voice line into the very same `/asr` endpoint
(response is labelled `demo-inject`). On real G2 hardware, the glasses' mic
PCM streams through the same endpoint to faster-whisper.

## Run it

```bash
# 1) Relay server (terminal A)
python3 server/server.py            # http://0.0.0.0:8787

# 2) Glasses app (terminal B)
npm install
npm run dev                         # http://localhost:5173

# 3) Simulator (terminal C)
npm run simulate
```

On a headless Linux box the simulator needs a virtual display:
`Xvfb :99 & DISPLAY=:99 npm run simulate` (plus
`libwebkit2gtk-4.1-0` installed). The simulator's automation API
(`--automation-port 9898`) can drive the whole flow without a display
session — `tools/drive_sim.py` does exactly that and regenerates every
screenshot in `evidence/`.

## Demo

- **Video (2 min 42 s, silent screencast):** `docs/teleglance-demo.mp4`,
  assembled from the simulator screenshot sequence; narration script in
  `docs/DEMO-SCRIPT.md` (Chinese, with per-shot timings).
- **Evidence:** `evidence/` holds the raw 576×288 simulator frames plus
  `-view` renderings (the raw frame stores brightness in the alpha
  channel; the view files map it to grayscale) for every step of the
  flow: alert queue → detail → read-sync → paging → quick reply →
  voice reply → empty state → a freshly injected alert jumping the queue.

For real glasses / a remote phone, deploy the relay on any host you control
and build with its URL: `VITE_RELAY_URL=https://your-relay.example npm run build`.
Package: `npm run pack` → `teleglance.ehpk`.

## Relay API (minimal set)

`GET /queue` · `GET /msg/:id` (paginated full text) · `POST /reply` ·
`POST /read` · `POST /star` · `POST /asr` · `GET /pair/status` ·
`GET|POST /settings` (keywords / VIP list / quick-reply templates) ·
`POST /demo/inject` (demo: push a message into the queue)

## What existed before Nov 23, 2026 (hackathon disclosure)

Per the event rules, everything in this repository was written during the
build week **except**:

- The **official Even Hub `minimal` template** (`even-realities/evenhub-templates`,
  MIT-licensed upstream starter) — this repo was scaffolded from it; its
  event-routing pattern (notably the `eventType === undefined` tap handling)
  is retained and credited in `src/main.ts`.
- A **pre-event preparation study** (Nov 20, 2026): toolchain smoke test of
  the *unmodified* official template (install CLI/simulator, pack an
  `.ehpk`, render one frame) plus a design document (card layouts, gesture
  table, Telegram Bot-vs-MTProto comparison). No TeleGlance implementation
  code was written before the build week; the design notes are summarised
  in `docs/DESIGN-NOTES.md`.

## Feature requests for the platform (≤5)

1. Pack-time static check that the SDK permission APIs actually called in
   code match the `permissions` declared in `app.json` (today a mismatch is
   only discovered on-device).
2. Simulator support for **injecting a WAV/PCM file as microphone input**,
   so voice flows can be CI-tested without hardware.
3. A first-class **network allowlist** field in `app.json`, validated at
   pack time, instead of relying on runtime CORS behaviour.
4. Documented examples for **partial text updates** via
   `TextContainerUpgrade.contentOffset/contentLength` (incremental refresh
   of long pages without full re-render flicker).
5. Simulator screenshot endpoint returning **PNG directly** (today it
   returns a raw RGBA frame that every CI pipeline must transcode first).

## License

MIT — see `LICENSE`. The upstream Even Hub templates are © Even Realities,
used under their license.
