// The network: every agent is a line. It starts at the agent's name, runs into the channel and
// down beside the messages; each message is a station on its author's line. The lines stay in
// place while the stations scroll past with their messages.

import { state, findMessage } from "./store.js";
import { $, reducedMotion } from "./util.js";

const INKS = 8; // --l0 ... --l7 in style.css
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

function svg(tag, attrs) {
  const node = document.createElementNS(SVG, tag);
  for (const [key, val] of Object.entries(attrs)) node.setAttribute(key, val);
  return node;
}

// ---- colours ------------------------------------------------------------------------

/** The busiest agents get an ink each, their earlier one if it is free; the others share the grey.
    What is already on the page is recoloured. */
function assignInks(names) {
  const now = new Map();
  const wanted = names.slice(0, INKS);
  for (const name of wanted) {
    const ink = remembered.get(name);
    if (ink !== undefined && ![...now.values()].includes(ink)) now.set(name, ink);
  }
  for (const name of wanted) {
    if (now.has(name)) continue;
    const used = [...now.values()];
    now.set(name, [...Array(INKS).keys()].find((ink) => !used.includes(ink)));
  }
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

/** Which agents get a lane of their own, in list order: lines leaving the list then nest, not cross. */
function pickLanes(names, posts) {
  const best = names
    .filter((n) => (inks.has(n) || isPerson(n)) && (!PHONE.matches || posts.has(n)))
    .slice(0, PHONE.matches ? 4 : 7);
  const rank = (n) => (roster.includes(n) ? roster.indexOf(n) : roster.length + best.indexOf(n));
  return best.sort((a, b) => rank(a) - rank(b));
}

function layOut() {
  const posts = lastPosts();
  const names = byRelevance(posts);
  assignInks(names.filter((n) => !isPerson(n)));
  const picked = pickLanes(names, posts);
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

/** Every line runs through from top to bottom, over the lines that come in from the list. */
function drawNet() {
  const box = measure();
  const feeders = [];
  const trunks = [];
  const bends = [];
  const group = (name, ink, ...paths) => {
    const g = svg("g", { "data-line": name, style: `--c:${ink}` });
    g.append(...paths.map(([cls, d]) => svg("path", { class: cls, d })));
    return g;
  };
  const add = (name, laneAt, ink) => {
    const x = box.main + laneAt;
    const y = name ? joinAt(name, box) : null;
    const trunk = [["casing", `M${x} ${box.logTop}V${box.bottom}`], ["line", `M${x} ${box.logTop}V${box.bottom}`]];
    if (y !== null) {
      feeders.push(group(name, ink, ["line", `M${box.start} ${y}H${x - BEND}`]));
      bends.push(group(name, ink, ["line", `M${x - BEND - 1} ${y}H${x - BEND}L${x} ${y + BEND}`]));
    }
    trunks.push(group(name, ink, ...trunk));
  };
  if (otherX !== null) add("", otherX, "var(--l-other)");
  for (const [name, x] of lanes) add(name, x, inkOf(name));
  $("#net").replaceChildren(...feeders, ...trunks, ...bends);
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
  parts.push(svg("circle", { class: small ? "halt" : "station", cx: x, cy: y, r: small ? 4.5 : row.classList.contains("to-me") ? 8 : 6 }));
  mark.style.setProperty("--c", inkOf(msg.author));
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
    const light = svg("path", { class: "signal", d: `${feed}V${stop}` });
    $("#net").append(light);
    const length = light.getTotalLength();
    const tail = 42;
    light.style.strokeDasharray = `${tail} ${length + tail * 2}`;
    light
      .animate([{ strokeDashoffset: tail }, { strokeDashoffset: -length }], { duration: 760, easing: "cubic-bezier(0.45, 0, 0.2, 1)" })
      .finished.then(() => light.remove(), () => light.remove());
    station.animate(
      [{ transform: "scale(1)" }, { transform: "scale(1.7)" }, { transform: "scale(1)" }],
      { duration: 420, delay: 680, easing: "cubic-bezier(0.16, 1, 0.3, 1)" },
    );
  });
}

/** Pointing at an agent fades every other line. */
function trace(name) {
  const net = $("#net");
  net.classList.toggle("tracing", name !== null && lanes.has(name));
  for (const g of net.children) g.classList?.toggle("traced", g.dataset.line === name);
}

export function initLines() {
  const watch = new ResizeObserver(refresh);
  for (const id of ["#panes", "#log", "#agents"]) watch.observe($(id));
  $("#roster").addEventListener("scroll", refresh, { passive: true });
  $("#agents").addEventListener("pointerover", (e) => trace(e.target.closest("[data-agent]")?.dataset.agent ?? null));
  $("#agents").addEventListener("pointerleave", () => trace(null));
  document.fonts?.ready.then(refresh);
}
