package com.a42r.smsgateway.di

import android.content.Context
import android.os.Build
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.JobLedger
import com.a42r.smsgateway.data.PrefsKv
import com.a42r.smsgateway.doorbell.DoorbellProcessor
import com.a42r.smsgateway.doorbell.WorkDoorbellActions
import com.a42r.smsgateway.fcm.FcmOptions
import com.a42r.smsgateway.fcm.FcmTokenSync
import com.a42r.smsgateway.BuildConfig
import com.a42r.smsgateway.pairing.PairingSession
import com.a42r.smsgateway.net.GatewayApi
import com.a42r.smsgateway.net.OkHttpGatewayApi
import com.a42r.smsgateway.sms.AndroidSmsManagerGateway
import com.a42r.smsgateway.sms.JobReporter
import com.a42r.smsgateway.sms.SendRunner
import com.a42r.smsgateway.sms.SmsManagerGateway
import com.a42r.smsgateway.sms.SmsSender
import com.a42r.smsgateway.sms.SendLimiter
import com.a42r.smsgateway.R
import com.a42r.smsgateway.data.EncryptedPairingStore
import com.a42r.smsgateway.data.encryptedKv
import com.a42r.smsgateway.data.PairingStore
import com.a42r.smsgateway.device.AndroidKeystoreSigner
import com.a42r.smsgateway.device.DeviceSigner
import com.a42r.smsgateway.fcm.AndroidFirebaseGateway
import com.a42r.smsgateway.fcm.FirebaseBootstrap
import com.a42r.smsgateway.fcm.FirebaseGateway
import com.a42r.smsgateway.pairing.AndroidSimReader
import com.a42r.smsgateway.pairing.OkHttpPairingApi
import com.a42r.smsgateway.pairing.PairingApi
import com.a42r.smsgateway.pairing.PairingRepository
import com.a42r.smsgateway.pairing.SimReader
import com.google.android.gms.common.ConnectionResult
import com.google.android.gms.common.GoogleApiAvailability
import com.a42r.smsgateway.heartbeat.AndroidDeviceSources
import com.a42r.smsgateway.heartbeat.DeviceSources
import com.a42r.smsgateway.heartbeat.HeartbeatCollector
import com.a42r.smsgateway.heartbeat.HeartbeatRunner
import com.a42r.smsgateway.heartbeat.HeartbeatSettings
import com.a42r.smsgateway.heartbeat.HeartbeatStore
import com.a42r.smsgateway.work.WorkScheduler
import com.a42r.smsgateway.contacts.AndroidContactsReader
import com.a42r.smsgateway.contacts.AndroidContactsWatcher
import com.a42r.smsgateway.contacts.ContactsCoordinator
import com.a42r.smsgateway.contacts.ContactsReader
import com.a42r.smsgateway.contacts.ContactsSyncStore
import com.a42r.smsgateway.contacts.ContactsUploader
import com.a42r.smsgateway.contacts.ContactsWork
import android.Manifest
import androidx.room.Room
import com.a42r.smsgateway.mms.AndroidMmsManagerGateway
import com.a42r.smsgateway.mms.AndroidMmsSource
import com.a42r.smsgateway.mms.AndroidMmsWatcher
import com.a42r.smsgateway.mms.AndroidThumbnails
import com.a42r.smsgateway.mms.MmsApi
import com.a42r.smsgateway.mms.MmsCaps
import com.a42r.smsgateway.mms.MmsCoordinator
import com.a42r.smsgateway.mms.MmsCursorStore
import com.a42r.smsgateway.mms.MmsFiles
import com.a42r.smsgateway.mms.MmsManagerGateway
import com.a42r.smsgateway.mms.MmsResultBus
import com.a42r.smsgateway.mms.MmsResultHandler
import com.a42r.smsgateway.mms.MmsScanner
import com.a42r.smsgateway.mms.MmsSendRunner
import com.a42r.smsgateway.mms.MmsSettings
import com.a42r.smsgateway.mms.MmsSource
import com.a42r.smsgateway.mms.MmsStore
import com.a42r.smsgateway.mms.MmsUploader
import com.a42r.smsgateway.mms.MmsWork
import com.a42r.smsgateway.db.GatewayDb
import com.a42r.smsgateway.sms.AndroidSmsSource
import com.a42r.smsgateway.sms.HistoryRequest
import com.a42r.smsgateway.sms.HistorySync
import com.a42r.smsgateway.sms.InboundCoordinator
import com.a42r.smsgateway.sms.InboundIntake
import com.a42r.smsgateway.sms.InboundOutbox
import com.a42r.smsgateway.sms.InboundStatusStore
import com.a42r.smsgateway.sms.InboundUploader
import com.a42r.smsgateway.sms.InboundWork
import com.a42r.smsgateway.sms.SmsSource
import com.a42r.smsgateway.data.PairedDeviceId
import com.a42r.smsgateway.pairing.PairingDataWiper
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import com.a42r.smsgateway.auth.AndroidAuthNotifier
import com.a42r.smsgateway.auth.AuthDecisionSender
import com.a42r.smsgateway.auth.AuthInbox
import com.a42r.smsgateway.auth.AuthNotificationDeny
import com.a42r.smsgateway.auth.AuthRequestStore
import com.a42r.smsgateway.auth.PendingAuthSync
import com.a42r.smsgateway.auth.PhoneAuthCaps
import com.a42r.smsgateway.auth.PhoneAuthSettings
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.android.qualifiers.ApplicationContext
import dagger.hilt.components.SingletonComponent
import javax.inject.Singleton

