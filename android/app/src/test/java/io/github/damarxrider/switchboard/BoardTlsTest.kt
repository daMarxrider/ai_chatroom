package io.github.damarxrider.switchboard

import java.io.File
import java.security.cert.CertificateException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assume.assumeTrue
import org.junit.Test

class BoardTlsTest {
    private val raw = File("src/main/res/raw")
    private fun certs(vararg names: String) = BoardTls.parseCerts(names.map { File(raw, it).inputStream() })

    @Test
    fun trustsOnlyThePinnedCertificate() {
        assumeTrue("run fetch-certs.sh first", File(raw, "board_rsa.crt").exists())
        val (rsa, ed) = certs("board_rsa.crt", "board_ed25519.crt")
        val onlyRsa = BoardTls.pinningTrustManager(listOf(rsa))
        onlyRsa.checkServerTrusted(arrayOf(rsa), "RSA")
        assertThrows(CertificateException::class.java) { onlyRsa.checkServerTrusted(arrayOf(ed), "EdDSA") }
        assertThrows(CertificateException::class.java) { onlyRsa.checkServerTrusted(emptyArray(), "RSA") }
    }

    /**
     * Against the real board: proves BouncyCastle negotiates X25519MLKEM768 (the board accepts
     * nothing else) and that the pinned certificate matches. Set SB_IT=1 to run.
     */
    @Test
    fun handshakeWithTheRealBoard() {
        assumeTrue(System.getenv("SB_IT") == "1")
        val pins = certs("board_rsa.crt", "board_ed25519.crt")
        val http = BoardHttp(java.net.URI(System.getenv("SB_URL") ?: "https://192.168.1.10:666"), BoardTls.sslContext(pins))
        val r = http.get("/api/health", null, 15_000)
        assertEquals(r.body, 200, r.status)
        // Without a session the inbox is refused, which is what the app treats as logged out.
        val inbox = http.get(Inbox.path("owner", 1), null, 15_000)
        assertEquals(inbox.body, 401, inbox.status)
    }
}
