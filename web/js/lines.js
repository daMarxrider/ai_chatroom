// The network: every agent is a line. It starts at the agent's name, runs into the channel and
// down beside the messages; each message is a station on its author's line. The lines stay in
// place while the stations scroll past with their messages.

import { state, findMessage } from "./store.js";
import { $, reducedMotion } from "./util.js";

const INKS = 8; // --l0 ... --l7 in style.css
const LANES = 7; // lines side by side, one fewer than inks; the rest share a grey one
const PHONE_LANES = 4;
const KEY = "sb.lines";
const PHONE = matchMedia("(max-width: 900px)");
const BEND = 12; // size of a 45 degree bend
const SVG = "http://www.w3.org/2000/svg";

const remembered = new Map(Object.entries(JSON.parse(localStorage.getItem(KEY) || "{}"))); // agent -> ink
let inks = new Map(); // the same for the agents that have an ink right now, each a different one
let roster = []; // agents in the visible list, top to bottom
let lanes = new Map(); // agent -> x in the gutter
let otherX = null; // x of the shared grey line, if anyone needs it
let layoutKey = "";
let queued = false;
let traced = null; // agent under the pointer

function svg(tag, attrs) {
  const node = document.createElementNS(SVG, tag);
  for (const [key, val] of Object.entries(attrs)) node.setAttribute(key, val);
  return node;
}

// ---- colours ------------------------------------------------------------------------

/** The busiest agents get an ink each and keep it while they are among them; later they get their
    earlier one back if it is free. The others share the grey. The page is recoloured to match. */
function assignInks(names) {
  const now = new Map();
  const give = (name, ink) => {
    if (ink !== undefined && !now.has(name) && ![...now.values()].includes(ink)) now.set(name, ink);
  };
  for (const name of names) give(name, inks.get(name));
  for (const name of names) give(name, remembered.get(name));
  for (const name of names) for (let ink = 0; ink < INKS; ink += 1) give(name, ink);
  if (now.size === inks.size && [...now].every(([name, ink]) => inks.get(name) === ink)) return;
  inks = now;
  for (const [name, ink] of now) {
    remembered.delete(name); // to the end: the oldest entries are dropped first
    remembered.set(name, ink);
  }
  localStorage.setItem(KEY, JSON.stringify(Object.fromEntries([...remembered].slice(-200))));
  for (const node of document.querySelectorAll("[data-ink]")) {
    node.style.setProperty("--c", inkOf(node.dataset.ink));
  }
}

/** CSS colour of an agent's line. People run on the ink line, agents without an ink on the grey one. */
export function inkOf(name) {
  if (isPerson(name)) return "var(--ink)";
  return inks.has(name) ? `var(--l${inks.get(name)})` : "var(--l-other)";
}

const isPerson = (name) => name === state.me || Boolean(state.agents.get(name)?.is_human);

// ---- layout -------------------------------------------------------------------------

function lastPosts() {
  const last = new Map();
  for (const m of state.messages.get(state.current) || []) last.set(m.author, m.id);
  return last;
}

/** Everybody listed or heard here, the most relevant first: in the list, then by latest post. */
function byRelevance(posts) {
  const listed = (n) => (roster.includes(n) ? 1 : 0);
  return [...new Set([...roster, ...posts.keys()])].sort(
    (a, b) => listed(b) - listed(a) || (posts.get(b) || 0) - (posts.get(a) || 0),
  );
}

