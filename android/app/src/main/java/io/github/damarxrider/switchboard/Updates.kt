package io.github.damarxrider.switchboard

import android.app.PendingIntent
import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.os.Build
import android.util.Log
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

/** A release version, x.y.z; anything else (a development build) is not one and never updates itself. */
data class Version(val major: Int, val minor: Int, val patch: Int) : Comparable<Version> {
    override fun compareTo(other: Version) = compareValuesBy(this, other, { it.major }, { it.minor }, { it.patch })
    override fun toString() = "$major.$minor.$patch"

    companion object {
        private val PATTERN = Regex("""(\d{1,6})\.(\d{1,6})\.(\d{1,6})""")

        fun parse(text: String): Version? = PATTERN.matchEntire(text)?.destructured
            ?.let { (major, minor, patch) -> Version(major.toInt(), minor.toInt(), patch.toInt()) }
    }
}

/**
 * Installs new GitHub releases of the app. Android only accepts an APK signed with the same key as
 * the installed one, so whoever controls the download still cannot replace the app.
 */
object Updates {
    enum class Result { UP_TO_DATE, INSTALLING, NEEDS_PERMISSION, LATER }
    data class Outcome(val result: Result, val version: Version? = null)

    private const val JOB_ID = 1
    private const val EVERY_MS = 12 * 60 * 60 * 1000L
    private const val TIMEOUT_MS = 30_000
    private const val MAX_APK = 200_000_000L

    val current: Version? = Version.parse(BuildConfig.VERSION_NAME)

    /** The version in the address that <repo>/releases/latest redirects to. */
    fun versionOf(location: String?): Version? =
        location?.substringAfterLast("/releases/tag/v", "")?.let(Version::parse)

    /** Looks for updates twice a day on unmetered networks, or not at all, as set in settings. */
    fun schedule(context: Context) {
        val jobs = context.getSystemService(JobScheduler::class.java)
        if (current == null || !Prefs(context).autoUpdate) {
            jobs.cancel(JOB_ID)
        } else if (jobs.getPendingJob(JOB_ID) == null) { // scheduling it again would restart its period
            jobs.schedule(
                JobInfo.Builder(JOB_ID, ComponentName(context, UpdateJob::class.java))
                    .setPeriodic(EVERY_MS)
                    .setRequiredNetworkType(JobInfo.NETWORK_TYPE_UNMETERED)
                    .setPersisted(true)
                    .build(),
            )
        }
    }

    /**
     * Blocking; not for the main thread. [auto] is the background check: it leaves the app alone
     * while it is on screen, since installing closes it, and bothers the owner once per version.
     */
    @Synchronized
    @Throws(IOException::class)
    fun run(context: Context, auto: Boolean): Outcome {
        val installed = current ?: return Outcome(Result.UP_TO_DATE)
        val latest = latest() ?: return Outcome(Result.UP_TO_DATE)
        val prefs = Prefs(context)
        if (latest <= installed || (auto && prefs.handledUpdate == latest.toString())) return Outcome(Result.UP_TO_DATE)
        if (auto && inUse()) return Outcome(Result.LATER, latest)
        // The release is there a few minutes before its APK, which is signed elsewhere.
        val apk = open("${BuildConfig.UPDATES_URL}/releases/download/v$latest/switchboard-$latest.apk")
        try {
            when (apk.responseCode) {
                HttpURLConnection.HTTP_OK -> Unit
                HttpURLConnection.HTTP_NOT_FOUND -> return Outcome(Result.UP_TO_DATE)
                else -> throw IOException("HTTP ${apk.responseCode}")
            }
            if (!context.packageManager.canRequestPackageInstalls()) {
                if (auto) {
                    prefs.handledUpdate = latest.toString()
                    Notifications.update(context, context.getString(R.string.update_allow_text, latest))
                }
                return Outcome(Result.NEEDS_PERMISSION, latest)
            }
            return if (install(context, apk, latest, auto)) Outcome(Result.INSTALLING, latest) else Outcome(Result.LATER, latest)
        } finally {
            apk.disconnect()
        }
    }

    private fun inUse() = MainActivity.visible || SettingsActivity.visible

    private fun latest(): Version? {
        val c = open("${BuildConfig.UPDATES_URL}/releases/latest", follow = false)
        try {
            val status = c.responseCode
            if (status !in 300..399) throw IOException("HTTP $status")
            return versionOf(c.getHeaderField("Location"))
        } finally {
            c.disconnect()
        }
    }

    private fun open(url: String, follow: Boolean = true) = (URL(url).openConnection() as HttpURLConnection).apply {
        instanceFollowRedirects = follow
        connectTimeout = TIMEOUT_MS
        readTimeout = TIMEOUT_MS
    }

    private fun install(context: Context, apk: HttpURLConnection, version: Version, auto: Boolean): Boolean {
        val installer = context.packageManager.packageInstaller
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)
        params.setAppPackageName(context.packageName)
        // An app that updates itself needs no confirmation from Android 12 on.
        if (Build.VERSION.SDK_INT >= 31) params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
        val id = installer.createSession(params)
        var committed = false
        try {
            installer.openSession(id).use { session ->
                val expected = apk.contentLengthLong
                if (expected > MAX_APK) throw IOException("the APK is too large")
                session.openWrite("switchboard.apk", 0, expected).use { out ->
                    val copied = apk.inputStream.use { it.copyTo(out) }
                    if (expected >= 0 && copied != expected) throw IOException("the download was cut off")
                    session.fsync(out)
                }
                if (auto && inUse()) return false
                val result = Intent(context, UpdateReceiver::class.java).putExtra(UpdateReceiver.EXTRA_VERSION, version.toString())
                // Mutable: the installer adds the outcome to it.
                val flags = PendingIntent.FLAG_UPDATE_CURRENT or (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0)
                session.commit(PendingIntent.getBroadcast(context, id, result, flags).intentSender)
                committed = true
            }
            return true
        } finally {
            if (!committed) runCatching { installer.abandonSession(id) }
        }
    }
}

class UpdateJob : JobService() {
    override fun onStartJob(params: JobParameters): Boolean {
        thread(name = "update") {
            val again = try {
                Updates.run(applicationContext, auto = true).result == Updates.Result.LATER
            } catch (e: Exception) {
                Log.w("Switchboard", "update check failed: $e")
                true
            }
            jobFinished(params, again)
        }
        return true
    }

    override fun onStopJob(params: JobParameters) = true
}

/** What the package installer has to say about an update: it needs a confirmation, or it failed. */
class UpdateReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val version = intent.getStringExtra(EXTRA_VERSION) ?: return
        when (val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
            PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                @Suppress("DEPRECATION") // the typed getter is unreliable on Android 13
                val confirm = intent.getParcelableExtra<Intent>(Intent.EXTRA_INTENT) ?: return
                Prefs(context).handledUpdate = version
                if (SettingsActivity.visible) {
                    context.startActivity(confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                } else {
                    Notifications.update(context, context.getString(R.string.update_confirm_text, version), confirm)
                }
            }
            PackageInstaller.STATUS_SUCCESS -> Notifications.clearUpdate(context)
            PackageInstaller.STATUS_FAILURE_ABORTED -> Unit // the owner said no
            else -> {
                val why = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE) ?: "status $status"
                Log.w("Switchboard", "update to $version failed: $why")
                Prefs(context).handledUpdate = version
                Notifications.update(context, context.getString(R.string.update_failed_text, version, why))
            }
        }
    }

    companion object {
        const val EXTRA_VERSION = "version"
    }
}