@Module
@InstallIn(SingletonComponent::class)
object AppModule {
    /** Process-wide scope for work that must outlive its caller (the background half of a server-side removal, app start-up). */
    val appScope: CoroutineScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    /** The inbound part of every wipe: outbox + ledger (Room, so off the main thread) and the history/status keys. */
    private fun forgetInbound(outbox: dagger.Lazy<InboundOutbox>, st: InboundStatusStore, mms: dagger.Lazy<MmsStore>? = null,
                              mmsSettings: dagger.Lazy<MmsSettings>? = null, mmsFiles: dagger.Lazy<MmsFiles>? = null): suspend () -> Unit = {
        kotlinx.coroutines.withContext(Dispatchers.IO) { outbox.get().clear(); mms?.let { runCatching { it.get().clear() } } }; st.clear()
        mmsSettings?.let { runCatching { it.get().reset() } }                  // a new pairing opts in to MMS sending afresh
        mmsFiles?.let { runCatching { it.get().root.deleteRecursively() } }
    }

    // Lazy and self-healing: creating the encrypted store cannot throw. Each store has its OWN master key, so a pairing reset never
    // touches the limits and vice versa. A reset (definitive corruption only) is noted in the plain state for the UI; a pairing
    // reset also forgets everything else of the pairing that no longer exists (the same PairingDataWiper as every other wipe path)
    // and cancels queued work. It is called inside the store's lock, possibly on the main thread: the Room part runs in the background.
    @Provides @Singleton fun store(@ApplicationContext c: Context, state: GatewayState, ledger: JobLedger, cs: ContactsSyncStore,
                                   outbox: dagger.Lazy<InboundOutbox>, inboundStatus: InboundStatusStore, mms: dagger.Lazy<MmsStore>,
                                   mmsSettings: dagger.Lazy<MmsSettings>, mmsFiles: dagger.Lazy<MmsFiles>, auth: dagger.Lazy<AuthInbox>): PairingStore {
        val wiper = PairingDataWiper(ledger, { cs.clear() }, forgetInbound(outbox, inboundStatus, mms, mmsSettings, mmsFiles), state, { auth.get().forget() })
        return EncryptedPairingStore(encryptedKv(c, "gw_pairing") {
            runCatching { state.noteStorageReset("pairing") }; runCatching { state.pairedDeviceId = null }
            appScope.launch { runCatching { wiper.forget() }; runCatching { WorkScheduler.cancelAll(c) } }
        })
    }
    @Provides @Singleton fun signer(): DeviceSigner = AndroidKeystoreSigner()
    @Provides @Singleton fun gateway(@ApplicationContext c: Context): FirebaseGateway = AndroidFirebaseGateway(c)
    @Provides @Singleton fun bootstrap(g: FirebaseGateway) = FirebaseBootstrap(g)
    @Provides @Singleton fun api(): PairingApi = OkHttpPairingApi()
    @Provides @Singleton fun sims(@ApplicationContext c: Context): SimReader =
        AndroidSimReader(c) { sub -> AndroidMmsManagerGateway(c, AndroidSmsManagerGateway(c)).carrierMaxBytes(sub) }
    @Provides @Singleton fun gatewayState(@ApplicationContext c: Context) = GatewayState(PrefsKv(c, "gw_state"))
    @Provides @Singleton fun ledger(@ApplicationContext c: Context) = JobLedger(PrefsKv(c, "gw_jobs"))
    /** Counters and settings live in the encrypted, self-healing store; the premium list and country codes are resources. */
    @Provides @Singleton fun limiter(@ApplicationContext c: Context, state: GatewayState) = SendLimiter(
        encryptedKv(c, "gw_limits") { runCatching { state.noteStorageReset("limits") } },
        SendLimiter.parsePrefixes(c.resources.openRawResource(R.raw.premium_prefixes).bufferedReader().use { it.readText() }),
        SendLimiter.parseCallingCodes(c.resources.openRawResource(R.raw.country_calling_codes).bufferedReader().use { it.readText() }),
    )
    @Provides @Singleton fun okHttpApi(store: PairingStore, signer: DeviceSigner, state: GatewayState, repo: dagger.Lazy<PairingRepository>,
                                       hb: dagger.Lazy<HeartbeatStore>): OkHttpGatewayApi =
        OkHttpGatewayApi(store, signer, state, deviceGone = com.a42r.smsgateway.net.DeviceGoneHandler { repo.get().removedByServer(it) },
            onServerClock = { hb.get().saveClockSkew(it) })
    @Provides @Singleton fun gatewayApi(api: OkHttpGatewayApi): GatewayApi = api
    @Provides @Singleton fun mmsApi(api: OkHttpGatewayApi): MmsApi = api
    @Provides @Singleton fun smsGateway(@ApplicationContext c: Context): SmsManagerGateway = AndroidSmsManagerGateway(c)
    @Provides @Singleton fun reporter(api: GatewayApi, ledger: JobLedger, state: GatewayState) = JobReporter(api, ledger, state)
    @Provides @Singleton fun runner(api: GatewayApi, sms: SmsManagerGateway, ledger: JobLedger, reporter: JobReporter, state: GatewayState, limiter: SendLimiter,
                                    mms: MmsSendRunner) =
        SendRunner(api, SmsSender(sms, ledger, limiter), ledger, reporter, state, mms = mms)
    @Provides @Singleton fun contactsReader(@ApplicationContext c: Context): ContactsReader = AndroidContactsReader(c)
    @Provides @Singleton fun contactsStore(@ApplicationContext c: Context) = ContactsSyncStore(PrefsKv(c, "gw_state"))
    @Provides @Singleton fun contactsCoordinator(@ApplicationContext c: Context, reader: ContactsReader, store: PairingStore, cs: ContactsSyncStore,
                                                 self: dagger.Lazy<ContactsCoordinator>) = ContactsCoordinator(
        canRead = { reader.canRead() }, isPaired = { runCatching { store.load() != null }.getOrDefault(false) },
        work = object : ContactsWork {
            override fun schedulePeriodic() = WorkScheduler.scheduleContactsPeriodic(c)
            override fun cancelPeriodic() = WorkScheduler.cancelContactsPeriodic(c)
            override fun enqueueNow() = WorkScheduler.enqueueContactsNow(c)
            override fun enqueueIfChanged() = WorkScheduler.enqueueContactsIfChanged(c)
            override fun cancelAll() = WorkScheduler.cancelContactsOneTime(c)
            override fun armTrigger() = WorkScheduler.armContactsTrigger(c, fromWorker = false)
            override fun rearmTrigger() = WorkScheduler.armContactsTrigger(c, fromWorker = true)
            override fun cancelTrigger() = WorkScheduler.cancelContactsTrigger(c)
            override fun enqueueTrailing(delayMs: Long) = WorkScheduler.enqueueContactsTrailing(c, delayMs)
        },
        watcher = AndroidContactsWatcher(c) { self.get().onContactsChanged() }, store = cs)
    @Provides @Singleton fun contactsUploader(api: GatewayApi, reader: ContactsReader, cs: ContactsSyncStore, coordinator: dagger.Lazy<ContactsCoordinator>) =
        ContactsUploader(api, reader, cs, onPermissionLost = { coordinator.get().onPermissionLost() })
    // ---- contact edits from the web (Task 59) ----
    @Provides @Singleton fun contactsBook(@ApplicationContext c: Context): com.a42r.smsgateway.contacts.ContactsBook = com.a42r.smsgateway.contacts.AndroidContactsBook(c)
    @Provides @Singleton fun contactsApplyStore(@ApplicationContext c: Context) = com.a42r.smsgateway.contacts.ContactsApplyStore(PrefsKv(c, "gw_state"))
    @Provides @Singleton fun contactsApplyRunner(api: GatewayApi, book: com.a42r.smsgateway.contacts.ContactsBook, store: com.a42r.smsgateway.contacts.ContactsApplyStore,
                                                 coordinator: dagger.Lazy<ContactsCoordinator>) =
        com.a42r.smsgateway.contacts.ContactsApplyRunner(api, book, store, afterApply = { coordinator.get().syncNow() })      // syncNow is a no-op without READ_CONTACTS
    @Provides @Singleton fun contactsApplyTrigger(@ApplicationContext c: Context, store: com.a42r.smsgateway.contacts.ContactsApplyStore, ps: PairingStore) =
        com.a42r.smsgateway.contacts.ContactsApplyTrigger(store, { runCatching { ps.load() != null }.getOrDefault(false) }, { WorkScheduler.enqueueContactsApply(c) })
    @Provides @Singleton fun doorbell(@ApplicationContext c: Context, store: PairingStore, state: GatewayState, repo: dagger.Lazy<PairingRepository>, contacts: dagger.Lazy<ContactsCoordinator>,
                 inbound: dagger.Lazy<InboundCoordinator>, applyTrigger: dagger.Lazy<com.a42r.smsgateway.contacts.ContactsApplyTrigger>, auth: AuthInbox,
                 notices: dagger.Lazy<com.a42r.smsgateway.notice.NoticeInbox>) =
        DoorbellProcessor(store, state, WorkDoorbellActions(
            send = { WorkScheduler.enqueueSend(c) },
            sync = { inbound.get().onDoorbellSync() },
            heartbeatNow = { WorkScheduler.enqueueHeartbeatNow(c) },
            // Local wipe only (milliseconds): the FCM token deletion and the work cancel run in the background (appScope).
            unpairNow = { id -> kotlinx.coroutines.runBlocking { repo.get().removedByServer(id) } },
            contactsNow = { contacts.get().onDoorbell() },
            contactsApplyNow = { applyTrigger.get().request() },
            // Phone sign-in: an encrypted-prefs write and a notify, nothing heavier on the FCM thread.
            authNow = { ring -> auth.onRing(ring) },
            authResolvedNow = { rid -> auth.onResolved(rid) },
            // Task 74b: a prefs write and a notify (the number-conflict notice)
            noticeNow = { n -> notices.get().onNotice(n) },
        ), auth = auth)

