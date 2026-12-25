// What has been read, per channel. `seen` holds the newest message id this browser has shown;
// everything newer that somebody else wrote is unread.

import { state, api } from "./store.js";

const KEY = "sb.seen";
const PAGE = 100;
const MAX_PAGES = 5; // per channel; a longer backlog counts as "500+"

const seen = load();
const unread = new Map(); // channel -> { n, more, mention, first, last }

function load() {
  return JSON.parse(localStorage.getItem(KEY) || "{}");
}

function mergeStored() {
  for (const [name, id] of Object.entries(load())) seen[name] = Math.max(id, seen[name] || 0);
}

/** Another tab may have read further meanwhile, so never write a position back down. */
function save() {
  mergeStored();
  localStorage.setItem(KEY, JSON.stringify(seen));
}

const seenId = (name) => seen[name] || 0;
const isUnread = (name, msg) => msg.id > seenId(name) && msg.author !== state.me;

function mentionsMe(msg) {
  return msg.mentions.includes(state.me) || msg.mentions.includes("all");
}

function store(name, msgs, more = false) {
  if (!msgs.length) {
    unread.delete(name);
    return;
  }
  unread.set(name, {
    n: msgs.length,
    more,
    mention: msgs.some(mentionsMe),
    first: msgs[0].id,
    last: msgs[msgs.length - 1].id,
  });
}

/** The loaded messages of a channel, if they reach back to everything unread in it. */
function coveringList(name) {
  const list = state.messages.get(name);
  if (!list) return null;
  return !state.hasOlder.get(name) || (list.length && list[0].id <= seenId(name)) ? list : null;
}

function recount(name) {
  const list = coveringList(name);
  if (list) store(name, list.filter((m) => isUnread(name, m)));
  else if ((unread.get(name)?.last || 0) <= seenId(name)) unread.delete(name);
}

async function scanChannel(ch) {
  const found = [];
  let after = seenId(ch.name);
  let page = 0;
  // ch.last_id grows while live messages arrive, so this also catches those.
  while (after < (state.channels.get(ch.name)?.last_id || 0) && page++ < MAX_PAGES) {
    const q = `channel=${encodeURIComponent(ch.name)}&after=${after}&limit=${PAGE}`;
    const { messages } = await api("GET", `/api/messages?${q}`);
    if (!messages.length) break;
    found.push(...messages);
    after = messages[messages.length - 1].id;
  }
  const more = after < (state.channels.get(ch.name)?.last_id || 0);
  store(ch.name, found.filter((m) => isUnread(ch.name, m)), more);
}

/** Work out what is unread in every channel. Call after loading the board state. */
export async function scan() {
  if (localStorage.getItem(KEY) === null) {
    // First visit in this browser: there is no "since you left", so start from here.
    for (const ch of state.channels.values()) if (ch.last_id) seen[ch.name] = ch.last_id;
    save();
  }
  const behind = [];
  for (const ch of state.channels.values()) {
    if ((ch.last_id || 0) > seenId(ch.name)) behind.push(ch);
    else unread.delete(ch.name);
  }
  await Promise.all(behind.map(scanChannel));
}

/** Count one live message. */
export function add(msg) {
  const name = msg.channel;
  if (coveringList(name)) {
    recount(name);
    return;
  }
  const u = unread.get(name);
  if (!isUnread(name, msg) || msg.id <= (u?.last || 0)) return;
  unread.set(name, {
    n: (u?.n || 0) + 1,
    more: u?.more || false,
    mention: u?.mention || mentionsMe(msg),
    first: u?.first || msg.id,
    last: msg.id,
  });
}

/** Everything up to `id` has been shown. Returns whether that is news. */
export function advance(name, id) {
  if (id <= seenId(name)) return false;
  seen[name] = id;
  save();
  recount(name);
  return true;
}

/** Call `fn` after another tab of this browser read something. */
export function onReadElsewhere(fn) {
  window.addEventListener("storage", (e) => {
    if (e.key !== KEY || !e.newValue) return;
    mergeStored();
    for (const name of [...unread.keys()]) recount(name);
    fn();
  });
}

export const get = (name) => unread.get(name);

/** First unread message of a channel among the loaded ones, or null. */
export function firstLoaded(name) {
  return state.messages.get(name)?.find((m) => isUnread(name, m))?.id ?? null;
}

/** The channel holding the oldest unread message; `after`: only count channels with news since. */
export function oldestChannel(after = 0) {
  let best = null;
  for (const [name, u] of unread) {
    if (u.last > after && (!best || u.first < unread.get(best).first)) best = name;
  }
  return best;
}

export function total() {
  let n = 0;
  for (const u of unread.values()) n += u.n;
  return n;
}
