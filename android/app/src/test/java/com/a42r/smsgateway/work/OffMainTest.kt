package com.a42r.smsgateway.work

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.concurrent.Executor

/** Task 69 H1: the WorkManager look-ups (a blocking future, up to 2 s) never run on the main thread. */
class OffMainTest {
    private val queued = mutableListOf<Runnable>()
    private val exec = Executor { queued += it }

    @Test fun onTheMainThreadTheCallIsHandedToTheBackgroundInOrder() {
        val ran = mutableListOf<Int>()
        OffMain.run(onMain = true, background = exec) { ran += 1 }
        OffMain.run(onMain = true, background = exec) { ran += 2 }
        assertTrue(ran.isEmpty())                       // nothing ran on the caller's thread
        queued.forEach { it.run() }
        assertEquals(listOf(1, 2), ran)
    }

    @Test fun offTheMainThreadItRunsInlineSoWorkersSeeTheEnqueueAtOnce() {
        var ran = false
        OffMain.run(onMain = false, background = exec) { ran = true }
        assertTrue(ran); assertTrue(queued.isEmpty())
    }

    @Test fun aFailureInTheBackgroundDoesNotKillTheThread() {
        OffMain.run(onMain = true, background = exec) { throw IllegalStateException("WorkManager not initialised") }
        queued.single().run()        // swallowed and logged
    }
}