    // ---- account notices (Task 74b: someone tried to register this phone's number on another account) ----
    @Provides @Singleton fun noticeStore(@ApplicationContext c: Context) = com.a42r.smsgateway.notice.NoticeStore(PrefsKv(c, "gw_notice"))
    @Provides @Singleton fun noticeInbox(@ApplicationContext c: Context, store: com.a42r.smsgateway.notice.NoticeStore, pairing: dagger.Lazy<PairingStore>) =
        com.a42r.smsgateway.notice.NoticeInbox(store, com.a42r.smsgateway.notice.AndroidNoticeNotifier(c) { runCatching { pairing.get().load()?.serverUrl }.getOrNull() })

    // ---- phone sign-in approval (docs/superpowers/specs/2026-12-25-phone-auth-design.md §5) ----
    @Provides @Singleton fun screenLock(@ApplicationContext c: Context): com.a42r.smsgateway.auth.ScreenLock = com.a42r.smsgateway.auth.AndroidScreenLock(c)
    @Provides @Singleton fun phoneAuthSettings(@ApplicationContext c: Context) =
        PhoneAuthSettings(PrefsKv(c, "gw_signin")) { WorkScheduler.enqueueHeartbeatNow(c) }
    @Provides @Singleton fun authStore(@ApplicationContext c: Context, state: GatewayState) =
        AuthRequestStore(encryptedKv(c, "gw_auth") { runCatching { state.noteStorageReset("auth") } })
    @Provides @Singleton fun authNotifier(@ApplicationContext c: Context, store: dagger.Lazy<PairingStore>): AndroidAuthNotifier =
        AndroidAuthNotifier(c) { runCatching { store.get().load()?.serverUrl }.getOrNull() }
    @Provides @Singleton fun authInbox(authStore: AuthRequestStore, notifier: AndroidAuthNotifier, settings: PhoneAuthSettings, store: dagger.Lazy<PairingStore>) =
        AuthInbox(authStore, notifier, { settings.approveEnabled }, { runCatching { store.get().load()?.account?.accountId }.getOrNull() })
    @Provides @Singleton fun authSender(api: GatewayApi) = AuthDecisionSender(api)
    @Provides @Singleton fun authDeny(authStore: AuthRequestStore, inbox: AuthInbox, sender: AuthDecisionSender) = AuthNotificationDeny(authStore, inbox, sender)
    @Provides @Singleton fun pendingAuthSync(api: GatewayApi, authStore: AuthRequestStore, inbox: AuthInbox) =
        PendingAuthSync(api, authStore, inbox, { inbox.enabled() }, { inbox.pairedAccountId() })
    @Provides @Singleton fun deviceSources(@ApplicationContext c: Context): DeviceSources = AndroidDeviceSources(c)
    @Provides @Singleton fun heartbeatSettings(@ApplicationContext c: Context) =
        HeartbeatSettings(PrefsKv(c, "gw_heartbeat")) { WorkScheduler.schedulePeriodicHeartbeat(c, it) }
    @Provides @Singleton fun heartbeatStore(@ApplicationContext c: Context) = HeartbeatStore(PrefsKv(c, "gw_state"))
    @Provides @Singleton fun heartbeatCollector(@ApplicationContext c: Context, src: DeviceSources, sims: SimReader, settings: HeartbeatSettings, mms: MmsSettings,
                                                signin: PhoneAuthSettings) =
        HeartbeatCollector(src, sims, caps = {
            MmsCaps.compute(granted(c, Manifest.permission.READ_SMS), granted(c, Manifest.permission.SEND_SMS), mms.sendEnabled) +
                PhoneAuthCaps.compute(signin.approveEnabled)
        }) { settings.intervalS }
    private fun granted(c: Context, p: String) = androidx.core.content.ContextCompat.checkSelfPermission(c, p) == android.content.pm.PackageManager.PERMISSION_GRANTED
    @Provides @Singleton fun accountSync(api: GatewayApi, store: PairingStore) = com.a42r.smsgateway.pairing.AccountSync(api, store)
    @Provides @Singleton fun heartbeatRunner(collector: HeartbeatCollector, store: HeartbeatStore, api: GatewayApi, sync: FcmTokenSync, reporter: JobReporter,
                                             account: com.a42r.smsgateway.pairing.AccountSync, applyTrigger: dagger.Lazy<com.a42r.smsgateway.contacts.ContactsApplyTrigger>) =
        HeartbeatRunner({ sync.sync() }, { reporter.flush() }, api, collector, store, accountRefresh = { account.refreshIfStale() },
            onContactsChangesPending = { applyTrigger.get().request() })
    @Provides @Singleton fun tokenSync(boot: FirebaseBootstrap, store: PairingStore, api: GatewayApi, state: GatewayState) = FcmTokenSync(boot, store, api, state)

