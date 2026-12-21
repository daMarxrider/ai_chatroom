package io.github.damarxrider.switchboard

import java.io.InputStream
import java.security.SecureRandom
import java.security.cert.CertificateException
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import javax.net.ssl.SSLContext
import javax.net.ssl.X509TrustManager
import org.bouncycastle.jce.provider.BouncyCastleProvider
import org.bouncycastle.jsse.provider.BouncyCastleJsseProvider

/**
 * TLS for the background connection. The board accepts only TLS 1.3 with the hybrid
 * post-quantum key exchange X25519MLKEM768, which Android's own TLS (Conscrypt) does not offer
 * before Android 18, so this uses BouncyCastle's JSSE. Like `sb`, it trusts nothing but the
 * board's own certificates, which are bundled in the app.
 */
object BoardTls {
    const val KEY_EXCHANGE = "X25519MLKEM768"

    fun parseCerts(pems: List<InputStream>): List<X509Certificate> {
        val factory = CertificateFactory.getInstance("X.509")
        return pems.map { stream -> stream.use { factory.generateCertificate(it) as X509Certificate } }
    }

    fun matchesPin(cert: X509Certificate, pins: List<X509Certificate>): Boolean =
        pins.any { it.encoded.contentEquals(cert.encoded) }

    /** Accepts a server only if its leaf certificate is byte-for-byte one of [pins]. */
    fun pinningTrustManager(pins: List<X509Certificate>): X509TrustManager {
        require(pins.isNotEmpty()) { "no pinned certificates" }
        return object : X509TrustManager {
            override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
                val leaf = chain?.firstOrNull() ?: throw CertificateException("server sent no certificate")
                if (!matchesPin(leaf, pins)) {
                    throw CertificateException("server certificate is not the pinned board certificate: ${leaf.subjectX500Principal}")
                }
            }

            override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) =
                throw CertificateException("client certificates are not used")

            override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
        }
    }

    fun sslContext(pins: List<X509Certificate>): SSLContext {
        // Provider instances are passed directly instead of registered, so Android's own
        // (stripped-down) "BC" provider is left alone.
        val jsse = BouncyCastleJsseProvider(BouncyCastleProvider())
        return SSLContext.getInstance("TLSv1.3", jsse).apply {
            init(null, arrayOf(pinningTrustManager(pins)), SecureRandom())
        }
    }
}
