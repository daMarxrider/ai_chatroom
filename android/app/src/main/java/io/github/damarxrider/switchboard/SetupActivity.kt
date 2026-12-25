package io.github.damarxrider.switchboard

import android.app.Activity
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.util.TypedValue
import android.view.View
import android.view.inputmethod.EditorInfo
import android.webkit.CookieManager
import android.widget.GridLayout
import android.widget.LinearLayout
import android.widget.TextView
import android.window.OnBackInvokedCallback
import android.window.OnBackInvokedDispatcher
import com.google.android.material.button.MaterialButton
import com.google.android.material.textfield.TextInputEditText
import com.google.android.material.textfield.TextInputLayout
import java.net.URI
import javax.net.ssl.HttpsURLConnection

/**
 * Connect the app to a board: its address, then, when Android does not already trust its
 * certificate, the owner compares the fingerprint with the server's and trusts it.
 * Also opened from settings ("Change") and when a trusted certificate changed (EXTRA_RECHECK).
 */
class SetupActivity : Activity() {
    private lateinit var prefs: Prefs
    private lateinit var addressStep: View
    private lateinit var certStep: View
    private lateinit var addressLayout: TextInputLayout
    private lateinit var address: TextInputEditText
    private lateinit var primary: MaterialButton
    private lateinit var back: MaterialButton

    /** The board shown on the certificate step, waiting for "Trust". */
    private var pending: Pair<URI, String>? = null
    private var busy = false
    /** When the fingerprint appeared: a key or tap still in flight from "Connect" must not trust it. */
    private var shownAt = 0L
    private var recheck = false
    private var backCallback: OnBackInvokedCallback? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = Prefs(this)
        setContentView(R.layout.activity_setup)
        findViewById<View>(R.id.root).padForSystemBars()
        addressStep = findViewById(R.id.address_step)
        certStep = findViewById(R.id.cert_step)
        addressLayout = findViewById(R.id.address_layout)
        address = findViewById(R.id.address)
        primary = findViewById(R.id.primary)
        back = findViewById(R.id.back)

        prefs.board?.let { address.setText(Board.origin(it).removePrefix("https://")) }
        address.setOnEditorActionListener { _, action, _ ->
            if (action == EditorInfo.IME_ACTION_GO) { connect(); true } else false
        }
        address.setOnFocusChangeListener { _, _ -> addressLayout.error = null }
        primary.setOnClickListener { if (pending == null) connect() else trust() }
        back.setOnClickListener { stepBack() }
        // The drawing is whole or absent, never a fragment (small screen, keyboard, large text).
        findViewById<View>(R.id.lines).addOnLayoutChangeListener { v, left, top, right, bottom, _, _, _, _ ->
            val art = v.foreground
            v.alpha = if (right - left >= art.intrinsicWidth && bottom - top >= art.intrinsicHeight) 1f else 0f
        }

