// SonosGlow for Stream Deck. Talks to the SonosGlow app on this PC, and starts Orca bots.
const { execFile } = require("node:child_process");
const path = require("node:path");

const APP = "http://127.0.0.1:47821";
const HEADERS = { "X-SonosGlow": "1" };
const POLL_MS = 500;        // ask SonosGlow what is playing
const FRAME_MS = 200;       // redraw the glowing keys
const WAVE_SPEED = 0.06;    // same drift as the keyboard
const PREFIX = "com.sonosglow.deck.";
const COMMANDS = { art: "toggle", toggle: "toggle", next: "next", previous: "previous",
                   volumeup: "volume_up", volumedown: "volume_down", sonos: "sonos" };

// ---- Orca keys (optional) ------------------------------------------------------
// Four keys that start work in Orca. Set them up in %APPDATA%\\sonosglow-keys.json;
// see orca-keys.example.json in the repo.
const fs = require("node:fs");
const ORCA = path.join(process.env.LOCALAPPDATA || "", "Programs", "orca", "resources", "bin", "orca.exe");
const KEYS_FILE = path.join(process.env.APPDATA || "", "sonosglow-keys.json");
const BOT_KINDS = ["orca1", "orca2", "orca3", "orca4"];

function loadBots() {
  let cfg = {};
  try { cfg = JSON.parse(fs.readFileSync(KEYS_FILE, "utf8")); } catch { /* not set up */ }
  const bots = {};
  for (const kind of BOT_KINDS) {
    const k = cfg.keys?.[kind];
    if (!k) { bots[kind] = { label: "Set up", icon: "bolt", args: null }; continue; }
    const args = k.automation
      ? ["automations", "run", "--id", k.automation, "--json"]
      : ["agent", "launch", "--agent", k.agent || "claude", "--worktree", `path:${cfg.workspace || process.cwd()}`,
         "--prompt", k.prompt || "", "--json"];
    bots[kind] = { label: k.label || kind, icon: k.icon || "bolt", args, cwd: cfg.workspace };
  }
  return bots;
}
let BOTS = loadBots();
fs.watchFile(KEYS_FILE, { interval: 2000 }, () => { BOTS = loadBots(); });   // edits apply without a restart
const DONE_MS = 8000;       // how long a key shows "started" or "failed"

const arg = (name) => process.argv[process.argv.indexOf(name) + 1];
const socket = new WebSocket(`ws://127.0.0.1:${arg("-port")}`);
const HOLD_MS = 400, REPEAT_MS = 200;   // hold a volume key to keep turning it
const held = new Map();     // context -> repeat timer
const keys = new Map();     // context -> { kind, device, x, y, shown }
const tiles = new Map();    // art slices for the current cover
const runs = new Map();     // bot kind -> { status: "running" | "started" | "failed", until }
let state = null, tilesFor = null, busy = false, again = false, phase = 0, lastFrame = Date.now();

const send = (message) => socket.send(JSON.stringify(message));
const log = (message) => send({ event: "logMessage", payload: { message } });

function show(context, key, image) {
  if (key.shown === image) return;
  key.shown = image;
  send({ event: "setImage", context, payload: { image, target: 0 } });
}

// ---- colour, matching the keyboard ------------------------------------------
const DEFAULT = ["#0078ff", "#8200ff", "#00dcbe"];
const rgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
const hex = (c) => "#" + c.map((v) => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, "0")).join("");
const mixc = (a, b, t) => a.map((v, i) => v + (b[i] - v) * t);
const scalec = (c, k) => c.map((v) => v * k);

function palette() {
  const live = state && !state.message;
  const list = (live && state.colors?.length ? state.colors : DEFAULT).map(rgb);
  return [0, 1, 2].map((i) => list[i % list.length]);
}

