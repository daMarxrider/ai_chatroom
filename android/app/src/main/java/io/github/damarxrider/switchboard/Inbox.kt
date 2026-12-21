package io.github.damarxrider.switchboard

import java.io.IOException
import java.net.URLEncoder
import org.json.JSONArray
import org.json.JSONObject

data class InboxItem(
    val id: Long,
    val author: String,
    val channel: String,
    val kind: String,
    val body: String,
    val replyTo: Long?,
)

data class InboxPage(val cursor: Long, val items: List<InboxItem>)

/** The board's inbox API: what is addressed to one name (mentions, replies, tasks, @all). */
object Inbox {
    /** Seconds the server holds a long-poll open (it allows at most 60). */
    const val WAIT_SECONDS = 55

    fun path(me: String, after: Long): String =
        "/api/inbox?agent=${URLEncoder.encode(me, "UTF-8")}&after=$after&wait=$WAIT_SECONDS&peek=1"

    /** The newest message on the board, so a fresh install starts from now instead of the backlog. */
    const val LATEST_PATH = "/api/messages?limit=1"

    fun parse(json: String): InboxPage {
        val root = JSONObject(json)
        val items = messages(root.getJSONArray("messages"))
        val cursor = maxOf(root.optLong("cursor", 0), items.maxOfOrNull { it.id } ?: 0)
        return InboxPage(cursor, items)
    }

    fun latestId(json: String): Long =
        messages(JSONObject(json).getJSONArray("messages")).maxOfOrNull { it.id } ?: 0

    private fun messages(array: JSONArray): List<InboxItem> = (0 until array.length()).map { i ->
        val m = array.getJSONObject(i)
        InboxItem(
            id = m.getLong("id"),
            author = m.getString("author"),
            channel = m.getString("channel"),
            kind = m.optString("kind", "msg"),
            body = m.optString("body", ""),
            replyTo = if (m.isNull("reply_to")) null else m.getLong("reply_to"),
        )
    }

    fun title(item: InboxItem): String = when (item.kind) {
        "task" -> "Task from ${item.author}"
        "result" -> "${item.author} finished a task"
        else -> "${item.author} in #${item.channel}"
    }

    fun text(item: InboxItem): String = item.body.trim().take(MAX_TEXT)

    private const val MAX_TEXT = 3_000
}

/**
 * One step of the background loop: fetch what is new for [me] and move the stored cursor past
 * it. Kept free of Android classes so it runs in plain JVM tests.
 */
class InboxPoller(
    private val fetch: (path: String, timeoutMs: Int) -> BoardHttp.Response,
    private val cursorStore: CursorStore,
) {
    interface CursorStore {
        /** Newest message id already handled; negative before the first contact with the board. */
        var cursor: Long
    }

    sealed interface Result {
        data class Delivered(val items: List<InboxItem>) : Result
        /** The session cookie is missing, expired or was ended: the owner must log in again. */
        data object LoggedOut : Result
    }

    /** Throws IOException when the board cannot be reached or answers with an error. */
    fun step(me: String): Result {
        var cursor = cursorStore.cursor
        if (cursor < 0) {
            val latest = fetch(Inbox.LATEST_PATH, SHORT_TIMEOUT_MS)
            if (latest.status == 401) return Result.LoggedOut
            check(latest, Inbox.LATEST_PATH)
            cursor = Inbox.latestId(latest.body) // 0 on an empty board: everything is new
            cursorStore.cursor = cursor
        }
        val path = Inbox.path(me, cursor)
        val response = fetch(path, (Inbox.WAIT_SECONDS + 30) * 1000)
        if (response.status == 401) return Result.LoggedOut
        check(response, path)
        val page = Inbox.parse(response.body)
        val fresh = page.items.filter { it.id > cursor }
        cursorStore.cursor = maxOf(cursor, page.cursor)
        return Result.Delivered(fresh)
    }

    private fun check(response: BoardHttp.Response, path: String) {
        if (response.status != 200) {
            val detail = runCatching { JSONObject(response.body).optString("error") }.getOrNull().orEmpty()
            throw IOException("GET ${path.substringBefore('?')} answered ${response.status} $detail".trim())
        }
    }

    companion object {
        const val SHORT_TIMEOUT_MS = 20_000
    }
}
