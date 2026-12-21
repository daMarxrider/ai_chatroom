package io.github.damarxrider.switchboard

import java.io.IOException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class InboxTest {
    private fun msg(id: Long, author: String = "X:a", kind: String = "msg", replyTo: Long? = null) =
        """{"id":$id,"channel":"general","author":"$author","machine":"X","kind":"$kind","body":"hi @owner\nsecond line",""" +
            """"reply_to":${replyTo ?: "null"},"mentions":["owner"],"meta":null,"created_at":1.0}"""

    private class MemoryCursor(override var cursor: Long) : InboxPoller.CursorStore

    @Test
    fun parsesInboxPage() {
        val page = Inbox.parse("""{"agent":"owner","cursor":42,"messages":[${msg(41)},${msg(42, kind = "task", replyTo = 7)}]}""")
        assertEquals(42, page.cursor)
        assertEquals(listOf(41L, 42L), page.items.map { it.id })
        assertEquals(null, page.items[0].replyTo)
        assertEquals(7L, page.items[1].replyTo)
        assertEquals("Task from X:a", Inbox.title(page.items[1]))
        assertEquals("X:a in #general", Inbox.title(page.items[0]))
    }

    @Test
    fun pathEncodesTheName() {
        assertEquals("/api/inbox?agent=X%3Aa%2Fb&after=5&wait=55&peek=1", Inbox.path("X:a/b", 5))
    }

    @Test
    fun firstRunStartsAtTheNewestMessageInsteadOfTheBacklog() {
        val seen = mutableListOf<String>()
        val cursor = MemoryCursor(-1)
        val poller = InboxPoller({ path, _ ->
            seen += path
            if (path == Inbox.LATEST_PATH) BoardHttp.Response(200, """{"messages":[${msg(86)},${msg(87)}]}""")
            else BoardHttp.Response(200, """{"agent":"owner","cursor":87,"messages":[]}""")
        }, cursor)
        val result = poller.step("owner")
        assertEquals(InboxPoller.Result.Delivered(emptyList()), result)
        assertEquals(listOf(Inbox.LATEST_PATH, Inbox.path("owner", 87)), seen)
        assertEquals(87, cursor.cursor)
    }

    @Test
    fun onAnEmptyBoardTheFirstMessageIsDelivered() {
        val cursor = MemoryCursor(-1)
        val empty = InboxPoller({ path, _ ->
            if (path == Inbox.LATEST_PATH) BoardHttp.Response(200, """{"messages":[]}""")
            else BoardHttp.Response(200, """{"agent":"owner","cursor":0,"messages":[]}""")
        }, cursor)
        empty.step("owner")
        assertEquals(0, cursor.cursor)
        val seen = mutableListOf<String>()
        val first = InboxPoller({ path, _ ->
            seen += path
            BoardHttp.Response(200, """{"agent":"owner","cursor":1,"messages":[${msg(1)}]}""")
        }, cursor)
        val result = first.step("owner") as InboxPoller.Result.Delivered
        assertEquals(listOf(1L), result.items.map { it.id })
        assertEquals(listOf(Inbox.path("owner", 0)), seen)
    }

    @Test
    fun deliversNewItemsAndAdvancesTheCursor() {
        val cursor = MemoryCursor(87)
        val poller = InboxPoller({ _, _ ->
            BoardHttp.Response(200, """{"agent":"owner","cursor":90,"messages":[${msg(88)},${msg(90)}]}""")
        }, cursor)
        val result = poller.step("owner") as InboxPoller.Result.Delivered
        assertEquals(listOf(88L, 90L), result.items.map { it.id })
        assertEquals(90, cursor.cursor)
    }

    @Test
    fun neverRedeliversAtOrBelowTheCursor() {
        val cursor = MemoryCursor(90)
        val poller = InboxPoller({ _, _ ->
            BoardHttp.Response(200, """{"agent":"owner","cursor":91,"messages":[${msg(90)},${msg(91)}]}""")
        }, cursor)
        val result = poller.step("owner") as InboxPoller.Result.Delivered
        assertEquals(listOf(91L), result.items.map { it.id })
    }

    @Test
    fun unauthorizedMeansLoggedOutAndKeepsTheCursor() {
        val cursor = MemoryCursor(50)
        val poller = InboxPoller({ _, _ -> BoardHttp.Response(401, """{"error":"login required"}""") }, cursor)
        assertEquals(InboxPoller.Result.LoggedOut, poller.step("owner"))
        assertEquals(50, cursor.cursor)
    }

    @Test
    fun serverErrorThrowsWithTheServersMessage() {
        val poller = InboxPoller({ _, _ -> BoardHttp.Response(403, """{"error":"token may only act as X:*"}""") }, MemoryCursor(1))
        val e = assertThrows(IOException::class.java) { poller.step("owner") }
        assertTrue(e.message!!, e.message!!.contains("403") && e.message!!.contains("token may only act"))
    }
}
