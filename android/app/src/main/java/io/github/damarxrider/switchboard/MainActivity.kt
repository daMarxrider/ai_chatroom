package io.github.damarxrider.switchboard

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.net.Uri
import android.net.http.SslError
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import android.webkit.CookieManager
import android.webkit.SslErrorHandler
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.window.OnBackInvokedDispatcher
import java.net.URI
import org.json.JSONArray

/** The web board in a WebView, plus the setup the background service needs. */
class MainActivity : Activity() {
    private lateinit var web: WebView
    private lateinit var prefs: Prefs
    private lateinit var board: URI
    private lateinit var origin: String
    private var fileCallback: ValueCallback<Array<Uri>>? = null

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = Prefs(this)
        board = prefs.board ?: run {
            // First start: the app knows no board yet.
            startActivity(Intent(this, SetupActivity::class.java))
            finish()
            return
        }
        origin = Board.origin(board)
        reloadOnResume = false
        Notifications.createChannels(this)

        if (BuildConfig.WEB_DEBUG) WebView.setWebContentsDebuggingEnabled(true)
        web = WebView(this)
        // Android 15+ draws apps edge to edge; keep the board clear of the system bars and the
        // keyboard. A WebView ignores its own padding, so the frame around it is padded.
        val frame = FrameLayout(this).apply { addView(web) }
        setContentView(frame)
        frame.padForSystemBars()

        web.settings.javaScriptEnabled = true
        web.settings.domStorageEnabled = true
        web.settings.allowFileAccess = false
        web.settings.allowContentAccess = false
        CookieManager.getInstance().setAcceptCookie(true)
        web.webViewClient = BoardClient()
        web.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(
                view: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams,
            ): Boolean {
                fileCallback?.onReceiveValue(null)
                fileCallback = callback
                return try {
                    startActivityForResult(params.createIntent(), REQUEST_FILE)
                    true
                } catch (e: ActivityNotFoundException) {
                    fileCallback = null
                    false
                }
            }
        }

        if (Build.VERSION.SDK_INT >= 33) {
            onBackInvokedDispatcher.registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT) {
                if (web.canGoBack()) web.goBack() else finish()
            }
        }

        // After Android killed the app in the background, start afresh as well: the restored URL
        // would name the last channel, but the web UI picks the one with the first unread message.
        // The old intent may still carry a notification from back then.
        web.loadUrl(urlFor(if (savedInstanceState == null) intent else null))
        askPermissions()
        InboxService.start(this)
        Updates.schedule(this)
    }

    @Deprecated("Back on Android 10-12; 13+ uses OnBackInvokedDispatcher")
    override fun onBackPressed() {
        if (web.canGoBack()) web.goBack() else @Suppress("DEPRECATION") super.onBackPressed()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        val id = intent.getLongExtra(EXTRA_MESSAGE_ID, 0)
        if (id > 0) web.evaluateJavascript("location.hash = '#/m/$id'", null)
    }

    override fun onResume() {
        super.onResume()
        visible = true
        web.onResume()
        if (reloadOnResume) { // logged out in settings
            reloadOnResume = false
            web.loadUrl(urlFor(null))
        }
    }

    override fun onPause() {
        visible = false
        web.onPause()
        CookieManager.getInstance().flush()
        super.onPause()
    }

    @Deprecated("startActivityForResult is enough for the one file chooser")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (requestCode == REQUEST_FILE) {
            fileCallback?.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(resultCode, data))
            fileCallback = null
            return
        }
        @Suppress("DEPRECATION") super.onActivityResult(requestCode, resultCode, data)
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, results: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, results)
        if (requestCode == REQUEST_NOTIFICATIONS) askBattery()
    }

    private fun urlFor(intent: Intent?): String {
        val id = intent?.getLongExtra(EXTRA_MESSAGE_ID, 0) ?: 0
        return if (id > 0) "$origin/#/m/$id" else "$origin/"
    }

    /** Notifications first, then the battery exemption that keeps the connection alive in Doze. */
    private fun askPermissions() {
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), REQUEST_NOTIFICATIONS)
        } else {
            askBattery()
        }
    }

    /** Asked once: Android's own dialog, the owner decides. */
    @SuppressLint("BatteryLife")
    private fun askBattery() {
        if (prefs.askedBattery) return
        prefs.askedBattery = true
        if (getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(packageName)) return
        runCatching {
            startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
        }
    }

    private inner class BoardClient : WebViewClient() {
        private fun isBoard(uri: Uri?): Boolean =
            uri != null && uri.scheme == "https" && uri.host.equals(board.host, ignoreCase = true) &&
                (if (uri.port == -1) 443 else uri.port) == Board.port(board)

        /**
         * Certificates Android trusts never get here. A self-signed one is accepted only when it is
         * the one the owner confirmed in setup.
         */
        override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, error: SslError) {
            val cert = error.certificate.x509Certificate
            val pinned = prefs.pinned
            if (isBoard(Uri.parse(error.url)) && cert != null && pinned != null && BoardTls.fingerprint(cert) == pinned) {
                handler.proceed()
            } else {
                handler.cancel()
            }
        }

        /** Links off the board open in the browser. */
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            if (isBoard(request.url)) return false
            runCatching { startActivity(Intent(Intent.ACTION_VIEW, request.url)) }
            return true
        }

        override fun onPageStarted(view: WebView, url: String?, favicon: Bitmap?) {
            super.onPageStarted(view, url, favicon)
            saveSession()
        }

        override fun onPageFinished(view: WebView, url: String?) {
            super.onPageFinished(view, url)
            saveSession()
            // The web UI keeps the owner's posting name in localStorage; watch that name's inbox.
            view.evaluateJavascript("localStorage.getItem('sb.me')") { raw ->
                // evaluateJavascript hands back JSON: a quoted string, or null when unset.
                val name = runCatching { JSONArray("[$raw]").opt(0) as? String }.getOrNull()
                if (name != null && Board.validName(name) && name != prefs.me) prefs.me = name
            }
        }
    }

    /** Hand the WebView's session cookie to the background service (it changes on each login). */
    private fun saveSession() {
        val manager = CookieManager.getInstance()
        manager.flush()
        val session = Board.sessionCookie(manager.getCookie(origin))
        if (session != null && session != prefs.cookie) prefs.cookie = session
    }

    companion object {
        const val EXTRA_MESSAGE_ID = "message_id"
        private const val REQUEST_FILE = 1
        private const val REQUEST_NOTIFICATIONS = 2

        /** While the board is on screen the web UI shows new messages itself. */
        @Volatile var visible = false

        /** Set by settings and setup: load the board afresh the next time it is shown. */
        @Volatile var reloadOnResume = false
    }
}
