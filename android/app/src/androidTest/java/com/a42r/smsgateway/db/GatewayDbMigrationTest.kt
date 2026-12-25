package com.a42r.smsgateway.db

import androidx.room.testing.MigrationTestHelper
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Task 51 M5: migration tests. Every version is exported to app/schemas (committed: 1.json and 2.json). A new version keeps the old JSON,
 * adds its Migration to the builder in AppModule and a test here that checks a pending row (message content) survives.
 * NOT run by the agent that wrote it: running androidTest installs a second package on the phone (use an emulator).
 */
@RunWith(AndroidJUnit4::class)
class GatewayDbMigrationTest {
    @get:Rule val helper = MigrationTestHelper(InstrumentationRegistry.getInstrumentation(), GatewayDb::class.java)

    @Test fun v1IsCreatedFromTheExportedSchema() {
        helper.createDatabase(NAME, 1).use { db ->
            db.execSQL("INSERT INTO inbound_outbox (`key`, deviceId, direction, address, body, subId, tsMs, enqueuedMs) VALUES ('k', 'dev', 'in', '+61400000001', 'b', NULL, 1, 1)")
            db.query("SELECT COUNT(*) FROM inbound_outbox").use { c -> c.moveToFirst(); assertEquals(1, c.getInt(0)) }
        }
    }

    /** 1 -> 2 adds the MMS outbox: a pending SMS (message content) survives, and the new table is usable and matches the exported v2 schema. */
    @Test fun v1ToV2KeepsPendingMessagesAndAddsTheMmsOutbox() {
        helper.createDatabase(NAME, 1).use { db ->
            db.execSQL("INSERT INTO inbound_outbox (`key`, deviceId, direction, address, body, subId, tsMs, enqueuedMs) VALUES ('k', 'dev', 'in', '+61400000001', 'b', NULL, 1, 1)")
            db.execSQL("INSERT INTO inbound_ledger (`key`, tsMs, direction, status, updatedMs) VALUES ('k', 1, 'in', 'pending', 1)")
        }
        helper.runMigrationsAndValidate(NAME, 2, true, GatewayDb.MIGRATION_1_2).use { db ->
            db.query("SELECT body FROM inbound_outbox WHERE `key` = 'k'").use { c -> c.moveToFirst(); assertEquals("b", c.getString(0)) }
            db.query("SELECT status FROM inbound_ledger WHERE `key` = 'k'").use { c -> c.moveToFirst(); assertEquals("pending", c.getString(0)) }
            db.execSQL("INSERT INTO mms_outbox (`key`, deviceId, direction, address, participantsJson, subject, body, subId, tsMs, mmsMessageId, providerId, partsJson, live, enqueuedMs) " +
                "VALUES ('m', 'dev', 'in', '+61400000001', '[]', NULL, 't', NULL, 2, NULL, 9, '[]', 1, 2)")
            db.query("SELECT COUNT(*) FROM mms_outbox").use { c -> c.moveToFirst(); assertEquals(1, c.getInt(0)) }
        }
    }

    private companion object { const val NAME = "migration-test.db" }
}
