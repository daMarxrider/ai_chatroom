package io.github.damarxrider.switchboard

import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.SharedPreferences
import android.content.pm.ServiceInfo
import android.net.ConnectivityManager
import android.net.Network
import android.os.IBinder
import android.os.PowerManager
import android.util.Log
import java.io.IOException
import java.security.GeneralSecurityException

/**
 * Keeps a long-poll open on the owner's inbox and turns each new item into a notification.
 * The board has no push service and the server makes no outgoing connections, so the phone
 * holds the line itself: over the LAN at home, over WireGuard outside.
 */
class InboxService : Service() {
    private lateinit var prefs: Prefs
    private lateinit var poller: InboxPoller
    private lateinit var wakeLock: PowerManager.WakeLock
    @Volatile private var running = false
    private var worker: Thread? = null
    private val signal = Object()
    @Volatile private var lastStatus: String? = null

    private val prefListener = SharedPreferences.OnSharedPreferenceChangeListener { _, key ->
        if (key == Prefs.KEY_COOKIE || key == Prefs.KEY_ME) wake()
    }

    private val networkCallback = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) = wake()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        prefs = Prefs(this)
        Notifications.createChannels(this)
        val http = BoardHttp(Board.url, BoardTls.sslContext(Board.pins(this)))
        poller = InboxPoller(
            // Show "Listening" as soon as the board takes the request, not only when the
            // long-poll returns up to a minute later.
            fetch = { path, timeout -> http.get(path, prefs.cookie, timeout) { setStatus(getString(R.string.status_listening, prefs.me)) } },
            cursorStore = object : InboxPoller.CursorStore {
                override var cursor: Long
                    get() = prefs.cursor
                    set(v) { prefs.cursor = v }
            },
        )
        wakeLock = getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "switchboard:inbox")
            .apply { setReferenceCounted(false) }
        prefs.raw.registerOnSharedPreferenceChangeListener(prefListener)
        getSystemService(ConnectivityManager::class.java).registerDefaultNetworkCallback(networkCallback)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val text = lastStatus ?: getString(R.string.status_connecting)
        startForeground(Notifications.ID_STATUS, Notifications.status(this, text), ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        if (worker == null) {
            running = true
            worker = Thread(::loop, "inbox").apply { isDaemon = true; start() }
        } else {
            wake()
        }
        return START_STICKY
    }

    override fun onDestroy() {
        running = false
        wake()
        prefs.raw.unregisterOnSharedPreferenceChangeListener(prefListener)
        runCatching { getSystemService(ConnectivityManager::class.java).unregisterNetworkCallback(networkCallback) }
        if (wakeLock.isHeld) wakeLock.release()
        super.onDestroy()
    }

    private fun wake() = synchronized(signal) { signal.notifyAll() }

    private fun sleep(ms: Long) = synchronized(signal) { if (running) signal.wait(ms) }

    private fun setStatus(text: String) {
        if (text == lastStatus) return
        lastStatus = text
        Notifications.updateStatus(this, text)
    }

    private fun loop() {
        var backoff = MIN_BACKOFF_MS
        var loggedOutCookie: String? = null
        while (running) {
            // Long enough to send the next request after a response woke the device; it runs
            // out while the long-poll blocks, so the phone can sleep in between.
            wakeLock.acquire(WAKE_MS)
            val cookie = prefs.cookie
            if (cookie == null || cookie == loggedOutCookie) {
                setStatus(getString(R.string.status_logged_out))
                sleep(LOGGED_OUT_RECHECK_MS) // woken early when a new cookie is saved
                continue
            }
            val me = prefs.me
            try {
                when (val result = poller.step(me)) {
                    is InboxPoller.Result.Delivered -> {
                        backoff = MIN_BACKOFF_MS
                        loggedOutCookie = null
                        Notifications.clearLoggedOut(this)
                        setStatus(getString(R.string.status_listening, me))
                        if (!MainActivity.visible && result.items.isNotEmpty()) {
                            result.items.forEach { Notifications.message(this, it) }
                            Notifications.summary(this)
                        }
                    }
                    InboxPoller.Result.LoggedOut -> {
                        loggedOutCookie = cookie
                        Notifications.loggedOut(this)
                    }
                }
            } catch (e: Exception) {
                if (e !is IOException && e !is GeneralSecurityException && e !is org.json.JSONException) throw e
                Log.w(TAG, "inbox poll failed, retrying in ${backoff / 1000}s", e)
                setStatus(getString(R.string.status_unreachable, e.message ?: e.javaClass.simpleName))
                sleep(backoff) // woken early when a network comes up
                backoff = (backoff * 2).coerceAtMost(MAX_BACKOFF_MS)
            }
        }
    }

    companion object {
        private const val TAG = "InboxService"
        private const val MIN_BACKOFF_MS = 2_000L
        private const val MAX_BACKOFF_MS = 60_000L
        private const val WAKE_MS = 15_000L
        private const val LOGGED_OUT_RECHECK_MS = 300_000L

        fun start(context: Context) {
            context.startForegroundService(Intent(context, InboxService::class.java))
        }
    }
}
