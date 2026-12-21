package io.github.damarxrider.switchboard

import java.net.URI
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class BoardTest {
    private fun ok(input: String) = (Board.parse(input) as Board.Parsed.Ok).uri.toString()
    private fun reason(input: String) = (Board.parse(input) as Board.Parsed.Invalid).reason

    @Test
    fun anIpAndPortBecomeAnHttpsOrigin() {
        assertEquals("https://192.168.1.10:666", ok("192.168.1.10:666"))
        assertEquals("https://192.168.1.10:666", ok("  192.168.1.10:666 \n"))
    }

    @Test
    fun aFullUrlIsKeptAsItsOriginWithTheHostLowercased() {
        assertEquals("https://board.example.org", ok("https://Board.Example.org/"))
        assertEquals("https://board.example.org:8443", ok("HTTPS://board.example.org:8443"))
        assertEquals("https://board.example.org", ok("board.example.org"))
    }

    @Test
    fun ipv6NeedsBrackets() {
        assertEquals("https://[fd00::1]:666", ok("[fd00::1]:666"))
    }

    @Test
    fun plainHttpIsRefusedRatherThanUpgraded() {
        assertEquals(Board.Reason.PLAIN_HTTP, reason("http://192.168.1.10:666"))
    }

    @Test
    fun emptyAndNonAddressesAreRefused() {
        assertEquals(Board.Reason.EMPTY, reason("   "))
        for (bad in listOf("not an address", "https://", "host:0", "host:70000", "host/path", "host?q=1", "user@host", "ftp://host")) {
            assertEquals(bad, Board.Reason.NOT_AN_ADDRESS, reason(bad))
        }
    }

    @Test
    fun portDefaultsTo443() {
        assertEquals(443, Board.port(URI("https://board.example.org")))
        assertEquals(666, Board.port(URI("https://192.168.1.10:666")))
    }

    @Test
    fun onlyTheSessionCookieIsKept() {
        assertEquals("sb_session=abc", Board.sessionCookie("theme=dark; sb_session=abc; x=y"))
        assertNull(Board.sessionCookie("sb_session=; x=y"))
        assertNull(Board.sessionCookie(null))
    }

    @Test
    fun namesFollowTheBoardsRules() {
        assertTrue(Board.validName("owner"))
        assertTrue(Board.validName("laptop:ai_chatroom/a"))
        assertFalse(Board.validName(""))
        assertFalse(Board.validName("-x"))
        assertFalse(Board.validName(null))
    }
}