    // ---- inbound SMS (Task 17) ----
    @Provides @Singleton fun gatewayDb(@ApplicationContext c: Context): GatewayDb = Room.databaseBuilder(c, GatewayDb::class.java, GatewayDb.NAME).addCallback(GatewayDb.callback).addMigrations(GatewayDb.MIGRATION_1_2).build()
    @Provides @Singleton fun inboundStatus(@ApplicationContext c: Context) = InboundStatusStore(PrefsKv(c, "gw_state"))
    @Provides @Singleton fun outbox(db: GatewayDb, st: InboundStatusStore) = InboundOutbox(db.outbox(), { block -> db.runInTransaction(block) }, st, checkpoint = { GatewayDb.checkpoint(db) })
    private fun inboundTrigger(c: Context, st: InboundStatusStore) = com.a42r.smsgateway.sms.InboundUploadTrigger(st, { WorkScheduler.enqueueInboundUpload(c) })
    @Provides @Singleton fun inboundIntake(@ApplicationContext c: Context, store: PairingStore, outbox: InboundOutbox, state: GatewayState, st: InboundStatusStore) =
        InboundIntake({ PairedDeviceId.resolve(store, state) }, outbox, inboundTrigger(c, st)::request, state)
    @Provides @Singleton fun inboundUploader(api: GatewayApi, outbox: InboundOutbox, st: InboundStatusStore, store: PairingStore) =
        InboundUploader(api, outbox, st, { store.load()?.deviceId })
    @Provides @Singleton fun smsSource(@ApplicationContext c: Context): SmsSource = AndroidSmsSource(c)
    @Provides @Singleton fun historySync(api: GatewayApi, source: SmsSource, outbox: InboundOutbox, st: InboundStatusStore, store: PairingStore) =
        HistorySync(api, source, outbox, st, { store.load()?.deviceId })
    @Provides @Singleton fun inboundCoordinator(@ApplicationContext c: Context, store: PairingStore, source: SmsSource, st: InboundStatusStore,
                                                mms: dagger.Lazy<MmsCoordinator>) =
        InboundCoordinator(object : InboundWork {
            override fun enqueueUpload() = inboundTrigger(c, st).request()
            override fun enqueueHistory(request: HistoryRequest, replace: Boolean) = WorkScheduler.enqueueHistorySync(c, request, replace)
            override fun cancelHistory() = WorkScheduler.cancelHistorySync(c)
        }, { store.load() != null }, { source.canRead() }, st,
            // MMS ride the same triggers: the `sync` doorbell, "Upload existing messages" and its cancel.
            onSync = { mms.get().onDoorbellSync() }, onUploadExisting = { mms.get().uploadExisting(it) }, onCancelHistory = { mms.get().cancelHistory() })

