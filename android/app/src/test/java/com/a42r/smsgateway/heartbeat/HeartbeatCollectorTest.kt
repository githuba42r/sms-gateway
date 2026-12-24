package com.a42r.smsgateway.heartbeat

import com.a42r.smsgateway.pairing.FakeSims
import com.a42r.smsgateway.pairing.SimInfo
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class FakeSources : DeviceSources {
    var battery: BatteryReading? = BatteryReading(level = 73, scale = 100, charging = true)
    var network = NetworkKind.Wifi
    var version = "0.1.1-rc.12"
    var ignoring = true
    var restricted = false
    var phone = true
    override fun battery() = battery
    override fun network() = network
    override fun appVersion() = version
    override fun ignoringBatteryOptimizations() = ignoring
    override fun backgroundRestricted() = restricted
    override fun hasPhonePermissions() = phone
}

class HeartbeatCollectorTest {
    private val src = FakeSources()
    private val sims = FakeSims(listOf(SimInfo(3, "+61400000001", "Telco A")))
    private var interval = 3600
    private val c = HeartbeatCollector(src, sims) { interval }

    @Test fun collectsAllFields() {
        val p = c.collect()
        assertEquals(HeartbeatPayload(73, "wifi", "0.1.1-rc.12", true, 3600, listOf(SimInfo(3, "+61400000001", "Telco A"))), p)
    }

    @Test fun batteryIsRoundedPercentAndClamped() {
        src.battery = BatteryReading(1, 3, false); assertEquals(33, c.collect().battery)
        src.battery = BatteryReading(250, 100, false); assertEquals(100, c.collect().battery)
        src.battery = BatteryReading(0, 100, false); assertEquals(0, c.collect().battery)
    }

    @Test fun unreadableBatteryIsOmittedNotZero() {
        src.battery = null; assertNull(c.collect().battery)
        src.battery = BatteryReading(50, 0, false); assertNull(c.collect().battery)
        src.battery = BatteryReading(-1, 100, false); assertNull(c.collect().battery)
    }

    @Test fun networkMapping() {
        assertEquals(NetworkKind.None, NetworkMapper.kind(connected = false, wifi = true, cellular = true, ethernet = true))
        assertEquals(NetworkKind.Wifi, NetworkMapper.kind(true, wifi = true, cellular = true, ethernet = false))
        assertEquals(NetworkKind.Cellular, NetworkMapper.kind(true, wifi = false, cellular = true, ethernet = false))
        assertEquals(NetworkKind.Ethernet, NetworkMapper.kind(true, wifi = true, cellular = false, ethernet = true))
        assertEquals(NetworkKind.None, NetworkMapper.kind(true, wifi = false, cellular = false, ethernet = false))
        assertEquals(setOf("wifi", "cellular", "ethernet", "none"), NetworkKind.values().map { it.wire }.toSet())
        src.network = NetworkKind.Cellular; assertEquals("cellular", c.collect().network)
    }

    @Test fun unrestrictedNeedsBothOptimisationExemptionAndNoBackgroundRestriction() {
        assertTrue(c.collect().unrestrictedBattery)
        src.ignoring = false; assertFalse(c.collect().unrestrictedBattery)
        src.ignoring = true; src.restricted = true; assertFalse(c.collect().unrestrictedBattery)
    }

    @Test fun missingPhonePermissionOmitsSimsInsteadOfSendingAnEmptyList() {
        src.phone = false
        assertNull(c.collect().sims)
    }

    @Test fun grantedPermissionWithNoSimSendsAnEmptyList() {
        sims.sims = emptyList(); assertEquals(emptyList<SimInfo>(), c.collect().sims)
    }

    @Test fun simNumberAndVersionRespectServerLimits() {
        sims.sims = listOf(SimInfo(1, "1".repeat(80), "L".repeat(300)))
        src.version = "9".repeat(50)
        val p = c.collect()
        assertEquals(64, p.sims!![0].number.length); assertEquals(32, p.appVersion.length)
    }

    @Test fun intervalIsTheClampedPhoneSetting() {
        interval = 900; assertEquals(900, c.collect().intervalS)
        interval = 5; assertEquals(900, c.collect().intervalS)
        interval = 10_000_000; assertEquals(86400, c.collect().intervalS)
    }

    @Test fun localStatusKeepsChargingForTheUi() {
        val l = c.local(); assertEquals(73, l.battery); assertEquals(true, l.charging); assertEquals(NetworkKind.Wifi, l.network)
    }
}
