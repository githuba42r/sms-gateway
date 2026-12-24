package com.a42r.smsgateway.fcm

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class FcmOptionsTest {
    @Test fun emptyOrBlankMeansNoDefault() { assertNull(FcmOptions.fromJson("")); assertNull(FcmOptions.fromJson("  ")) }
    @Test fun validJsonParses() = assertEquals(FcmOptions("p", "1:2:android:3", "k", "2"),
        FcmOptions.fromJson("""{"projectId":"p","applicationId":"1:2:android:3","apiKey":"k","gcmSenderId":"2"}"""))
    @Test fun incompleteOrGarbageMeansNoDefault() {
        assertNull(FcmOptions.fromJson("""{"projectId":"p"}""")); assertNull(FcmOptions.fromJson("nope"))
    }
}
