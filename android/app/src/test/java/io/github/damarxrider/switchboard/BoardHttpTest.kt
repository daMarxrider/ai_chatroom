package io.github.damarxrider.switchboard

import java.io.ByteArrayInputStream
import java.io.IOException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class BoardHttpTest {
    private fun read(raw: String) = BoardHttp.readResponse(ByteArrayInputStream(raw.toByteArray(Charsets.UTF_8)))

    @Test
    fun readsBodyByContentLengthAndIgnoresTrailingBytes() {
        val r = read("HTTP/1.0 200 OK\r\nContent-Type: application/json\r\nContent-Length: 7\r\n\r\n{\"a\":1}garbage")
        assertEquals(200, r.status)
        assertEquals("{\"a\":1}", r.body)
    }

    @Test
    fun contentLengthCountsUtf8Bytes() {
        val body = "{\"b\":\"ä→\"}"
        val r = read("HTTP/1.1 200 OK\r\nContent-Length: ${body.toByteArray().size}\r\n\r\n$body")
        assertEquals(body, r.body)
    }

    @Test
    fun withoutContentLengthReadsToEnd() {
        assertEquals("rest", read("HTTP/1.1 401 Unauthorized\r\n\r\nrest").body)
    }

    @Test
    fun shortBodyIsAnError() {
        assertThrows(IOException::class.java) { read("HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\nabc") }
    }

    @Test
    fun badStatusLineIsAnError() {
        assertThrows(IOException::class.java) { read("SSH-2.0-OpenSSH\r\n\r\n") }
        assertThrows(IOException::class.java) { read("") }
    }

    @Test
    fun chunkedIsRefusedInsteadOfMisread() {
        assertThrows(IOException::class.java) { read("HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n0\r\n\r\n") }
    }

    @Test
    fun requestCarriesHostAndCookie() {
        val req = BoardHttp.request("GET", "192.168.1.10", 666, "/api/inbox?agent=owner", "sb_session=abc")
        assertTrue(req.startsWith("GET /api/inbox?agent=owner HTTP/1.1\r\n"))
        assertTrue(req.contains("\r\nHost: 192.168.1.10:666\r\n"))
        assertTrue(req.contains("\r\nCookie: sb_session=abc\r\n"))
        assertTrue(req.endsWith("\r\n\r\n"))
        assertFalse(BoardHttp.request("GET", "h", 1, "/", null).contains("Cookie"))
    }

    @Test
    fun requestRefusesHeaderInjection() {
        assertThrows(IllegalArgumentException::class.java) { BoardHttp.request("GET", "h", 1, "/", "a=b\r\nX-Evil: 1") }
        assertThrows(IllegalArgumentException::class.java) { BoardHttp.request("GET", "h", 1, "/x\nGET /", null) }
    }

    @Test
    fun postSaysItHasNoBody() {
        val req = BoardHttp.request("POST", "h", 1, "/api/logout", "sb_session=abc")
        assertTrue(req.startsWith("POST /api/logout HTTP/1.1\r\n"))
        assertTrue(req.contains("\r\nContent-Length: 0\r\n"))
        assertFalse(BoardHttp.request("GET", "h", 1, "/", null).contains("Content-Length"))
    }
}
