/**
 * TeleGlance — Telegram unread queue for Even Realities G2 glasses.
 *
 * One full-screen text container, a small state machine on top:
 *   queue -> detail -> reply (quick templates / voice) -> confirm -> send
 * All Telegram data comes from our own relay server (see server/);
 * no API keys or sessions ever live in this app package.
 *
 * Event-routing notes (from the official minimal template, kept verbatim
 * in spirit): CLICK_EVENT is 0 and protobuf omits zero-value fields, so a
 * tap arrives with eventType === undefined — resolve the default INSIDE
 * the envelope check. Scroll arrives via textEvent, taps via sysEvent.
 * Double-tap exits from anywhere and is checked before click.
 */
import {
  waitForEvenAppBridge,
  TextContainerProperty,
  CreateStartUpPageContainer,
  TextContainerUpgrade,
  OsEventTypeList,
  AudioInputSource,
} from '@evenrealities/even_hub_sdk'

const RELAY: string =
  (import.meta as unknown as { env?: Record<string, string> }).env?.VITE_RELAY_URL ??
  'http://127.0.0.1:8787'

// Long-press pair in SDK 0.0.16: LONG_PRESS_EVENT (9, press start) and
// LONG_PRESS_RELEASE_EVENT (10, release). Resolved by name so the intent
// is explicit at the call site.
const LONG_PRESS_START: number = OsEventTypeList.LONG_PRESS_EVENT
const LONG_PRESS_END: number = OsEventTypeList.LONG_PRESS_RELEASE_EVENT

interface Card {
  id: string
  chatId: string
  chatTitle: string
  sender: string
  text: string
  excerpt: string
  relTime: string
  alert: boolean
  keyword: string | null
  vip: boolean
  read: boolean
  starred: boolean
}

interface QueueData {
  mode: string
  unread: number
  alerts: number
  readLastHour: number
  cards: Card[]
}

type View =
  | { kind: 'boot' }
  | { kind: 'queue' }
  | { kind: 'detail'; pages: string[]; page: number }
  | { kind: 'reply' }
  | { kind: 'voice' }
  | { kind: 'voiceConfirm'; text: string }
  | { kind: 'toast'; text: string; back: View }
  | { kind: 'offline' }
  | { kind: 'pair' }

const bridge = await waitForEvenAppBridge()

let queue: QueueData | null = null
let templates: string[] = ['好的', '收到，我看一下', '👍', '晚点回复你', '打个电话说']
let view: View = { kind: 'boot' }
let qi = 0 // index into queue.cards
let ti = 0 // template selection index (templates.length === voice entry)
let hintBudget = 3 // operation hints shown only for the first cards
let asrLine = 0
let recording = false
let audioChunks: Uint8Array[] = []

const card = (): Card | null => queue?.cards[qi] ?? null

