package com.a42r.smsgateway.fcm

import com.a42r.smsgateway.pairing.FakeGateway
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
}