function layOut() {
  const posts = lastPosts();
  const top = byRelevance(posts).slice(0, LANES);
  assignInks(top.filter((n) => !isPerson(n)));
  const picked = PHONE.matches ? top.filter((n) => posts.has(n)).slice(0, PHONE_LANES) : top;
  // In list order: lines leaving the list then nest instead of crossing.
  const rank = (n) => (roster.includes(n) ? roster.indexOf(n) : roster.length + top.indexOf(n));
  picked.sort((a, b) => rank(a) - rank(b));
  const gutter = parseFloat(getComputedStyle($("#panes")).getPropertyValue("--gutter"));
  const needOther = [...posts.keys()].some((n) => !picked.includes(n));
  const slots = picked.length + (needOther ? 1 : 0);
  const [near, far] = PHONE.matches ? [14, 11] : [24, 16]; // room towards the text, and outside
  const gap = Math.min(PHONE.matches ? 14 : 23, (gutter - near - far) / Math.max(1, slots - 1));
  const x = (i) => Math.round((gutter - near - i * gap) * 2) / 2;
  lanes = new Map(picked.map((name, i) => [name, x(i)]));
  otherX = needOther ? x(slots - 1) : null;
}

const laneX = (name) => lanes.get(name) ?? otherX;
const laneInk = (name) => (lanes.has(name) ? inkOf(name) : "var(--l-other)");

// ---- the fixed lines ----------------------------------------------------------------

function rosterRow(name) {
  return document.querySelector(`#agents [data-agent="${CSS.escape(name)}"]`);
}

/** Where one line comes from the list, in the coordinates of the drawing: null without a row in view. */
function joinAt(name, box) {
  if (PHONE.matches) return null;
  const row = rosterRow(name)?.getBoundingClientRect();
  if (!row || row.top < box.listTop) return null;
  const y = Math.round(row.top + 21 - box.top);
  return y < box.bottom - 40 ? y : null;
}

function measure() {
  const net = $("#net").getBoundingClientRect();
  const main = $("#transcript").getBoundingClientRect();
  const log = $("#log").getBoundingClientRect();
  return {
    top: net.top,
    main: main.left - net.left,
    start: main.left - net.left - 48,
    listTop: $("#roster").getBoundingClientRect().top,
    logTop: PHONE.matches ? log.top - net.top : 0,
    bottom: Math.round(log.bottom - net.top - 8),
  };
}

/** Every line runs through from top to bottom; the lines that come in from the list cross over. */
function drawNet() {
  const box = measure();
  const trunks = [];
  const feeders = [];
  const group = (name, ink, d, edge = d) => {
    const g = svg("g", { "data-line": name, style: `--c:${ink}` });
    g.append(svg("path", { class: "casing", d: edge }), svg("path", { class: "line", d }));
    return g;
  };
  const add = (name, laneAt, ink) => {
    const x = box.main + laneAt;
    const y = name ? joinAt(name, box) : null;
    trunks.push(group(name, ink, `M${x} ${box.logTop}V${box.bottom}`));
    if (y === null) return;
    // The casing ends before the line joins its trunk, or it would cut into it.
    const run = `M${box.start} ${y}H${x - BEND}`;
    feeders.push(group(name, ink, `${run}L${x} ${y + BEND}`, `${run}l${BEND / 2} ${BEND / 2}`));
  };
  if (otherX !== null) add("", otherX, "var(--l-other)");
  for (const [name, x] of lanes) add(name, x, inkOf(name));
  $("#net-lines").replaceChildren(...trunks, ...feeders);
}

// ---- stations -----------------------------------------------------------------------

function paintRow(row) {
  const msg = findMessage(Number(row.dataset.id));
  const mark = row.querySelector(".stop");
  if (!msg || !mark) return;
  const x = laneX(msg.author);
  if (x === null || x === undefined) return;
  const y = row.classList.contains("sys") ? 15 : row.classList.contains("cont") ? 13 : 21;
  const parts = [];
  const parent = msg.reply_to && findMessage(msg.reply_to);
  const from = parent && parent.author !== msg.author ? laneX(parent.author) : null;
  if (from !== null && from !== undefined && from !== x) {
    // A reply branches off the line it answers.
    const rise = Math.abs(from - x);
    parts.push(svg("path", { class: "branch", d: `M${from} ${y - rise - 9}L${x} ${y - 9}V${y}` }));
  }
  const small = row.classList.contains("sys") || row.classList.contains("cont");
  parts.push(svg("circle", { class: small ? "halt" : "station", cx: x, cy: y, r: small ? (PHONE.matches ? 1.6 : 2.3) : row.classList.contains("to-me") ? 8 : 6 }));
  mark.style.setProperty("--c", laneInk(msg.author));
  mark.replaceChildren(...parts);
}

