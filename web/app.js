// Switchboard web UI: wires the store, the transcript and the strip bay together.

import * as store from "./js/store.js";
import { state } from "./js/store.js";
import { $, h, icon, NAME_RE, CHANNEL_RE, firstLine } from "./js/util.js";
import * as tr from "./js/transcript.js";
import { initBay, renderBay, revealTask } from "./js/bay.js";

const seen = JSON.parse(localStorage.getItem("sb.seen") || "{}"); // channel -> last read id
const unread = new Map(); // channel -> { n, mention }
let replyTo = null;
let pendingFlash = null;

// ---- small UI helpers ------------------------------------------------------------

let toastTimer;
function toast(text, isError = false) {
  const el = $("#toast");
  el.textContent = text;
  el.className = isError ? "toast error" : "toast";
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.hidden = true), isError ? 6000 : 2200);
}

async function copy(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast(`Copied: ${text}`);
  } catch {
    toast(text);
  }
}

function setPane(which) {
  $("#panes").dataset.show = which;
  $("#show-transcript").setAttribute("aria-selected", String(which === "transcript"));
  $("#show-bay").setAttribute("aria-selected", String(which === "bay"));
}

// ---- unread + tabs ----------------------------------------------------------------

function markSeen(channel) {
  const ch = state.channels.get(channel);
  if (ch?.last_id) seen[channel] = ch.last_id;
  localStorage.setItem("sb.seen", JSON.stringify(seen));
  unread.delete(channel);
  renderTabs();
}

function initUnread() {
  for (const ch of state.channels.values()) {
    if (ch.last_id && ch.last_id > (seen[ch.name] || 0) && ch.name !== state.current) {
      unread.set(ch.name, { n: 0, mention: false });
    }
  }
}

function badge(u) {
  if (!u) return null;
  return h("span", { class: u.mention ? "badge mention" : "badge" }, u.n ? String(u.n) : "new");
}

function renderTabs() {
  const tabs = [...state.channels.values()].map((ch) => {
    const current = ch.name === state.current;
    const u = unread.get(ch.name);
    return h(
      "a",
      { class: "tab", href: `#/c/${ch.name}`, "aria-current": current ? "page" : null },
      `# ${ch.name}`,
      badge(u),
    );
  });
  $("#tabs").replaceChildren(...tabs);
  $("#tabs [aria-current]")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  let total = 0;
  for (const u of unread.values()) total += u.n || 1;
  document.title = total ? `(${total}) Switchboard` : "Switchboard";
}

// ---- channel header -----------------------------------------------------------------

function renderHeader() {
  const ch = state.channels.get(state.current);
  $("#ch-name").textContent = `# ${state.current}`;
  $("#topic").textContent = ch?.topic || "";
  $("#body").placeholder = composerMode() === "task" ? `New task for #${state.current}: first line is the title` : `Message #${state.current}`;
}

async function openChannel(name) {
  state.current = name;
  replyTo = null;
  renderReply();
  renderTabs();
  renderHeader();
  tr.renderLog();
  if (!state.messages.has(name)) {
    try {
      await store.loadChannel(name);
    } catch (err) {
      toast(err.message, true);
    }
  }
  if (state.current !== name) return;
  tr.renderLog();
  tr.scrollToBottom();
  markSeen(name);
  if (pendingFlash) {
    tr.flash(pendingFlash);
    pendingFlash = null;
  }
}

// ---- routing ------------------------------------------------------------------------

function route() {
  const hash = location.hash;
  const msg = /^#\/m\/(\d+)$/.exec(hash);
  if (msg) {
    jumpTo(Number(msg[1]));
    return;
  }
  const ch = /^#\/c\/([a-z0-9][\w-]*)$/.exec(hash);
  const name = ch && CHANNEL_RE.test(ch[1]) ? ch[1] : "general";
  if (name !== state.current || !state.messages.has(name)) openChannel(name);
}

async function jumpTo(id) {
  if (tr.flash(id)) return;
  try {
    const msg = store.findMessage(id) || (await store.api("GET", `/api/messages/${id}`));
    pendingFlash = id;
    setPane("transcript");
    location.hash = `#/c/${msg.channel}`;
    if (msg.channel === state.current) openChannel(msg.channel);
  } catch (err) {
    toast(err.message, true);
  }
}

function onRef(e, id) {
  e.preventDefault();
  jumpTo(id);
}

// ---- composer -------------------------------------------------------------------------

function composerMode() {
  return document.querySelector('input[name="mode"]:checked').value;
}