// colour of the wave at deck column x, row y (same formula the keyboard uses)
function wave(x, y, pal, offset = 0) {
  const p = (((x / 5 + y * 0.05 - phase + offset) % 1) + 1) % 1 * 3;
  const i = Math.floor(p);
  let c = mixc(pal[i % 3], pal[(i + 1) % 3], p - i);
  const peak = Math.max(...c);
  if (peak > 1) c = scalec(c, 255 / peak);
  return c;
}

const svg = (body, defs = "") => "data:image/svg+xml;charset=utf8," + encodeURIComponent(
  `<svg xmlns="http://www.w3.org/2000/svg" width="144" height="144" viewBox="0 0 144 144">` +
  `<defs><filter id="glow" x="-50%" y="-50%" width="200%" height="200%">` +
  `<feGaussianBlur stdDeviation="4" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>${defs}</defs>` +
  `${body}</svg>`);

// a glowing tile: the album colours flow across the deck like they do on the keyboard
function tile(key, body, { dim = 1, label = "" } = {}) {
  const live = state && !state.message;
  const playing = live && state.playing;
  const breathe = playing ? 1 : 0.45 + 0.12 * Math.sin(Date.now() / 700);
  const pal = palette();
  const a = scalec(wave(key.x, key.y, pal), 0.62 * breathe * dim);
  const b = scalec(wave(key.x, key.y, pal, 0.18), 0.22 * breathe * dim);
  const defs = `<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">` +
               `<stop offset="0" stop-color="${hex(a)}"/><stop offset="1" stop-color="${hex(b)}"/></linearGradient>` +
               `<radialGradient id="shine" cx="0.3" cy="0.2" r="0.9">` +
               `<stop offset="0" stop-color="#fff" stop-opacity="0.18"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></radialGradient>`;
  const text = label ? `<text x="72" y="128" text-anchor="middle" font-family="Segoe UI, Arial" font-size="17" ` +
                       `font-weight="600" fill="#fff" fill-opacity="0.92">${label}</text>` : "";
  return svg(`<rect width="144" height="144" fill="#07080a"/><rect width="144" height="144" fill="url(#bg)"/>` +
             `<rect width="144" height="144" fill="url(#shine)"/>` +
             `<g fill="#fff" filter="url(#glow)">${body}</g>${text}`, defs);
}

const SPEAKER = `<path d="M38 60h16l22-18v60L54 84H38z"/>`;
const ICONS = {
  play: `<path d="M56 44l46 28-46 28z"/>`,
  pause: `<path d="M50 46h14v52H50zM80 46h14v52H80z"/>`,
  next: `<path d="M44 46l38 26-38 26zM88 46h12v52H88z"/>`,
  previous: `<path d="M100 46L62 72l38 26zM44 46h12v52H44z"/>`,
  volumeup: SPEAKER + `<path d="M88 68h8v-8h8v8h8v8h-8v8h-8v-8h-8z"/>`,
  volumedown: SPEAKER + `<path d="M88 68h24v8H88z"/>`,
  sonos: `<path d="M40 44h64v8H40zM40 60h64v8H40zM40 76h40v8H40z"/><circle cx="98" cy="90" r="10"/><path d="M104 54h6v36h-6z"/>`,
  bolt: `<path d="M80 30L44 80h24l-8 36 40-52H74z"/>`,
  art: `<circle cx="56" cy="94" r="13"/><path d="M61 44l40-8v48h-8V52l-24 5v37h-8z"/><circle cx="88" cy="86" r="13"/>`,
  list: `<path d="M36 40h72v10H36zM36 60h52v10H36zM36 80h62v10H36z"/>`,
  news: `<path d="M34 38h64v62H34zM42 46v14h48V46zM42 68h48v6H42zM42 80h34v6H42z" fill-rule="evenodd"/><path d="M100 50h10v44a6 6 0 0 1-12 0z"/>`,
  receipt: `<path d="M44 34h56v70l-8-6-8 6-8-6-8 6-8-6-8 6-8-6z"/><path d="M54 50h36v6H54zM54 64h36v6H54zM54 78h24v6H54z" fill="#000" fill-opacity="0.45"/>`,
  shield: `<path d="M72 34l34 14v22c0 20-14 34-34 40-20-6-34-20-34-40V48z"/><path d="M58 70l10 10 20-22" fill="none" stroke="#000" stroke-opacity="0.45" stroke-width="8"/>`,
};

