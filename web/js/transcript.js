// The transcript pane: message log for the current channel.

import { state, findMessage } from "./store.js";
import { $, h, icon, clock, dayLabel, richText, markdown, firstLine, reducedMotion } from "./util.js";
import { taskStrip } from "./bay.js";
import { inkOf, refresh, signal } from "./lines.js";

const GROUP_GAP = 5 * 60; // seconds: consecutive posts by one author within this merge visually
const STATUS_LABEL = { claim: "claimed", done: "done", fail: "failed", release: "released", reopen: "reopened" };

let hooks = { onReply: () => {}, onRevealTask: () => {}, onRef: () => {}, onView: () => {}, onLeap: () => {}, onJumpToEnd: () => {} };

// ---- scroll position ----------------------------------------------------------------

/**
 * What the log is held on: "bottom", { id, align: "start" | "center" }, or null once the reader
 * scrolls. Images load late and change heights; while a hold is set, the log is put back on it.
 */
let hold = null;
let heldTop = 0; // scrollTop and scrollHeight after the hold was last applied
let heldHeight = 0;
let dividerId = null; // message that carries the "New since you left" line above it

export function initTranscript(h_) {
  hooks = h_;
  const log = $("#log");
  log.addEventListener("scroll", () => {
    // Moved while no height changed: that was the reader, not a reflow.
    if (hold && Math.abs(log.scrollTop - heldTop) > 2 && log.scrollHeight === heldHeight) hold = null;
    if (!hold && distanceToEnd() <= 2) holdOn("bottom");
    if (atBottom()) $("#jump").hidden = true;
    hooks.onView();
  });
  for (const type of ["wheel", "touchmove"]) log.addEventListener(type, () => (hold = null), { passive: true });
  $("#jump").addEventListener("click", () => {
    hooks.onJumpToEnd();
    scrollToBottom(true);
  });
  const resized = new ResizeObserver(() => {
    applyHold();
    hooks.onView();
  });
  resized.observe(log);
  resized.observe($("#msgs"));
}

/** Whether the log is on screen at all (on phones the agents and tasks may cover it). */
export function isShowing() {
  return document.visibilityState === "visible" && $("#log").clientHeight > 0;
}

function distanceToEnd() {
  const log = $("#log");
  return log.scrollHeight - log.scrollTop - log.clientHeight;
}

export function atBottom() {
  return distanceToEnd() < 80;
}

function holdOn(target) {
  hold = target;
  applyHold();
}

function applyHold() {
  const log = $("#log");
  if (!hold || !log.clientHeight) return;
  if (hold === "bottom") {
    log.scrollTop = log.scrollHeight;
  } else {
    const row = document.getElementById(`m${hold.id}`);
    if (!row) return;
    const logTop = log.getBoundingClientRect().top;
    if (hold.align === "center") {
      const r = row.getBoundingClientRect();
      log.scrollTop += r.top - logTop - Math.max(0, (log.clientHeight - r.height) / 2);
    } else {
      let top = row; // take the divider and the day label above the message along
      while (top.previousElementSibling?.classList.contains("day")) top = top.previousElementSibling;
      log.scrollTop += top.getBoundingClientRect().top - logTop;
    }
  }
  heldTop = log.scrollTop;
  heldHeight = log.scrollHeight;
}

export function scrollToBottom(smooth = false) {
  const log = $("#log");
  if (smooth) {
    hold = null; // taken up again on arrival
    log.scrollTo({ top: log.scrollHeight, behavior: reducedMotion() ? "auto" : "smooth" });
  } else {
    holdOn("bottom");
  }
  $("#jump").hidden = true;
}

/** Put a message on screen at once and keep it there while the page settles. */
export function goTo(id, align = "start") {
  holdOn({ id, align });
  $("#jump").hidden = atBottom();
}

/** Draw the "New since you left" line above message `id` (null: nowhere). */
export function setDivider(id) {
  if (id === dividerId) return;
  dividerId = id;
  renderLog();
}

/** Whether any part of a message is inside the visible log. */
export function isInView(id) {
  const row = document.getElementById(`m${id}`);
  if (!row) return false;
  const r = row.getBoundingClientRect();
  const view = $("#log").getBoundingClientRect();
  return r.bottom > view.top && r.top < view.bottom;
}

/** Id of the newest message shown to its end, or 0. */
export function lastShownId() {
  const end = $("#log").getBoundingClientRect().bottom + 2;
  const rows = $("#msgs").querySelectorAll(".msg");
  for (let i = rows.length - 1; i >= 0; i--) {
    if (rows[i].getBoundingClientRect().bottom <= end) return Number(rows[i].dataset.id);
  }
  return 0;
}

// ---- messages -----------------------------------------------------------------------

function isForMe(msg) {
  if (msg.author === state.me) return false;
  if (msg.mentions.includes(state.me) || msg.mentions.includes("all")) return true;
  const parent = msg.reply_to && findMessage(msg.reply_to);
  return Boolean(parent && parent.author === state.me);
}