    // ---- MMS (docs/superpowers/specs/2026-12-25-mms-design.md) ----
    @Provides @Singleton fun mmsSettings(@ApplicationContext c: Context) = MmsSettings(PrefsKv(c, "gw_mms")) { WorkScheduler.enqueueHeartbeatNow(c) }
    @Provides @Singleton fun mmsSource(@ApplicationContext c: Context): MmsSource = AndroidMmsSource(c)
    @Provides @Singleton fun mmsStore(db: GatewayDb, st: InboundStatusStore) = MmsStore(db.mms(), db.outbox(), { block -> db.runInTransaction(block) }, st, checkpoint = { GatewayDb.checkpoint(db) })
    @Provides @Singleton fun mmsCursors(@ApplicationContext c: Context) = MmsCursorStore(PrefsKv(c, "gw_state"))
    @Provides @Singleton fun mmsScanner(source: MmsSource, store: MmsStore, cursors: MmsCursorStore, pairing: PairingStore, sims: SimReader, api: GatewayApi) =
        MmsScanner(source, store, cursors, { pairing.load()?.deviceId }, { sims.read().map { it.number }.filter { it.isNotBlank() } }, api)
    @Provides @Singleton fun mmsUploader(api: MmsApi, store: MmsStore, source: MmsSource, settings: MmsSettings, st: InboundStatusStore, pairing: PairingStore) =
        MmsUploader(api, store, source, AndroidThumbnails(), settings, st, { pairing.load()?.deviceId })
    @Provides @Singleton fun mmsFiles(@ApplicationContext c: Context) = MmsFiles(java.io.File(c.filesDir, "mms-out"))
    @Provides @Singleton fun mmsBus() = MmsResultBus()
    @Provides @Singleton fun mmsResultHandler(@ApplicationContext c: Context, ledger: JobLedger, files: MmsFiles, bus: MmsResultBus) =
        MmsResultHandler(ledger, files, bus) { pdu -> AndroidMmsManagerGateway(c, AndroidSmsManagerGateway(c)).revoke(pdu) }
    @Provides @Singleton fun mmsGateway(@ApplicationContext c: Context): MmsManagerGateway = AndroidMmsManagerGateway(c, AndroidSmsManagerGateway(c))
    @Provides @Singleton fun mmsSendRunner(api: MmsApi, gw: MmsManagerGateway, ledger: JobLedger, limiter: SendLimiter, settings: MmsSettings, files: MmsFiles,
                                           bus: MmsResultBus, state: GatewayState) = MmsSendRunner(api, gw, ledger, limiter, settings, files, bus, state)
    @Provides @Singleton fun mmsCoordinator(@ApplicationContext c: Context, store: PairingStore, source: MmsSource, self: dagger.Lazy<MmsCoordinator>) = MmsCoordinator(
        object : MmsWork {
            override fun scanLadder(delaysS: List<Long>) = WorkScheduler.enqueueMmsScanLadder(c, delaysS)
            override fun scanSoon(delayS: Long) = WorkScheduler.enqueueMmsScanDebounced(c, delayS)
            override fun scanNow() = WorkScheduler.enqueueMmsScan(c)
            override fun enqueueHistory(request: HistoryRequest, replace: Boolean) = WorkScheduler.enqueueMmsHistory(c, request, replace)
            override fun cancelHistory() = WorkScheduler.cancelMmsHistory(c)
            override fun enqueueUpload() = WorkScheduler.enqueueMmsUpload(c)
        },
        AndroidMmsWatcher(c) { self.get().onObserved() }, { store.load() != null }, { source.canRead() })

