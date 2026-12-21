package io.github.damarxrider.switchboard

import java.security.KeyStore
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509TrustManager
import org.bouncycastle.jce.provider.BouncyCastleProvider
import org.bouncycastle.jsse.provider.BouncyCastleJsseProvider

/**
 * TLS for the app's own connections. A board accepts only TLS 1.3 with the hybrid post-quantum
 * key exchange X25519MLKEM768, which Android's TLS (Conscrypt) does not offer before Android 18,
 * so this uses BouncyCastle's JSSE.
 *
 * Trust: a certificate from a CA the phone trusts is accepted (the hostname is checked by the
 * caller), and a self-signed one only when its SHA-256 fingerprint is the one the owner
 * confirmed during setup.
 */
object BoardTls {
    const val KEY_EXCHANGE = "X25519MLKEM768"

    /**
     * Without Ed25519: the WebView (Chromium) cannot use Ed25519 certificates, and a board that
     * has one picks its certificate by what the client offers. Leaving it out makes the app's
     * connections see the same certificate as the WebView, so one confirmed fingerprint covers both.
     */
    val SIGNATURE_SCHEMES = arrayOf(
        "ecdsa_secp256r1_sha256", "ecdsa_secp384r1_sha384", "ecdsa_secp521r1_sha512",
        "rsa_pss_rsae_sha256", "rsa_pss_rsae_sha384", "rsa_pss_rsae_sha512",
        "rsa_pss_pss_sha256", "rsa_pss_pss_sha384", "rsa_pss_pss_sha512",
        "rsa_pkcs1_sha256", "rsa_pkcs1_sha384", "rsa_pkcs1_sha512",
    )

    /** SHA-256 over the DER certificate as AA:BB:..., the form `switchboard.admin tls fingerprint` prints. */
    fun fingerprint(cert: X509Certificate): String =
        MessageDigest.getInstance("SHA-256").digest(cert.encoded).joinToString(":") { "%02X".format(it) }

    /**
     * Did the TLS handshake fail (rather than the network)? BouncyCastle reports a refused
     * certificate as its own TlsFatalAlert, an IOException that is not an SSLException.
     */
    fun isTlsFailure(e: Throwable): Boolean =
        generateSequence(e) { it.cause }.take(8).any { it is javax.net.ssl.SSLException || it is org.bouncycastle.tls.TlsException }

    /** The phone's own trust store (system CAs). */
    fun systemTrust(): X509TrustManager {
        val factory = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm())
        factory.init(null as KeyStore?)
        return factory.trustManagers.filterIsInstance<X509TrustManager>().first()
    }

    /** Accepts the pinned certificate, otherwise whatever [system] accepts. */
    fun boardTrust(pinned: String?, system: X509TrustManager): X509TrustManager = object : X509TrustManager {
        override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
            val leaf = chain?.firstOrNull() ?: throw CertificateException("server sent no certificate")
            if (pinned != null && fingerprint(leaf) == pinned) return
            system.checkServerTrusted(chain, authType)
        }

        override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) =
            throw CertificateException("client certificates are not used")

        override fun getAcceptedIssuers(): Array<X509Certificate> = system.acceptedIssuers
    }

    /** Accepts any certificate and remembers the chain: only for setup's probe, which sends no credentials. */
    class Recorder : X509TrustManager {
        @Volatile var chain: List<X509Certificate> = emptyList()
            private set

        override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
            this.chain = chain?.toList().orEmpty()
        }

        override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) =
            throw CertificateException("client certificates are not used")

        override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
    }

    fun sslContext(trust: X509TrustManager): SSLContext {
        // Provider instances are passed directly instead of registered, so Android's own
        // (stripped-down) "BC" provider is left alone.
        val jsse = BouncyCastleJsseProvider(BouncyCastleProvider())
        return SSLContext.getInstance("TLSv1.3", jsse).apply { init(null, arrayOf(trust), SecureRandom()) }
    }
}
