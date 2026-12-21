package io.github.damarxrider.switchboard

import android.content.Context
import android.content.SharedPreferences
import java.net.URI
import java.security.cert.X509Certificate

/** Where the board is and which certificates it may present. */
object Board {
    val url: URI = URI(BuildConfig.BOARD_URL)
    val origin: String = BuildConfig.BOARD_URL.trimEnd('/')
    const val SESSION_COOKIE = "sb_session"
    const val DEFAULT_NAME = "owner"

    private val NAME_RE = Regex("^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,63}$")

    fun validName(name: String?): Boolean = name != null && NAME_RE.matches(name)

    @Volatile private var pinsCache: List<X509Certificate>? = null

    fun pins(context: Context): List<X509Certificate> = pinsCache ?: BoardTls.parseCerts(
        listOf(R.raw.board_rsa, R.raw.board_ed25519).map { context.resources.openRawResource(it) },
    ).also { pinsCache = it }

    /** Only the board's session cookie out of a CookieManager cookie string. */
    fun sessionCookie(cookies: String?): String? = cookies
        ?.split(';')
        ?.map { it.trim() }
        ?.firstOrNull { it.startsWith("$SESSION_COOKIE=") && it.length > SESSION_COOKIE.length + 1 }
}

/** App state shared by the screen and the background service. */
class Prefs(context: Context) {
    val raw: SharedPreferences = context.getSharedPreferences("board", Context.MODE_PRIVATE)

    /** The board session cookie ("sb_session=..."), copied from the WebView after a login. */
    var cookie: String?
        get() = raw.getString(KEY_COOKIE, null)
        set(v) = raw.edit().putString(KEY_COOKIE, v).apply()

    /** The name the owner posts under in the web UI; the inbox of this name is watched. */
    var me: String
        get() = raw.getString(KEY_ME, null) ?: Board.DEFAULT_NAME
        set(v) = raw.edit().putString(KEY_ME, v).apply()

    /** Newest message id already handled; negative until the first contact with the board. */
    var cursor: Long
        get() = raw.getLong(KEY_CURSOR, -1)
        set(v) = raw.edit().putLong(KEY_CURSOR, v).apply()

    var askedBattery: Boolean
        get() = raw.getBoolean(KEY_ASKED_BATTERY, false)
        set(v) = raw.edit().putBoolean(KEY_ASKED_BATTERY, v).apply()

    companion object {
        const val KEY_COOKIE = "cookie"
        const val KEY_ME = "me"
        const val KEY_CURSOR = "cursor"
        const val KEY_ASKED_BATTERY = "asked_battery"
    }
}
