package com.a42r.smsgateway.db

import androidx.room.Dao
import androidx.room.Database
import androidx.room.Entity
import androidx.room.Index
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.PrimaryKey
import androidx.room.Query
import androidx.room.RoomDatabase

/**
 * One received (or history) SMS waiting for the server's acknowledgement. Holds MESSAGE CONTENT: it exists only until the server
 * acknowledged it (or it was parked/dropped) and is never logged. [deviceId] is the pairing it belongs to: rows of another pairing
 * are never uploaded (they are purged). [enqueuedMs] breaks ties between messages with the same SMS timestamp.
 */
@Entity(tableName = "inbound_outbox", indices = [Index("tsMs")])
data class OutboxEntity(
    @PrimaryKey val key: String,
    val deviceId: String,
    val direction: String,
    val address: String,
    val body: String,
    val subId: Int?,
    val tsMs: Long,
    val enqueuedMs: Long,
)

/** Content-free memory of a message: its idempotency key, time and status (pending | acked | parked | dropped). For dedupe only. */
@Entity(tableName = "inbound_ledger", indices = [Index("updatedMs")])
data class LedgerEntity(
    @PrimaryKey val key: String,
    val tsMs: Long,
    val direction: String,
    val status: String,
    val updatedMs: Long,
)

/** Blocking DAO: callers run on a background thread (receiver executor, workers, Dispatchers.IO). Faked 1:1 in tests. */
@Dao
interface OutboxDao {
    @Insert(onConflict = OnConflictStrategy.IGNORE) fun insertOutbox(row: OutboxEntity): Long
    @Query("SELECT * FROM inbound_outbox WHERE deviceId = :deviceId ORDER BY tsMs ASC, enqueuedMs ASC, `key` ASC LIMIT :limit")
    fun oldest(deviceId: String, limit: Int): List<OutboxEntity>
    @Query("SELECT `key` FROM inbound_outbox ORDER BY tsMs ASC, enqueuedMs ASC, `key` ASC LIMIT :n") fun oldestKeys(n: Int): List<String>
    @Query("DELETE FROM inbound_outbox WHERE `key` IN (:keys)") fun deleteOutbox(keys: List<String>)
    @Query("DELETE FROM inbound_outbox WHERE deviceId != :deviceId") fun deleteOtherDevices(deviceId: String): Int
    @Query("SELECT COUNT(*) FROM inbound_outbox") fun outboxCount(): Int

    @Insert(onConflict = OnConflictStrategy.REPLACE) fun upsertLedger(row: LedgerEntity)
    @Query("SELECT * FROM inbound_ledger WHERE `key` = :key") fun ledger(key: String): LedgerEntity?
    @Query("SELECT `key` FROM inbound_ledger WHERE `key` IN (:keys) AND status = 'acked'") fun ackedAmong(keys: List<String>): List<String>
    @Query("UPDATE inbound_ledger SET status = :status, updatedMs = :now WHERE `key` IN (:keys)") fun setStatus(keys: List<String>, status: String, now: Long)
    @Query("SELECT COUNT(*) FROM inbound_ledger") fun ledgerCount(): Int
    /** Oldest finished entries first; `pending` ones (content still in the outbox) are never pruned. */
    @Query("DELETE FROM inbound_ledger WHERE `key` IN (SELECT `key` FROM inbound_ledger WHERE status != 'pending' ORDER BY updatedMs ASC LIMIT :n)")
    fun pruneLedger(n: Int)

    @Query("DELETE FROM inbound_outbox") fun clearOutbox()
    @Query("DELETE FROM inbound_ledger") fun clearLedger()
}

/**
 * The app's only Room database (`gw_inbound.db`, app-private, excluded from every backup and device transfer by
 * res/xml/backup_rules.xml + data_extraction_rules.xml). Version 1: a later schema change must add a Migration (no destructive
 * fallback, so pending messages are never silently thrown away by an upgrade).
 */
@Database(entities = [OutboxEntity::class, LedgerEntity::class], version = 1, exportSchema = false)
abstract class GatewayDb : RoomDatabase() {
    abstract fun outbox(): OutboxDao
    companion object { const val NAME = "gw_inbound.db" }
}
