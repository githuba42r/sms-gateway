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

/**
 * One received (or history) MMS waiting for the server's acknowledgement (docs/superpowers/specs/2026-12-25-mms-design.md 6). Holds MESSAGE
 * CONTENT (text, subject, sender, participants, attachment names): it exists only until the server has the metadata and every part it
 * asked for, and is never logged. It stores NO attachment bytes: [partsJson] only names the provider part ids, and the bytes are
 * streamed from the telephony provider at upload time. [live] = received now (parts go on any network); false = history (Wi-Fi only by default).
 * Shares `inbound_ledger` with the SMS outbox (the `mms-` key prefix keeps the key spaces apart).
 */
@Entity(tableName = "mms_outbox", indices = [Index("tsMs")])
data class MmsOutboxEntity(
    @PrimaryKey val key: String,
    val deviceId: String,
    val direction: String,
    val address: String,
    val participantsJson: String,
    val subject: String?,
    val body: String,
    val subId: Int?,
    val tsMs: Long,
    val mmsMessageId: String?,
    val providerId: Long,
    val partsJson: String,
    val live: Boolean,
    val enqueuedMs: Long,
)

@Dao
interface MmsDao {
    @Insert(onConflict = OnConflictStrategy.IGNORE) fun insertMms(row: MmsOutboxEntity): Long
    @Query("SELECT * FROM mms_outbox WHERE deviceId = :deviceId ORDER BY tsMs ASC, enqueuedMs ASC, `key` ASC LIMIT :limit")
    fun oldestMms(deviceId: String, limit: Int): List<MmsOutboxEntity>
    @Query("SELECT `key` FROM mms_outbox ORDER BY tsMs ASC, enqueuedMs ASC, `key` ASC LIMIT :n") fun oldestMmsKeys(n: Int): List<String>
    @Query("DELETE FROM mms_outbox WHERE `key` IN (:keys)") fun deleteMms(keys: List<String>)
    @Query("DELETE FROM mms_outbox WHERE deviceId != :deviceId") fun deleteMmsOtherDevices(deviceId: String): Int
    @Query("SELECT COUNT(*) FROM mms_outbox") fun mmsCount(): Int
    @Query("SELECT COUNT(*) FROM mms_outbox WHERE live = 0") fun mmsHistoryCount(): Int
    @Query("DELETE FROM mms_outbox") fun clearMms()
}

/** Blocking DAO: callers run on a background thread (receiver executor, workers, Dispatchers.IO). Faked 1:1 in tests. */
@Dao
interface OutboxDao {
    @Insert(onConflict = OnConflictStrategy.IGNORE) fun insertOutbox(row: OutboxEntity): Long
    @Query("SELECT * FROM inbound_outbox WHERE deviceId = :deviceId ORDER BY tsMs ASC, enqueuedMs ASC, `key` ASC LIMIT :limit")
    fun oldest(deviceId: String, limit: Int): List<OutboxEntity>
    @Query("SELECT `key` FROM inbound_outbox ORDER BY tsMs ASC, enqueuedMs ASC, `key` ASC LIMIT :n") fun oldestKeys(n: Int): List<String>
    @Query("DELETE FROM inbound_outbox WHERE `key` IN (:keys)") fun deleteOutbox(keys: List<String>)
    /** SQLite row ids (opaque integers) of these rows: the main screen's "last received" line refers to a message by it, never by key. */
    @Query("SELECT rowid FROM inbound_outbox WHERE `key` IN (:keys)") fun rowIds(keys: List<String>): List<Long>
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
 * res/xml/backup_rules.xml + data_extraction_rules.xml). Version 2 (1 added the MMS outbox via [MIGRATION_1_2]): a later schema change must add a Migration (no destructive
 * fallback, so pending messages are never silently thrown away by an upgrade) and a MigrationTestHelper test from the exported
 * app/schemas/<this class>/1.json (see androidTest GatewayDbMigrationTest). A missing migration would make Room throw when the
 * SMS receiver opens the database, and that SMS would only reach the server through a history upload.
 *
 * Content scrubbing: [callback] turns on `secure_delete` for every connection (deleted rows are overwritten with zeros, also in
 * the WAL), and [checkpoint] runs after acknowledgements so the zeroed pages replace the old ones in the main file and the WAL is
 * truncated.
 */
@Database(entities = [OutboxEntity::class, LedgerEntity::class, MmsOutboxEntity::class], version = 2, exportSchema = true)
abstract class GatewayDb : RoomDatabase() {
    abstract fun outbox(): OutboxDao
    abstract fun mms(): MmsDao
    companion object {
        const val NAME = "gw_inbound.db"

        /** 1 -> 2: the MMS outbox (a new table; the SMS outbox, its ledger and every pending message are untouched). */
        val MIGRATION_1_2 = object : androidx.room.migration.Migration(1, 2) {
            override fun migrate(db: androidx.sqlite.db.SupportSQLiteDatabase) {
                db.execSQL("CREATE TABLE IF NOT EXISTS `mms_outbox` (`key` TEXT NOT NULL, `deviceId` TEXT NOT NULL, `direction` TEXT NOT NULL, `address` TEXT NOT NULL, " +
                    "`participantsJson` TEXT NOT NULL, `subject` TEXT, `body` TEXT NOT NULL, `subId` INTEGER, `tsMs` INTEGER NOT NULL, `mmsMessageId` TEXT, " +
                    "`providerId` INTEGER NOT NULL, `partsJson` TEXT NOT NULL, `live` INTEGER NOT NULL, `enqueuedMs` INTEGER NOT NULL, PRIMARY KEY(`key`))")
                db.execSQL("CREATE INDEX IF NOT EXISTS `index_mms_outbox_tsMs` ON `mms_outbox` (`tsMs`)")
            }
        }

        val callback = object : Callback() {
            override fun onOpen(db: androidx.sqlite.db.SupportSQLiteDatabase) {
                db.query("PRAGMA secure_delete = ON").use { it.moveToFirst() }
            }
        }

        /** Best effort: copies the zeroed pages into the main file and truncates the WAL. */
        fun checkpoint(db: RoomDatabase) {
            runCatching { db.query(androidx.sqlite.db.SimpleSQLiteQuery("PRAGMA wal_checkpoint(TRUNCATE)")).use { it.moveToFirst() } }
        }
    }
}
