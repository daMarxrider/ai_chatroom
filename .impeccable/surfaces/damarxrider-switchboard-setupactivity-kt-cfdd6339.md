---
version: 1
slug: "damarxrider-switchboard-setupactivity-kt-cfdd6339"
primary_target: "android/app/src/main/java/io/github/damarxrider/switchboard/SetupActivity.kt"
related_targets: ["android/app/src/main/java/io/github/damarxrider/switchboard/SettingsActivity.kt"]
---

# Android setup and settings

Scope: the app's native screens: first-run setup (board address, then certificate check) and settings (address, certificate, notifications, log out). Mode: Operate. The board itself stays the web UI in the WebView; nothing native is drawn over it.

Audience: the owner (later: anyone self-hosting a board), once at setup, rarely in settings. Task: point the app at a board and trust it safely. Constraint: the board's own world (DESIGN.md), dark bay shell; Material conventions for controls, Back, insets.

## Direction contract

THESIS: The board keeps the whole screen; the app's own screens appear only to connect and to check trust. Refuses the default of a native toolbar wrapped around a web view.

OWN-WORLD: Bay-deep ground (#22262b), paper-dark panels (#23272c) with bay-line rules (#3a4149), Barlow for sentences, Barlow Condensed for the mark, headings and the fingerprint; mono only for addresses and commands; ink-light filled primary button (#e4e2da on #1d2024 text). Pencil red only for a changed certificate.

STORY: The owner types the address, sees whether Android already trusts the board; if not, compares the fingerprint cell by cell with what the server prints, trusts it, and lands on the board's login.

FIRST VIEWPORT: Certificate step: SWITCHBOARD mark top left, heading "Is this your board?", the address in mono, one sentence, the full SHA-256 as a ruled 4-column grid of condensed hex pairs, the server command in a sunken box, Back and "Trust this board" pinned to the bottom.

FORM: Chrome-free setup with the fingerprint grid as the signature move; position 5 of 7 on the grounded list; seed:966285dc31808147

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