function ring(progress) {
  const length = 2 * Math.PI * 58;
  return `<circle cx="72" cy="72" r="58" fill="none" stroke="#fff" stroke-opacity="0.18" stroke-width="7"/>` +
         `<circle cx="72" cy="72" r="58" fill="none" stroke="#fff" stroke-width="7" stroke-linecap="round" ` +
         `stroke-dasharray="${(length * progress).toFixed(1)} ${length.toFixed(1)}" transform="rotate(-90 72 72)"/>`;
}

function draw(key) {
  const kind = key.kind;
  if (kind in BOTS) {
    const run = runs.get(kind);
    if (run && run.status === "running") {
      const spin = (Date.now() / 6) % 360;
      return tile(key, `<g transform="rotate(${spin.toFixed(0)} 72 72)">${ring(0.28)}</g>` +
                       `<g transform="translate(36 30) scale(0.5)">${ICONS[BOTS[kind].icon] || ICONS.bolt}</g>`, { label: "Starting" });
    }
    if (run && run.status === "started") return tile(key, `<path d="M42 70l20 20 40-44" fill="none" stroke="#fff" stroke-width="12" stroke-linecap="round" stroke-linejoin="round"/>`, { label: "Started" });
    if (run && run.status === "failed") return tile(key, `<path d="M46 40l52 52M98 40L46 92" stroke="#fff" stroke-width="12" stroke-linecap="round"/>`, { label: "Failed", dim: 0.5 });
    return tile(key, `<g transform="translate(14 4) scale(0.8)">${ICONS[BOTS[kind].icon] || ICONS.bolt}</g>`,
                { label: BOTS[kind].label, dim: BOTS[kind].args ? 1 : 0.5 });
  }
  const live = state && !state.message;
  if (!live) {
    // SonosGlow is closed: still look alive, but quieter
    return tile(key, ICONS[kind === "toggle" ? "play" : kind], { dim: 0.5 });
  }
  if (kind === "toggle") {
    const body = (state.progress != null ? ring(state.progress) : "") + ICONS[state.playing ? "pause" : "play"];
    return tile(key, body);
  }
  if (kind.startsWith("volume") && state.volume != null) {
    const bar = `<rect x="22" y="118" width="100" height="8" rx="4" fill="#fff" fill-opacity="0.2"/>` +
                `<rect x="22" y="118" width="${state.volume}" height="8" rx="4" fill="#fff"/>`;
    return tile(key, `<g transform="translate(0 -8)">${ICONS[kind]}</g>${bar}`);
  }
  return tile(key, ICONS[kind]);
}

async function artTile(cols, rows, x, y) {
  const id = [cols, rows, x, y].join();
  if (!tiles.has(id)) {
    const r = await fetch(`${APP}/art?cols=${cols}&rows=${rows}&x=${x}&y=${y}`,
                          { headers: HEADERS, signal: AbortSignal.timeout(2000) });
    if (!r.ok) return null;
    tiles.set(id, "data:image/png;base64," + Buffer.from(await r.arrayBuffer()).toString("base64"));
  }
  return tiles.get(id);
}

