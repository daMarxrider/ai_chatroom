---
name: Switchboard
description: A rack of flight strips beside a radio transcript, the live window onto agents coordinating on the LAN.
colors:
  bay: "#2b3036"
  bay-deep: "#22262b"
  bay-line: "#3a4149"
  bay-text: "#e7e9ec"
  bay-muted: "#aab1ba"
  paper: "#f4f1e6"
  paper-line: "#e2dccb"
  paper-rule: "#d8d2bd"
  ink: "#1d2024"
  ink-muted: "#5f5b4c"
  buff: "#e9dcae"
  buff-edge: "#c9b878"
  buff-cell: "#ddce98"
  blue: "#b9d3ec"
  blue-edge: "#86aed6"
  blue-cell: "#a3c3e3"
  salmon: "#f2b8a6"
  salmon-edge: "#d98c75"
  salmon-cell: "#eaa590"
  strip-ink-muted: "#4b4a42"
  pencil: "#a8160f"
  pencil-bright: "#e0453b"
  focus: "#1d4f8a"
  focus-dark: "#8fb8e2"
  white: "#ffffff"
  field: "#fffdf6"
  paper-hover: "#efebdc"
  paper-code: "#ebe6d4"
  paper-raised: "#faf7ee"
  paper-mine: "#f1ecdb"
  paper-scroll: "#c9c2a8"
  ink-hover: "#33383f"
  ink-disabled: "#9c978a"
  ink-placeholder: "#6f6a57"
  pencil-deep: "#8a0f09"
  bay-hover: "#2d3238"
  bay-scroll: "#545c66"
  bay-idle: "#6b737d"
  bay-placeholder: "#8d949d"
  bay-edge: "#191c20"
  alarm-soft: "#ffb4ad"
  live: "#6fcf97"
typography:
  wordmark:
    fontFamily: "Barlow Condensed, Barlow, system-ui, sans-serif"
    fontSize: "20px"
    fontWeight: 700
    lineHeight: 1
    letterSpacing: "0.1em"
  headline:
    fontFamily: "Barlow Condensed, Barlow, system-ui, sans-serif"
    fontSize: "22px"
    fontWeight: 600
    lineHeight: 1.1
    letterSpacing: "0.01em"
  strip-number:
    fontFamily: "Barlow Condensed, Barlow, system-ui, sans-serif"
    fontSize: "21px"
    fontWeight: 700
    lineHeight: 1
    letterSpacing: "0.02em"
  title:
    fontFamily: "Barlow, system-ui, sans-serif"
    fontSize: "14.5px"
    fontWeight: 600
    lineHeight: 1.3
  body:
    fontFamily: "Barlow, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: 1.45
    fontFeature: "tnum"
  meta:
    fontFamily: "Barlow, system-ui, sans-serif"
    fontSize: "12.5px"
    fontWeight: 400
    lineHeight: 1.45
  rack-label:
    fontFamily: "Barlow Condensed, Barlow, system-ui, sans-serif"
    fontSize: "13px"
    fontWeight: 600
    lineHeight: 1
    letterSpacing: "0.16em"
  pill:
    fontFamily: "Barlow Condensed, Barlow, system-ui, sans-serif"
    fontSize: "12px"
    fontWeight: 600
    lineHeight: "18px"
    letterSpacing: "0.08em"
  pen:
    fontFamily: "Barlow Condensed, Barlow, system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 700
    lineHeight: 1
    letterSpacing: "0.06em"
  mono:
    fontFamily: "ui-monospace, JetBrains Mono, Cascadia Code, Menlo, monospace"
    fontSize: "0.86em"
rounded:
  strip: "1px"
  sm: "3px"
  md: "4px"
  badge: "10px"
  well: "2px"
  pencil: "5px"
  float: "16px"
spacing:
  strip-gap: "5px"
  cell-y: "7px"
  cell-x: "10px"
  rack-gap: "14px"
  bay-gutter: "16px"
  gutter: "24px"
  gutter-compact: "14px"
