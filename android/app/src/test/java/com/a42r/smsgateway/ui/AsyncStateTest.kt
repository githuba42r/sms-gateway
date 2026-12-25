package com.a42r.smsgateway.ui

import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Test
import java.util.concurrent.Executors
import kotlinx.coroutines.asCoroutineDispatcher

@OptIn(ExperimentalCoroutinesApi::class)
class AsyncStateTest {
    @Test fun theInitialValueShowsFirstAndTheLoadRunsOffTheCallingThread() = runTest {
        val ioThread = Executors.newSingleThreadExecutor { Thread(it, "fake-io") }
        val io = ioThread.asCoroutineDispatcher()
        try {
            var loadedOn: String? = null
            val a = AsyncState("empty", this, io) { loadedOn = Thread.currentThread().name; "loaded" }
            assertEquals("empty", a.state.value)
            a.refresh()
            testScheduler.advanceUntilIdle()
            // the IO hop is real here, so wait for it
            val deadline = System.currentTimeMillis() + 5_000
            while (a.state.value != "loaded" && System.currentTimeMillis() < deadline) { Thread.sleep(5); testScheduler.advanceUntilIdle() }
            assertEquals("loaded", a.state.value); org.junit.Assert.assertTrue(loadedOn!!.startsWith("fake-io"))
        } finally { ioThread.shutdown() }
    }

    @Test fun refreshesRunInCallOrderAndTheLastWins() = runTest {
        val d = StandardTestDispatcher(testScheduler)
        var n = 0; var before = 0
        val a = AsyncState(0, this, d, before = { before++ }) { ++n }
        a.refresh(); a.refresh(); a.refresh()
        advanceUntilIdle()
        assertEquals(3, a.state.value); assertEquals(3, before)
    }

    @Test fun aFailingBeforeStepDoesNotStopTheRead() = runTest {
        val d = StandardTestDispatcher(testScheduler)
        val a = AsyncState("x", this, d, before = { error("reconcile failed") }) { "ok" }
        a.refresh(); advanceUntilIdle()
        assertEquals("ok", a.state.value)
    }
}
