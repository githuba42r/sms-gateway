package com.a42r.smsgateway.sms

import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.db.LedgerEntity
import com.a42r.smsgateway.db.OutboxDao
import com.a42r.smsgateway.db.OutboxEntity
import com.a42r.smsgateway.net.CursorOutcome
import com.a42r.smsgateway.net.MessagesOutcome
import com.a42r.smsgateway.net.UploadItem

/** In-memory twin of the Room DAO with the same SQL semantics (INSERT OR IGNORE, ORDER BY tsMs, enqueuedMs). */
class FakeOutboxDao : OutboxDao {
    val outbox = LinkedHashMap<String, OutboxEntity>()
    val ledger = LinkedHashMap<String, LedgerEntity>()
    var failWrites = false
    private val rows = HashMap<String, Long>(); private var nextRow = 1L
    private fun order(rows: Collection<OutboxEntity>) = rows.sortedWith(compareBy({ it.tsMs }, { it.enqueuedMs }, { it.key }))

    override fun insertOutbox(row: OutboxEntity): Long {
        if (failWrites) throw IllegalStateException("disk full")
        if (row.key in outbox) return -1
        outbox[row.key] = row; return (nextRow++).also { rows[row.key] = it }
    }
    override fun oldest(deviceId: String, limit: Int) = order(outbox.values.filter { it.deviceId == deviceId }).take(limit)
    override fun oldestKeys(n: Int) = order(outbox.values).take(n).map { it.key }
    override fun deleteOutbox(keys: List<String>) { keys.forEach { outbox.remove(it) } }
    override fun rowIds(keys: List<String>) = keys.filter { it in outbox }.mapNotNull { rows[it] }
    override fun deleteOtherDevices(deviceId: String): Int { val k = outbox.values.filter { it.deviceId != deviceId }.map { it.key }; k.forEach { outbox.remove(it) }; return k.size }
    override fun outboxCount() = outbox.size
    override fun upsertLedger(row: LedgerEntity) { if (failWrites) throw IllegalStateException("disk full"); ledger[row.key] = row }
    override fun ledger(key: String) = ledger[key]
    override fun ackedAmong(keys: List<String>) = keys.filter { ledger[it]?.status == "acked" }
    override fun setStatus(keys: List<String>, status: String, now: Long) { keys.forEach { k -> ledger[k]?.let { ledger[k] = it.copy(status = status, updatedMs = now) } } }
    override fun ledgerCount() = ledger.size
    override fun pruneLedger(n: Int) { ledger.values.filter { it.status != "pending" }.sortedBy { it.updatedMs }.take(n).map { it.key }.forEach { ledger.remove(it) } }
    override fun clearOutbox() { outbox.clear() }
    override fun clearLedger() { ledger.clear() }
}

class Clock(var ms: Long = 1_800_000_000_000L) { fun now() = ms }

fun testOutbox(dao: FakeOutboxDao = FakeOutboxDao(), status: InboundStatusStore = InboundStatusStore(MemoryKv()), clock: Clock = Clock(), cap: Int = 5_000) =
    InboundOutbox(dao, { it() }, status, clock::now, cap = cap)

fun sms(n: Int, body: String = "body $n", ts: Long = 1_700_000_000_000L + n * 1000L, addr: String = "+61400000001", dir: String = "in", sub: Int? = 1) =
    InboundSms(dir, addr, body, sub, ts)

/** Scripted device-messages API: each call pops the next outcome (or uses [default]). */
class FakeMessagesApi {
    val calls = mutableListOf<List<UploadItem>>()
    val outcomes = ArrayDeque<Any>()          // MessagesOutcome | Throwable | ((List<UploadItem>) -> MessagesOutcome)
    var default: (List<UploadItem>) -> MessagesOutcome = { MessagesOutcome.Ok(it.map { i -> i.deviceMsgId }) }
    var cursor: Any = CursorOutcome.Ok(null)
    var cursorCalls = 0
    @Suppress("UNCHECKED_CAST")
    suspend fun upload(items: List<UploadItem>): MessagesOutcome {
        calls += items
        val n = if (outcomes.isEmpty()) null else outcomes.removeFirst()
        return when (n) {
            null -> default(items)
            is Throwable -> throw n
            is MessagesOutcome -> n
            else -> (n as (List<UploadItem>) -> MessagesOutcome)(items)
        }
    }
    suspend fun syncCursor(): CursorOutcome { cursorCalls++; val c = cursor; if (c is Throwable) throw c; return c as CursorOutcome }
}