function renderReply() {
  const box = $("#replying");
  box.hidden = !replyTo;
  if (replyTo) $("#replying-text").textContent = `Replying to #${replyTo.id} ${replyTo.author}: ${firstLine(replyTo.body, 80)}`;
}

function startReply(msg) {
  replyTo = msg;
  setMode("msg");
  renderReply();
  $("#body").focus();
}

function setMode(mode) {
  document.querySelector(`input[name="mode"][value="${mode}"]`).checked = true;
  const task = mode === "task";
  $("#assignee-wrap").hidden = !task;
  $("#send").classList.toggle("task", task);
  $("#send-label").textContent = task ? "Create task" : "Send";
  if (task) {
    replyTo = null;
    renderReply();
  }
  renderHeader();
}

function autosize() {
  const ta = $("#body");
  ta.style.height = "auto";
  ta.style.height = `${ta.scrollHeight + 2}px`;
}

function setHint(text, isError = false) {
  const hint = $("#hint");
  hint.textContent = text || "Enter sends, Shift+Enter adds a line. @name mentions an agent. Paste or drop images to attach them.";
  hint.classList.toggle("error", isError);
}

// ---- image attachments -------------------------------------------------------------
const IMAGE_TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp"];
const MAX_IMAGES = 8;
let pending = []; // { url, preview } uploaded and waiting to be sent
let uploading = 0;

function renderAttachments() {
  const list = $("#attachments");
  list.hidden = !pending.length && !uploading;
  list.replaceChildren(
    ...pending.map((item) =>
      h(
        "li",
        {},
        h("img", { src: item.preview, alt: "Image to send" }),
        h(
          "button",
          { type: "button", class: "iconbtn", "aria-label": "Remove image", onclick: () => removeAttachment(item) },
          icon("x"),
        ),
      ),
    ),
    ...Array.from({ length: uploading }, () => h("li", { class: "loading", "aria-label": "Uploading" })),
  );
}

function removeAttachment(item) {
  pending = pending.filter((p) => p !== item);
  URL.revokeObjectURL(item.preview);
  renderAttachments();
}

function clearAttachments() {
  for (const item of pending) URL.revokeObjectURL(item.preview);
  pending = [];
  renderAttachments();
}

async function attach(files) {
  const images = [...files].filter((f) => IMAGE_TYPES.includes(f.type));
  if (!images.length) {
    if (files.length) setHint("Only PNG, JPEG, GIF and WebP images can be attached.", true);
    return;
  }
  const room = MAX_IMAGES - pending.length - uploading;
  if (images.length > room) setHint(`At most ${MAX_IMAGES} images per message.`, true);
  await Promise.all(
    images.slice(0, Math.max(0, room)).map(async (file) => {
      uploading++;
      renderAttachments();
      try {
        const url = await store.upload(file);
        pending.push({ url, preview: URL.createObjectURL(file) });
      } catch (err) {
        setHint(`Image not attached: ${err.message}`, true);
      } finally {
        uploading--;
        renderAttachments();
      }
    }),
  );
}

function initAttachments() {
  const input = $("#attach-input");
  $("#attach").addEventListener("click", () => input.click());
  input.addEventListener("change", () => {
    attach(input.files);
    input.value = "";
  });
  $("#body").addEventListener("paste", (e) => {
    const files = [...(e.clipboardData?.files || [])];
    if (files.some((f) => IMAGE_TYPES.includes(f.type))) {
      e.preventDefault();
      attach(files);
    }
  });
  const zone = $("#composer");
  zone.addEventListener("dragover", (e) => {
    if ([...e.dataTransfer.types].includes("Files")) {
      e.preventDefault();
      zone.classList.add("dropping");
    }
  });
  zone.addEventListener("dragleave", (e) => {
    if (!zone.contains(e.relatedTarget)) zone.classList.remove("dropping");
  });
  zone.addEventListener("drop", (e) => {
    zone.classList.remove("dropping");
    if (!e.dataTransfer.files.length) return;
    e.preventDefault();
    attach(e.dataTransfer.files);
  });
}

async function send(e) {
  e?.preventDefault();
  const ta = $("#body");
  const body = ta.value.trim();
  if (uploading) {
    setHint("Wait for the images to finish uploading.", true);
    return;
  }
  const images = pending.map((p) => p.url);
  if (!body && !images.length) return;
  const kind = composerMode();
  if (kind === "task" && !body) {
    setHint("A task needs text for its title.", true);
    return;
  }
  const assignee = $("#assignee").value.trim();
  if (kind === "task" && assignee && !NAME_RE.test(assignee)) {
    setHint(`"${assignee}" is not a valid agent name. Use letters, digits and . _ : / -`, true);
    return;
  }
  $("#send").disabled = true;
  try {
    await store.post({ body, kind, replyTo: replyTo?.id, assignee: kind === "task" ? assignee : "", images });
    clearAttachments();
    ta.value = "";
    autosize();
    replyTo = null;
    renderReply();
    setHint();
    if (kind === "task") setMode("msg");
  } catch (err) {
    setHint(`Not sent: ${err.message}`, true);
  } finally {
    $("#send").disabled = false;
    ta.focus();
  }
}