// redraw every key; album art comes from SonosGlow, the rest is drawn here
async function paint() {
  const now = Date.now();
  if (state && !state.message && state.playing) phase += (now - lastFrame) / 1000 * WAVE_SPEED;
  lastFrame = now;
  for (const [kind, run] of runs) if (run.until && now > run.until) runs.delete(kind);

  const art = state && !state.message ? state.art : null;
  if (art !== tilesFor) { tiles.clear(); tilesFor = art; }
  for (const [context, key] of [...keys]) {
    let image = null;
    if (key.kind === "art" && art) {
      // all album-art keys on the same deck share one picture
      const group = [...keys.values()].filter((k) => k.kind === "art" && k.device === key.device);
      const xs = group.map((k) => k.x), ys = group.map((k) => k.y);
      const left = Math.min(...xs), top = Math.min(...ys);
      try {
        image = await artTile(Math.max(...xs) - left + 1, Math.max(...ys) - top + 1, key.x - left, key.y - top);
      } catch { /* app closed mid-way: fall back to the icon */ }
    }
    if (keys.has(context)) show(context, key, image ?? draw(key));
  }
}

async function refresh() {
  if (busy) { again = true; return; }
  busy = true;
  try {
    try {
      const r = await fetch(`${APP}/state`, { headers: HEADERS, signal: AbortSignal.timeout(2000) });
      state = r.ok ? await r.json() : null;
    } catch { state = null; }
    await paint();
  } finally {
    busy = false;
    if (again) { again = false; refresh(); }
  }
}

async function press(context, kind) {
  try {
    const r = await fetch(`${APP}/command/${COMMANDS[kind]}`,
                          { method: "POST", headers: HEADERS, signal: AbortSignal.timeout(2000) });
    if (!r.ok) throw new Error(r.status);
  } catch {
    send({ event: "showAlert", context });    // SonosGlow isn't running
  }
}

function startBot(context, kind) {
  if (runs.get(kind)?.status === "running") return;          // one press is enough
  if (!BOTS[kind].args) {                                     // not set up yet
    log(`SonosGlow: ${kind} has no job. Add it to ${KEYS_FILE}.`);
    return send({ event: "showAlert", context });
  }
  runs.set(kind, { status: "running" });
  paint();
  execFile(ORCA, BOTS[kind].args, { cwd: BOTS[kind].cwd || undefined, timeout: 120000, windowsHide: true }, (error, stdout, stderr) => {
    let ok = !error;
    try { ok = ok && JSON.parse(stdout).ok !== false; } catch { /* not JSON: trust the exit code */ }
    runs.set(kind, { status: ok ? "started" : "failed", until: Date.now() + DONE_MS });
    if (!ok) {
      log(`Orca ${kind} failed: ${(error?.message || "")} ${String(stderr).slice(0, 400)} ${String(stdout).slice(0, 400)}`);
      send({ event: "showAlert", context });
    }
    paint();
  });
}

function stopHold(context) {
  clearTimeout(held.get(context)); clearInterval(held.get(context)); held.delete(context);
}

socket.addEventListener("open", () => {
  send({ event: arg("-registerEvent"), uuid: arg("-pluginUUID") });
  setInterval(() => { if (keys.size) refresh(); }, POLL_MS);
  setInterval(() => { if (keys.size && !busy) paint(); }, FRAME_MS);
});
socket.addEventListener("close", () => process.exit(0));
socket.addEventListener("message", ({ data }) => {
  const e = JSON.parse(data);
  if (!e.action?.startsWith(PREFIX)) return;
  const kind = e.action.slice(PREFIX.length);
  if (!(kind in COMMANDS) && !(kind in BOTS)) return;
  if (e.event === "willAppear" && !e.payload.isInMultiAction) {
    const { column = 0, row = 0 } = e.payload.coordinates ?? {};
    keys.set(e.context, { kind, device: e.device, x: column, y: row, shown: null });
    refresh();
  } else if (e.event === "willDisappear") {
    stopHold(e.context);
    keys.delete(e.context);
  } else if (e.event === "keyDown") {
    if (kind in BOTS) return startBot(e.context, kind);
    press(e.context, kind);
    if (kind.startsWith("volume")) {
      stopHold(e.context);
      held.set(e.context, setTimeout(() =>
        held.set(e.context, setInterval(() => press(e.context, kind), REPEAT_MS)), HOLD_MS));
    }
  } else if (e.event === "keyUp") {
    stopHold(e.context);
  }
});
