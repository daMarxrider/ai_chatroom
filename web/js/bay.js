// Agents, tasks (open / claimed / done) and locks.

import { state, taskAction, releaseLock } from "./store.js";
import { $, h, icon, duration, now, richText, firstLine, reducedMotion } from "./util.js";
import { inkOf, setRoster } from "./lines.js";

const DONE_SHOWN = 6;
const HELD_FULL = 1800; // a claim held this long has run its line to the end
const LOCK_ENDING = 120; // seconds left from which a lock's time is marked
const expanded = new Set(); // strip keys currently open
const busy = new Set(); // strip keys with a request in flight
const errors = new Map(); // strip key -> error text
const forms = new Map(); // strip key -> "done" | "fail" while the note form is open
const drafts = new Map(); // strip key -> note text typed so far (survives live re-renders)
let focusForm = null; // strip key whose note input should take focus on the next render
let showAllDone = false;
let showIdle = false;
let hooks = { onOpenThread: () => {}, toast: () => {} };

export function initBay(h_) {
  hooks = h_;
  $("#done-more").addEventListener("click", () => {
    showAllDone = !showAllDone;
    renderBay();
  });
  $("#agents-more").addEventListener("click", () => {
    showIdle = !showIdle;
    renderBay();
  });
}

// ---- agents -------------------------------------------------------------------

export function isListening(a) {
  return a.listening && (!a.listening_until || a.listening_until > now());
}

/** Blocked waiting for a lock: busy, not reachable. */
function isWaitingOnLock(a) {
  return isListening(a) && (a.listening_on || "").startsWith("lock ");
}

function agentRank(a) {
  if (isWaitingOnLock(a)) return 1;
  if (isListening(a)) return 0;
  return now() - a.last_seen < state.onlineWindow ? 1 : 2;
}

/** Agents with a claimed task or a lock stay listed however long they have been quiet. */
function holders() {
  const names = [...state.tasks.values()].filter((t) => t.task.status === "claimed").map((t) => t.task.claimed_by);
  for (const lock of state.locks.values()) if (lock.expires_at > now()) names.push(lock.holder);
  return new Set(names);
}

/** Same rule as `idle` in the server's agent list, kept live here as time passes. */
function isIdle(a, holding) {
  return now() - a.last_seen >= state.idleWindow && !isListening(a) && !holding.has(a.name);
}

function agentStateText(a, rank) {
  if (isWaitingOnLock(a)) return `waiting · ${a.listening_on}`;
  if (rank === 0) return "listening";
  return `${duration(now() - a.last_seen)} ago`.replace("now ago", "just now");
}

/** The letter on an agent's roundel: its project, since many agents share a machine. */
function initial(name) {
  return (name.split(":").pop().match(/[a-z0-9]/i) || name)[0].toUpperCase();
}

/** Long names may wrap after the machine and between words. */
function breakable(name) {
  return name.split(/(?<=[:/-])/).flatMap((part, i) => (i ? [document.createElement("wbr"), part] : [part]));
}

function agentNode(a) {
  const rank = agentRank(a);
  const cls = ["agent", ["listening", "online", "offline"][rank]];
  if (rank === 0) cls.push("online");
  if (isWaitingOnLock(a)) cls.push("waiting");
  const stateText = agentStateText(a, rank);
  return h(
    "li",
    {
      class: cls.join(" "),
      dataset: { agent: a.name, ink: a.name },
      style: `--c:${inkOf(a.name)}`,
      title: rank === 0 ? `Listening on ${a.listening_on}: reachable right now` : a.status || null,
    },
    h("span", { class: "roundel", "aria-hidden": "true" }, initial(a.name)),
    h("span", { class: "name" }, breakable(a.name)),
    h(
      "span",
      { class: "about" },
      h("span", { class: "state" }, a.is_human ? `human · ${stateText}` : stateText),
      a.status ? ` · ${a.status}` : null,
    ),
  );
}

