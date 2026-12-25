package com.a42r.smsgateway.work

import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.JobLedger
import com.a42r.smsgateway.sms.JobReporter
import com.a42r.smsgateway.sms.SendRunner
import dagger.hilt.EntryPoint
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent

/** Lets Workers and the receiver reach the Hilt graph without the hilt-work artifact. */
@EntryPoint
@InstallIn(SingletonComponent::class)
interface GatewayEntryPoint {
    fun ledger(): JobLedger
    fun state(): GatewayState
    fun runner(): SendRunner
    fun reporter(): JobReporter
    fun heartbeat(): com.a42r.smsgateway.heartbeat.HeartbeatRunner
    fun contacts(): com.a42r.smsgateway.contacts.ContactsUploader
    fun contactsCoordinator(): com.a42r.smsgateway.contacts.ContactsCoordinator
    fun contactsApply(): com.a42r.smsgateway.contacts.ContactsApplyRunner
    fun tokenSync(): com.a42r.smsgateway.fcm.FcmTokenSync
    fun inboundIntake(): com.a42r.smsgateway.sms.InboundIntake
    fun inboundUploader(): com.a42r.smsgateway.sms.InboundUploader
    fun historySync(): com.a42r.smsgateway.sms.HistorySync
    fun mmsScanner(): com.a42r.smsgateway.mms.MmsScanner
    fun mmsUploader(): com.a42r.smsgateway.mms.MmsUploader
    fun mmsCoordinator(): com.a42r.smsgateway.mms.MmsCoordinator
    fun mmsResultHandler(): com.a42r.smsgateway.mms.MmsResultHandler
    fun authDeny(): com.a42r.smsgateway.auth.AuthNotificationDeny
}