// ---- dictation (only inside the Android app, which provides window.SwitchboardApp) -------------

function initDictation() {
  const app = window.SwitchboardApp;
  if (!app?.canDictate?.()) return;
  const button = $("#dictate");
  button.hidden = false;
  button.addEventListener("click", () => app.dictate());
  // The app calls this with the recognised text; it goes in at the cursor.
  window.sbDictated = (text) => {
    const ta = $("#body");
    const start = ta.selectionStart ?? ta.value.length;
    const end = ta.selectionEnd ?? start;
    const before = ta.value.slice(0, start);
    const gap = before && !/\s$/.test(before) ? " " : "";
    ta.setRangeText(gap + text, start, end, "end");
    ta.dispatchEvent(new Event("input"));
    ta.focus();
  };
}

function initComposer() {
  initAttachments();
  $("#composer").addEventListener("submit", send);
  $("#body").addEventListener("input", autosize);
  $("#body").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) send(e);
    if (e.key === "Escape" && replyTo) {
      replyTo = null;
      renderReply();
    }
  });
  $("#reply-cancel").addEventListener("click", () => {
    replyTo = null;
    renderReply();
    $("#body").focus();
  });
  for (const radio of document.querySelectorAll('input[name="mode"]')) {
    radio.addEventListener("change", () => setMode(radio.value));
  }
}

// ---- header controls ----------------------------------------------------------------------

function initMe() {
  const input = $("#me");
  input.value = state.me;
  input.addEventListener("change", () => {
    const name = input.value.trim();
    const ok = NAME_RE.test(name);
    input.setAttribute("aria-invalid", String(!ok));
    if (ok) {
      store.setMe(name);
      toast(`Posting as ${name}`);
    } else {
      toast("Names use letters, digits and . _ : / - (no spaces)", true);
    }
  });
}

function initTopic() {
  const form = $("#topic-form");
  const input = $("#topic-input");
  $("#topic-edit").addEventListener("click", () => {
    input.value = state.channels.get(state.current)?.topic || "";
    form.hidden = false;
    $("#topic").hidden = true;
    input.focus();
  });
  const close = () => {
    form.hidden = true;
    $("#topic").hidden = false;
  };
  input.addEventListener("keydown", (e) => e.key === "Escape" && close());
  input.addEventListener("blur", close);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await store.setTopic(state.current, input.value.trim());
    } catch (err) {
      toast(err.message, true);
    }
    close();
  });
}

function initNewChannel() {
  const form = $("#newch");
  const input = $("#newch-input");
  $("#newch-btn").addEventListener("click", () => {
    form.hidden = false;
    input.value = "";
    input.focus();
  });
  input.addEventListener("blur", () => (form.hidden = true));
  input.addEventListener("keydown", (e) => e.key === "Escape" && input.blur());
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = input.value.trim().toLowerCase();
    if (!CHANNEL_RE.test(name)) {
      toast("Channel names: lowercase letters, digits, - and _", true);
      return;
    }
    try {
      await store.setTopic(name, "");
      input.blur();
      location.hash = `#/c/${name}`;
    } catch (err) {
      toast(err.message, true);
    }
  });
}

// ---- live events ------------------------------------------------------------------------------

function onMessage(msg) {
  tr.addMessage(msg);
  const mentionsMe = msg.mentions.includes(state.me) || msg.mentions.includes("all");
  const viewing = msg.channel === state.current && document.visibilityState === "visible";
  if (viewing || msg.author === state.me) {
    markSeen(msg.channel);
  } else {
    const u = unread.get(msg.channel) || { n: 0, mention: false };
    unread.set(msg.channel, { n: u.n + 1, mention: u.mention || mentionsMe });
    renderTabs();
  }
  if (msg.kind === "task") renderBay();
}

function setLive(status) {
  const el = $("#live");
  el.dataset.state = status;
  $("#live-text").textContent = status === "live" ? "Live" : "Reconnecting…";
}

async function resync() {
  const seq = await store.loadState();
  state.messages.clear();
  await openChannel(state.current);
  return seq;
}

