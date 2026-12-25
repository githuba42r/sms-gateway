package com.a42r.smsgateway.mms

import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.net.DeviceRemovedException
import com.a42r.smsgateway.net.GatewayIoException
import com.a42r.smsgateway.net.PairingInvalidException
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class MmsUploaderTest {
    private val env = MmsEnv()
    private val source = FakeMmsSource()
    private val api = FakeMmsApi()
    private val settings = MmsSettings(MemoryKv())
    private var thumb: ByteArray? = byteArrayOf(9, 9, 9)
    private var paired: String? = "dev"
    private val up get() = MmsUploader(api, env.store, source, { _, _ -> thumb }, settings, env.status, { paired }, { env.clock.now() }, kotlinx.coroutines.Dispatchers.Unconfined)
    private val jpeg = ByteArray(5000) { (it % 251).toByte() }
    private val pdf = ByteArray(300) { 7 }

    private fun queue(n: Long, live: Boolean = true, media: List<Triple<Long, String, String?>> = listOf(Triple(1000L + n, "image/jpeg", "p.jpg"))): String {
        val m = MmsMapper.assemble(mmsRow(n, 1_700_000_000L + n, media = media), emptyList())
        env.store.record("dev", listOf(m), live); return m.key
    }
    init { source.partData[1001] = jpeg; source.partData[1002] = pdf }

    @Test fun uploadsMetadataThenEveryPartTheServerAsksFor() = runTest {
        val k = queue(1)
        assertEquals(MmsUploadOutcome.Done, up.run(unmetered = false))
        val item = api.uploads.single().single()
        assertEquals(k, item.deviceMsgId); assertEquals("in", item.direction); assertEquals("hi", item.body); assertEquals("+61400000001", item.address)
        assertEquals(listOf("content" to 0, "thumb" to 1), item.parts.map { it.role to it.ordinal }); assertEquals(0, item.parts[1].thumbOf)
        assertEquals(jpeg.size.toLong(), item.parts[0].size); assertEquals("image/jpeg", item.parts[0].contentType); assertEquals("p.jpg", item.parts[0].name)
        assertEquals(listOf(0, 1), api.puts.map { it.ordinal })
        assertArrayEquals(jpeg, api.puts[0].bytes); assertEquals(sha256(jpeg), api.puts[0].sha); assertEquals(jpeg.size.toLong(), api.puts[0].size)
        assertArrayEquals(thumb, api.puts[1].bytes)
        assertEquals(0, env.store.count())
    }

    @Test fun onlyTheMissingOrdinalsAreSentOnAResume() = runTest {
        val k = queue(1)
        api.metaOutcomes += MmsMetaOutcome.Ok(listOf(k), mapOf(k to listOf(1)))        // the server already has part 0
        up.run(false)
        assertEquals(listOf(1), api.puts.map { it.ordinal }); assertEquals(0, env.store.count())
    }

    @Test fun anInterruptedPartLeavesTheMessageForTheNextRun() = runTest {
        queue(1)
        api.putOutcomes += PartOutcome.Stored; api.putOutcomes += PartOutcome.RetryLater(503)
        assertEquals(MmsUploadOutcome.Retry, up.run(false)); assertEquals(1, env.store.count())
        assertEquals(MmsUploadOutcome.Done, up.run(false)); assertEquals(0, env.store.count())
    }

    @Test fun textOnlyMessageNeedsNoParts() = runTest {
        queue(1, media = emptyList())
        assertEquals(MmsUploadOutcome.Done, up.run(false)); assertTrue(api.puts.isEmpty()); assertTrue(api.uploads.single().single().parts.isEmpty()); assertEquals(0, env.store.count())
    }

    @Test fun noThumbnailForNonImagesAndNoneWhenItCannotBeMade() = runTest {
        queue(1, media = listOf(Triple(1002L, "application/pdf", "a.pdf")))
        up.run(false); assertEquals(listOf("content"), api.uploads.single().single().parts.map { it.role })
        queue(2); thumb = null; up.run(false); assertEquals(listOf("content"), api.uploads.last().single().parts.map { it.role })
    }

    @Test fun partsThatAreGoneOrHugeAreLeftOutOfTheMetadata() = runTest {
        val gone = queue(1, media = listOf(Triple(7777L, "image/jpeg", "gone.jpg"), Triple(1002L, "application/pdf", "a.pdf")))
        up.run(false)
        val parts = api.uploads.single().single().parts
        assertEquals(listOf(1), parts.map { it.ordinal }); assertEquals(listOf(1), api.puts.map { it.ordinal }); assertEquals(0, env.store.count()); assertTrue(gone.isNotEmpty())
        source.partData[1003] = ByteArray((MmsInboundLimits.MAX_PART_BYTES + 1).toInt())
        queue(2, media = listOf(Triple(1003L, "video/mp4", "big.mp4"))); up.run(false)
        assertTrue(api.uploads.last().single().parts.isEmpty())
    }

    @Test fun aPartThatVanishesBetweenTheMetadataAndTheUploadIsMarkedMissing() = runTest {
        queue(1, media = listOf(Triple(1002L, "application/pdf", "a.pdf")))
        api.metaOutcomes += { items: List<MmsUploadItem> -> source.partData.remove(1002L); MmsMetaOutcome.Ok(items.map { it.deviceMsgId }, items.associate { it.deviceMsgId to listOf(0) }) }
        up.run(false); assertEquals(1, api.missing.size); assertTrue(api.puts.isEmpty()); assertEquals(0, env.store.count())
    }

    @Test fun aDeletedMessageIsDroppedWithoutFurtherParts() = runTest {
        queue(1); api.putOutcomes += PartOutcome.Deleted
        assertEquals(MmsUploadOutcome.Done, up.run(false)); assertEquals(1, api.puts.size); assertEquals(0, env.store.count())
    }

    @Test fun aTombstonedMessageIsAckedWithNothingNeeded() = runTest {
        val k = queue(1); api.metaOutcomes += MmsMetaOutcome.Ok(listOf(k), mapOf(k to emptyList()))
        up.run(false); assertTrue(api.puts.isEmpty()); assertEquals(0, env.store.count())
    }

    @Test fun anItemListedOnlyInPartsNeededCountsAsAcknowledged() = runTest {
        val k = queue(1); api.metaOutcomes += MmsMetaOutcome.Ok(emptyList(), mapOf(k to emptyList()))      // e.g. matched to our own sent job
        assertEquals(MmsUploadOutcome.Done, up.run(false)); assertEquals(0, env.store.count())
    }

    @Test fun refusedPartsAreMarkedMissingAndTheRestGoesOn() = runTest {
        queue(1)
        api.putOutcomes += PartOutcome.Refused(422, "size_mismatch")
        up.run(false)
        assertEquals(listOf("" to 0).size, api.missing.size); assertEquals(listOf(0, 1), api.puts.map { it.ordinal }); assertEquals(0, env.store.count())
    }

    @Test fun overQuotaKeepsTheTextAndFinishes() = runTest {
        queue(1); api.putOutcomes += PartOutcome.QuotaExceeded
        assertEquals(MmsUploadOutcome.Done, up.run(false)); assertEquals(0, env.store.count())
    }

    @Test fun anUnknownMessageIsRetried() = runTest {
        queue(1); api.putOutcomes += PartOutcome.Unknown
        assertEquals(MmsUploadOutcome.Retry, up.run(false)); assertEquals(1, env.store.count())
    }

    @Test fun rejectedMetadataIsParkedAndCounted() = runTest {
        val a = queue(1); queue(2)
        api.metaOutcomes += MmsMetaOutcome.Invalid(0, "bad_address")
        up.run(false)
        assertEquals(1, env.status.parkedTotal); assertEquals(setOf(a), env.ledgerDao.ledger.values.filter { it.status == "parked" }.map { it.key }.toSet())
        assertEquals(0, env.store.count())          // the other one went through in the same run
    }

    @Test fun anInvalidBatchWithoutAnIndexParksAll() = runTest {
        queue(1); queue(2); api.metaOutcomes += MmsMetaOutcome.Invalid(null, "bad")
        up.run(false); assertEquals(2, env.status.parkedTotal)
    }

    @Test fun tooLargeBatchesAreHalved() = runTest {
        (1L..4L).forEach { queue(it, media = emptyList()) }
        api.metaOutcomes += MmsMetaOutcome.TooLarge
        up.run(false); assertEquals(listOf(4, 2, 2), api.uploads.map { it.size }.let { listOf(it[0]) + it.drop(1) }.take(3)); assertEquals(0, env.store.count())
    }

    @Test fun rateLimitDefersAndRetryLaterKeepsEverything() = runTest {
        queue(1); api.metaOutcomes += MmsMetaOutcome.RateLimited(90)
        assertEquals(MmsUploadOutcome.RetryAfter(90), up.run(false)); assertTrue(env.status.uploadDeferred(env.clock.now())); assertEquals(1, env.store.count())
        api.metaOutcomes += MmsMetaOutcome.RetryLater(503); assertEquals(MmsUploadOutcome.Retry, up.run(false))
        api.metaOutcomes += GatewayIoException("io"); assertEquals(MmsUploadOutcome.Retry, up.run(false))
        api.metaOutcomes += MmsMetaOutcome.Rejected(403); assertEquals(MmsUploadOutcome.Done, up.run(false)); assertEquals(1, env.store.count())
        assertEquals("http_403", env.status.lastUpload()!!.error)
    }

    @Test fun anAnswerThatAcknowledgesNothingStopsWithRetry() = runTest {
        queue(1); api.metaOutcomes += MmsMetaOutcome.Ok(emptyList(), emptyMap())
        assertEquals(MmsUploadOutcome.Retry, up.run(false)); assertEquals(1, env.store.count())
    }

    @Test fun authFailuresFollowTheSmsRules() = runTest {
        queue(1)
        api.metaOutcomes += PairingInvalidException(); assertEquals(MmsUploadOutcome.Retry, up.run(false)); assertEquals(1, env.store.count())
        api.metaOutcomes += DeviceRemovedException(); assertEquals(MmsUploadOutcome.Done, up.run(false))
        paired = null; assertEquals(MmsUploadOutcome.Done, up.run(false))
    }

    @Test fun duplicateAnswerMeansDone() = runTest {
        queue(1); api.metaOutcomes += MmsMetaOutcome.Duplicate
        assertEquals(MmsUploadOutcome.Done, up.run(false)); assertEquals(0, env.store.count())
    }

    // ---- Wi-Fi only for older messages ----
    @Test fun historyAttachmentsWaitForAnUnmeteredNetworkButTheMetadataGoesNow() = runTest {
        val k = queue(1, live = false)
        assertEquals(MmsUploadOutcome.WaitUnmetered, up.run(unmetered = false))
        assertEquals(1, api.uploads.size); assertTrue(api.puts.isEmpty()); assertEquals(1, env.store.count())
        assertEquals(MmsUploadOutcome.Done, up.run(unmetered = true))
        assertEquals(listOf(0, 1), api.puts.map { it.ordinal }); assertEquals(0, env.store.count()); assertTrue(k.isNotEmpty())
    }

    @Test fun liveAttachmentsGoOnAnyNetwork() = runTest {
        queue(1, live = true); assertEquals(MmsUploadOutcome.Done, up.run(unmetered = false)); assertEquals(2, api.puts.size)
    }

    @Test fun theWifiOnlySettingCanBeSwitchedOff() = runTest {
        queue(1, live = false); settings.historyWifiOnly = false
        assertEquals(MmsUploadOutcome.Done, up.run(unmetered = false)); assertEquals(2, api.puts.size)
    }

    @Test fun aDeferredMessageDoesNotBlockTheOnesBehindIt() = runTest {
        queue(1, live = false); queue(2, live = true)
        assertEquals(MmsUploadOutcome.WaitUnmetered, up.run(false))
        assertEquals(1, env.store.count()); assertEquals(2, api.puts.size)
    }

    @Test fun nothingQueuedIsDone() = runTest {
        assertEquals(MmsUploadOutcome.Done, up.run(false)); assertTrue(api.uploads.isEmpty()); assertFalse(env.status.lastUpload()!!.error != null)
    }
}
