package io.github.damarxrider.switchboard

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class BoardProbeTest {
    private fun board(status: Int, body: String) = BoardProbe.isBoard(BoardHttp.Response(status, body))

    @Test
    fun aBoardSaysSoInItsHealthCheck() {
        assertTrue(board(200, """{"ok": true, "app": "switchboard", "time": 1, "seq": 5}"""))
    }

    @Test
    fun boardsFromBeforeTheAppFieldAreRecognisedByTheirSequence() {
        assertTrue(board(200, """{"ok": true, "time": 1, "seq": 5}"""))
    }

    @Test
    fun otherServersAreNotBoards() {
        assertFalse(board(200, "<html>router login</html>"))
        assertFalse(board(200, """{"ok": true}"""))
        assertFalse(board(200, """{"ok": false, "app": "switchboard"}"""))
        assertFalse(board(404, """{"ok": true, "app": "switchboard"}"""))
        assertFalse(board(200, "[1, 2]"))
    }

    @Test
    fun networkFailuresAreNamedShortly() {
        assertEquals("connection refused", BoardProbe.reason(java.net.ConnectException("failed to connect to /10.0.2.2 (port 9) after 10000ms: isConnected failed: ECONNREFUSED (Connection refused)")))
        assertEquals("no answer", BoardProbe.reason(java.net.SocketTimeoutException("failed to connect after 10000ms")))
        assertEquals("unknown name", BoardProbe.reason(java.io.IOException("x", java.net.UnknownHostException("board.example"))))
        assertEquals("no route to it", BoardProbe.reason(java.net.NoRouteToHostException("EHOSTUNREACH")))
    }
}