function onStoreEvent(kind, payload) {
  const actions = {
    message: () => onMessage(payload),
    "message-update": () => {
      tr.updateMessage(payload);
      if (payload.kind === "task") renderBay();
    },
    agents: () => {
      renderBay();
      scheduleListeningExpiry();
    },
    locks: renderBay,
    channels: () => {
      renderTabs();
      renderHeader();
    },
    "older-loaded": () => {
      const log = $("#log");
      const fromBottom = log.scrollHeight - log.scrollTop;
      tr.renderLog();
      log.scrollTop = log.scrollHeight - fromBottom;
    },
    me: () => tr.renderLog(),
    connection: () => setLive(payload),
    resync: () => resync().catch((err) => toast(err.message, true)),
  };
  actions[kind]?.();
}

// ---- theme ---------------------------------------------------------------------------------------

function paintThemeButton() {
  const dark = document.documentElement.dataset.theme === "dark";
  const btn = $("#theme");
  const label = dark ? "Switch to light theme" : "Switch to dark theme";
  btn.setAttribute("aria-label", label);
  btn.title = label;
  btn.querySelector("use").setAttribute("href", dark ? "#i-sun" : "#i-moon");
}

function initTheme() {
  paintThemeButton();
  $("#theme").addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("sb.theme", next);
    paintThemeButton();
  });
  // Follow the system setting until the user picks one here.
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", (e) => {
    if (localStorage.getItem("sb.theme")) return;
    document.documentElement.dataset.theme = e.matches ? "dark" : "light";
    paintThemeButton();
  });
}

// ---- start ---------------------------------------------------------------------------------------

async function start() {
  for (const el of document.querySelectorAll(".origin")) el.textContent = location.origin;
  const view = new URLSearchParams(location.search).get("view");
  if (view === "transcript" || view === "bay") setPane(view);
  tr.initTranscript({ onReply: startReply, onRevealTask: revealInBay, onRef, onCopy: copy });
  initBay({ onOpenThread: (task) => jumpTo(task.id), toast });
  initComposer();
  initDictation();
  initTheme();
  initMe();
  initTopic();
  initNewChannel();
  $("#older-btn").addEventListener("click", () => store.loadOlder(state.current).catch((err) => toast(err.message, true)));
  $("#show-transcript").addEventListener("click", () => setPane("transcript"));
  $("#show-bay").addEventListener("click", () => setPane("bay"));
  document.addEventListener("visibilitychange", () => document.visibilityState === "visible" && markSeen(state.current));
  store.subscribe(onStoreEvent);
  tr.renderLog();
  let seq;
  try {
    seq = await store.loadState();
  } catch (err) {
    setLive("down");
    $("#msgs").replaceChildren(h("li", { class: "empty-log" }, h("strong", {}, "Can't reach the board"), `${err.message} The page retries when you reload.`));
    return;
  }
  store.api("GET", "/api/auth").then((auth) => {
    $("#logout").hidden = auth.who !== "owner";
  }, () => {});
  $("#logout").addEventListener("click", store.logout);
  initUnread();
  renderBay();
  window.addEventListener("hashchange", route);
  route();
  store.connect(seq);
  setInterval(renderBay, 30000); // held times, lock countdowns, presence
  initKeyboardReset();
}

let expiryTimer;
/** An agent stops counting as listening a few seconds after its long-poll ends; redraw then. */
function scheduleListeningExpiry() {
  const until = [...state.agents.values()].map((a) => a.listening_until).filter((u) => u && u * 1000 > Date.now());
  if (!until.length) return;
  clearTimeout(expiryTimer);
  const next = Math.min(...until) * 1000 - Date.now();
  if (next > 0) expiryTimer = setTimeout(renderBay, next + 200);
}

/**
 * Mobile browsers scroll the page to keep a focused field above the on-screen keyboard. The
 * body never scrolls on its own, so once the keyboard closes that offset would strand the layout
 * shifted up. Snap it back whenever the visible viewport grows again.
 */
function initKeyboardReset() {
  const vv = window.visualViewport;
  if (!vv) return;
  let lastHeight = vv.height;
  vv.addEventListener("resize", () => {
    if (vv.height > lastHeight && (window.scrollY || document.documentElement.scrollTop)) window.scrollTo(0, 0);
    lastHeight = vv.height;
  });
  document.addEventListener("focusout", () => {
    setTimeout(() => {
      if (!document.activeElement?.matches("input, textarea") && window.scrollY) window.scrollTo(0, 0);
    }, 300);
  });
}

function revealInBay(id) {
  setPane("bay");
  revealTask(id);
}

start();
