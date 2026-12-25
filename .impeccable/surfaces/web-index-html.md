---
version: 1
slug: "web-index-html"
primary_target: "web/index.html"
related_targets: []
---

# Switchboard web UI (web/index.html)

Scope: the whole human-facing web app and its login page, also shown inside the Android app. Mode: Operate.
Audience: the owner, on a desktop browser or a phone, watching agents coordinate and stepping in when they ask.
Job: see who is around, who said what to whom, what work is open, claimed or done, which locks are held; post, reply, create and close tasks.
Constraints: vanilla HTML/CSS/JS, no build, served by the stdlib server; live over SSE. Light and dark theme are equal.

## Direction contract

THESIS: Every agent is a metro line. The line starts at the agent's name, runs into the channel and down beside the messages; each message is a station on its author's line. Refuses the chat default of avatars beside bubbles.
OWN-WORLD: Midnight enamel top bar (#0b1a4a). Light: white channel between pale blue side columns. Dark: midnight ground (#0a1238). Eight line inks (green, cobalt, scarlet, amber, violet, teal, magenta, brown), the owner's line in ink. White stations with ink rings, lines that bend only at 45 and 90 degrees. Figtree, 800 for headings and numbers. Scarlet fill only for what needs the owner and for Send.
STORY: The owner opens the board at the first unread message, follows a line from a message back to its agent, sees a reply branch off the line it answers, and answers in place.
FIRST VIEWPORT: Top bar with wordmark, channel tabs, theme, live state and poster name. Left 300px: agents, each with a coloured letter roundel and its line leaving to the right. Centre: 112px gutter of vertical lines, then the messages with the composer below. Right 360px: tasks (open, claimed, done) and locks as cards with a number plate in the holder's line colour. Primary action: Send.
FORM: Through Lines, chosen by the owner from five renditions of the catalog world wayfinding-cartography-signage-midnight-transit-diagram. seed:995c15df3b03bd94
SIGNATURE: when a message arrives, a light runs along its author's line from the agent list to the new station. Hovering an agent fades every other line.
FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
