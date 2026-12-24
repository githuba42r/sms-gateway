package com.a42r.smsgateway.sms

import com.a42r.smsgateway.db.LedgerEntity
import com.a42r.smsgateway.db.OutboxDao
import com.a42r.smsgateway.db.OutboxEntity
import java.security.MessageDigest

/** One SMS to upload. Contains message content: never log it. [direction] is the wire value `in` | `out`. */
data class InboundSms(val direction: String, val address: String, val body: String, val subId: Int?, val tsMs: Long) {
    val key: String get() = InboundKey.of(direction, address, tsMs, body, subId)
}

/**
 * The deterministic idempotency key (`device_msg_id`): SHA-256 hex (64 chars, under the server's 128) over a versioned,
 * length-prefixed encoding of direction, sender, SMS timestamp, body and subscription id, so the same message read again
 * (a redelivered broadcast, a WorkManager retry, a history resync) always has the same id and the server stores it once.
 * Length prefixes make field boundaries unambiguous. Changing this re-uploads everything as new: it is pinned by a test.
 */
object InboundKey {
    fun of(direction: String, address: String, tsMs: Long, body: String, subId: Int?): String {
        val sb = StringBuilder("smsgw-in-v1")
        for (f in listOf(direction, address, tsMs.toString(), body, subId?.toString() ?: "-")) sb.append('|').append(f.length).append(':').append(f)
        return MessageDigest.getInstance("SHA-256").digest(sb.toString().toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it) }
    }
}

/**
 * The durable inbound outbox (Room `inbound_outbox`) plus its content-free ledger (`inbound_ledger`).
 * - [record] writes BEFORE the receiver returns; a message whose key is already known (pending, acked, parked, dropped) is skipped.
 * - Content lives only until [ack] (or [park] / cap eviction), then only key, time and status remain.
 * - At most [cap] rows: beyond it the oldest are dropped and counted (the newest message is always stored: reception never blocks).
 * Blocking: call from a background thread.
 */
class InboundOutbox(
    private val dao: OutboxDao,
    private val tx: (() -> Unit) -> Unit,
    private val status: InboundStatusStore,
    private val now: () -> Long = { System.currentTimeMillis() },
    private val cap: Int = CAP,
    private val ledgerCap: Int = LEDGER_CAP,
    /** After content was deleted (ack / park / clear): lets SQLite write the zeroed pages back (see GatewayDb). */
    private val checkpoint: () -> Unit = {},
) {
    /** Number of messages newly stored. Throws if the write failed (nothing was stored then). */
    fun record(deviceId: String, msgs: List<InboundSms>, live: Boolean = true): Int {
        var added = 0; var dropped = emptyList<String>(); var droppedRows = emptyList<Long>(); var newest: Long? = null
        tx {
            val t = now()
            for (m in msgs) {
                val k = m.key
                if (dao.ledger(k) != null) continue
                val row = dao.insertOutbox(OutboxEntity(k, deviceId, m.direction, m.address, m.body, m.subId, m.tsMs, t))
                if (row == -1L) continue
                dao.upsertLedger(LedgerEntity(k, m.tsMs, m.direction, PENDING, t))
                added++; newest = row
            }
            val over = dao.outboxCount() - cap
            if (over > 0) {
                val victims = dao.oldestKeys(over)
                droppedRows = victims.chunked(CHUNK).flatMap { dao.rowIds(it) }
                dao.deleteOutbox(victims); dao.setStatus(victims, DROPPED, t); dropped = victims
            }
            val extra = dao.ledgerCount() - ledgerCap
            if (extra > 0) dao.pruneLedger(extra)
        }
        if (live) newest?.let { status.noteReceived(it) }
        if (dropped.isNotEmpty()) { status.addDropped(dropped.size); status.noteState(droppedRows, InboundState.NotUploaded) }
        return added
    }

    /** Oldest first, only this pairing's rows (another pairing's leftovers are deleted, never offered). */
    fun pending(deviceId: String, limit: Int): List<OutboxEntity> {
        dao.deleteOtherDevices(deviceId)
        return dao.oldest(deviceId, limit)
    }

    fun ack(keys: Collection<String>) {
        if (keys.isEmpty()) return
        val rows = ArrayList<Long>()
        tx { keys.chunked(CHUNK).forEach { c -> rows += dao.rowIds(c); dao.deleteOutbox(c); dao.setStatus(c, ACKED, now()) } }
        status.noteState(rows, InboundState.Uploaded)
        checkpoint()
    }

    /** The server refused these for good (or they can never be valid): content deleted, counted and shown. A history upload can retry them. */
    fun park(keys: Collection<String>, reason: String) {
        if (keys.isEmpty()) return
        val rows = ArrayList<Long>()
        tx { keys.chunked(CHUNK).forEach { c -> rows += dao.rowIds(c); dao.deleteOutbox(c); dao.setStatus(c, PARKED, now()) } }
        status.addParked(keys.size, reason)
        status.noteState(rows, InboundState.NotUploaded)
        checkpoint()
    }

    fun ackedAmong(keys: Collection<String>): Set<String> = keys.chunked(CHUNK).flatMap { dao.ackedAmong(it) }.toSet()

    fun count(): Int = dao.outboxCount()

    fun clear() { tx { dao.clearOutbox(); dao.clearLedger() }; checkpoint() }

    companion object {
        const val CAP = 5_000
        const val LEDGER_CAP = 20_000
        private const val CHUNK = 500          // well under SQLite's 999 bound variables
        const val PENDING = "pending"; const val ACKED = "acked"; const val PARKED = "parked"; const val DROPPED = "dropped"
    }
}
