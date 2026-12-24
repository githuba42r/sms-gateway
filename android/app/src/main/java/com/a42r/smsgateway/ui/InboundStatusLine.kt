package com.a42r.smsgateway.ui

import com.a42r.smsgateway.sms.HistoryProgress
import com.a42r.smsgateway.sms.HistoryResult
import com.a42r.smsgateway.sms.UploadStatus

/** Everything the Messages and history page shows. Counts, times and short codes only: never message content. */
data class InboundUi(
    val receiveGranted: Boolean, val readGranted: Boolean,
    val pending: Int, val lastUpload: UploadStatus?, val parkedTotal: Int, val droppedUnseen: Int,
    val progress: HistoryProgress?, val result: HistoryResult?,
)

sealed interface InboundLine {
    /** RECEIVE_SMS not granted (and nothing waiting): the receiver does nothing. */
    object Off : InboundLine
    data class AllUploaded(val lastMs: Long?) : InboundLine
    /** [error] = why the last attempt stopped (null while it simply has not run yet or the last run was fine). */
    data class Waiting(val count: Int, val error: String?) : InboundLine
}

sealed interface HistoryLine {
    data class Running(val uploaded: Int) : HistoryLine
    data class Finished(val uploaded: Int, val skipped: Int, val timeMs: Long) : HistoryLine
    data class Cancelled(val uploaded: Int, val timeMs: Long) : HistoryLine
    data class Failed(val error: String, val uploaded: Int, val timeMs: Long) : HistoryLine
}

fun InboundUi.line(): InboundLine = when {
    pending > 0 -> InboundLine.Waiting(pending, lastUpload?.takeIf { !it.ok }?.error)
    !receiveGranted -> InboundLine.Off
    else -> InboundLine.AllUploaded(lastUpload?.timeMs)
}

fun InboundUi.history(): HistoryLine? {
    progress?.let { return HistoryLine.Running(it.uploaded) }
    val r = result ?: return null
    return when {
        r.cancelled -> HistoryLine.Cancelled(r.uploaded, r.timeMs)
        r.error != null -> HistoryLine.Failed(r.error, r.uploaded, r.timeMs)
        else -> HistoryLine.Finished(r.uploaded, r.skipped, r.timeMs)
    }
}

fun InboundUi.canStartHistory() = readGranted && progress == null
