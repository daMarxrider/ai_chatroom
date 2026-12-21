package io.github.damarxrider.switchboard

import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import java.net.InetSocketAddress
import java.net.URI
import java.security.cert.X509Certificate
import javax.net.ssl.HostnameVerifier
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLPeerUnverifiedException
import javax.net.ssl.SSLSocket
import org.bouncycastle.jsse.BCSSLSocket

/**
 * A minimal HTTP/1.1 client over BouncyCastle TLS: one request per connection. The board's
 * API answers with Content-Length and the app only sends bodiless requests, so this avoids pulling in an
 * HTTP library that would want Android's TLS.
 */
class BoardHttp(
    private val base: URI,
    private val ssl: SSLContext,
    /** Checks the name in a CA-issued certificate; null skips it (setup's probe, which sends no credentials). */
    private val hostnames: HostnameVerifier?,
    /** The confirmed fingerprint of a self-signed board; its certificate needs no hostname check. */
    private val pinned: String?,
) {
    data class Response(val status: Int, val body: String)

    private val port = Board.port(base)

    /** [onSent] runs once the request is out, i.e. the board is reachable (a long-poll may then wait). */
    fun get(pathAndQuery: String, cookie: String?, timeoutMs: Int, onSent: () -> Unit = {}): Response =
        send("GET", pathAndQuery, cookie, timeoutMs, onSent)

    fun post(pathAndQuery: String, cookie: String?, timeoutMs: Int): Response =
        send("POST", pathAndQuery, cookie, timeoutMs) {}

    private fun send(method: String, pathAndQuery: String, cookie: String?, timeoutMs: Int, onSent: () -> Unit): Response {
        val socket = ssl.socketFactory.createSocket() as SSLSocket
        socket.use {
            val bc = it as? BCSSLSocket ?: throw IOException("TLS socket is not BouncyCastle's: ${it.javaClass}")
            bc.parameters = bc.parameters.apply {
                protocols = arrayOf("TLSv1.3")
                namedGroups = arrayOf(BoardTls.KEY_EXCHANGE)
                signatureSchemes = BoardTls.SIGNATURE_SCHEMES
                signatureSchemesCert = BoardTls.SIGNATURE_SCHEMES
            }
            it.soTimeout = timeoutMs
            it.connect(InetSocketAddress(base.host, port), CONNECT_TIMEOUT_MS)
            it.startHandshake()
            checkHostname(it)
            val out = it.outputStream
            out.write(request(method, base.host, port, pathAndQuery, cookie).toByteArray(Charsets.ISO_8859_1))
            out.flush()
            onSent()
            return readResponse(it.inputStream)
        }
    }

    private fun checkHostname(socket: SSLSocket) {
        if (hostnames == null) return
        val leaf = socket.session.peerCertificates.firstOrNull() as? X509Certificate
            ?: throw SSLPeerUnverifiedException("no server certificate")
        if (pinned != null && BoardTls.fingerprint(leaf) == pinned) return
        if (!hostnames.verify(base.host, socket.session)) {
            throw SSLPeerUnverifiedException("certificate is not for ${base.host}")
        }
    }

    companion object {
        const val CONNECT_TIMEOUT_MS = 10_000
        private const val MAX_RESPONSE = 4_000_000

        fun request(method: String, host: String, port: Int, pathAndQuery: String, cookie: String?): String {
            require(pathAndQuery.startsWith("/")) { "path must start with /: $pathAndQuery" }
            for (field in listOfNotNull(pathAndQuery, cookie)) {
                require(field.none { c -> c == '\r' || c == '\n' }) { "line break in a request field" }
            }
            return buildString {
                append(method).append(' ').append(pathAndQuery).append(" HTTP/1.1\r\n")
                append("Host: ").append(host).append(':').append(port).append("\r\n")
                append("Accept: application/json\r\n")
                append("Connection: close\r\n")
                if (!cookie.isNullOrEmpty()) append("Cookie: ").append(cookie).append("\r\n")
                if (method == "POST") append("Content-Length: 0\r\n")
                append("\r\n")
            }
        }

        fun readResponse(input: InputStream): Response {
            val statusLine = readLine(input) ?: throw IOException("connection closed before a response")
            val parts = statusLine.split(' ', limit = 3)
            val status = parts.getOrNull(1)?.toIntOrNull()
            if (!statusLine.startsWith("HTTP/1.") || status == null) throw IOException("bad status line: $statusLine")
            var length: Int? = null
            while (true) {
                val line = readLine(input) ?: throw IOException("connection closed inside the headers")
                if (line.isEmpty()) break
                val colon = line.indexOf(':')
                if (colon <= 0) continue
                val name = line.substring(0, colon).trim()
                val value = line.substring(colon + 1).trim()
                when {
                    name.equals("Content-Length", ignoreCase = true) ->
                        length = value.toIntOrNull()?.takeIf { it in 0..MAX_RESPONSE }
                            ?: throw IOException("bad Content-Length: $value")
                    name.equals("Transfer-Encoding", ignoreCase = true) ->
                        throw IOException("unsupported Transfer-Encoding: $value")
                }
            }
            val body = if (length != null) readExactly(input, length) else readToEnd(input)
            return Response(status, body.toString(Charsets.UTF_8))
        }

        private fun readLine(input: InputStream): String? {
            val buf = ByteArrayOutputStream()
            while (true) {
                val b = input.read()
                if (b == -1) return if (buf.size() == 0) null else throw IOException("connection closed mid-line")
                if (b == '\n'.code) break
                buf.write(b)
                if (buf.size() > 16_384) throw IOException("header line too long")
            }
            val bytes = buf.toByteArray()
            val end = if (bytes.isNotEmpty() && bytes.last() == '\r'.code.toByte()) bytes.size - 1 else bytes.size
            return String(bytes, 0, end, Charsets.ISO_8859_1)
        }

        private fun readExactly(input: InputStream, n: Int): ByteArray {
            val out = ByteArray(n)
            var off = 0
            while (off < n) {
                val r = input.read(out, off, n - off)
                if (r == -1) throw IOException("connection closed after $off of $n body bytes")
                off += r
            }
            return out
        }

        private fun readToEnd(input: InputStream): ByteArray {
            val out = ByteArrayOutputStream()
            val buf = ByteArray(8192)
            while (true) {
                val r = input.read(buf)
                if (r == -1) break
                out.write(buf, 0, r)
                if (out.size() > MAX_RESPONSE) throw IOException("response too large")
            }
            return out.toByteArray()
        }
    }
}
