// Board state, the HTTP API, and the live event stream.

export const state = {
  channels: new Map(), // name -> channel
  agents: new Map(), // name -> agent
  tasks: new Map(), // id -> task message
  locks: new Map(), // name -> lock
  messages: new Map(), // channel -> message[] (oldest first), only for loaded channels
  hasOlder: new Map(), // channel -> bool
  current: "general",
  me: localStorage.getItem("sb.me") || "owner",
  onlineWindow: 0, // seconds; both windows come from the server
  idleWindow: Infinity,
};

const listeners = new Set();

/** Subscribe to state changes. fn(kind, payload) */
export function subscribe(fn) {
  listeners.add(fn);
}

function emit(kind, payload) {
  for (const fn of listeners) fn(kind, payload);
}

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

export async function api(method, path, body) {
  let res;
  try {
    res = await fetch(path, {
      method,
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError("Cannot reach the Switchboard server. Check that it is running.", 0);
  }
  const data = await res.json().catch(() => ({}));
  if (res.status === 401) toLogin();
  if (!res.ok) throw new ApiError(data.error || `Request failed (${res.status})`, res.status);
  return data;
}

/** The session expired or was never there: go log in. */
function toLogin() {
  location.replace("/login");
}

export async function logout() {
  await fetch("/api/logout", { method: "POST" }).catch(() => {});
  toLogin();
}

// ---- loading ---------------------------------------------------------------

export async function loadState() {
  const data = await api("GET", "/api/state");
  const before = state.channels; // a live message may have overtaken this snapshot
  state.channels = new Map(
    data.channels.map((c) => [c.name, { ...c, last_id: Math.max(c.last_id || 0, before.get(c.name)?.last_id || 0) }]),
  );
  state.agents = new Map(data.agents.map((a) => [a.name, a]));
  state.tasks = new Map(data.tasks.map((t) => [t.id, t]));
  state.locks = new Map(data.locks.map((l) => [l.name, l]));
  state.onlineWindow = data.online_window;
  state.idleWindow = data.idle_window;
  emit("reset");
  return data.seq;
}

export async function loadChannel(name) {
  const data = await api("GET", `/api/messages?channel=${encodeURIComponent(name)}&limit=100`);
  state.messages.set(name, data.messages);
  state.hasOlder.set(name, data.messages.length === 100);
  emit("channel-loaded", name);
}

async function fetchOlder(name, limit) {
  const [oldest] = state.messages.get(name) || [];
  if (!oldest) return;
  const q = `channel=${encodeURIComponent(name)}&before=${oldest.id}&limit=${limit}`;
  const data = await api("GET", `/api/messages?${q}`);
  const list = state.messages.get(name); // live messages may have arrived meanwhile
  state.messages.set(name, [...data.messages.filter((m) => m.id < list[0].id), ...list]);
  state.hasOlder.set(name, data.messages.length === limit);
}

export async function loadOlder(name) {
  await fetchOlder(name, 100);
  emit("older-loaded", name);
}

const BACKFILL_PAGES = 4; // of 500 messages

/** Load older messages until `id` is among them, within BACKFILL_PAGES. */
export async function loadBackTo(name, id) {
  for (let page = 0; page < BACKFILL_PAGES; page++) {
    if (!state.hasOlder.get(name) || state.messages.get(name)[0].id <= id) return;
    await fetchOlder(name, 500);
  }
}

/** Fetch the newest messages of a loaded channel again and keep the older ones we have. */
export async function reloadChannel(name) {
  const before = state.messages.get(name) || [];
  const limit = Math.min(500, Math.max(100, before.length));
  const { messages } = await api("GET", `/api/messages?channel=${encodeURIComponent(name)}&limit=${limit}`);
  const whole = messages.length < limit;
  const joined = !whole && before.length > 0 && before[before.length - 1].id >= messages[0].id;
  const list = state.messages.get(name) || []; // live messages may have arrived meanwhile
  const newest = messages.length ? messages[messages.length - 1].id : 0;
  state.messages.set(name, [
    ...(joined ? list.filter((m) => m.id < messages[0].id) : []),
    ...messages,
    ...list.filter((m) => m.id > newest),
  ]);
  if (!joined) state.hasOlder.set(name, !whole);
}

/** Get up to date after the page was away: board state, current channel, a fresh event stream. */
export async function refresh() {
  await loadState();
  for (const name of [...state.messages.keys()]) {
    if (name !== state.current) state.messages.delete(name); // loaded again when opened
  }
  if (state.messages.has(state.current)) await reloadChannel(state.current);
}

// ---- live updates ------------------------------------------------------------

function upsertMessage(msg) {
  const list = state.messages.get(msg.channel);
  if (list) {
    const i = list.findIndex((m) => m.id === msg.id);
    if (i >= 0) list[i] = msg;
    else list.push(msg);
  }
  if (msg.kind === "task") state.tasks.set(msg.id, msg);
}

function bumpChannel(msg) {
  const ch = state.channels.get(msg.channel) || { name: msg.channel, topic: "", message_count: 0 };
  if (msg.id <= (ch.last_id || 0)) return; // replayed by the event stream, already counted
  ch.message_count = (ch.message_count || 0) + 1;
  ch.last_id = msg.id;
  ch.last_at = msg.created_at;
  state.channels.set(msg.channel, ch);
}

const handlers = {
  message(msg) {
    upsertMessage(msg);
    bumpChannel(msg);
    emit("message", msg);
  },
  message_update(msg) {
    upsertMessage(msg);
    emit("message-update", msg);
  },
  agent(agent) {
    state.agents.set(agent.name, agent);
    emit("agents");
  },
  channel(ch) {
    state.channels.set(ch.name, { ...state.channels.get(ch.name), ...ch });
    emit("channels");
  },
  lock(lock) {
    if (lock.released) state.locks.delete(lock.name);
    else state.locks.set(lock.name, lock);
    emit("locks");
  },
};

let source;
let lastSeq = 0;

/** Open the SSE stream; reconnects on its own and resyncs when it fell too far behind. */
export function connect(seq) {
  source?.close();
  lastSeq = seq;
  source = new EventSource(`/api/events?since=${seq}`);
  source.addEventListener("open", () => emit("connection", "live"));
  source.addEventListener("error", () => emit("connection", "down"));
  for (const [kind, fn] of Object.entries(handlers)) {
    source.addEventListener(kind, (e) => {
      lastSeq = Number(e.lastEventId) || lastSeq;
      fn(JSON.parse(e.data));
    });
  }
  source.addEventListener("resync", (e) => {
    lastSeq = Number(e.lastEventId) || 0;
    emit("resync");
  });
}

/** Replace a stream that may have died unnoticed (sleep, network change); nothing is missed. */
export function reconnect() {
  connect(lastSeq);
}

// ---- actions -------------------------------------------------------------------

export function setMe(name) {
  state.me = name;
  localStorage.setItem("sb.me", name);
  emit("me");
}

/** Upload one image file; resolves to its board URL (/uploads/...). */
export async function upload(file) {
  let res;
  try {
    res = await fetch("/api/uploads", { method: "POST", headers: { "Content-Type": file.type }, body: file });
  } catch {
    throw new ApiError("Cannot reach the Switchboard server. Check that it is running.", 0);
  }
  const data = await res.json().catch(() => ({}));
  if (res.status === 401) toLogin();
  if (!res.ok) throw new ApiError(data.error || `Upload failed (${res.status})`, res.status);
  return data.url;
}

export function post({ body, kind, replyTo, assignee, images = [] }) {
  return api("POST", "/api/messages", {
    author: state.me,
    channel: state.current,
    body,
    kind,
    meta: images.length ? { images } : undefined,
    reply_to: replyTo ?? undefined,
    assignee: assignee || undefined,
    human: true,
    machine: "browser",
  });
}

export function taskAction(id, action, note = "") {
  return api("POST", `/api/tasks/${id}/${action}`, { agent: state.me, note, machine: "browser" });
}

export function setTopic(channel, topic) {
  return api("POST", `/api/channels/${encodeURIComponent(channel)}`, { agent: state.me, topic });
}

export function releaseLock(name) {
  const q = new URLSearchParams({ agent: state.me, force: "1" });
  return api("DELETE", `/api/locks/${encodeURIComponent(name)}?${q}`);
}

export function findMessage(id) {
  for (const list of state.messages.values()) {
    const m = list.find((x) => x.id === id);
    if (m) return m;
  }
  return state.tasks.get(id);
}
