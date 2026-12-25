package com.a42r.smsgateway.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SettingsNavTest {
    @Test fun pageListIsTheSevenPagesInDrawerOrder() {
        assertEquals(listOf("setup", "heartbeat", "messages", "limits", "signin", "server", "about"), SettingsPages.all.map { it.id })
    }

    @Test fun idsAreUniqueAndEachPageHasATitle() {
        assertEquals(SettingsPages.all.size, SettingsPages.all.map { it.id }.toSet().size)
        assertTrue(SettingsPages.all.all { it.titleRes != 0 })
        assertEquals(SettingsPages.all.size, SettingsPages.all.map { it.titleRes }.toSet().size)
    }

    @Test fun drawerEntriesAreExactlyThePages() {
        assertEquals(SettingsPages.all.map { it.id }, SettingsNav().drawerEntries.map { it.id })
    }

    @Test fun startsOnMain() { val n = SettingsNav(); assertTrue(n.onMain); assertNull(n.current) }

    @Test fun openSelectsAPageAndBackReturnsToMain() {
        val n = SettingsNav().open("limits")
        assertFalse(n.onMain); assertEquals("limits", n.current!!.id)
        assertTrue(n.back().onMain)
    }

    @Test fun backOnMainStaysOnMain() { assertTrue(SettingsNav().back().onMain) }

    @Test fun openingAnUnknownPageStaysOnMain() { assertTrue(SettingsNav().open("nope").onMain) }

    @Test fun savedIdRestoresThePageAndAnUnknownSavedIdFallsBackToMain() {
        val restored = SettingsNav.restore(SettingsNav().open("heartbeat").savedId)
        assertEquals("heartbeat", restored.current!!.id)
        assertTrue(SettingsNav.restore(null).onMain)
        assertTrue(SettingsNav.restore("removed-in-a-later-version").onMain)
    }

    @Test fun mainIsNotAPageAndPagesHaveDistinctIds() { assertNotEquals("main", SettingsPages.all.first().id); assertNull(SettingsPages.byId("main")) }
}
