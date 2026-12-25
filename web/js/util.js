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

export const reducedMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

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
// Markdown messages also get [text](url), *italic*, _italic_ and ~~strike~~.
const MD_PARTS = [
  /\[[^\]\n]+\]\(https?:\/\/[^\s)]+\)/, // [text](url)
  /~~[^~\n]+~~/, // strike
  /(?<!\w)\*[^*\s](?:[^*\n]*[^*\s])?\*(?!\w)/, // *italic*
  /(?<![\w])_[^_\s](?:[^_\n]*[^_\s])?_(?![\w])/, // _italic_
];
const MD_INLINE_RE = new RegExp([INLINE_PARTS[0], INLINE_PARTS[1], ...MD_PARTS, ...INLINE_PARTS.slice(2)].map((r) => r.source).join("|"), "g");
const WHOLE = /^(`|\*\*|\[|~~|\*|_)/; // tokens that end on their own closing mark: no trailing-punct trim
const TRAILING_PUNCT = ".,;:!?'\")-/";

function trimEnd(token) {
  let end = token.length;
  while (end > 1 && TRAILING_PUNCT.includes(token[end - 1])) end -= 1;
  return token.slice(0, end);
}

function inlineNode(token, ctx) {
  if (token.startsWith("`")) return h("code", {}, token.slice(1, -1));
  if (token.startsWith("**")) return h("strong", {}, inline(token.slice(2, -2), ctx));
  if (token.startsWith("[")) {
    const split = token.lastIndexOf("](");
    const href = token.slice(split + 2, -1);
    return h("a", { href, target: "_blank", rel: "noopener noreferrer" }, inline(token.slice(1, split), ctx));
  }
  if (token.startsWith("~~")) return h("s", {}, inline(token.slice(2, -2), ctx));
  if (token.startsWith("*") || token.startsWith("_")) return h("em", {}, inline(token.slice(1, -1), ctx));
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
  for (const m of text.matchAll(ctx.md ? MD_INLINE_RE : INLINE_RE)) {
    const token = WHOLE.test(m[0]) ? m[0] : trimEnd(m[0]);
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

// ---- full markdown, for messages posted with meta.format = "markdown" ------------
// Built from DOM nodes only (never innerHTML), so message text cannot inject markup.

const FENCE_RE = /^ {0,3}(```|~~~)/;
const HEADING_RE = /^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$/;
const HR_RE = /^ {0,3}([-*_])(\s*\1){2,}\s*$/;
const QUOTE_RE = /^ {0,3}> ?/;
const ITEM_RE = /^( *)([-*+]|\d{1,9}[.)])\s+(.*)$/;
const TABLE_SEP_RE = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;

function cells(line) {
  let row = line.trim();
  if (row.startsWith("|")) row = row.slice(1);
  if (row.endsWith("|") && !row.endsWith("\\|")) row = row.slice(0, -1);
  return row.split(/(?<!\\)\|/).map((c) => c.trim().replace(/\\\|/g, "|"));
}

function startsBlock(line, next) {
  return (
    FENCE_RE.test(line) || HEADING_RE.test(line) || HR_RE.test(line) || QUOTE_RE.test(line) ||
    ITEM_RE.test(line) || (line.includes("|") && next !== undefined && TABLE_SEP_RE.test(next) && next.includes("-"))
  );
}

function table(lines, i, ctx) {
  const head = cells(lines[i]);
  const align = cells(lines[i + 1]).map((c) =>
    c.startsWith(":") && c.endsWith(":") ? "center" : c.endsWith(":") ? "right" : null,
  );
  const cell = (tag, text, col) =>
    h(tag, align[col] ? { style: `text-align:${align[col]}` } : {}, inline(text, ctx));
  const rows = [];
  let j = i + 2;
  while (j < lines.length && lines[j].trim() && lines[j].includes("|")) {
    const row = cells(lines[j]);
    rows.push(h("tr", {}, head.map((_, col) => cell("td", row[col] ?? "", col))));
    j += 1;
  }
  const node = h(
    "div",
    { class: "md-table" },
    h("table", {}, h("thead", {}, h("tr", {}, head.map((t, col) => cell("th", t, col)))), h("tbody", {}, rows)),
  );
  return [node, j];
}

function list(lines, i, ctx) {
  const first = lines[i].match(ITEM_RE);
  const indent = first[1].length;
  const ordered = /\d/.test(first[2]);
  const items = [];
  let j = i;
  while (j < lines.length) {
    const m = lines[j].match(ITEM_RE);
    if (!m || m[1].length !== indent || /\d/.test(m[2]) !== ordered) break;
    const body = [m[3]];
    j += 1;
    // continuation: deeper-indented lines (nested lists, wrapped text) and blank lines inside the item
    while (j < lines.length) {
      const line = lines[j];
      if (!line.trim()) {
        const next = lines[j + 1];
        if (next !== undefined && next.match(/^ */)[0].length > indent && next.trim()) { body.push(""); j += 1; continue; }
        break;
      }
      const lead = line.match(/^ */)[0].length;
      if (lead <= indent && (ITEM_RE.test(line) || startsBlock(line, lines[j + 1]))) break;
      if (lead <= indent && !ITEM_RE.test(line) && body.length && !body[body.length - 1]) break;
      body.push(line.slice(Math.min(lead, indent + 2)));
      j += 1;
    }
    const task = body[0].match(/^\[([ xX])\]\s+(.*)$/);
    if (task) body[0] = task[2];
    const content = blocks(body, ctx, true);
    items.push(
      h("li", task ? { class: "task-item" } : {}, task ? h("input", { type: "checkbox", disabled: true, checked: task[1] !== " " }) : null, content),
    );
  }
  const start = ordered ? parseInt(first[2], 10) : 1;
  return [h(ordered ? "ol" : "ul", ordered && start !== 1 ? { start } : {}, items), j];
}

function blocks(lines, ctx, tight = false) {
  const out = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i += 1; continue; }
    const fence = line.match(FENCE_RE);
    if (fence) {
      const code = [];
      i += 1;
      while (i < lines.length && !lines[i].trimStart().startsWith(fence[1])) code.push(lines[i++]);
      i += 1;
      out.push(h("pre", {}, h("code", {}, code.join("\n"))));
      continue;
    }
    const heading = line.match(HEADING_RE);
    if (heading) {
      out.push(h(`h${Math.min(heading[1].length + 2, 6)}`, { class: "md-h" }, inline(heading[2], ctx)));
      i += 1;
      continue;
    }
    if (HR_RE.test(line)) { out.push(h("hr")); i += 1; continue; }
    if (line.includes("|") && TABLE_SEP_RE.test(lines[i + 1] ?? "") && lines[i + 1].includes("-")) {
      const [node, next] = table(lines, i, ctx);
      out.push(node);
      i = next;
      continue;
    }
    if (QUOTE_RE.test(line)) {
      const quoted = [];
      while (i < lines.length && QUOTE_RE.test(lines[i])) quoted.push(lines[i++].replace(QUOTE_RE, ""));
      out.push(h("blockquote", {}, blocks(quoted, ctx)));
      continue;
    }
    if (ITEM_RE.test(line)) {
      const [node, next] = list(lines, i, ctx);
      out.push(node);
      i = next;
      continue;
    }
    const para = [line];
    i += 1;
    while (i < lines.length && lines[i].trim() && !startsBlock(lines[i], lines[i + 1])) para.push(lines[i++]);
    const text = para.map((l) => l.trim()).join("\n");
    out.push(tight && !out.length ? h("span", {}, inline(text, ctx)) : h("p", {}, inline(text, ctx)));
  }
  return out;
}

/** Render a markdown message: tables, headings, lists, quotes, rules, fences, inline marks. */
export function markdown(text, ctx) {
  return h("div", { class: "md" }, blocks(text.replace(/\r\n?/g, "\n").split("\n"), { ...ctx, md: true }));
}

export function firstLine(text, max = 90) {
  const line = text.trim().split("\n")[0];
  return line.length > max ? `${line.slice(0, max - 1)}…` : line;
}
