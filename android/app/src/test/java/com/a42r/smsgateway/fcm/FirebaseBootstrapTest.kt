package com.a42r.smsgateway.fcm

import com.a42r.smsgateway.pairing.FakeGateway
import kotlinx.coroutines.async
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Test

class FirebaseBootstrapTest {
    private val a = FcmOptions("proj-a", "1:1:android:a", "key-a", "1")
    private val b = FcmOptions("proj-b", "1:2:android:b", "key-b", "2")

    @Test fun firstEnsureInitialises() = runTest {
        val g = FakeGateway(); FirebaseBootstrap(g).ensure(a)
        assertEquals(listOf("init:proj-a"), g.log)
    }

    @Test fun sameOptionsIsNoOp() = runTest {
        val g = FakeGateway(); val boot = FirebaseBootstrap(g)
        boot.ensure(a); boot.ensure(a)
        assertEquals(listOf("init:proj-a"), g.log)
    }

    @Test fun changedOptionsDeletesTokenAndAppThenReinitialises() = runTest {
        val g = FakeGateway(); val boot = FirebaseBootstrap(g)
        boot.ensure(a); boot.ensure(b)
        assertEquals(listOf("init:proj-a", "deleteToken", "deleteApp", "init:proj-b"), g.log)
    }

    @Test fun releaseDeletesTokenAndApp() = runTest {
        val g = FakeGateway(); val boot = FirebaseBootstrap(g)
        boot.ensure(a); boot.release()
        assertEquals(listOf("init:proj-a", "deleteToken", "deleteApp"), g.log)
    }

    @Test fun releaseWithNoAppDoesNothing() = runTest {
        val g = FakeGateway(); FirebaseBootstrap(g).release()
        assertEquals(emptyList<String>(), g.log)
    }

    @Test fun tokenComesFromGateway() = runTest {
        val g = FakeGateway(); val boot = FirebaseBootstrap(g)
        boot.ensure(a)
        assertEquals("FCMTOKEN", boot.token())
    }

    /** Gateway with suspension points and Firebase's real "already exists" behaviour. */
    private class RacyGateway : FirebaseGateway {
        var options: FcmOptions? = null
        override fun currentOptions() = options
        override fun initialize(options: FcmOptions) {
            if (this.options != null) throw IllegalStateException("FirebaseApp name gw already exists!")
            this.options = options
        }
        override suspend fun fetchToken(): String { kotlinx.coroutines.delay(5); return "T" }
        override suspend fun deleteToken() { kotlinx.coroutines.delay(10) }
        override fun deleteApp() { options = null }
    }

    @Test fun concurrentEnsureOfNewOptionsDoesNotThrowAlreadyExists() = runTest {
        val g = RacyGateway(); val boot = FirebaseBootstrap(g)
        boot.ensure(a)
        val r1 = async { boot.ensure(b) }; val r2 = async { boot.ensure(b) }
        r1.await(); r2.await()
        assertEquals(b, g.options)
    }

    @Test fun concurrentEnsureAndReleaseLeaveConsistentState() = runTest {
        val g = RacyGateway(); val boot = FirebaseBootstrap(g)
        boot.ensure(a)
        val jobs = listOf(async { boot.ensure(b) }, async { boot.release() }, async { boot.ensure(a) })
        jobs.forEach { it.await() }
        assertEquals(a, g.options)
    }
}