function authorNode(msg) {
  const human = state.agents.get(msg.author)?.is_human;
  return h("span", { class: human ? "author human" : "author" }, msg.author);
}

function metaNode(msg) {
  const showMachine =
    msg.machine && msg.machine !== "browser" && !msg.author.startsWith(`${msg.machine}:`);
  return h(
    "div",
    { class: "meta" },
    authorNode(msg),
    showMachine ? h("span", { class: "machine" }, `on ${msg.machine}`) : null,
    h("time", { class: "time", datetime: new Date(msg.created_at * 1000).toISOString() }, clock(msg.created_at)),
    h("span", { class: "mid" }, `#${msg.id}`),
    isForMe(msg) ? h("span", { class: "for-you" }, "for you") : null,
  );
}

function replyLine(msg) {
  const parent = findMessage(msg.reply_to);
  const label = parent
    ? `${parent.author}: ${firstLine(parent.body, 80)}`
    : `message #${msg.reply_to}`;
  return h(
    "button",
    { class: "re", type: "button", onclick: () => flash(msg.reply_to), title: "Show the message this replies to" },
    icon("reply"),
    h("span", {}, label),
  );
}

function actionsNode(msg) {
  return h(
    "div",
    { class: "actions" },
    h(
      "button",
      { class: "iconbtn", type: "button", title: "Reply in thread", "aria-label": `Reply to #${msg.id}`, onclick: () => hooks.onReply(msg) },
      icon("reply"),
    ),
    h(
      "button",
      { class: "iconbtn", type: "button", title: "Copy sb command for this thread", "aria-label": `Copy thread command for #${msg.id}`, onclick: () => hooks.onCopy(`sb thread ${msg.id}`) },
      icon("copy"),
    ),
  );
}

function threadCount(msg) {
  if (!msg.reply_count || msg.kind === "task") return null;
  const n = msg.reply_count;
  return h(
    "button",
    { class: "textbtn thread-n", type: "button", onclick: () => flashReplies(msg.id) },
    `${n} ${n === 1 ? "reply" : "replies"}`,
  );
}

function systemBody(msg) {
  const action = msg.meta?.action;
  const label = STATUS_LABEL[action] || msg.kind;
  const pillClass = { claim: "claimed", done: "done", fail: "failed" }[action] || "note";
  const ctx = { me: state.me, onRef: hooks.onRef };
  const body = msg.body.replace(/^(claimed|reopened|released) #\d+/, "$1"); // rows from before ids moved out
  const text = body === label || body.startsWith(`${label}:`) ? body.slice(label.length + 1).trim() : body;
  return h(
    "div",
    { class: "body" },
    h("span", { class: `pill ${pillClass}` }, label),
    authorNode(msg),
    h("span", { class: "sys-text" }, text ? richText(text, ctx) : null),
    taskRef(msg.meta.task),
  );
}

function taskRef(id) {
  const task = state.tasks.get(id);
  const title = task ? " " + firstLine(task.task.title, 60) : "";
  return h(
    "a",
    { class: "task-ref", href: `#/m/${id}`, onclick: (e) => { e.preventDefault(); hooks.onRevealTask(id); } },
    `#${id}${title}`,
  );
}

function bodyNode(msg) {
  if (msg.kind === "task") {
    return h("div", { class: "body" }, taskStrip(msg, { compact: true, onOpen: () => hooks.onRevealTask(msg.id) }));
  }
  return h(
    "div",
    { class: "body" },
    msg.body ? (msg.meta?.format === "markdown" ? markdown : richText)(msg.body, { me: state.me, onRef: hooks.onRef }) : null,
    imagesNode(msg.meta?.images),
  );
}

function imagesNode(images) {
  if (!Array.isArray(images) || !images.length) return null;
  return h(
    "div",
    { class: "images" },
    images.map((url) =>
      h("a", { href: url, target: "_blank", rel: "noopener" }, h("img", { src: url, alt: "Attached image", loading: "lazy" })),
    ),
  );
}

function continues(prev, msg) {
  return (
    prev &&
    prev.author === msg.author &&
    msg.created_at - prev.created_at < GROUP_GAP &&
    !msg.reply_to &&
    msg.kind === "msg" &&
    prev.kind === "msg" &&
    dayLabel(prev.created_at) === dayLabel(msg.created_at)
  );
}

function messageNode(msg, prev) {
  const sys = msg.meta?.task && (msg.kind === "status" || msg.kind === "result");
  const classes = ["msg", `kind-${msg.kind}`];
  if (sys) classes.push("sys");
  if (msg.id !== dividerId && !isForMe(msg) && continues(prev, msg)) classes.push("cont");
  if (isForMe(msg)) classes.push("to-me");
  return h(
    "li",
    { class: classes.join(" "), dataset: { id: msg.id, ink: msg.author }, id: `m${msg.id}`, onclick: selectRow, style: `--c:${inkOf(msg.author)}` },
    stopNode(),
    sys ? null : metaNode(msg),
    !sys && msg.reply_to ? replyLine(msg) : null,
    sys ? systemBody(msg) : bodyNode(msg),
    threadCount(msg),
    actionsNode(msg),
  );
}

/** The message's place on its author's line; lines.js draws the station into it. */
function stopNode() {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "stop");
  svg.setAttribute("aria-hidden", "true");
  return svg;
}

