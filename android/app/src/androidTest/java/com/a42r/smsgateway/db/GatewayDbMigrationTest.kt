package com.a42r.smsgateway.db

import androidx.room.testing.MigrationTestHelper
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Task 51 M5: migration scaffold. Version 1 is exported to app/schemas (committed). When version 2 is added: keep 1.json, add the
 * Migration(1, 2) to the builder in AppModule and here, and extend [v1IsCreatedFromTheExportedSchema] into a 1 -> 2 test with
 * `helper.runMigrationsAndValidate(NAME, 2, true, MIGRATION_1_2)` that checks a pending row (message content) survives.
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

    private companion object { const val NAME = "migration-test.db" }
}
