---
version: 1
slug: "damarxrider-switchboard-setupactivity-kt-cfdd6339"
primary_target: "android/app/src/main/java/io/github/damarxrider/switchboard/SetupActivity.kt"
related_targets: ["android/app/src/main/java/io/github/damarxrider/switchboard/SettingsActivity.kt"]
---

# Android setup and settings

Scope: the app's native screens: first-run setup (board address, then certificate check) and settings (address, certificate, notifications, log out). Mode: Operate. The board itself stays the web UI in the WebView; nothing native is drawn over it.

Audience: the owner (later: anyone self-hosting a board), once at setup, rarely in settings. Task: point the app at a board and trust it safely. Constraint: the board's own world (DESIGN.md), a metro map at midnight; Material conventions for controls, Back, insets.

## Direction contract

THESIS: The board keeps the whole screen; the app's own screens appear only to connect and to check trust. Refuses the default of a native toolbar wrapped around a web view.

OWN-WORLD: Midnight shell (#0b1a4a light, #060b26 dark) under setup in both themes and under the settings toolbar; settings stand on the board's side ground (#e9eff9 / #0e1848) with cards (#ffffff / #152052), so the light theme is light. Figtree throughout, 800 for headings, no tracked capitals; mono only for addresses and commands. 7dp radius. Scarlet fill (#cc1a2b / #ff5562) for the one primary action, scarlet text only for errors and a changed certificate; blue (#1747c9 / #9db8ff) for text buttons and focus.

STORY: The owner types the address, sees whether Android already trusts the board; if not, compares the fingerprint cell by cell with what the server prints, trusts it, and lands on the board's login.

FIRST VIEWPORT: Certificate step: Switchboard mark top left, heading "Is this your board?", the address in mono, one sentence, the full SHA-256 as a ruled 4-column grid of hex pairs, the server command in a box, Back and "Trust this board" pinned to the bottom.

FORM: Chrome-free setup with the fingerprint grid as the signature move. One world element: lines meeting at an interchange, in the room the address step leaves over; whole or absent, never beside or behind the task. No progress stations: a CA-trusted board skips the certificate and changing the address may skip the login, so the stops would be wrong. Launcher and notification icon are the web favicon's interchange.

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