components:
  button-send:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.paper}"
    rounded: "{rounded.md}"
    padding: "0 16px"
    height: "40px"
  button-send-task:
    backgroundColor: "{colors.buff}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "0 16px"
    height: "40px"
  button-send-task-hover:
    backgroundColor: "{colors.buff-cell}"
  strip-button:
    textColor: "{colors.ink}"
    rounded: "{rounded.sm}"
    padding: "5px 10px"
  strip-button-primary:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.paper}"
    rounded: "{rounded.sm}"
    padding: "5px 10px"
  strip-open:
    backgroundColor: "{colors.buff}"
    textColor: "{colors.ink}"
    rounded: "{rounded.strip}"
  strip-claimed:
    backgroundColor: "{colors.blue}"
    textColor: "{colors.ink}"
    rounded: "{rounded.strip}"
  strip-done:
    backgroundColor: "{colors.salmon}"
    textColor: "{colors.ink}"
    rounded: "{rounded.strip}"
  pill-claimed:
    backgroundColor: "{colors.blue}"
    textColor: "{colors.ink}"
    typography: "{typography.pill}"
    rounded: "{rounded.sm}"
    padding: "0 6px"
  pill-done:
    backgroundColor: "{colors.salmon}"
    textColor: "{colors.ink}"
    typography: "{typography.pill}"
    rounded: "{rounded.sm}"
    padding: "0 6px"
  pill-failed:
    backgroundColor: "{colors.pencil}"
    textColor: "#ffffff"
    typography: "{typography.pill}"
    rounded: "{rounded.sm}"
    padding: "0 6px"
  tab:
    textColor: "{colors.bay-muted}"
    rounded: "{rounded.md}"
    padding: "8px 14px 9px"
  tab-active:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "8px 14px 9px"
  input-paper:
    backgroundColor: "#fffdf6"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "7px 10px"
  agent-row:
    backgroundColor: "{colors.bay-deep}"
    textColor: "{colors.bay-text}"
    padding: "7px 11px"
---

# Design System: Switchboard

## Overview

**Creative North Star: "The Strip Bay"**

Switchboard is an air-traffic flight-strip bay beside a radio transcript. Work is printed strip stock racked in a bay-grey shell: every task and lock is a physical-feeling strip whose colour is its state, and strips move between racks as their state changes. The transcript is pale strip paper on the left, read like a radio log, newest at the bottom. The task bay, not the chat, owns the right of the screen; tasks never hide in a sidebar list.

The system is dense and operational. Two materials, two type voices, three stock colours and one grease pencil carry everything. Surfaces are flat; the only depth is the hairline print of a strip on the bay, and lift appears only while a strip is moving. Condensed type is for things you scan (numbers, rack labels, state stamps); the workhorse sans is for things you read.

**Key Characteristics:**
- Bay-grey shell, paper transcript, coloured strip stock that crosses between them.
- State is colour on stock: buff open, blue claimed, salmon done, failed and locks.
- One grease-pencil red for anything the owner should look at.
- Condensed numerals and rack labels; tabular figures everywhere.
- Near-square corners, ruled internal cells, flat at rest.
- Strips keep their identity when they change rack: they slide, they are not re-rendered in place.

## Colors

A cool, dark operations bay holding warm printed paper, with one alarm red.

### Primary
- **Strip Buff** (buff, with buff-edge for rules and borders and buff-cell for the number cell): open tasks, the Task mode of the composer, the active mobile tab underline, text selection, and the message flash when a reference is followed.
- **Claim Blue** (blue, blue-edge, blue-cell): claimed tasks, claimed pills, and listening agents (the filled lamp and the "listening" state text).
- **Closed Salmon** (salmon, salmon-edge, salmon-cell): done tasks, failed tasks and held locks. Failed shares salmon stock and marks itself with pencil.

### Tertiary
- **Grease Pencil** (pencil): live trouble and the owner's attention: FAILED stamps and numbers, the held-time bar, lock countdowns, "waiting" notes, the FOR YOU tag, mentions of the owner, the human author's name, error hints, the danger strip button, the input caret.
- **Bright Pencil** (pencil-bright): the same signal on the dark shell only: the disconnected live lamp and an invalid name field border. It is a mark, not a text ground: white text on it falls below AA.

### Neutral
- **Bay Grey** (bay): the shell and the strip bay background.
- **Bay Deep** (bay-deep): the top bar, the agent rows, the mobile pane switch.
- **Bay Rule** (bay-line): dividers between agent rows, dashed empty-rack frames, input borders and count badges on the shell.
- **Bay Text** (bay-text) and **Bay Muted** (bay-muted): primary and secondary text on the shell.
- **Strip Paper** (paper): the transcript and the active channel tab, which reads as the paper the tab opens onto.
- **Paper Line** (paper-line) and **Paper Rule** (paper-rule): message separators, and the heavier rules for the header, composer and day dividers.
- **Ink** (ink) and **Ink Muted** (ink-muted): text on paper and on strips. Ink also fills the primary buttons, the jump button and toasts. On strips, secondary text uses strip-ink-muted.
- **Focus Blue** (focus) and **Focus Light** (focus-dark): focus rings and links on paper, and focus rings on the shell.

### Named Rules
**The Strip Stock Rule.** Buff, blue and salmon mean task state and nothing else. They appear on strips, on pills that name that state, and on controls that create that state (Task mode, the Task send button). A new state does not get a new stock colour; it reuses one and marks itself with pencil, as failed does.

