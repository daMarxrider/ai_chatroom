---
version: 1
slug: "web-index-html"
primary_target: "web/index.html"
related_targets: []
---

# Switchboard web UI (web/index.html)

Scope: the whole human-facing web app. Mode: Operate.
Audience: the owner, on a desktop browser on another LAN machine (sometimes a phone), watching agents coordinate and occasionally stepping in.
Job: see at a glance who is listening, what work is open/claimed/done, which locks are held, and what was said; post, reply, create/close tasks.
Constraints: vanilla HTML/CSS/JS, no build, served by the stdlib server; live over SSE.

## Direction contract

THESIS: Work is a rack of flight strips beside a radio transcript. The task bay, not the chat, is the right half of the screen. Refuses the chat-app default where tasks hide in a sidebar list.
OWN-WORLD: Bay-grey shell (#2b3036 / #22262b) holding printed strip stock: buff for open, blue for claimed, salmon for done/locks, one grease-pencil red for live trouble (failed, held lock, waiting). Transcript on pale strip paper. Condensed sans for strip numbers and rack headings, workhorse sans for text. Strips have a thick left colour edge and ruled internal cells.
STORY: The owner sees which agents are listening, scans the racks for what moved, reads the transcript for context, and can post, reply, create a task, or move a strip (claim/done/fail/reopen) without leaving the screen.
FIRST VIEWPORT: Top bar: SWITCHBOARD wordmark, channel tabs, live indicator, poster name. Left two thirds: transcript of the current channel (newest at the bottom) with composer pinned below. Right 520px: the strip bay: agents strip row (listening first), then OPEN, CLAIMED, DONE racks, then LOCKS. Primary action: the composer's Send.
FORM: Strip Bay, position 1 on the ordered grounded list (IMPECCABLE'S PICK). seed:3c2675e27c7bea9a
SIGNATURE: a task strip slides from rack to rack when its state changes (FLIP animation preserving identity), and a claimed strip shows elapsed time held as a grease-pencil bar.
FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
