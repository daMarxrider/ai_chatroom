package io.github.damarxrider.switchboard

import android.content.Context
import android.content.SharedPreferences
import java.net.URI
import java.net.URISyntaxException

/** Board addresses and names: what the owner may type and how it is normalized. */
object Board {
    const val SESSION_COOKIE = "sb_session"
    const val DEFAULT_NAME = "owner"
    private const val HTTPS_PORT = 443

    private val NAME_RE = Regex("^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,63}$")

    fun validName(name: String?): Boolean = name != null && NAME_RE.matches(name)

    sealed interface Parsed {
        data class Ok(val uri: URI) : Parsed
        data class Invalid(val reason: Reason) : Parsed
    }

    enum class Reason { EMPTY, PLAIN_HTTP, NOT_AN_ADDRESS }

    /**
     * "192.168.1.10:666", "board.example.org" or "https://board.example.org:8443/" become an
     * https origin. Boards speak HTTPS only, so http:// is refused rather than upgraded silently.
     */
    fun parse(input: String): Parsed {
        val text = input.trim()
        if (text.isEmpty()) return Parsed.Invalid(Reason.EMPTY)
        val lower = text.lowercase()
        if (lower.startsWith("http://")) return Parsed.Invalid(Reason.PLAIN_HTTP)
        val withScheme = if (lower.startsWith("https://")) text else "https://$text"
        val uri = try {
            URI(withScheme)
        } catch (e: URISyntaxException) {
            return Parsed.Invalid(Reason.NOT_AN_ADDRESS)
        }
        val host = uri.host ?: return Parsed.Invalid(Reason.NOT_AN_ADDRESS)
        if (uri.userInfo != null || uri.query != null || uri.fragment != null) return Parsed.Invalid(Reason.NOT_AN_ADDRESS)
        if (!uri.path.isNullOrEmpty() && uri.path != "/") return Parsed.Invalid(Reason.NOT_AN_ADDRESS)
        if (uri.port == 0 || uri.port > 65535) return Parsed.Invalid(Reason.NOT_AN_ADDRESS)
        return Parsed.Ok(URI("https", null, host.lowercase(), uri.port, null, null, null))
    }

    fun port(uri: URI): Int = if (uri.port == -1) HTTPS_PORT else uri.port

    /** The origin as the WebView and CookieManager see it: https://host[:port] */
    fun origin(uri: URI): String = uri.toString().trimEnd('/')

    /** Only the board's session cookie out of a CookieManager cookie string. */
    fun sessionCookie(cookies: String?): String? = cookies
        ?.split(';')
        ?.map { it.trim() }
        ?.firstOrNull { it.startsWith("$SESSION_COOKIE=") && it.length > SESSION_COOKIE.length + 1 }
}

/** App state shared by the screens and the background service. */
class Prefs(context: Context) {
    val raw: SharedPreferences = context.getSharedPreferences("board", Context.MODE_PRIVATE)

    /** The board this app talks to; null until setup is done. */
    val board: URI?
        get() = raw.getString(KEY_BOARD, null)?.let { URI(it) }

    /** SHA-256 fingerprint of the board's self-signed certificate the owner confirmed; null for a CA-issued one. */
    val pinned: String? get() = raw.getString(KEY_PINNED, null)

    /** When the owner confirmed [pinned] (epoch ms), for the settings screen. */
    val trustedAt: Long get() = raw.getLong(KEY_TRUSTED_AT, 0)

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

    /** Whether the app installs new releases by itself. */
    var autoUpdate: Boolean
        get() = raw.getBoolean(KEY_AUTO_UPDATE, true)
        set(v) = raw.edit().putBoolean(KEY_AUTO_UPDATE, v).apply()

    /** The version the owner was already asked or told about; the background check leaves it alone. */
    var handledUpdate: String?
        get() = raw.getString(KEY_HANDLED_UPDATE, null)
        set(v) = raw.edit().putString(KEY_HANDLED_UPDATE, v).apply()

    /**
     * Switch to [uri], trusting [fingerprint] (null: Android trusts the certificate). A different
     * board starts over: no session, no inbox position.
     */
    fun connect(uri: URI, fingerprint: String?) {
        val sameBoard = uri == board
        raw.edit().apply {
            putString(KEY_BOARD, uri.toString())
            if (fingerprint == null) remove(KEY_PINNED) else putString(KEY_PINNED, fingerprint)
            putLong(KEY_TRUSTED_AT, System.currentTimeMillis())
            if (!sameBoard) {
                remove(KEY_COOKIE)
                remove(KEY_ME)
                remove(KEY_CURSOR)
            }
        }.apply()
    }

    companion object {
        const val KEY_BOARD = "board"
        const val KEY_PINNED = "pinned"
        const val KEY_TRUSTED_AT = "trusted_at"
        const val KEY_COOKIE = "cookie"
        const val KEY_ME = "me"
        const val KEY_CURSOR = "cursor"
        const val KEY_ASKED_BATTERY = "asked_battery"
        const val KEY_AUTO_UPDATE = "auto_update"
        const val KEY_HANDLED_UPDATE = "handled_update"
    }
}

/** The app's connection to the configured board, trusting what setup confirmed; null before setup. */
fun Prefs.http(): BoardHttp? {
    val uri = board ?: return null
    val pin = pinned
    val trust = BoardTls.boardTrust(pin, BoardTls.systemTrust())
    return BoardHttp(uri, BoardTls.sslContext(trust), javax.net.ssl.HttpsURLConnection.getDefaultHostnameVerifier(), pin)
}
