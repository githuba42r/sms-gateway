package com.a42r.smsgateway.mms

import com.a42r.smsgateway.db.LedgerEntity
import com.a42r.smsgateway.db.MmsDao
import com.a42r.smsgateway.db.MmsOutboxEntity
import com.a42r.smsgateway.db.OutboxDao
import com.a42r.smsgateway.sms.InboundOutbox
import com.a42r.smsgateway.sms.InboundStatusStore
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.builtins.serializer
import kotlinx.serialization.json.Json

/**
 * The MMS outbox (Room `mms_outbox`) with the SMS ledger (`inbound_ledger`, shared: the `mms-` keys cannot collide). A row exists until
 * the server has the metadata AND every part it asked for ([complete]); only references to provider parts are stored, never bytes.
 * At most [cap] rows: beyond it the oldest are dropped and counted (shown by the existing banner). Blocking: call from a background thread.
 */
class MmsStore(
    private val dao: MmsDao,
    private val ledger: OutboxDao,
    private val tx: (() -> Unit) -> Unit,
    private val status: InboundStatusStore,
    private val now: () -> Long = { System.currentTimeMillis() },
    private val cap: Int = CAP,
    private val checkpoint: () -> Unit = {},
) {
    private val json = Json { ignoreUnknownKeys = true }
    private val partsSer = ListSerializer(StoredPart.serializer())
    private val strings = ListSerializer(String.serializer())

    /** In the outbox already or acknowledged: never read again. With [reconsider] a parked or dropped one is read again (a history run retries them). */
    fun isKnown(key: String, reconsider: Boolean): Boolean {
        val l = ledger.ledger(key) ?: return false
        return !(reconsider && (l.status == InboundOutbox.PARKED || l.status == InboundOutbox.DROPPED))
    }

    /** Number newly stored. Throws if the write failed (nothing was stored then). */
    fun record(deviceId: String, items: List<InboundMms>, live: Boolean, reconsider: Boolean = false): Int {
        var added = 0; var dropped = 0
        tx {
            val t = now()
            for (m in items) {
                if (isKnown(m.key, reconsider)) continue
                val row = MmsOutboxEntity(m.key, deviceId, m.direction, m.address, json.encodeToString(strings, m.participants), m.subject, m.body, m.subId, m.tsMs,
                    m.mmsMessageId, m.providerId, json.encodeToString(partsSer, m.parts), live, t)
                if (dao.insertMms(row) == -1L) continue
                ledger.upsertLedger(LedgerEntity(m.key, m.tsMs, m.direction, InboundOutbox.PENDING, t))
                added++
            }
            val over = dao.mmsCount() - cap
            if (over > 0) {
                val victims = dao.oldestMmsKeys(over)
                dao.deleteMms(victims); ledger.setStatus(victims, InboundOutbox.DROPPED, t); dropped = victims.size
            }
        }
        if (dropped > 0) status.addDropped(dropped)
        return added
    }

    fun pending(deviceId: String, limit: Int): List<MmsOutboxEntity> { dao.deleteMmsOtherDevices(deviceId); return dao.oldestMms(deviceId, limit) }
    fun parts(row: MmsOutboxEntity): List<StoredPart> = runCatching { json.decodeFromString(partsSer, row.partsJson) }.getOrDefault(emptyList())
    fun participants(row: MmsOutboxEntity): List<String> = runCatching { json.decodeFromString(strings, row.participantsJson) }.getOrDefault(emptyList())

    /** The server has everything it wants of this MMS (or it was deleted there): content gone, only the key remembered. */
    fun complete(key: String) { tx { dao.deleteMms(listOf(key)); ledger.setStatus(listOf(key), InboundOutbox.ACKED, now()) }; checkpoint() }

    /** The server refused it for good: content deleted, counted and shown. */
    fun park(key: String, reason: String) {
        tx { dao.deleteMms(listOf(key)); ledger.setStatus(listOf(key), InboundOutbox.PARKED, now()) }
        status.addParked(1, reason); checkpoint()
    }

    fun count(): Int = dao.mmsCount()
    fun clear() { tx { dao.clearMms() }; checkpoint() }

    companion object { const val CAP = 1_000 }
}
