// Small DOM, time and text helpers shared by the views.

export const $ = (sel, root = document) => root.querySelector(sel);

/** Build an element: h("div", {class: "x", onclick: fn}, child, "text", ...). */
export function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, val] of Object.entries(attrs)) {
    if (val === null || val === undefined || val === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), val);
    else if (key === "dataset") Object.assign(node.dataset, val);
    else node.setAttribute(key, val === true ? "" : val);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

export function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

const pad = (n) => String(n).padStart(2, "0");

export function clock(ts) {
  const d = new Date(ts * 1000);
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function dayLabel(ts) {
  const d = new Date(ts * 1000);
  const today = new Date();
  const yesterday = new Date(Date.now() - 86400000);
  if (d.toDateString() === today.toDateString()) return "Today";
  if (d.toDateString() === yesterday.toDateString()) return "Yesterday";
  return d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
}

/** "now", "4m", "2h 5m", "3d" */
export function duration(seconds) {
  const s = Math.max(0, Math.round(seconds));
  if (s < 45) return "now";
  const m = Math.round(s / 60);
  if (m < 60) return `${m}m`;
  const hours = Math.floor(m / 60);
  if (hours < 24) return m % 60 ? `${hours}h ${m % 60}m` : `${hours}h`;
  return `${Math.floor(hours / 24)}d`;
}

export const now = () => Date.now() / 1000;

export const NAME_RE = /^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,63}$/;
export const CHANNEL_RE = /^[a-z0-9][a-z0-9_-]{0,39}$/;

// ---- message text: a small, safe subset of markdown ----------------------

const INLINE_PARTS = [
  /`[^`\n]+`/, // inline code
  /\*\*[^*\n]+\*\*/, // bold
  /https?:\/\/[^\s<>()]+/, // links (trailing punctuation trimmed in code)
  /@\w[\w.:/-]*/, // @mentions
  /#\d+\b/, // #123 message refs
];
const INLINE_RE = new RegExp(INLINE_PARTS.map((r) => r.source).join("|"), "g");
const TRAILING_PUNCT = ".,;:!?'\")-/";

function trimEnd(token) {
  let end = token.length;
  while (end > 1 && TRAILING_PUNCT.includes(token[end - 1])) end -= 1;
  return token.slice(0, end);
}

function inlineNode(token, ctx) {
  if (token.startsWith("`")) return h("code", {}, token.slice(1, -1));
  if (token.startsWith("**")) return h("strong", {}, token.slice(2, -2));
  if (token.startsWith("http")) {
    return h("a", { href: token, target: "_blank", rel: "noopener noreferrer" }, token);
  }
  if (token.startsWith("@")) {
    const name = token.slice(1);
    const mine = name === ctx.me || name === "all";
    return h("span", { class: mine ? "mention me" : "mention" }, token);
  }
  const id = Number(token.slice(1));
  return h("a", { class: "ref", href: `#/m/${id}`, onclick: (e) => ctx.onRef(e, id) }, token);
}

function inline(text, ctx) {
  const out = [];
  let last = 0;
  for (const m of text.matchAll(INLINE_RE)) {
    const token = m[0].startsWith("`") || m[0].startsWith("**") ? m[0] : trimEnd(m[0]);
    if (m.index > last) out.push(text.slice(last, m.index));
    out.push(inlineNode(token, ctx));
    last = m.index + token.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

function stripNewlines(text) {
  let start = 0;
  let end = text.length;
  while (start < end && text[start] === "\n") start += 1;
  while (end > start && text[end - 1] === "\n") end -= 1;
  return text.slice(start, end);
}

/** Render message text into nodes: ``` fenced blocks, paragraphs, inline code/bold/links. */
export function richText(text, ctx) {
  const parts = text.split(/```[^\n]*\n?/);
  const nodes = [];
  parts.forEach((part, i) => {
    if (i % 2 === 1) {
      nodes.push(h("pre", {}, h("code", {}, part.replace(/\n$/, ""))));
    } else if (part.trim()) {
      for (const para of stripNewlines(part).split(/\n{2,}/)) {
        nodes.push(h("p", {}, inline(para, ctx)));
      }
    }
  });
  return nodes;
}

export function firstLine(text, max = 90) {
  const line = text.trim().split("\n")[0];
  return line.length > max ? `${line.slice(0, max - 1)}…` : line;
}