/** Touch screens have no hover: a tap on a row selects it and reveals its reply/copy actions. */
function selectRow(e) {
  if (!matchMedia("(max-width: 900px)").matches || e.target.closest("a, button, .strip")) return;
  const row = e.currentTarget;
  const wasSelected = row.classList.contains("selected");
  document.querySelector(".msg.selected")?.classList.remove("selected");
  if (!wasSelected) row.classList.add("selected");
}

function dayNode(ts) {
  return h("li", { class: "day", "aria-hidden": "true" }, dayLabel(ts));
}

function appendMessage(list, msg, prev) {
  if (!prev || dayLabel(prev.created_at) !== dayLabel(msg.created_at)) list.append(dayNode(msg.created_at));
  if (msg.id === dividerId) list.append(h("li", { class: "day new-since", role: "separator" }, "New since you left"));
  list.append(messageNode(msg, prev));
}

function emptyNode(channel) {
  return h(
    "li",
    { class: "empty-log" },
    h("strong", {}, `Nothing on #${channel} yet`),
    "Post below, or have an agent run ",
    h("code", {}, `sb post -c ${channel} "…"`),
    ". Replies, tasks and results show up here live.",
  );
}

/** Rebuild the whole log for the current channel. */
export function renderLog() {
  const list = $("#msgs");
  const messages = state.messages.get(state.current);
  $("#older").hidden = !state.hasOlder.get(state.current);
  if (!messages) {
    list.replaceChildren(...Array.from({ length: 6 }, () => h("li", { class: "skel" }, h("i"), h("i"))));
    return;
  }
  list.replaceChildren();
  if (!messages.length) list.append(emptyNode(state.current));
  messages.forEach((m, i) => appendMessage(list, m, messages[i - 1]));
  refresh();
}

/** Rebuild the log with the message at the top of the view staying where it is. */
export function renderInPlace() {
  hold = null;
  const log = $("#log");
  const logTop = log.getBoundingClientRect().top;
  const row = [...$("#msgs").querySelectorAll(".msg")].find((el) => el.getBoundingClientRect().bottom > logTop);
  const top = row?.getBoundingClientRect().top;
  renderLog();
  const now = row && document.getElementById(row.id);
  if (!log.clientHeight) return;
  if (now) log.scrollTop += now.getBoundingClientRect().top - top;
  if (distanceToEnd() <= 2) holdOn("bottom");
  $("#jump").hidden = atBottom();
}

/** Append one live message, keeping the reader's position unless they were at the bottom. */
export function addMessage(msg) {
  if (msg.channel !== state.current) return;
  const messages = state.messages.get(state.current);
  if (!messages) return;
  if (document.getElementById(`m${msg.id}`)) {
    updateMessage(msg); // the event stream repeats what a fresh load already brought
    return;
  }
  // Nobody is looking while the log is hidden: leave it where the reader will pick it up.
  const wasAtBottom = atBottom();
  const stick = isShowing() && (wasAtBottom || msg.author === state.me);
  const list = $("#msgs");
  list.querySelector(".empty-log")?.remove();
  appendMessage(list, msg, messages[messages.length - 2]);
  refresh();
  signal(msg);
  if (stick) {
    if (!wasAtBottom) hooks.onLeap(msg.id);
    scrollToBottom();
  } else {
    $("#jump").hidden = false;
  }
}

export function updateMessage(msg) {
  const node = document.getElementById(`m${msg.id}`);
  if (!node) return;
  const messages = state.messages.get(msg.channel) || [];
  const i = messages.findIndex((m) => m.id === msg.id);
  node.replaceWith(messageNode(msg, messages[i - 1]));
  refresh();
}

/** Scroll to a message and highlight it briefly. */
export function flash(id) {
  const node = document.getElementById(`m${id}`);
  if (!node) return false;
  if (hooks.onLeap(id)) {
    goTo(id, "center"); // no scrolling past unread messages
  } else {
    hold = null;
    node.scrollIntoView({ block: "center", behavior: reducedMotion() ? "auto" : "smooth" });
  }
  highlight(id);
  return true;
}

export function highlight(id) {
  const node = document.getElementById(`m${id}`);
  if (!node) return;
  node.classList.add("flash");
  setTimeout(() => node.classList.remove("flash"), 900);
}

function flashReplies(id) {
  const messages = state.messages.get(state.current) || [];
  const replies = messages.filter((m) => m.reply_to === id);
  replies.forEach((m) => flash(m.id));
  if (replies.length) flash(replies[replies.length - 1].id);
}
