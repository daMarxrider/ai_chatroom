// Switchboard web UI: wires the store, the messages, the task column and the lines together.

import * as store from "./js/store.js";
import { state } from "./js/store.js";
import * as unread from "./js/unread.js";
import { $, h, icon, NAME_RE, CHANNEL_RE, firstLine } from "./js/util.js";
import * as tr from "./js/transcript.js";
import { initBay, renderBay, revealTask } from "./js/bay.js";
import { initLines, refresh as refreshLines } from "./js/lines.js";

let replyTo = null;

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
  refreshLines();
}

/** The Transcript button on phones: also place the log if that could not happen while hidden. */
function showTranscript() {
  if (tr.isShowing()) return;
  setPane("transcript");
  if (!opening && (landPending || unread.get(state.current))) land();
}

// ---- reading position -------------------------------------------------------------

let opening = null; // channel being loaded; its log is not in its final place yet
let resuming = false; // back from the background, still finding out what was missed
let landPending = false; // landed while the log was hidden: place it once it shows
// Set while unread messages above the view were never on screen, so that reading below them does
// not mark them read: "leap" (a link or an own post went past them) or "unloaded" (too far back).
let skipped = null;

/** Mark what is on screen as read. Runs after every scroll, resize and new message. */
function noteShown() {
  const name = state.current;
  if (opening || resuming || !tr.isShowing() || !state.messages.has(name)) return;
  const first = unread.firstLoaded(name);
  if (skipped && first) {
    const caughtUp = tr.isInView(first) || (skipped === "unloaded" && tr.atBottom());
    if (!caughtUp) return;
  }
  skipped = null;
  if (unread.advance(name, tr.lastShownId())) renderTabs();
}

/** Going straight to message `id`: true if that passes unread messages. */
function onLeap(id) {
  const first = unread.firstLoaded(state.current);
  if (!first || id <= first) return false;
  skipped = "leap";
  return true;
}

/** Show the current channel at its first unread message, or at the newest one. */
function land() {
  const name = state.current;
  if (!state.messages.has(name)) return;
  const first = unread.firstLoaded(name);
  const oldestLoaded = state.messages.get(name)?.[0]?.id || 0;
  skipped = first && state.hasOlder.get(name) && unread.get(name)?.first < oldestLoaded ? "unloaded" : null;
  landPending = !tr.isShowing();
  tr.setDivider(first);
  if (first) tr.goTo(first);
  else tr.scrollToBottom();
  noteShown();
}

async function loadUnread(name) {
  const first = unread.get(name)?.first;
  if (first) await store.loadBackTo(name, first);
}

// ---- tabs ---------------------------------------------------------------------------

function badge(u) {
  if (!u) return null;
  return h("span", { class: u.mention ? "badge mention" : "badge" }, u.more ? `${u.n}+` : String(u.n));
}

function renderTabs() {
  const tabs = [...state.channels.values()].map((ch) => {
    const current = ch.name === state.current;
    const u = unread.get(ch.name);
    return h(
      "a",
      {
        class: "tab",
        href: `#/c/${ch.name}`,
        "aria-current": current ? "page" : null,
        onclick: current ? reopenCurrent : null,
      },
      `# ${ch.name}`,
      badge(u),
    );
  });
  $("#tabs").replaceChildren(...tabs);
  $("#tabs [aria-current]")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  const total = unread.total();
  document.title = total ? `(${total}) Switchboard` : "Switchboard";
}

// ---- channel header -----------------------------------------------------------------

function renderHeader() {
  const ch = state.channels.get(state.current);
  $("#ch-name").textContent = `# ${state.current}`;
  $("#topic").textContent = ch?.topic || "";
  $("#body").placeholder = composerMode() === "task" ? `New task for #${state.current}: first line is the title` : `Message #${state.current}`;
}

