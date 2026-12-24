package com.a42r.smsgateway.ui

import com.a42r.smsgateway.heartbeat.HeartbeatResult
import com.a42r.smsgateway.heartbeat.HeartbeatResult.Kind
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class MainStatusTest {
    private val now = 10_000_000_000L
    private fun hb(kind: Kind, ago: Long = 60_000, http: Int? = null) = HeartbeatResult(now - ago, kind, http)
    private fun inputs(
        last: HeartbeatResult? = hb(Kind.Ok), lastOk: Long? = now - 60_000, invalid: Boolean = false, storage: Boolean = false,
        reset: Long? = null, limitsReset: Long? = null, limitsDown: Boolean = false, job: String? = null, jobMs: Long? = null, interval: Int = 3600,
        inbound: com.a42r.smsgateway.sms.LastInbound? = null, dropped: Int = 0,
    ) = MainInputs(now, interval, last, lastOk, invalid, storage, reset, limitsReset, limitsDown, job, jobMs, inbound, dropped)

    @Test fun recentOkHeartbeatIsConnected() {
        val s = MainStatus.of(inputs())
        assertEquals(Connection.Connected, s.connection); assertNull(s.attention)
    }

    @Test fun noHeartbeatYetIsNotConnected() {
        val s = MainStatus.of(inputs(last = null, lastOk = null))
        assertEquals(Connection.NotConnected, s.connection); assertNull(s.lastPingMs); assertNull(s.attention)
    }

    @Test fun networkAndServerErrorsAreNotConnectedNotAttention() {
        for (k in listOf(Kind.Network, Kind.ServerError, Kind.RateLimited, Kind.Rejected)) {
            val s = MainStatus.of(inputs(last = hb(k, http = 500)))
            assertEquals(k.name, Connection.NotConnected, s.connection); assertNull(k.name, s.attention)
        }
    }

    @Test fun okButOlderThanTwoIntervalsPlusGraceIsNotConnected() {
        val stale = hb(Kind.Ok, ago = 2 * 3600_000L + 16 * 60_000L)
        assertEquals(Connection.NotConnected, MainStatus.of(inputs(last = stale)).connection)
        val fine = hb(Kind.Ok, ago = 2 * 3600_000L + 14 * 60_000L)
        assertEquals(Connection.Connected, MainStatus.of(inputs(last = fine)).connection)
    }

    @Test fun unauthorizedHeartbeatNeedsAttention() {
        val s = MainStatus.of(inputs(last = hb(Kind.Unauthorized, http = 401)))
        assertEquals(Connection.NeedsAttention, s.connection); assertEquals(Attention.PairingInvalid, s.attention)
    }

    @Test fun pairingInvalidFlagNeedsAttentionEvenWithRecentOk() {
        val s = MainStatus.of(inputs(invalid = true))
        assertEquals(Connection.NeedsAttention, s.connection); assertEquals(Attention.PairingInvalid, s.attention)
    }

    @Test fun storageUnavailableAndPairingResetNeedAttention() {
        assertEquals(Attention.StorageUnavailable, MainStatus.of(inputs(storage = true)).attention)
        assertEquals(Connection.NeedsAttention, MainStatus.of(inputs(storage = true)).connection)
        assertEquals(Attention.PairingReset, MainStatus.of(inputs(reset = 5L)).attention)
        assertEquals(Connection.NeedsAttention, MainStatus.of(inputs(reset = 5L)).connection)
    }

    @Test fun limitsNoticesShowABannerButDoNotChangeConnection() {
        val a = MainStatus.of(inputs(limitsReset = 5L)); assertEquals(Attention.LimitsReset, a.attention); assertEquals(Connection.Connected, a.connection)
        val b = MainStatus.of(inputs(limitsDown = true)); assertEquals(Attention.LimitsUnavailable, b.attention); assertEquals(Connection.Connected, b.connection)
    }

    @Test fun onlyOneBannerHighestPriorityWins() {
        assertEquals(Attention.PairingInvalid, MainStatus.of(inputs(invalid = true, storage = true, reset = 1L, limitsReset = 1L)).attention)
        assertEquals(Attention.StorageUnavailable, MainStatus.of(inputs(storage = true, reset = 1L, limitsReset = 1L)).attention)
        assertEquals(Attention.PairingReset, MainStatus.of(inputs(reset = 1L, limitsReset = 1L, limitsDown = true)).attention)
        assertEquals(Attention.LimitsUnavailable, MainStatus.of(inputs(limitsReset = 1L, limitsDown = true)).attention)
    }

    @Test fun lastPingIsTheLastSuccessNotTheLastAttempt() {
        val s = MainStatus.of(inputs(last = hb(Kind.Network, ago = 1_000), lastOk = now - 900_000))
        assertEquals(now - 900_000, s.lastPingMs)
    }

    @Test fun lastPingFallsBackToAnOkLastResultFromBeforeTheSuccessTimestampExisted() {
        assertEquals(now - 60_000, MainStatus.of(inputs(lastOk = null)).lastPingMs)
        assertNull(MainStatus.of(inputs(last = hb(Kind.Network), lastOk = null)).lastPingMs)
    }

    @Test fun noJobMeansNoLastMessage() { assertNull(MainStatus.of(inputs()).lastMessage) }

    @Test fun jobStatesMapToStatuses() {
        fun st(s: String) = MainStatus.of(inputs(job = s, jobMs = now - 5_000)).lastMessage!!
        assertEquals(MessageStatus.Sending, st("sending").status)
        assertEquals(MessageStatus.Sent, st("sent").status)
        assertEquals(MessageStatus.Delivered, st("delivered").status)
        assertEquals(MessageStatus.Failed, st("failed").status)
        assertEquals(MessageStatus.Unknown, st("weird").status)
        assertEquals(Direction.Sent, st("sent").direction)
        assertEquals(now - 5_000, st("sent").timeMs)
    }

    @Test fun jobWithoutTimeIsNoMessage() { assertNull(MainStatus.of(inputs(job = "sent", jobMs = null)).lastMessage) }

    @Test fun mainScreenStateCarriesOnlyStatusNoSettings() {
        val fields = MainScreenState::class.java.declaredFields.filter { !it.isSynthetic && !java.lang.reflect.Modifier.isStatic(it.modifiers) }.map { it.name }.toSet()
        assertEquals(setOf("connection", "attention", "lastMessage", "lastPingMs"), fields)
    }

    // ---- Task 17: received messages on the main screen ----
    @Test fun aReceivedMessageNewerThanTheLastSendIsTheLastMessage() {
        val inb = com.a42r.smsgateway.sms.LastInbound(now - 1_000, com.a42r.smsgateway.sms.InboundState.Uploaded)
        assertEquals(LastMessage(now - 1_000, Direction.Received, MessageStatus.Uploaded), MainStatus.of(inputs(job = "sent", jobMs = now - 5_000, inbound = inb)).lastMessage)
        assertEquals(LastMessage(now - 5_000, Direction.Sent, MessageStatus.Sent),
            MainStatus.of(inputs(job = "sent", jobMs = now - 5_000, inbound = inb.copy(timeMs = now - 9_000))).lastMessage)
    }

    @Test fun receivedStatesMap() {
        fun st(s: com.a42r.smsgateway.sms.InboundState) = MainStatus.of(inputs(inbound = com.a42r.smsgateway.sms.LastInbound(now, s))).lastMessage!!.status
        assertEquals(MessageStatus.Uploading, st(com.a42r.smsgateway.sms.InboundState.Pending))
        assertEquals(MessageStatus.Uploaded, st(com.a42r.smsgateway.sms.InboundState.Uploaded))
        assertEquals(MessageStatus.NotUploaded, st(com.a42r.smsgateway.sms.InboundState.NotUploaded))
    }

    @Test fun droppedInboundMessagesShowTheLowestPriorityBanner() {
        assertEquals(Attention.InboundDropped, MainStatus.of(inputs(dropped = 3)).attention)
        assertEquals(Connection.Connected, MainStatus.of(inputs(dropped = 3)).connection)
        assertEquals(Attention.LimitsReset, MainStatus.of(inputs(dropped = 3, limitsReset = now)).attention)
    }
}

class RelativeTimeTest {
    private val now = 1_000_000_000L
    @Test fun underAMinuteIsJustNow() { assertEquals(RelativeTime.JustNow, relativeTime(now, now - 30_000)) }
    @Test fun futureTimesClampToJustNow() { assertEquals(RelativeTime.JustNow, relativeTime(now, now + 5_000_000)) }
    @Test fun minutes() { assertEquals(RelativeTime.Minutes(1), relativeTime(now, now - 60_000)); assertEquals(RelativeTime.Minutes(59), relativeTime(now, now - 3_599_000)) }
    @Test fun hours() { assertEquals(RelativeTime.Hours(1), relativeTime(now, now - 3_600_000)); assertEquals(RelativeTime.Hours(23), relativeTime(now, now - 86_399_000)) }
    @Test fun days() { assertEquals(RelativeTime.Days(1), relativeTime(now, now - 86_400_000)); assertEquals(RelativeTime.Days(10), relativeTime(now, now - 10 * 86_400_000L - 5)) }
}
