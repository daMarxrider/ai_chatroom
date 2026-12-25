package io.github.damarxrider.switchboard

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import android.text.format.DateFormat
import android.view.View
import android.webkit.CookieManager
import android.widget.TextView
import com.google.android.material.appbar.MaterialToolbar
import com.google.android.material.button.MaterialButton
import com.google.android.material.materialswitch.MaterialSwitch
import java.io.IOException
import java.util.Date

/**
 * The app's settings: which board, why it is trusted, whose notifications, and log out.
 * Reached from the ongoing notification's Settings action and a long-press on the app icon,
 * so nothing is drawn over the board itself.
 */
class SettingsActivity : Activity() {
    private lateinit var prefs: Prefs

    /** Set while the owner is on Android's screen that lets the app install updates. */
    private var askedToInstall = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = Prefs(this)
        if (prefs.board == null) { // nothing to set yet: go through setup
            startActivity(Intent(this, SetupActivity::class.java))
            finish()
            return
        }
        setContentView(R.layout.activity_settings)
        findViewById<View>(R.id.root).padForSystemBars(bar = findViewById(R.id.bar), body = findViewById(R.id.body))
        findViewById<MaterialToolbar>(R.id.toolbar).setNavigationOnClickListener { finish() }
        findViewById<MaterialButton>(R.id.change).setOnClickListener {
            startActivity(Intent(this, SetupActivity::class.java))
        }
        findViewById<MaterialButton>(R.id.cert_toggle).setOnClickListener { toggleFingerprint() }
        findViewById<MaterialButton>(R.id.notification_settings).setOnClickListener {
            startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, packageName))
        }
        findViewById<MaterialButton>(R.id.logout).setOnClickListener { logout() }
        findViewById<MaterialButton>(R.id.update_check).setOnClickListener { checkForUpdate() }
        findViewById<MaterialSwitch>(R.id.update_auto).apply {
            isChecked = prefs.autoUpdate
            setOnCheckedChangeListener { _, on ->
                prefs.autoUpdate = on
                Updates.schedule(this@SettingsActivity)
            }
        }
    }

    override fun onResume() {
        super.onResume()
        if (prefs.board == null) return
        visible = true
        render()
        if (askedToInstall) {
            askedToInstall = false
            if (packageManager.canRequestPackageInstalls()) checkForUpdate()
        }
    }

    override fun onPause() {
        visible = false
        super.onPause()
    }

    private fun render() {
        val board = prefs.board ?: return
        findViewById<TextView>(R.id.address).text = Board.origin(board)
        val pinned = prefs.pinned
        findViewById<TextView>(R.id.cert_status).text = if (pinned != null) {
            getString(R.string.settings_cert_pinned, DateFormat.getMediumDateFormat(this).format(Date(prefs.trustedAt)))
        } else {
            getString(R.string.settings_cert_ca)
        }
        findViewById<View>(R.id.cert_toggle).visibility = if (pinned != null) View.VISIBLE else View.GONE
        // Eight pairs per line: four lines that match the setup grid's rows two by two.
        findViewById<TextView>(R.id.cert_fingerprint).text =
            pinned?.split(':')?.chunked(8)?.joinToString("\n") { it.joinToString(":") }
        findViewById<TextView>(R.id.version).text = BuildConfig.VERSION_NAME
        findViewById<TextView>(R.id.listening).text = getString(R.string.settings_listening_as, prefs.me)
        val loggedIn = prefs.cookie != null
        findViewById<TextView>(R.id.account).setText(if (loggedIn) R.string.settings_logged_in else R.string.settings_logged_out)
        findViewById<MaterialButton>(R.id.logout).apply {
            visibility = if (loggedIn) View.VISIBLE else View.GONE
            isEnabled = true
            setText(R.string.settings_logout)
        }
    }

    private fun toggleFingerprint() {
        val view = findViewById<TextView>(R.id.cert_fingerprint)
        val show = view.visibility != View.VISIBLE
        view.visibility = if (show) View.VISIBLE else View.GONE
        findViewById<MaterialButton>(R.id.cert_toggle).setText(if (show) R.string.settings_hide else R.string.settings_show)
    }

    private fun checkForUpdate() {
        val button = findViewById<MaterialButton>(R.id.update_check)
        val note = findViewById<TextView>(R.id.update_note)
        button.isEnabled = false
        note.visibility = View.VISIBLE
        note.setText(R.string.update_checking)
        Thread {
            var needsPermission = false
            val text = try {
                val outcome = Updates.run(applicationContext, auto = false)
                needsPermission = outcome.result == Updates.Result.NEEDS_PERMISSION
                when (outcome.result) {
                    Updates.Result.INSTALLING, Updates.Result.LATER -> getString(R.string.update_installing, outcome.version)
                    Updates.Result.NEEDS_PERMISSION -> getString(R.string.update_allow_text, outcome.version)
                    Updates.Result.UP_TO_DATE -> getString(R.string.update_none)
                }
            } catch (e: IOException) {
                getString(R.string.update_check_failed, e.message ?: e.javaClass.simpleName)
            }
            runOnUiThread {
                button.isEnabled = true
                note.text = text
                if (needsPermission && visible) {
                    askedToInstall = true
                    startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:$packageName")))
                }
            }
        }.start()
    }

    /** Ends the session on the board, then forgets it here; the latter happens even if the board is unreachable. */
    private fun logout() {
        val cookie = prefs.cookie ?: return
        val button = findViewById<MaterialButton>(R.id.logout)
        button.isEnabled = false
        button.setText(R.string.settings_logging_out)
        Thread {
            val failure = try {
                val r = prefs.http()?.post("/api/logout", cookie, LOGOUT_TIMEOUT_MS)
                if (r == null || r.status in 200..299) null else "HTTP ${r.status}"
            } catch (e: IOException) {
                e.message ?: e.javaClass.simpleName
            }
            runOnUiThread {
                prefs.cookie = null
                CookieManager.getInstance().removeAllCookies(null)
                CookieManager.getInstance().flush()
                MainActivity.reloadOnResume = true
                findViewById<TextView>(R.id.logout_note).apply {
                    visibility = if (failure != null) View.VISIBLE else View.GONE
                    text = failure?.let { getString(R.string.settings_logout_failed, it) }
                }
                render()
            }
        }.start()
    }

    companion object {
        private const val LOGOUT_TIMEOUT_MS = 15_000

        @Volatile var visible = false
    }
}