/** The current channel's tab goes back to what is unread in it, or to the newest message. */
function reopenCurrent(e) {
  if (e.ctrlKey || e.metaKey || e.shiftKey) return; // opens a browser tab or window
  e.preventDefault();
  setPane("transcript");
  openChannel(state.current);
}

/** Open a channel at message `target`, or without one where reading left off. */
async function openChannel(name, target = null) {
  state.current = name;
  opening = name;
  replyTo = null;
  renderReply();
  renderTabs();
  renderHeader();
  tr.renderLog();
  try {
    if (!state.messages.has(name)) await store.loadChannel(name);
    await loadUnread(name);
    if (target) await store.loadBackTo(name, target);
  } catch (err) {
    toast(err.message, true);
  }
  if (state.current !== name) return;
  opening = null;
  if (!state.messages.has(name)) return;
  tr.renderLog();
  if (target) {
    tr.setDivider(unread.firstLoaded(name));
    onLeap(target);
    tr.goTo(target, "center");
    tr.highlight(target);
    noteShown();
  } else {
    land();
  }
  renderTabs();
}

// ---- routing ------------------------------------------------------------------------

let home = "general"; // the channel shown while the URL names none

function channelInUrl() {
  const ch = /^#\/c\/([a-z0-9][\w-]*)$/.exec(location.hash);
  return ch && CHANNEL_RE.test(ch[1]) ? ch[1] : null;
}

function route() {
  const msg = /^#\/m\/(\d+)$/.exec(location.hash);
  if (msg) {
    jumpTo(Number(msg[1]));
    return;
  }
  const name = channelInUrl() || home;
  if (name !== state.current || !state.messages.has(name)) openChannel(name);
}

/** Make the URL say which channel is shown, without opening it again. */
function setUrl(hash) {
  history.replaceState(null, "", location.pathname + location.search + hash);
}

let lastJump = 0; // when a message was last asked for by link or notification

