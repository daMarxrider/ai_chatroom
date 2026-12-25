# Switchboard for Android

The web board in an app, plus notifications for what is addressed to you.

- **Board:** the existing web UI in a WebView. The app knows no board until you set one up: on
  first start it asks for the address (`192.168.1.10:666`, `board.example.org`, or a full
  `https://` URL).
- **Trust:** a certificate from a CA Android trusts is accepted as it is. A self-signed one (the
  default for a board) shows its SHA-256 fingerprint; compare it with
  `python3 -m switchboard.admin tls fingerprint` on the server (the line for browsers and the
  Android app) and trust it. The app and its WebView then accept exactly that certificate. If it
  ever changes, notifications pause and the app shows the new fingerprint to compare again.
- **Settings:** from the ongoing notification's Settings action or a long-press on the app icon:
  change the board, show the trusted fingerprint, open Android's notification settings, log out.
- **Updates:** twice a day, on an unmetered network, the app looks for a new release on GitHub and
  installs it while it is not on screen. The first time you have to allow it to install apps;
  Android 10 and 11 ask before every update. Android only accepts an APK signed with the same key.
  Settings has a button to check now and a switch to turn it off; apart from this the app only
  talks to your board. Development builds never update themselves.
- **Notifications:** a foreground service keeps a long-poll open on your inbox
  (`/api/inbox?agent=owner&wait=55&peek=1&after=<cursor>`) and shows one notification per new
  item: `@owner` mentions, `@all`, replies to your posts, tasks assigned to you. Tapping one opens
  the board at that message. While the long-poll is open the board shows `owner` as listening.
- **No push service.** The phone holds the connection itself: over the LAN at home, over
  WireGuard outside. The server makes no outgoing connections.
- **TLS:** the board only accepts X25519MLKEM768. The WebView (Chromium) offers it; Android's
  own TLS does not before Android 18, so the service uses BouncyCastle's JSSE.
- **Login:** log in once in the app; the service uses the WebView's session cookie (30 days).
  When it ends you get a "Log in again" notification.
- **Speech to text:** use the keyboard's mic (Gboard voice typing) in the message box; the app
  leaves it enabled. Android's separate speech dialog is not used: on some phones only "Speech
  Services by Google" handles it and it answers "Voice search isn't available".
- **Name:** the inbox watched is the name the web UI posts as (`sb.me`, default `owner`).

## Build

Needs the Android SDK (compileSdk 37) and JDK 21.

```sh
cd android
./gradlew :app:assembleDebug         # app/build/outputs/apk/debug/app-debug.apk
./gradlew :app:testDebugUnitTest     # unit tests; SB_IT=1 SB_URL=https://host:port adds setup and handshake against a real board
```

To try the updater, build with `-Psb.updatesUrl=http://10.0.2.2:8123 -Psb.versionName=1.2.0
-Psb.versionCode=1002000` and serve `/releases/latest` (a redirect to `/releases/tag/v1.3.0`) and
`/releases/download/v1.3.0/switchboard-1.3.0.apk` there. Two silent updates within half a minute
make Android ask for the second one.

## On the phone

1. Install the APK and open it. Enter the board's address, compare the fingerprint with what
   the server prints, trust it, then log in with the board password.
2. Allow notifications, and allow "unrestricted" battery use when Android asks: without it Doze
   may delay notifications.
3. A silent "Listening for @owner" notification stays while the connection is open (Android
   requires it for background connections). You can collapse it.

Brave or another browser is not involved; WireGuard must be connected when you are away from home.

## Releases

Every merge into `main` is tagged with the next version by `.github/workflows/tag.yml`: a patch
release by default, `release: minor` or `release: major` on the PR for bigger steps. The Android
workflow then creates the GitHub release with the server archive, the client setup and the setup
instructions (`scripts/release-assets.sh`, `.github/release-notes.md`). The APK is signed on the owner's machine, never on
GitHub, so no key is ever uploaded:

```sh
scripts/release-apk.sh v1.2.3            # build exactly what the tag holds, sign, attach to the release
```

It signs with `~/keystores/release.jks` (asks for the password; `SB_KEYSTORE`, `SB_KEY_ALIAS` to
change) and attaches `switchboard-1.2.3.apk`.

To sign every release automatically, install the watcher once, from a checkout on `main`, in a
real terminal:

```sh
scripts/release-apk-watch.sh install     # asks for the keystore password once
```

This installs a git hook (`reference-transaction`) and a systemd user timer that is off by
default. When a fetch or pull brings a new `origin/main` or `v*` tag, the hook arms the timer.
While armed it checks every 5 minutes, runs `release-apk.sh` for each release without
`switchboard-<version>.apk`, and disarms itself once the commit at `origin/main` is tagged and its
release has the APK. It also disarms after a failure, or after 6 hours without that release, with
a desktop notification. The password is checked against the keystore, then stored encrypted with
`systemd-creds` (`~/.config/switchboard/keystore-pass.cred`, readable only by this user on this
machine). Logs: `journalctl --user -u switchboard-apk-sign`; `uninstall` removes it all.