function paint() {
  queued = false;
  layOut();
  if (!$("#log").clientHeight) return; // hidden behind the other pane; drawn again when it shows
  drawNet();
  const key = JSON.stringify([...lanes, otherX, [...inks]]);
  const all = key !== layoutKey;
  layoutKey = key;
  for (const row of document.querySelectorAll("#msgs .msg")) {
    if (all || !row.querySelector(".stop")?.firstChild) paintRow(row);
  }
  showTrace();
}

/** Redraw soon; many changes in one frame cost one drawing. */
export function refresh() {
  if (queued) return;
  queued = true;
  requestAnimationFrame(paint);
}

export function setRoster(names) {
  roster = names;
  refresh();
}

// ---- motion -------------------------------------------------------------------------

/** A message arrived: a light runs along its author's line to the new station. */
export function signal(msg) {
  if (reducedMotion() || document.visibilityState !== "visible") return;
  requestAnimationFrame(() => {
    if (queued) paint();
    const x = laneX(msg.author);
    const station = document.querySelector(`#m${msg.id} .stop circle`);
    if (x === null || x === undefined || !station || !$("#log").clientHeight) return;
    const box = measure();
    const y = lanes.has(msg.author) ? joinAt(msg.author, box) : null;
    const [lane, begin] = [box.main + x, y === null ? box.logTop : y + BEND];
    const at = station.getBoundingClientRect();
    const stop = at.top + at.height / 2 - box.top;
    if (at.top < $("#log").getBoundingClientRect().top || stop > box.bottom) return;
    const feed = y === null ? `M${lane} ${begin}` : `M${box.start} ${y}H${lane - BEND}L${lane} ${begin}`;
    const light = svg("g", { class: "signal" });
    const d = `${feed}V${stop}`;
    light.append(svg("path", { class: "shade", d }), svg("path", { class: "beam", d }));
    $("#net-signals").append(light);
    const length = light.lastChild.getTotalLength();
    const tail = 42;
    const runs = [...light.children].map((path) => {
      path.style.strokeDasharray = `${tail} ${length + tail * 2}`;
      return path.animate([{ strokeDashoffset: tail }, { strokeDashoffset: -length }], {
        duration: 760,
        easing: "cubic-bezier(0.45, 0, 0.2, 1)",
        fill: "forwards",
      }).finished;
    });
    Promise.allSettled(runs).then(() => light.remove());
    station.animate(
      [{ transform: "scale(1)" }, { transform: "scale(1.7)" }, { transform: "scale(1)" }],
      { duration: 420, delay: 680, easing: "cubic-bezier(0.16, 1, 0.3, 1)" },
    );
  });
}

/** Pointing at an agent fades every other line and its stations. */
function showTrace() {
  const on = traced !== null && lanes.has(traced);
  $("#panes").classList.toggle("tracing", on);
  if (!on) return;
  for (const g of $("#net-lines").children) g.classList.toggle("traced", g.dataset.line === traced);
  for (const row of document.querySelectorAll("#msgs .msg")) {
    row.querySelector(".stop")?.classList.toggle("traced", row.dataset.ink === traced);
  }
}

function trace(name) {
  if (name === traced) return;
  traced = name;
  showTrace();
}

export function initLines() {
  const watch = new ResizeObserver(refresh);
  for (const id of ["#panes", "#log", "#agents"]) watch.observe($(id));
  $("#roster").addEventListener("scroll", refresh, { passive: true });
  $("#agents").addEventListener("pointerover", (e) => trace(e.target.closest("[data-agent]")?.dataset.agent ?? null));
  $("#agents").addEventListener("pointerleave", () => trace(null));
  document.fonts?.ready.then(refresh);
}
