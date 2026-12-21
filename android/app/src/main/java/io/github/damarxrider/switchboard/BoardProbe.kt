package io.github.damarxrider.switchboard

import java.io.IOException
import java.net.URI
import javax.net.ssl.HostnameVerifier
import javax.net.ssl.X509TrustManager
import org.json.JSONException
import org.json.JSONObject

/**
 * Setup's first contact with a board: is it reachable, is it a Switchboard, and does Android
 * already trust its certificate? Sends no credentials, so it may look before trusting.
 */
class BoardProbe(
    private val system: X509TrustManager,
    private val hostnames: HostnameVerifier,
    private val connect: (URI, X509TrustManager, HostnameVerifier?) -> BoardHttp =
        { uri, trust, names -> BoardHttp(uri, BoardTls.sslContext(trust), names, null) },
) {
    sealed interface Result {
        /** A CA Android trusts issued the certificate for this name: nothing to confirm. */
        data class Trusted(val uri: URI) : Result
        /** Self-signed (or otherwise unknown): the owner compares and confirms [fingerprint]. */
        data class Confirm(val uri: URI, val fingerprint: String) : Result
        data class Failed(val failure: Failure, val detail: String) : Result
    }

    enum class Failure { UNREACHABLE, TLS, NOT_A_BOARD }

    fun probe(uri: URI): Result {
        val recorder = BoardTls.Recorder()
        val health = try {
            connect(uri, recorder, null).get(HEALTH, null, TIMEOUT_MS)
        } catch (e: IOException) {
            val failure = if (BoardTls.isTlsFailure(e)) Failure.TLS else Failure.UNREACHABLE
            return Result.Failed(failure, reason(e))
        }
        if (!isBoard(health)) return Result.Failed(Failure.NOT_A_BOARD, "HTTP ${health.status}")
        val leaf = recorder.chain.firstOrNull() ?: return Result.Failed(Failure.TLS, "no certificate")
        return try {
            connect(uri, BoardTls.boardTrust(null, system), hostnames).get(HEALTH, null, TIMEOUT_MS)
            Result.Trusted(uri)
        } catch (e: IOException) {
            // Certificate not from a trusted CA, or not for this name: the owner decides.
            if (BoardTls.isTlsFailure(e)) Result.Confirm(uri, BoardTls.fingerprint(leaf))
            else Result.Failed(Failure.UNREACHABLE, reason(e))
        }
    }

    companion object {
        const val HEALTH = "/api/health"
        private const val TIMEOUT_MS = 15_000

        /** A short cause for the owner instead of the socket's full message. */
        fun reason(e: Throwable): String {
            val chain = generateSequence(e) { it.cause }.take(8).toList()
            return when {
                chain.any { it is java.net.UnknownHostException } -> "unknown name"
                chain.any { it is java.net.ConnectException && it.message?.contains("ECONNREFUSED") != false } -> "connection refused"
                chain.any { it is java.net.SocketTimeoutException } || chain.any { it.message?.contains("ETIMEDOUT") == true } -> "no answer"
                chain.any { it is java.net.NoRouteToHostException || it.message?.contains("EHOSTUNREACH") == true || it.message?.contains("ENETUNREACH") == true } -> "no route to it"
                else -> e.message?.take(80) ?: e.javaClass.simpleName
            }
        }

        /** A board answers its health check with {"ok": true, "app": "switchboard", ...}. */
        fun isBoard(r: BoardHttp.Response): Boolean = r.status == 200 && try {
            val json = JSONObject(r.body)
            json.optBoolean("ok") && (json.optString("app") == "switchboard" || json.has("seq"))
        } catch (e: JSONException) {
            false
        }
    }
}
