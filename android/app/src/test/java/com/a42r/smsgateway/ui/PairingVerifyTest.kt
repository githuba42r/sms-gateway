package com.a42r.smsgateway.ui

import com.a42r.smsgateway.fcm.TokenSyncResult
import com.a42r.smsgateway.heartbeat.HeartbeatResult
import com.a42r.smsgateway.heartbeat.HeartbeatResult.Kind
import com.a42r.smsgateway.ui.VerifyCheck.Id
import com.a42r.smsgateway.ui.VerifyCheck.State
import org.junit.Assert.assertEquals
import org.junit.Test

class PairingVerifyTest {
    private fun hb(k: Kind) = HeartbeatResult(1L, k, null)
    private fun states(t: TokenSyncResult, h: HeartbeatResult?, skew: Long?) = PairingVerify.build(t, h, skew).associate { it.id to it.state }

    @Test fun everythingGoodPassesAllFour() {
        val s = states(TokenSyncResult.Unchanged, hb(Kind.Ok), 2_000)
        assertEquals(mapOf(Id.Reachable to State.Pass, Id.Registered to State.Pass, Id.Clock to State.Pass, Id.Push to State.Pass), s)
    }

    @Test fun noAnswerFailsReachableAndLeavesTheRestUnknown() {
        val s = states(TokenSyncResult.RetryLater, hb(Kind.Network), null)
        assertEquals(State.Fail, s[Id.Reachable]); assertEquals(State.Unknown, s[Id.Registered]); assertEquals(State.Unknown, s[Id.Clock])
    }

    @Test fun unauthorizedIsReachableButNotRegisteredAndClockIsUnknownNotBlamed() {
        val s = states(TokenSyncResult.PairingInvalid, hb(Kind.Unauthorized), null)
        assertEquals(State.Pass, s[Id.Reachable]); assertEquals(State.Fail, s[Id.Registered]); assertEquals(State.Unknown, s[Id.Clock]); assertEquals(State.Unknown, s[Id.Push])
    }

    @Test fun unauthorizedHintMentionsTheClockAsAFirstCheck() {
        val reg = PairingVerify.build(TokenSyncResult.PairingInvalid, hb(Kind.Unauthorized), null).first { it.id == Id.Registered }
        assertEquals(VerifyCheck.Hint.CheckClockThenRepair, reg.hint)
    }

    @Test fun clockSkewOverFiveMinutesFailsEitherDirection() {
        assertEquals(State.Fail, states(TokenSyncResult.Unchanged, hb(Kind.Ok), 301_000)[Id.Clock])
        assertEquals(State.Fail, states(TokenSyncResult.Unchanged, hb(Kind.Ok), -301_000)[Id.Clock])
        assertEquals(State.Pass, states(TokenSyncResult.Unchanged, hb(Kind.Ok), -299_000)[Id.Clock])
    }

    @Test fun serverErrorIsReachableButRegistrationUnknown() {
        val s = states(TokenSyncResult.Unchanged, hb(Kind.ServerError), null)
        assertEquals(State.Pass, s[Id.Reachable]); assertEquals(State.Unknown, s[Id.Registered])
    }

    @Test fun pushStates() {
        assertEquals(State.Pass, states(TokenSyncResult.Synced, hb(Kind.Ok), 0)[Id.Push])
        assertEquals(State.Fail, states(TokenSyncResult.Rejected, hb(Kind.Ok), 0)[Id.Push])
        assertEquals(State.Fail, states(TokenSyncResult.Insecure, hb(Kind.Ok), 0)[Id.Push])
        assertEquals(State.Fail, states(TokenSyncResult.RetryLater, hb(Kind.Ok), 0)[Id.Push])
    }

    @Test fun noHeartbeatResultMeansNothingCouldBeChecked() {
        assertEquals(State.Fail, states(TokenSyncResult.RetryLater, null, null)[Id.Reachable])
    }

    @Test fun everyCheckHasAHintOnlyWhenNotPassing() {
        PairingVerify.build(TokenSyncResult.Unchanged, hb(Kind.Ok), 0).forEach { assertEquals(VerifyCheck.Hint.None, it.hint) }
        PairingVerify.build(TokenSyncResult.RetryLater, hb(Kind.Network), null).filter { it.state != State.Pass }.forEach { assert(it.hint != VerifyCheck.Hint.None) }
    }

    @Test fun aRemovedPhoneIsReportedAsRemovedNotAsAClockProblem() {
        val c = PairingVerify.build(TokenSyncResult.PairingInvalid, null, null, removed = true).associateBy { it.id }
        assertEquals(State.Fail, c[Id.Registered]!!.state); assertEquals(VerifyCheck.Hint.RemovedFromServer, c[Id.Registered]!!.hint)
        assertEquals(State.Unknown, c[Id.Clock]!!.state)
    }

    @Test fun notRemovedKeepsTheOldBehaviour() {
        val c = PairingVerify.build(TokenSyncResult.PairingInvalid, hb(Kind.Unauthorized), null, removed = false).associateBy { it.id }
        assertEquals(VerifyCheck.Hint.CheckClockThenRepair, c[Id.Registered]!!.hint)
    }

    /** Task 51 M15: a 401 carries the server's Date header: the clock check is decided from it instead of "not checked". */
    @Test fun unauthorizedWithAKnownSkewChecksTheClock() {
        assertEquals(State.Fail, states(TokenSyncResult.PairingInvalid, hb(Kind.Unauthorized), 400_000)[Id.Clock])
        assertEquals(VerifyCheck.Hint.FixClock, PairingVerify.build(TokenSyncResult.PairingInvalid, hb(Kind.Unauthorized), -400_000).first { it.id == Id.Clock }.hint)
        assertEquals(State.Pass, states(TokenSyncResult.PairingInvalid, hb(Kind.Unauthorized), 1_000)[Id.Clock])
    }
}
