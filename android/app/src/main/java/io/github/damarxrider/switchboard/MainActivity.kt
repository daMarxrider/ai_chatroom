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
import android.speech.RecognizerIntent
import android.view.WindowInsets
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.SslErrorHandler
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.window.OnBackInvokedDispatcher
import org.json.JSONArray
import org.json.JSONObject

/** The web board in a WebView, plus the setup the background service needs. */
class MainActivity : Activity() {
    private lateinit var web: WebView
    private lateinit var prefs: Prefs
    private var fileCallback: ValueCallback<Array<Uri>>? = null

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = Prefs(this)
        Notifications.createChannels(this)

        if (BuildConfig.WEB_DEBUG) WebView.setWebContentsDebuggingEnabled(true)
        web = WebView(this)
        // Android 15+ draws apps edge to edge; keep the board clear of the system bars and the
        // keyboard. A WebView ignores its own padding, so the frame around it is padded.
        val frame = FrameLayout(this).apply { addView(web) }
        setContentView(frame)
        frame.setOnApplyWindowInsetsListener { v, insets ->
            val bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.ime())
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            WindowInsets.CONSUMED
        }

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

        web.addJavascriptInterface(Dictation(), "SwitchboardApp")

        if (Build.VERSION.SDK_INT >= 33) {
            onBackInvokedDispatcher.registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT) {
                if (web.canGoBack()) web.goBack() else finish()
            }
        }

        if (savedInstanceState == null) web.loadUrl(urlFor(intent)) else web.restoreState(savedInstanceState)
        askPermissions()
        InboxService.start(this)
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
    }

    override fun onPause() {
        visible = false
        web.onPause()
        CookieManager.getInstance().flush()
        super.onPause()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        web.saveState(outState)
    }

    @Deprecated("startActivityForResult is enough for the one file chooser")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (requestCode == REQUEST_SPEECH) {
            val text = data?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)?.firstOrNull()
            if (resultCode == RESULT_OK && !text.isNullOrBlank()) {
                web.evaluateJavascript("window.sbDictated && window.sbDictated(${JSONObject.quote(text)})", null)
            }
            return
        }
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
        return if (id > 0) "${Board.origin}/#/m/$id" else "${Board.origin}/"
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

    /**
     * Speech to text for the web composer (Android WebView has no Web Speech API). Uses the
     * phone's speech service through its own dialog, in the phone's language, offline if the
     * service can. The only page ever loaded is the board (other links open in the browser).
     */
    private inner class Dictation {
        private fun intent() = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)

        @JavascriptInterface
        fun canDictate(): Boolean = intent().resolveActivity(packageManager) != null

        @JavascriptInterface
        fun dictate() = runOnUiThread {
            try {
                startActivityForResult(intent(), REQUEST_SPEECH)
            } catch (e: ActivityNotFoundException) {
                web.evaluateJavascript("console.warn('no speech recognition service on this phone')", null)
            }
        }
    }

    private inner class BoardClient : WebViewClient() {
        private fun isBoard(uri: Uri?): Boolean =
            uri != null && uri.scheme == Board.url.scheme && uri.host == Board.url.host && uri.port == Board.url.port

        /** Accept the board's self-signed certificate only if it is exactly the pinned one. */
        override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, error: SslError) {
            val cert = error.certificate.x509Certificate
            if (isBoard(Uri.parse(error.url)) && cert != null && BoardTls.matchesPin(cert, Board.pins(this@MainActivity))) {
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
        val session = Board.sessionCookie(manager.getCookie(Board.origin))
        if (session != null && session != prefs.cookie) prefs.cookie = session
    }

    companion object {
        const val EXTRA_MESSAGE_ID = "message_id"
        private const val REQUEST_FILE = 1
        private const val REQUEST_NOTIFICATIONS = 2
        private const val REQUEST_SPEECH = 3

        /** While the board is on screen the web UI shows new messages itself. */
        @Volatile var visible = false
    }
}
