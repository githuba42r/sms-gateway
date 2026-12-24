package com.a42r.smsgateway.sms

import com.a42r.smsgateway.net.SignedJob

/**
 * Remaining lease measured on the SERVER's clock. The phone's wall clock may legitimately be up to +-300 s off (the device
 * signature skew tolerance) while the lease is 120 s, so `lease_expires - wallClock` would skip every job on a fast phone.
 * Instead: server time at the pull (the response `Date` header) plus the monotonic time elapsed since (elapsedRealtime).
 * Without a Date header the wall clock is the fallback.
 */
object LeaseClock {
    fun remainingS(job: SignedJob, wallNowS: Long, elapsedNowMs: Long): Long {
        val date = job.serverDateS ?: return job.leaseExpires - wallNowS
        val serverNow = date + (elapsedNowMs - job.receivedAtMs).coerceAtLeast(0) / 1000
        return job.leaseExpires - serverNow
    }
}
