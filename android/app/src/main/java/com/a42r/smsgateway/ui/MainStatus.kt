package com.a42r.smsgateway.ui

import com.a42r.smsgateway.heartbeat.HeartbeatResult

enum class Connection { Connected, NotConnected, NeedsAttention }

/** The one compact banner shown on the main screen, in priority order (first wins). */
enum class Attention { PairingInvalid, StorageUnavailable, PairingReset, LimitsUnavailable, LimitsReset }

enum class Direction { Sent, Received }
enum class MessageStatus { Sending, Sent, Delivered, Failed, Unknown }

data class LastMessage(val timeMs: Long, val direction: Direction, val status: MessageStatus)

/** Everything the main screen shows. Deliberately nothing else: settings live on the settings pages. */
data class MainScreenState(val connection: Connection, val attention: Attention?, val lastMessage: LastMessage?, val lastPingMs: Long?)

data class MainInputs(
    val nowMs: Long, val intervalS: Int, val lastHeartbeat: HeartbeatResult?, val lastOkMs: Long?,
    val pairingInvalid: Boolean, val storageUnavailable: Boolean, val pairingResetMs: Long?,
    val limitsResetMs: Long?, val limitsUnavailable: Boolean,
    val lastJobState: String?, val lastJobMs: Long?,
)

object MainStatus {
    /** The server marks a phone offline after missing two heartbeats; allow that plus a little for Android's batching. */
    private const val GRACE_MS = 15 * 60_000L

    fun of(i: MainInputs): MainScreenState {
        val last = i.lastHeartbeat
        val attention = when {
            i.pairingInvalid || last?.kind == HeartbeatResult.Kind.Unauthorized -> Attention.PairingInvalid
            i.storageUnavailable -> Attention.StorageUnavailable
            i.pairingResetMs != null -> Attention.PairingReset
            i.limitsUnavailable -> Attention.LimitsUnavailable
            i.limitsResetMs != null -> Attention.LimitsReset
            else -> null
        }
        val connection = when {
            attention == Attention.PairingInvalid || attention == Attention.StorageUnavailable || attention == Attention.PairingReset -> Connection.NeedsAttention
            last?.kind == HeartbeatResult.Kind.Ok && i.nowMs - last.timeMs <= 2 * i.intervalS * 1000L + GRACE_MS -> Connection.Connected
            else -> Connection.NotConnected
        }
        val ping = i.lastOkMs ?: last?.takeIf { it.kind == HeartbeatResult.Kind.Ok }?.timeMs
        val msg = if (i.lastJobState != null && i.lastJobMs != null)
            LastMessage(i.lastJobMs, Direction.Sent, when (i.lastJobState) {
                "sending" -> MessageStatus.Sending; "sent" -> MessageStatus.Sent
                "delivered" -> MessageStatus.Delivered; "failed" -> MessageStatus.Failed
                else -> MessageStatus.Unknown
            }) else null
        return MainScreenState(connection, attention, msg, ping)
    }
}

sealed interface RelativeTime {
    data object JustNow : RelativeTime
    data class Minutes(val n: Int) : RelativeTime
    data class Hours(val n: Int) : RelativeTime
    data class Days(val n: Int) : RelativeTime
}

fun relativeTime(nowMs: Long, thenMs: Long): RelativeTime {
    val d = (nowMs - thenMs).coerceAtLeast(0)
    return when {
        d < 60_000 -> RelativeTime.JustNow
        d < 3_600_000 -> RelativeTime.Minutes((d / 60_000).toInt())
        d < 86_400_000 -> RelativeTime.Hours((d / 3_600_000).toInt())
        else -> RelativeTime.Days((d / 86_400_000).toInt())
    }
}