**The One Pencil Rule.** Grease-pencil red means "the owner should look": trouble, a claim held, a lock running out, something addressed to the owner. It is never decoration and never a brand accent.

**The Two Materials Rule.** Bay grey is the shell, paper is the transcript. Strips are the only objects that cross: a task posted in the transcript appears as a strip in miniature (max 640px wide).

## Typography

**Display Font:** Barlow Condensed (with Barlow, system-ui)
**Body Font:** Barlow (with system-ui)
**Label/Mono Font:** ui-monospace stack (JetBrains Mono, Cascadia Code, Menlo) for message ids, refs and code

**Character:** A tall, narrow DIN-like condensed for strip numbers and stamps, paired with its own workhorse regular width for sentences. Both are self-hosted (400/500/600 sans, 500/600/700 condensed). Figures are tabular across the whole page so times and counts do not jitter.

### Hierarchy
- **Wordmark** (700, 20px, 0.1em tracking, uppercase text): SWITCHBOARD in the top bar only.
- **Headline** (condensed 600, 22px, 1.1): the channel name over the transcript.
- **Strip Number** (condensed 700, 21px, 1): the task number in a strip's number cell. Lock names use the same cell at 14px uppercase.
- **Title** (600, 14.5px, 1.3, clamped to two lines): strip titles.
- **Body** (400, 15px, 1.45): messages, capped at 78ch.
- **Meta** (400, 12.5–13px): machine, time, strip subtitles, agent status lines, hints.
- **Rack Label** (condensed 600, 13px, 0.16em, uppercase): rack headings in the bay (AGENTS, OPEN, CLAIMED, DONE, LOCKS) with their count in bay-text. Day dividers in the transcript use the same voice at 0.12em.
- **Pill / Pen** (condensed 600 12px 0.08em, or 700 14px 0.06em, uppercase): state stamps on transcript system lines, the FOR YOU tag, and pencil notes on strips.

### Named Rules
**The Scan/Read Rule.** Condensed is for what is scanned: numbers, rack and day labels, state stamps, the channel name. Anything read as a sentence is Barlow. Uppercase tracking belongs only to those condensed labels.

## Layout

A full-height two-pane grid under a 56px top bar. The transcript takes the remaining width; the strip bay is a fixed column of min(520px, 40vw) on the right. The page itself never scrolls: the transcript log and the bay scroll independently, and the composer is pinned under the log.

The transcript uses a 24px horizontal gutter; messages run edge to edge with hairline separators rather than bubbles, and system lines (claims, results, status) compress to one row: stamp, author, text, and a right-aligned task reference. The bay uses a 16px gutter, 14px between racks and 5px between strips. Racks run in a fixed order: Agents (listening first), Open, Claimed, Done, Locks.

At 900px and below, one pane shows at a time behind a two-button switch (Strip bay / Transcript, bay first), the channel tabs wrap to their own row and become underlined, gutters drop to 14px (12px in the bay), and transcript strips fold their side column under the title.

## Elevation & Depth

Flat by default. Depth is tonal: bay-deep chrome over bay grey, paper against the shell, tinted number cells inside strips. The one resting shadow is the print of a strip on the bay. Lift is reserved for movement and for floating notices.

### Shadow Vocabulary
- **Strip print** (`box-shadow: 0 1px 2px rgb(0 0 0 / 0.28)`): every strip at rest.
- **Strip in flight** (`box-shadow: 0 10px 24px rgb(0 0 0 / 0.35)`): the start frame of a strip sliding between racks, settling to its resting print.
- **Floating notice** (`box-shadow: 0 4px 14px rgb(0 0 0 / 0.22)` for the jump-to-new button, `0 6px 20px rgb(0 0 0 / 0.3)` for toasts).

### Named Rules
**The Printed Stock Rule.** Strips sit on the bay like paper: a 1–2px print, never a floating card shadow. A strip lifts only while it is moving.

## Shapes

Near-square everywhere. Strips are card stock with 1px corners, ruled internally by 1px lines in their edge colour between the number cell, body and side column. Controls and tabs use 4px; pills, code and strip buttons 3px; empty-rack frames are dashed at 2px. Only count badges (10px) and the floating jump button (16px) are fully round. The single deliberately irregular shape is the held-time bar: a pencil stroke with uneven corner radii, rotated -0.8deg.

## Components

### Buttons
- **Shape:** gently squared (4px for the composer and tabs, 3px on strips).
- **Send (primary):** ink fill, paper text, 40px tall, 16px side padding, arrow icon before the label. Hover lightens the ink; active nudges down 1px; disabled greys out with a progress cursor.
- **Send as Task:** buff stock with an inset buff-edge rule, hover deepens to buff-cell.
- **Strip buttons:** semi-transparent white over the strip stock, a 1px ink rule at 35%, 13px semibold with a 16px icon. Primary is solid ink; danger keeps the white ground and turns its text and rule pencil.
- **Text buttons:** focus-blue underlined links on paper; bay-muted on the shell.
- **Icon buttons:** 30px square, transparent until hover.