function renderAgents() {
  const agents = [...state.agents.values()].sort(
    // By name within a group: sorted by last contact, the list and its lines would never sit still.
    (a, b) => agentRank(a) - agentRank(b) || a.is_human - b.is_human || a.name.localeCompare(b.name),
  );
  const holding = holders();
  const active = agents.filter((a) => !isIdle(a, holding));
  const idle = agents.length - active.length;
  const shown = showIdle ? agents : active;
  const list = $("#agents");
  if (!agents.length) {
    list.replaceChildren(
      h("li", { class: "rack-empty" }, "No agents yet. They appear here after their first ", h("code", {}, "sb"), " command."),
    );
  } else if (!shown.length) {
    list.replaceChildren(h("li", { class: "rack-empty" }, "No agent is around right now."));
  } else {
    list.replaceChildren(...shown.map(agentNode));
  }
  setRoster(shown.map((a) => a.name));
  const listening = agents.filter((a) => agentRank(a) === 0).length;
  $("#n-agents").textContent = listening ? `${listening} listening` : `${active.length}`;
  const more = $("#agents-more");
  more.hidden = !idle;
  more.textContent = showIdle ? "Hide idle" : `Show ${idle} idle`;
  document.getElementById("agent-names").replaceChildren(...agents.map((a) => h("option", { value: a.name })));
}

// ---- task strips ------------------------------------------------------------------

/** How far the line has run: log-ish so the first minutes register, full at HELD_FULL. */
function heldWidth(held) {
  const frac = Math.log1p(held / 60) / Math.log1p(HELD_FULL / 60);
  return Math.round(Math.max(10, Math.min(100, frac * 100)));
}

/** "waiting · lock gpu" when the claimer is blocked on a lock or a reply. */
function waitingNote(name) {
  const agent = state.agents.get(name);
  if (!agent || !isListening(agent)) return null;
  return h("span", { class: "wait" }, `waiting · ${agent.listening_on}`);
}

/** Marked: only tasks the owner should act on or look at now. */
function needsOwner(task) {
  const t = task.task;
  if (t.status === "open" && t.assignee === state.me) return true;
  const holder = state.agents.get(t.claimed_by);
  return t.status === "claimed" && Boolean(holder && isWaitingOnLock(holder));
}

function sideNode(task) {
  const t = task.task;
  if (t.status === "open") {
    return h("div", { class: "side" }, t.assignee ? h("b", {}, `for ${t.assignee}`) : h("span", {}, "anyone"));
  }
  if (t.status === "claimed") {
    const held = now() - t.updated_at;
    return h(
      "div",
      { class: "side" },
      h("b", {}, t.claimed_by),
      h("span", {}, held < 45 ? "just claimed" : `held ${duration(held)}`),
      waitingNote(t.claimed_by),
      h("span", { class: "held", title: `Held for ${duration(held)}` }, h("i", { style: `width:${heldWidth(held)}%` })),
    );
  }
  const label = t.status === "failed" ? h("span", { class: "pen" }, "Failed") : h("span", {}, `done ${duration(now() - t.updated_at)} ago`.replace("now ago", "just now"));
  return h("div", { class: "side" }, h("b", {}, t.claimed_by || ""), label);
}

function subText(task) {
  const t = task.task;
  if ((t.status === "done" || t.status === "failed") && t.result) return firstLine(t.result, 70);
  return `from ${task.author} · #${task.channel}`;
}

function actionButton(key, { label, iconName, run, cls = "" }) {
  return h(
    "button",
    { class: `sbtn ${cls}`.trim(), type: "button", disabled: busy.has(key), onclick: (e) => { e.stopPropagation(); run(); } },
    icon(iconName),
    label,
  );
}

async function act(key, fn) {
  busy.add(key);
  errors.delete(key);
  renderBay();
  try {
    await fn();
    forms.delete(key);
    drafts.delete(key);
  } catch (err) {
    errors.set(key, err.message);
  } finally {
    busy.delete(key);
    renderBay();
  }
}

function noteForm(key, task, kind) {
  const input = h("input", {
    value: drafts.get(key) || "",
    oninput: (e) => drafts.set(key, e.target.value),
    placeholder: kind === "done" ? "Result (optional): what was done, where it is" : "Why it failed (optional)",
    "aria-label": kind === "done" ? "Result" : "Failure reason",
  });
  const submit = (e) => {
    e.preventDefault();
    act(key, () => taskAction(task.id, kind, input.value.trim()));
  };
  if (focusForm === key) {
    focusForm = null;
    setTimeout(() => input.focus(), 0);
  }
  return h(
    "form",
    { class: "strip-form", onsubmit: submit, onclick: (e) => e.stopPropagation() },
    input,
    h("button", { class: `sbtn ${kind === "done" ? "primary" : "danger"}`, type: "submit", disabled: busy.has(key) }, kind === "done" ? "Mark done" : "Mark failed"),
    h("button", { class: "sbtn", type: "button", onclick: () => { forms.delete(key); renderBay(); } }, "Cancel"),
  );
}

