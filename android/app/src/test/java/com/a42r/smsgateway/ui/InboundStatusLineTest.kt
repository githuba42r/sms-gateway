package com.a42r.smsgateway.ui

import com.a42r.smsgateway.sms.HistoryProgress
import com.a42r.smsgateway.sms.HistoryResult
import com.a42r.smsgateway.sms.UploadStatus
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** What the Messages and history page says (pure, JVM-tested). */
class InboundStatusLineTest {
    private val base = InboundUi(receiveGranted = true, readGranted = true, pending = 0, lastUpload = null, parkedTotal = 0,
        droppedUnseen = 0, progress = null, result = null)

    @Test fun withoutReceiveSmsReceivingIsOff() {
        assertEquals(InboundLine.Off, base.copy(receiveGranted = false).line())
    }

    @Test fun nothingWaitingIsAllUploaded() {
        assertEquals(InboundLine.AllUploaded(null), base.line())
        assertEquals(InboundLine.AllUploaded(5L), base.copy(lastUpload = UploadStatus(5L, true, null)).line())
    }

    @Test fun waitingShowsTheCountAndTheLastError() {
        assertEquals(InboundLine.Waiting(3, null), base.copy(pending = 3).line())
        assertEquals(InboundLine.Waiting(3, "network"), base.copy(pending = 3, lastUpload = UploadStatus(5L, false, "network")).line())
        assertEquals(InboundLine.Waiting(3, null), base.copy(pending = 3, lastUpload = UploadStatus(5L, true, null)).line())
    }

    @Test fun waitingMessagesAreShownEvenIfThePermissionWasTakenAway() {
        assertEquals(InboundLine.Waiting(2, null), base.copy(receiveGranted = false, pending = 2).line())
    }

    @Test fun historyStateIsRunningOrTheLastResult() {
        assertNull(base.history())
        val p = HistoryProgress("days:30", 0, uploaded = 120)
        assertEquals(HistoryLine.Running(120), base.copy(progress = p).history())
        val r = HistoryResult(9L, 300, 2)
        assertEquals(HistoryLine.Finished(300, 2, 9L), base.copy(result = r).history())
        assertEquals(HistoryLine.Running(120), base.copy(progress = p, result = r).history())
        assertEquals(HistoryLine.Cancelled(40, 9L), base.copy(result = HistoryResult(9L, 40, 0, cancelled = true)).history())
        assertEquals(HistoryLine.Failed("http_404", 7, 9L), base.copy(result = HistoryResult(9L, 7, 0, "http_404")).history())
    }

    @Test fun theStartButtonNeedsReadSmsAndNoRunningUpload() {
        assertEquals(true, base.canStartHistory())
        assertEquals(false, base.copy(readGranted = false).canStartHistory())
        assertEquals(false, base.copy(progress = HistoryProgress("days:30", 0)).canStartHistory())
    }
}