async function api(path: string, body?: unknown): Promise<any> {
  const res = await fetch(RELAY + path, {
    method: body === undefined ? 'GET' : 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!res.ok) throw new Error(`${path} -> ${res.status}`)
  return res.json()
}

async function refresh(): Promise<boolean> {
  try {
    queue = (await api('/queue')) as QueueData
    const s = await api('/settings').catch(() => null)
    if (s?.templates?.length) templates = s.templates
    // Land on the first unread card (alerts sort first server-side, so a
    // fresh alert effectively jumps the queue on refresh).
    const cards = queue?.cards ?? []
    if (!cards[qi] || cards[qi].read) {
      const firstUnread = cards.findIndex((c) => !c.read)
      qi = firstUnread >= 0 ? firstUnread : 0
    }
    return true
  } catch {
    return false
  }
}

// ------------------------------------------------------------ rendering ---
function statusBar(): string {
  if (!queue) return 'TeleGlance'
  return `TeleGlance · 未读 ${queue.unread} · 警报 ${queue.alerts}`
}

function renderQueue(c: Card): string {
  const head = c.alert
    ? `★ ALERT · ${c.sender}`
    : c.starred
      ? `★ ${c.sender}`
      : c.vip
        ? `◆ VIP · ${c.sender}`
        : c.sender
  const lines = [statusBar(), head, c.excerpt, `${c.relTime} · ${c.chatTitle}`]
  lines.push(
    hintBudget > 0
      ? `[${qi + 1}/${queue!.cards.length}] 单击详情 · 长按回复`
      : `[${qi + 1}/${queue!.cards.length}]`,
  )
  return lines.join('\n')
}

function renderDetail(c: Card, pages: string[], page: number): string {
  const hint =
    page === pages.length - 1
      ? '长按回复 · 单击已读下一条 · 双击返回'
      : '上下滑翻页 · 长按回复'
  return [`${c.sender} · ${c.relTime}  (${page + 1}/${pages.length})`, pages[page], hint].join('\n')
}

function renderReply(c: Card): string {
  const items = [...templates, '语音回复 >>']
  const rows = items.map((t, i) => (i === ti ? `> ${t}` : `  ${t}`))
  return [`回复 ${c.sender}：`, ...rows.slice(0, 6), '上下滑选 · 单击发送 · 双击返回'].join('\n')
}

function renderVoice(c: Card): string {
  return [
    `回复 ${c.sender}：`,
    recording ? 'REC ● 录音中… 松开结束' : '长按说话，松开结束',
    '（模拟器无麦克风时：单击注入预录语音）',
    '双击取消',
  ].join('\n')
}

function renderVoiceConfirm(c: Card, text: string): string {
  return [`回复 ${c.sender}：`, `转写：${text}`, '单击发送 · 双击重录 · 上滑改快捷回复'].join('\n')
}

function renderEmpty(): string {
  return [
    statusBar(),
    '全部看完',
    `最近已读 ${queue?.readLastHour ?? 0} 条`,
    '单击刷新',
  ].join('\n')
}

function currentText(): string {
  const c = card()
  switch (view.kind) {
    case 'boot':
      return 'TeleGlance\n连接中…'
    case 'offline':
      return 'TeleGlance\n连接中断，重试中…\n单击重试'
    case 'pair':
      return 'TeleGlance\n未配对：请在手机端打开\nTeleGlance 设置页完成配对'
    case 'queue':
      if (!queue || queue.cards.length === 0 || queue.unread === 0) return renderEmpty()
      return c ? renderQueue(c) : renderEmpty()
    case 'detail':
      return c ? renderDetail(c, view.pages, view.page) : renderEmpty()
    case 'reply':
      return c ? renderReply(c) : renderEmpty()
    case 'voice':
      return c ? renderVoice(c) : renderEmpty()
    case 'voiceConfirm':
      return c ? renderVoiceConfirm(c, view.text) : renderEmpty()
    case 'toast':
      return view.text
  }
}

let pageCreated = false
async function render() {
  const content = currentText()
  // Brightness (SDK textColor, 0-4): alerts brightest (4), normal cards
  // mid (2), read cards dimmest (0).
  const c = card()
  const level = view.kind === 'queue' && c?.alert ? 4 : view.kind === 'queue' && c?.read ? 0 : 2
  if (!pageCreated) {
    const props = new TextContainerProperty({
      xPosition: 0,
      yPosition: 0,
      width: 576,
      height: 288,
      borderWidth: 0,
      borderColor: 5,
      paddingLength: 4,
      containerID: 1,
      containerName: 'main',
      content,
      isEventCapture: 1,
      textColor: level,
    })
    const result = await bridge.createStartUpPageContainer(
      new CreateStartUpPageContainer({ containerTotalNum: 1, textObject: [props] }),
    )
    pageCreated = result === 0
    console.log('TeleGlance page:', pageCreated ? 'created' : `failed (${result})`)
  } else {
    await bridge.textContainerUpgrade(
      new TextContainerUpgrade({
        containerID: 1,
        containerName: 'main',
        content,
        textColor: level,
      }),
    )
  }
}

function toast(text: string, back: View) {
  view = { kind: 'toast', text, back }
  void render()
  setTimeout(() => {
    if (view.kind === 'toast') {
      view = back
      void render()
    }
  }, 1400)
}

// -------------------------------------------------------------- actions ---
async function openDetail() {
  const c = card()
  if (!c) return
  let pages: string[]
  try {
    const full = await api(`/msg/${encodeURIComponent(c.id)}`)
    pages = full.pages as string[]
  } catch {
    pages = localPaginate(c.text)
  }
  view = { kind: 'detail', pages, page: 0 }
  await render()
}

/** Rough client-side pagination, only used if the relay is unreachable
 *  for the /msg call (mirrors the server's 5 lines x ~36 width budget). */
function localPaginate(text: string): string[] {
  const width = 36
  const lines: string[] = []
  let cur = ''
  let w = 0
  for (const ch of text) {
    const cw = ch.charCodeAt(0) > 0x2e7f ? 2 : 1
    if (w + cw > width && cur) {
      lines.push(cur)
      cur = ''
      w = 0
    }
    cur += ch
    w += cw
  }
  if (cur) lines.push(cur)
  const pages: string[] = []
  for (let i = 0; i < lines.length; i += 5) pages.push(lines.slice(i, i + 5).join('\n'))
  return pages.length ? pages : ['']
}

async function markReadAndNext() {
  const c = card()
  if (!c) return
  await api('/read', { id: c.id }).catch(() => undefined)
  c.read = true
  if (queue) {
    queue.unread = Math.max(0, queue.unread - 1)
    if (c.alert) queue.alerts = Math.max(0, queue.alerts - 1)
    queue.readLastHour += 1
  }
  // Jump to the next unread card; if none, back to queue (empty state).
  const next = queue?.cards.findIndex((x, i) => i > qi && !x.read) ?? -1
  if (next >= 0) {
    qi = next
    view = { kind: 'queue' }
    await render()
    await openDetail()
  } else {
    view = { kind: 'queue' }
    await refresh()
    await render()
  }
}

async function sendReply(text: string) {
  const c = card()
  if (!c) return
  try {
    const r = await api('/reply', { id: c.id, text })
    toast(`已发送\n(${r.channel ?? 'relay'})`, { kind: 'queue' })
  } catch {
    toast('发送失败，单击重试', view)
  }
}

async function runAsr() {
  const c = card()
  if (!c) return
  view = { kind: 'toast', text: '转写中…', back: view }
  await render()
  try {
    let payload: Record<string, unknown> = { lineIndex: asrLine++ }
    if (audioChunks.length) {
      let total = 0
      for (const ch of audioChunks) total += ch.length
      const buf = new Uint8Array(total)
      let off = 0
      for (const ch of audioChunks) {
        buf.set(ch, off)
        off += ch.length
      }
      let bin = ''
      buf.forEach((b) => (bin += String.fromCharCode(b)))
      payload = { audioBase64: btoa(bin) }
      audioChunks = []
    }
    const r = await api('/asr', payload)
    if (r.ok && r.text) {
      view = { kind: 'voiceConfirm', text: r.text as string }
    } else {
      view = { kind: 'toast', text: '转写失败，双击重录\n或上滑选快捷回复', back: { kind: 'reply' } }
    }
  } catch {
    view = { kind: 'toast', text: '转写失败，双击重录\n或上滑选快捷回复', back: { kind: 'reply' } }
  }
  await render()
}

function startRecording() {
  recording = true
  audioChunks = []
  // Real hardware: glasses microphone. In the simulator this is a no-op
  // and the tap-to-inject path on the voice page is used instead.
  void bridge.audioControl(true, AudioInputSource.Glasses).catch(() => undefined)
  void render()
}

function stopRecording() {
  recording = false
  void bridge.audioControl(false).catch(() => undefined)
  void runAsr()
}

// ---------------------------------------------------------------- events --
function eventTypeOf(envelope?: { eventType?: OsEventTypeList }): number | null {
  if (!envelope) return null
  return (envelope.eventType as number | undefined) ?? OsEventTypeList.CLICK_EVENT
}

async function onClick() {
  switch (view.kind) {
    case 'offline':
    case 'boot':
    case 'pair':
      if (await refresh()) {
        const pair = await api('/pair/status').catch(() => ({ paired: true }))
        view = pair.paired ? { kind: 'queue' } : { kind: 'pair' }
        await render()
      }
      break
    case 'queue': {
      const c = card()
      if (c && queue && queue.unread > 0) {
        hintBudget = Math.max(0, hintBudget - 1)
        await openDetail()
      } else if (await refresh()) {
        await render()
      }
      break
    }
    case 'detail':
      await markReadAndNext()
      break
    case 'reply':
      if (ti >= templates.length) {
        view = { kind: 'voice' }
        await render()
      } else {
        await sendReply(templates[ti])
      }
      break
    case 'voice':
      // Simulator path: no microphone, inject the pre-recorded clip.
      if (!recording) await runAsr()
      break
    case 'voiceConfirm':
      await sendReply(view.text)
      break
    default:
      break
  }
}

async function onDoubleClick(): Promise<boolean> {
  // Root-level exit only from the queue page; elsewhere double-tap = back.
  switch (view.kind) {
    case 'queue':
    case 'boot':
      await bridge.shutDownPageContainer(1)
      return true
    case 'detail':
      view = { kind: 'queue' }
      break
    case 'reply':
      view = { kind: 'queue' }
      break
    case 'voice':
      view = { kind: 'reply' }
      break
    case 'voiceConfirm':
      view = { kind: 'voice' }
      break
    default:
      view = { kind: 'queue' }
      break
  }
  await render()
  return true
}

async function onScroll(dir: 1 | -1) {
  switch (view.kind) {
    case 'queue': {
      const n = queue?.cards.length ?? 0
      if (n > 0) qi = Math.min(n - 1, Math.max(0, qi + dir))
      await render()
      break
    }
    case 'detail':
      view = {
        kind: 'detail',
        pages: view.pages,
        page: Math.min(view.pages.length - 1, Math.max(0, view.page + dir)),
      }
      await render()
      break
    case 'reply':
      ti = Math.min(templates.length, Math.max(0, ti + dir))
      await render()
      break
    case 'voiceConfirm':
      if (dir < 0) {
        view = { kind: 'reply' }
        await render()
      }
      break
    default:
      break
  }
}

async function onLongPressStart() {
  if (view.kind === 'queue' || view.kind === 'detail') {
    ti = 0
    view = { kind: 'reply' }
    await render()
  } else if (view.kind === 'voice') {
    startRecording()
  }
}

function onLongPressEnd() {
  if (view.kind === 'voice' && recording) stopRecording()
}

const unsubscribe = bridge.onEvenHubEvent((event) => {
  const sysType = eventTypeOf(event.sysEvent)
  const textType = eventTypeOf(event.textEvent)

  // Audio frames (real hardware): collect PCM while recording.
  const audio = (event as { audioEvent?: { audioPcm?: Uint8Array } }).audioEvent
  if (audio?.audioPcm && recording) {
    audioChunks.push(audio.audioPcm)
    return
  }

  const types = [sysType, textType]
  if (types.includes(OsEventTypeList.DOUBLE_CLICK_EVENT)) {
    void onDoubleClick()
    return
  }
  if (types.includes(LONG_PRESS_START)) {
    void onLongPressStart()
    return
  }
  if (types.includes(LONG_PRESS_END)) {
    onLongPressEnd()
    return
  }
  if (types.includes(OsEventTypeList.SCROLL_TOP_EVENT)) {
    void onScroll(-1)
    return
  }
  if (types.includes(OsEventTypeList.SCROLL_BOTTOM_EVENT)) {
    void onScroll(1)
    return
  }
  if (types.includes(OsEventTypeList.CLICK_EVENT)) {
    void onClick()
    return
  }
  if (
    sysType === OsEventTypeList.SYSTEM_EXIT_EVENT ||
    sysType === OsEventTypeList.ABNORMAL_EXIT_EVENT
  ) {
    unsubscribe()
  }
})

// ----------------------------------------------------------------- boot ---
await render()
if (await refresh()) {
  const pair = await api('/pair/status').catch(() => ({ paired: true }))
  view = pair.paired ? { kind: 'queue' } : { kind: 'pair' }
} else {
  view = { kind: 'offline' }
}
await render()

// Phone-side companion readout (the WebView page itself).
const el = document.getElementById('relay-state')
const finalQueue = queue as QueueData | null
if (el) el.textContent = finalQueue ? `connected (${finalQueue.mode} mode)` : 'unreachable'