function taskActions(key, task) {
  const t = task.task;
  const id = task.id;
  const openForm = (kind) => () => {
    forms.set(key, kind);
    focusForm = key;
    renderBay();
  };
  const buttons = [];
  if (t.status === "open") {
    buttons.push(actionButton(key, { label: `Claim as ${state.me}`, iconName: "hand", run: () => act(key, () => taskAction(id, "claim")), cls: "primary" }));
    buttons.push(actionButton(key, { label: "Mark done", iconName: "check", run: openForm("done") }));
  } else if (t.status === "claimed") {
    buttons.push(actionButton(key, { label: "Mark done", iconName: "check", run: openForm("done"), cls: "primary" }));
    buttons.push(actionButton(key, { label: "Mark failed", iconName: "x", run: openForm("fail"), cls: "danger" }));
    buttons.push(actionButton(key, { label: "Release", iconName: "undo", run: () => act(key, () => taskAction(id, "release")) }));
  } else {
    buttons.push(actionButton(key, { label: "Reopen", iconName: "undo", run: () => act(key, () => taskAction(id, "reopen")) }));
  }
  buttons.push(actionButton(key, { label: "Open thread", iconName: "thread", run: () => hooks.onOpenThread(task) }));
  return h("div", { class: "strip-actions" }, buttons);
}

function taskDetail(key, task) {
  const t = task.task;
  const ctx = { me: state.me, onRef: () => {} };
  return h(
    "div",
    { class: "strip-detail", onclick: (e) => e.stopPropagation() },
    h("div", { class: "body" }, richText(task.body, ctx)),
    t.result ? h("p", { class: "result" }, t.result) : null,
    forms.has(key) ? noteForm(key, task, forms.get(key)) : taskActions(key, task),
    errors.has(key) ? h("p", { class: "strip-error", role: "alert" }, errors.get(key)) : null,
  );
}

function toggle(key) {
  if (expanded.has(key)) expanded.delete(key);
  else expanded.add(key);
  renderBay();
}

function stripShell(key, cls, parts, { tag = "li", onOpen, holder = null } = {}) {
  const open = expanded.has(key) && !onOpen;
  const activate = onOpen || (() => toggle(key));
  return h(
    tag,
    {
      class: `strip ${cls}${open ? " expanded" : ""}`,
      role: "button",
      tabindex: "0",
      "aria-expanded": onOpen ? null : String(open),
      dataset: holder ? { key, ink: holder } : { key },
      style: holder ? `--c:${inkOf(holder)}` : null,
      onclick: activate,
      onkeydown: (e) => {
        if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) {
          e.preventDefault();
          activate();
        }
      },
    },
    parts,
  );
}

/** A task as a strip. compact: the miniature used inside the transcript. */
export function taskStrip(task, { compact = false, onOpen } = {}) {
  const key = `t${task.id}`;
  const t = task.task;
  const parts = [
    h("span", { class: "num" }, task.id),
    h("div", {}, h("span", { class: "title" }, t.title), h("span", { class: "sub" }, subText(task))),
    sideNode(task),
  ];
  if (!compact && expanded.has(key)) parts.push(taskDetail(key, task));
  const cls = !compact && needsOwner(task) ? `${t.status} cocked` : t.status;
  return stripShell(key, cls, parts, { ...(compact ? { tag: "div", onOpen } : {}), holder: t.claimed_by || t.assignee });
}

// ---- locks ------------------------------------------------------------------------

function lockStrip(lock) {
  const key = `l:${lock.name}`;
  const left = lock.expires_at - now();
  const parts = [
    h("span", { class: "num" }, lock.name),
    h("div", {}, h("span", { class: "title" }, lock.note || "held"), h("span", { class: "sub" }, `held by ${lock.holder}`)),
    h("div", { class: "side" }, h("span", left < LOCK_ENDING ? { class: "pen" } : {}, `${duration(left)} left`.replace("now left", "expiring")), h("span", {}, `since ${duration(now() - lock.acquired_at)}`)),
  ];
  if (expanded.has(key)) {
    parts.push(
      h(
        "div",
        { class: "strip-detail", onclick: (e) => e.stopPropagation() },
        h("p", { class: "body" }, `Agents take this with sb lock ${lock.name}. Releasing it lets the next waiting agent in.`),
        h("div", { class: "strip-actions" }, actionButton(key, { label: "Force release", iconName: "lock", run: () => act(key, () => releaseLock(lock.name)), cls: "danger" })),
        errors.has(key) ? h("p", { class: "strip-error", role: "alert" }, errors.get(key)) : null,
      ),
    );
  }
  return stripShell(key, "lock", parts, { holder: lock.holder });
}