        recheck = intent.getBooleanExtra(EXTRA_RECHECK, false)
        if (recheck) {
            Notifications.clearCertificateChanged(this)
            prefs.board?.let { probe(it) }
        }
    }

    override fun onDestroy() {
        backCallback?.let { if (Build.VERSION.SDK_INT >= 33) onBackInvokedDispatcher.unregisterOnBackInvokedCallback(it) }
        super.onDestroy()
    }

    @Deprecated("Back on Android 10-12; 13+ uses OnBackInvokedDispatcher")
    override fun onBackPressed() {
        if (pending != null && !recheck) stepBack() else @Suppress("DEPRECATION") super.onBackPressed()
    }

    private fun connect() {
        if (busy) return
        when (val parsed = Board.parse(address.text?.toString().orEmpty())) {
            is Board.Parsed.Invalid -> addressLayout.error = getString(
                when (parsed.reason) {
                    Board.Reason.EMPTY -> R.string.error_empty
                    Board.Reason.PLAIN_HTTP -> R.string.error_plain_http
                    Board.Reason.NOT_AN_ADDRESS -> R.string.error_not_an_address
                },
            )
            is Board.Parsed.Ok -> probe(parsed.uri)
        }
    }

    private fun probe(uri: URI) {
        busy = true
        addressLayout.error = null
        primary.isEnabled = false
        primary.setText(R.string.setup_connecting)
        Thread {
            val result = BoardProbe(BoardTls.systemTrust(), HttpsURLConnection.getDefaultHostnameVerifier()).probe(uri)
            runOnUiThread {
                busy = false
                primary.isEnabled = true
                primary.setText(R.string.setup_connect)
                if (isFinishing || isDestroyed) return@runOnUiThread
                val shown = Board.origin(uri)
                when (result) {
                    is BoardProbe.Result.Trusted -> finishSetup(uri, null)
                    is BoardProbe.Result.Confirm ->
                        if (uri == prefs.board && result.fingerprint == prefs.pinned && !recheck) finishSetup(uri, result.fingerprint)
                        else showCertificate(uri, result.fingerprint)
                    is BoardProbe.Result.Failed -> {
                        showAddress()
                        addressLayout.error = when (result.failure) {
                            BoardProbe.Failure.UNREACHABLE -> getString(R.string.error_unreachable, shown, result.detail)
                            BoardProbe.Failure.TLS -> getString(R.string.error_tls, shown, result.detail)
                            BoardProbe.Failure.NOT_A_BOARD -> getString(R.string.error_not_a_board, shown)
                        }
                    }
                }
            }
        }.start()
    }

    private fun showCertificate(uri: URI, fingerprint: String) {
        pending = uri to fingerprint
        val changed = uri == prefs.board && prefs.pinned != null && fingerprint != prefs.pinned
        findViewById<TextView>(R.id.cert_host).text = Board.origin(uri)
        findViewById<TextView>(R.id.cert_lead).apply {
            setText(if (changed) R.string.cert_changed_lead else R.string.cert_lead)
            // Red means "the owner should look": only a changed certificate gets it.
            setTextColor(getColor(if (changed) R.color.shell_error else R.color.shell_muted))
        }
        fillGrid(fingerprint)
        // The Enter that ran Connect can otherwise land on "Trust this board" once the field is gone.
        getSystemService(android.view.inputmethod.InputMethodManager::class.java)
            .hideSoftInputFromWindow(address.windowToken, 0)
        address.clearFocus()
        primary.isFocusable = false
        shownAt = android.os.SystemClock.uptimeMillis()
        addressStep.visibility = View.GONE
        certStep.visibility = View.VISIBLE
        back.visibility = View.VISIBLE
        primary.setText(R.string.cert_trust)
        findViewById<View>(R.id.scroll).scrollTo(0, 0)
        if (Build.VERSION.SDK_INT >= 33 && backCallback == null && !recheck) {
            backCallback = OnBackInvokedCallback { stepBack() }.also {
                onBackInvokedDispatcher.registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT, it)
            }
        }
    }

    private fun showAddress() {
        pending = null
        certStep.visibility = View.GONE
        addressStep.visibility = View.VISIBLE
        back.visibility = View.GONE
        primary.setText(R.string.setup_connect)
        primary.isFocusable = true
        backCallback?.let { if (Build.VERSION.SDK_INT >= 33) onBackInvokedDispatcher.unregisterOnBackInvokedCallback(it) }
        backCallback = null
    }

    private fun stepBack() {
        if (recheck) finish() else showAddress()
    }

    /** The fingerprint as 32 hex pairs in four ruled columns, read aloud as pairs. */
    private fun fillGrid(fingerprint: String) {
        val grid = findViewById<GridLayout>(R.id.fingerprint)
        grid.removeAllViews()
        grid.clipToOutline = true // the square cells keep to the rounded corners
        val pairs = fingerprint.split(':')
        val rows = (pairs.size + 3) / 4
        val gap = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, 1f, resources.displayMetrics).toInt()
        val height = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, 48f, resources.displayMetrics).toInt()
        pairs.forEachIndexed { i, pair ->
            val cell = TextView(this, null, 0, R.style.Text_Switchboard_Cell).apply {
                text = pair
                setBackgroundColor(getColor(R.color.card))
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            }
            val col = i % 4
            val row = i / 4
            val params = GridLayout.LayoutParams(GridLayout.spec(row), GridLayout.spec(col, 1f)).apply {
                width = 0
                this.height = height
                setMargins(0, 0, if (col < 3) gap else 0, if (row < rows - 1) gap else 0)
            }
            grid.addView(cell, params)
        }
        grid.contentDescription = getString(R.string.cert_fingerprint) + ": " + pairs.joinToString(", ")
    }

    private fun trust() {
        val (uri, fingerprint) = pending ?: return
        if (android.os.SystemClock.uptimeMillis() - shownAt < CONFIRM_DELAY_MS) return
        finishSetup(uri, fingerprint)
    }

    private fun finishSetup(uri: URI, fingerprint: String?) {
        val newBoard = uri != prefs.board
        prefs.connect(uri, fingerprint)
        if (newBoard) {
            // The old board's session is no use on the new one.
            CookieManager.getInstance().removeAllCookies(null)
            CookieManager.getInstance().flush()
        }
        Notifications.clearCertificateChanged(this)
        MainActivity.reloadOnResume = true
        InboxService.start(this)
        startActivity(
            Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK),
        )
        finish()
    }

    companion object {
        /** Opened because the trusted certificate changed: show the board's current fingerprint. */
        const val EXTRA_RECHECK = "recheck"
        private const val CONFIRM_DELAY_MS = 700L
    }
}
