package io.github.damarxrider.switchboard

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class UpdatesTest {
    private fun v(text: String) = Version.parse(text)!!

    @Test
    fun versionsCompareByNumberNotByText() {
        assertTrue(v("1.10.0") > v("1.9.9"))
        assertTrue(v("2.0.0") > v("1.99.99"))
        assertTrue(v("1.2.3") <= v("1.2.3"))
    }

    @Test
    fun aDevelopmentBuildHasNoVersionToUpdateFrom() {
        for (text in listOf("0.1.0-dev", "1.2", "v1.2.3", "", "1.2.3.4")) assertNull(text, Version.parse(text))
    }

    @Test
    fun theLatestVersionComesFromTheRedirectOfTheReleasePage() {
        assertEquals(v("1.2.0"), Updates.versionOf("https://github.com/me/switchboard/releases/tag/v1.2.0"))
    }

    @Test
    fun aRedirectElsewhereIsNoVersion() {
        // A repository without releases redirects to the list.
        assertNull(Updates.versionOf("https://github.com/me/switchboard/releases"))
        assertNull(Updates.versionOf("https://github.com/login"))
        assertNull(Updates.versionOf(null))
    }
}