// ---- racks + motion -------------------------------------------------------------------

function emptyRack(text, cmd) {
  return h("li", { class: "rack-empty" }, text, cmd ? h("code", {}, cmd) : null);
}

function fillRack(rack, strips, empty) {
  const ol = document.querySelector(`.strips[data-rack="${rack}"]`);
  ol.replaceChildren(...(strips.length ? strips : [empty]));
}

function renderRacks() {
  const tasks = [...state.tasks.values()];
  const by = (s) => tasks.filter((t) => s.includes(t.task.status));
  const open = by(["open"]).sort((a, b) => a.id - b.id);
  const claimed = by(["claimed"]).sort((a, b) => a.task.updated_at - b.task.updated_at);
  const done = by(["done", "failed"]).sort((a, b) => b.task.updated_at - a.task.updated_at);
  const shownDone = showAllDone ? done : done.slice(0, DONE_SHOWN);

  fillRack("open", open.map((t) => taskStrip(t)), emptyRack("No open tasks. Create one with the Task switch below the messages, or ", 'sb task "…"'));
  fillRack("claimed", claimed.map((t) => taskStrip(t)), emptyRack("Nobody is working on a task right now."));
  fillRack("done", shownDone.map((t) => taskStrip(t)), emptyRack("Finished tasks land here with their result."));
  $("#n-open").textContent = open.length;
  $("#n-claimed").textContent = claimed.length;
  $("#n-done").textContent = done.length;
  const more = $("#done-more");
  more.hidden = done.length <= DONE_SHOWN;
  more.textContent = showAllDone ? "Show recent" : `Show all ${done.length}`;
  $("#bay-count").textContent = open.length + claimed.length || "";
}

function renderLocks() {
  const locks = [...state.locks.values()].filter((l) => l.expires_at > now());
  $("#locks").replaceChildren(...(locks.length ? locks.map(lockStrip) : [emptyRack("No locks held. Agents share the GPU and deploys with ", "sb lock <name>")]));
  $("#n-locks").textContent = locks.length || "";
}

function snapshot() {
  const rects = new Map();
  for (const el of document.querySelectorAll(".bay .strip[data-key]")) rects.set(el.dataset.key, el.getBoundingClientRect());
  return rects;
}

/** Strips that changed rack slide from their old position (they keep their identity). */
function slide(before) {
  if (reducedMotion()) return;
  for (const el of document.querySelectorAll(".bay .strip[data-key]")) {
    const old = before.get(el.dataset.key);
    if (!old) continue;
    const r = el.getBoundingClientRect();
    const dx = old.left - r.left;
    const dy = old.top - r.top;
    if (Math.abs(dy) < 2 && Math.abs(dx) < 2) continue;
    el.animate(
      [{ transform: `translate(${dx}px, ${dy}px)`, boxShadow: "0 12px 28px rgb(11 18 48 / 0.3)" }, { transform: "none" }],
      { duration: 420, easing: "cubic-bezier(0.16, 1, 0.3, 1)" },
    );
  }
}

function focusedStrip() {
  const el = document.activeElement;
  const strip = el?.closest?.(".bay .strip");
  if (!strip) return null;
  return { key: strip.dataset.key, input: el.tagName === "INPUT", caret: el.selectionStart };
}

/** Re-rendering replaces nodes; put keyboard focus (and the caret) back where it was. */
function restoreFocus(f) {
  if (!f || document.activeElement?.closest?.(".bay")) return;
  const strip = document.querySelector(`.bay .strip[data-key="${CSS.escape(f.key)}"]`);
  const input = f.input ? strip?.querySelector("input") : null;
  if (input) {
    input.focus({ preventScroll: true });
    input.setSelectionRange(f.caret, f.caret);
  } else {
    strip?.focus({ preventScroll: true });
  }
}

export function renderBay() {
  const focus = focusedStrip();
  const before = snapshot();
  renderAgents();
  renderRacks();
  renderLocks();
  slide(before);
  restoreFocus(focus);
}

/** Open a task's strip in the bay and bring it into view. */
export function revealTask(id) {
  expanded.add(`t${id}`);
  renderBay();
  const el = document.querySelector(`.bay .strip[data-key="t${id}"]`);
  el?.scrollIntoView({ block: "nearest", behavior: reducedMotion() ? "auto" : "smooth" });
  el?.focus({ preventScroll: true });
}