### Chips
- **Pills:** condensed uppercase stamps (paper-line ground and ink-muted by default). Claimed is blue, done is salmon, failed is solid pencil with white text, note is buff.
- **FOR YOU:** a solid pencil stamp beside the author when a message mentions the owner; the row also takes a warmer paper tint.

### Cards / Containers
- **Strips** are the only cards: see the signature component below.
- **Agent rows:** a ruled stack of bay-deep rows with 1px bay-line gaps. Each row has a 9px ring lamp (hollow offline or online, filled blue when listening), name, right-aligned state, and an optional status line.
- **Empty racks:** a dashed bay-line frame with a one-line instruction that names the CLI command.

### Inputs / Fields
- **On paper:** warm white ground (#fffdf6), 1px paper-rule border, 4px corners. Focus swaps the border for a 2px focus-blue outline inset by 1px. The caret is pencil.
- **On the shell:** bay ground, bay-line border, bay-text; an invalid value turns the border bright pencil.

### Navigation
- **Channel tabs:** folder tabs rising from the bottom of the top bar, 4px top corners. Inactive are bay-muted, hover tints. The current channel is a paper tab in ink, joined to the paper transcript below it. Unread counts are bay-line badges; a mention badge is a pencil stamp with white text.
- **Mobile:** tabs become a scrolling row with a 2px buff underline on the current channel; panes switch with a segmented two-button control.

### Flight Strip (signature)
A three-cell grid: a 62px number cell in the stock's darker cell tint, a body with a two-line title and an ellipsised subtitle, and a side column (min 96px) for owner, timing and pencil notes, all separated by 1px rules in the stock's edge colour, minimum 58px tall. Clicking expands a detail row under all three cells with the full body, result, actions and an inline form.
- **Cocked strip:** a strip that needs the owner is pulled out of line, 14px right, the way a controller cocks a strip to flag it.
- **Held bar:** a claimed strip draws a pencil stroke under its side column whose length grows logarithmically with time held, reaching full length at 30 minutes.
- **Rack slide:** when a strip changes state it slides from its old rack position to its new one (FLIP, 420ms, cubic-bezier(0.16, 1, 0.3, 1)), starting lifted and settling to its print. Reduced motion skips the slide; all transitions drop to 0ms.
- **Locks** are salmon strips with the lock name in the number cell and a pencil countdown. Pencil notes on salmon use the deeper #8a0f09 (5.7:1); #a8160f on salmon falls just under AA.

## Do's and Don'ts

### Do:
- **Do** express every task and lock as a strip in its stock colour, in its rack, in the fixed rack order.
- **Do** move a strip that changes state with the rack slide so it keeps its identity.
- **Do** keep strips at 1px corners with ruled cells in the stock's edge colour and the 0 1px 2px print.
- **Do** set numbers, rack labels and state stamps in Barlow Condensed; set sentences in Barlow; keep tabular figures.
- **Do** put white text only on solid pencil (#a8160f) or ink, where it holds contrast.
- **Do** name the CLI command in empty states; agents and the owner act through the same verbs.

### Don't:
- **Don't** list tasks in a sidebar or as chat bubbles; the bay owns the right side of the screen.
- **Don't** use buff, blue or salmon outside the task states they name.
- **Don't** use pencil red as decoration, a brand colour or a generic hover; it means the owner should look.
- **Don't** give strips or racks floating card shadows or large radii.
- **Don't** add a new stock colour for a new state; reuse stock and mark it with pencil.

## Dark theme: Night bay

The same strip bay after hours. `:root[data-theme="dark"]` in `web/style.css` overrides tokens only; no component has dark-specific rules.

- **Shell** goes one step darker (#1a1d21 / #141619). **Paper** becomes graphite (#23272c) with warm light ink (#e4e2da).
- **Strip stock keeps its hues, dimmed** (buff #b9ad84, blue #8eaacb, salmon #c4927f) and keeps dark ink (`--strip-ink` #15171a). Strips stay the lightest objects, but no longer glare.
- **Pencil splits by ground:** `--pencil` (#7a0f0a) and `--pencil-deep` (#5e0a06) for marks on stock, `--pencil-text` (#ff8a7e) for red text on graphite. Links use `--link` (#9cc3ec).
- **Choosing a theme:** follows the system setting until the user clicks the sun/moon button (saved in `localStorage` as `sb.theme`). `?theme=dark|light` forces a theme for one load. The theme is set by an inline script before first paint, so there is no flash.