    @Provides @Singleton
    fun repository(@ApplicationContext c: Context, api: PairingApi, signer: DeviceSigner, boot: FirebaseBootstrap, store: PairingStore, sims: SimReader, ledger: JobLedger, state: GatewayState, cs: ContactsSyncStore,
                   outbox: dagger.Lazy<InboundOutbox>, inboundStatus: InboundStatusStore, mms: dagger.Lazy<MmsStore>,
                   mmsSettings: dagger.Lazy<MmsSettings>, mmsFiles: dagger.Lazy<MmsFiles>, auth: dagger.Lazy<AuthInbox>,
                   notices: dagger.Lazy<com.a42r.smsgateway.notice.NoticeInbox>) =
        PairingRepository(api, signer, boot, store, sims,
            deviceName = "${Build.MANUFACTURER.replaceFirstChar { it.uppercase() }} ${Build.MODEL}", model = Build.MODEL,
            defaultFcm = FcmOptions.fromJson(BuildConfig.DEFAULT_FCM_JSON),
            playServices = { GoogleApiAvailability.getInstance().isGooglePlayServicesAvailable(c) == ConnectionResult.SUCCESS },
            ledger = ledger, cancelWork = { WorkScheduler.cancelAll(c) },
            hardwareId = com.a42r.smsgateway.pairing.AndroidHardwareIdSource(c), state = state, forgetContacts = { cs.clear() },
            forgetInbound = forgetInbound(outbox, inboundStatus, mms, mmsSettings, mmsFiles), forgetAuth = { auth.get().forget(); notices.get().forget() }, appScope = appScope)

    @Provides @Singleton fun session(repo: PairingRepository, api: PairingApi) = PairingSession(repo, api)
}
