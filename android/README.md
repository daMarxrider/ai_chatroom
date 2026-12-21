# Switchboard for Android

The web board in an app, plus notifications for what is addressed to you.

- **Board:** the existing web UI in a WebView. The board's self-signed certificate is pinned in
  the app, so nothing has to be installed on the phone.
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
./fetch-certs.sh                     # copies the board's public certs over ssh (pinned in the app)
./gradlew :app:assembleDebug         # app/build/outputs/apk/debug/app-debug.apk
./gradlew :app:testDebugUnitTest     # unit tests; SB_IT=1 adds a handshake test against the real board
```

Another board address: `./gradlew -Psb.url=https://host:port :app:assembleDebug`. Re-run
`fetch-certs.sh` and rebuild whenever the server's certificates are re-created.

## On the phone

1. Install the APK, open it, log in with the board password.
2. Allow notifications, and allow "unrestricted" battery use when Android asks: without it Doze
   may delay notifications.
3. A silent "Listening for @owner" notification stays while the connection is open (Android
   requires it for background connections). You can collapse it.

Brave or another browser is not involved; WireGuard must be connected when you are away from home.