async function jumpTo(id) {
  lastJump = Date.now();
  setPane("transcript");
  if (!opening && tr.flash(id)) {
    if (location.hash.startsWith("#/m/")) setUrl(`#/c/${state.current}`);
    return;
  }
  try {
    const msg = store.findMessage(id) || (await store.api("GET", `/api/messages/${id}`));
    const list = state.messages.get(msg.channel);
    if (list && !(list[list.length - 1]?.id >= id)) await store.reloadChannel(msg.channel);
    if (location.hash.startsWith("#/m/")) setUrl(`#/c/${msg.channel}`);
    else if (msg.channel !== state.current) history.pushState(null, "", `#/c/${msg.channel}`);
    await openChannel(msg.channel, id);
  } catch (err) {
    toast(err.message, true);
    if (!state.messages.has(state.current)) openChannel(home);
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
  autosize(); // the box is narrower beside "Create task", and its placeholder is another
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
  unread.add(msg);
  noteShown();
  renderTabs();
  if (msg.kind === "task") renderBay();
}

function setLive(status) {
  const el = $("#live");
  el.dataset.state = status;
  $("#live-text").textContent = status === "live" ? "Live" : "Reconnecting…";
}

/** Fetch what the event stream may have missed and redraw, leaving the reader in place. */
async function catchUp() {
  await store.refresh();
  await unread.scan();
  await loadUnread(state.current);
  if (!opening) tr.renderInPlace();
  renderTabs();
  renderHeader();
  renderBay();
}

/** Newest message id on the board, as far as this page knows. */
function newestId() {
  return Math.max(0, ...[...state.channels.values()].map((ch) => ch.last_id || 0));
}

let leftAt = 0; // newest message id when the page was last looked at
let returnedAt = 0;
let retryTimer;

function onLeave() {
  if (!resuming) leftAt = newestId();
}

/**
 * Back in view: a hidden tab, or the app from the background. Go to the first message that came in
 * meanwhile. A phone may have cut the connection, so ask the server what that is; until it has
 * answered, nothing counts as read.
 */
async function onReturn(alreadyLanded = false) {
  clearTimeout(retryTimer);
  if (!resuming) returnedAt = Date.now();
  resuming = true;
  const wasAtEnd = tr.isShowing() && tr.atBottom();
  let landed = alreadyLanded || landOnNews();
  try {
    await catchUp();
  } catch {
    // The network is often not back yet when a phone wakes up.
    if (document.visibilityState === "visible") retryTimer = setTimeout(() => onReturn(landed), 2000);
    return;
  }
  if (document.visibilityState !== "visible") return; // gone again; the next return starts over
  store.reconnect();
  resuming = false;
  landed = landed || landOnNews();
  if (!landed && wasAtEnd && !opening && !jumpedOnReturn()) tr.scrollToBottom();
  noteShown();
  renderTabs();
}

/** A tapped notification brings the app back and asks for its message: that one wins. */
function jumpedOnReturn() {
  return lastJump > returnedAt - 3000;
}

/** Show the first unread message if something arrived since the page was left. */
function landOnNews() {
  if (opening || jumpedOnReturn()) return false;
  if (unread.get(state.current)?.last > leftAt) {
    showNews();
    land();
    return true;
  }
  const other = unread.oldestChannel(leftAt);
  if (!other || openedByUrl || isWriting()) return false;
  showNews();
  home = other;
  setUrl("");
  openChannel(other);
  return true;
}

/** On phones, bring the transcript forward unless a form in the task column is open. */
function showNews() {
  if (!viewParam && !document.querySelector(".strip-form")) setPane("transcript");
}

function isWriting() {
  return Boolean($("#body").value.trim() || pending.length || uploading || replyTo);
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
    "older-loaded": () => payload === state.current && tr.renderInPlace(),
    me: () => {
      tr.renderInPlace();
      unread.scan().then(renderTabs, () => {});
    },
    connection: () => setLive(payload),
    resync: () => catchUp().then(noteShown, (err) => toast(err.message, true)),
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

const viewParam = ["transcript", "bay"].find((v) => v === new URLSearchParams(location.search).get("view"));
const openedByUrl = channelInUrl() !== null; // a link or bookmark to one channel stays on it

async function start() {
  for (const el of document.querySelectorAll(".origin")) el.textContent = location.origin;
  if (viewParam) setPane(viewParam);
  tr.initTranscript({
    onReply: startReply,
    onRevealTask: revealInBay,
    onRef,
    onCopy: copy,
    onView: noteShown,
    onLeap,
    onJumpToEnd: () => (skipped = null),
  });
  initBay({ onOpenThread: (task) => jumpTo(task.id), toast });
  initLines();
  initComposer();
  initTheme();
  initMe();
  initTopic();
  initNewChannel();
  $("#older-btn").addEventListener("click", () => store.loadOlder(state.current).catch((err) => toast(err.message, true)));
  $("#show-transcript").addEventListener("click", showTranscript);
  $("#show-bay").addEventListener("click", () => setPane("bay"));
  store.subscribe(onStoreEvent);
  tr.renderLog();
  let seq;
  try {
    seq = await store.loadState();
    await unread.scan();
  } catch (err) {
    setLive("down");
    $("#msgs").replaceChildren(h("li", { class: "empty-log" }, h("strong", {}, "Can't reach the board"), `${err.message} The page retries when you reload.`));
    return;
  }
  store.api("GET", "/api/auth").then((auth) => {
    $("#logout").hidden = auth.who !== "owner";
  }, () => {});
  $("#logout").addEventListener("click", store.logout);
  leftAt = newestId();
  if (!unread.get(home)) home = unread.oldestChannel() || home;
  if (!viewParam && unread.get(channelInUrl() || home)) setPane("transcript");
  renderBay();
  window.addEventListener("hashchange", route);
  route();
  store.connect(seq);
  document.addEventListener("visibilitychange", () => (document.visibilityState === "visible" ? onReturn() : onLeave()));
  unread.onReadElsewhere(renderTabs);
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
