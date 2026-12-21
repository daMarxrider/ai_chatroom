package io.github.damarxrider.switchboard

import java.net.URI
import java.security.cert.CertificateException
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.X509TrustManager
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test

class BoardTlsTest {
    /** Throwaway self-signed certificates made for these tests only. */
    private fun cert(name: String): X509Certificate = javaClass.classLoader!!.getResourceAsStream(name).use {
        CertificateFactory.getInstance("X.509").generateCertificate(it) as X509Certificate
    }

    private val a = cert("test_a.pem")
    private val b = cert("test_b.pem")

    /** Stands in for the phone's CA store: trusts nothing. */
    private val noCas = object : X509TrustManager {
        override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) =
            throw CertificateException("not from a trusted CA")
        override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) = Unit
        override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
    }

    @Test
    fun fingerprintIsTheSha256OfTheCertificateAsOpensslPrintsIt() {
        // openssl x509 -in test_a.pem -noout -fingerprint -sha256
        assertEquals(
            "CD:9D:EF:C1:50:64:E0:AA:F5:CD:2C:4D:FD:89:F3:FC:2A:4B:1D:9E:20:BA:41:6A:4B:71:21:25:01:B0:8B:32",
            BoardTls.fingerprint(a),
        )
    }

    @Test
    fun aPinnedCertificateIsTrustedEvenThoughNoCaIssuedIt() {
        BoardTls.boardTrust(BoardTls.fingerprint(a), noCas).checkServerTrusted(arrayOf(a), "RSA")
    }

    @Test
    fun aDifferentCertificateIsRefusedWhenNoCaVouchesForIt() {
        val trust = BoardTls.boardTrust(BoardTls.fingerprint(a), noCas)
        assertThrows(CertificateException::class.java) { trust.checkServerTrusted(arrayOf(b), "RSA") }
        assertThrows(CertificateException::class.java) { trust.checkServerTrusted(emptyArray(), "RSA") }
    }

    @Test
    fun withoutAPinOnlyTheCaStoreDecides() {
        assertThrows(CertificateException::class.java) { BoardTls.boardTrust(null, noCas).checkServerTrusted(arrayOf(a), "RSA") }
    }

    @Test
    fun theRecorderAcceptsAnythingAndKeepsTheChain() {
        val recorder = BoardTls.Recorder()
        recorder.checkServerTrusted(arrayOf(b, a), "RSA")
        assertEquals(listOf(b, a), recorder.chain)
    }

    @Test
    fun bouncyCastleAlertsCountAsTlsFailuresAndNetworkErrorsDoNot() {
        val alert = org.bouncycastle.tls.TlsFatalAlert(org.bouncycastle.tls.AlertDescription.certificate_unknown)
        assertTrue(BoardTls.isTlsFailure(alert))
        assertTrue(BoardTls.isTlsFailure(java.io.IOException("wrapped", alert)))
        assertTrue(BoardTls.isTlsFailure(javax.net.ssl.SSLHandshakeException("x")))
        assertFalse(BoardTls.isTlsFailure(java.net.ConnectException("Connection refused")))
        assertFalse(BoardTls.isTlsFailure(java.net.SocketTimeoutException("timeout")))
    }

    /**
     * Against a real board (SB_IT=1 SB_URL=https://host:port): BouncyCastle negotiates X25519MLKEM768
     * (a board accepts nothing else), setup's probe sees a self-signed certificate, and once that
     * fingerprint is trusted the app's own connection works and is refused without a session.
     */
    @Test
    fun setupAndTrustAgainstARealBoard() {
        val url = System.getenv("SB_URL")
        assumeTrue(System.getenv("SB_IT") == "1" && url != null)
        val uri = (Board.parse(url!!) as Board.Parsed.Ok).uri
        val probe = BoardProbe(noCas, HttpsURLConnection.getDefaultHostnameVerifier()).probe(uri)
        assertTrue("$probe", probe is BoardProbe.Result.Confirm)
        val pin = (probe as BoardProbe.Result.Confirm).fingerprint
        val http = BoardHttp(uri, BoardTls.sslContext(BoardTls.boardTrust(pin, noCas)), HttpsURLConnection.getDefaultHostnameVerifier(), pin)
        val inbox = http.get(Inbox.path("owner", 1), null, 15_000)
        assertEquals(inbox.body, 401, inbox.status)
    }
}
