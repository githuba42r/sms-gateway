package com.a42r.smsgateway.fcm

import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.memKv
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class TokenRefreshHandlerTest {
    private val state = GatewayState(memKv()) { 0L }
    private class Up(var ok: Boolean) : FcmTokenUploader { val sent = mutableListOf<String>(); override suspend fun upload(token: String): Boolean { sent += token; return ok } }

    @Test fun persistsTokenAndKeepsItPendingWhenServerCannotTakeIt() = runTest {
        val up = Up(false)
        TokenRefreshHandler(state, up).onNewToken("tok-1")
        assertEquals("tok-1", state.pendingFcmToken)
        assertEquals(listOf("tok-1"), up.sent)
    }

    @Test fun clearsPendingOnceUploaded() = runTest {
        val up = Up(true)
        TokenRefreshHandler(state, up).onNewToken("tok-2")
        assertNull(state.pendingFcmToken)
    }

    @Test fun uploaderFailureIsSwallowed() = runTest {
        val bad = object : FcmTokenUploader { override suspend fun upload(token: String): Boolean = throw java.io.IOException("x") }
        TokenRefreshHandler(state, bad).onNewToken("tok-3")
        assertEquals("tok-3", state.pendingFcmToken)
    }

    @Test fun retryPendingUploadsStoredToken() = runTest {
        state.pendingFcmToken = "tok-4"
        val up = Up(true)
        TokenRefreshHandler(state, up).retryPending()
        assertEquals(listOf("tok-4"), up.sent); assertNull(state.pendingFcmToken)
    }
}
