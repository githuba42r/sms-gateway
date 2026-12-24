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
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.android.qualifiers.ApplicationContext
import dagger.hilt.components.SingletonComponent
import javax.inject.Singleton

@Module
@InstallIn(SingletonComponent::class)
object AppModule {
    // Lazy and self-healing: creating the encrypted store cannot throw; a broken keystore resets it (unpaired) on first use.
    @Provides @Singleton fun store(@ApplicationContext c: Context): PairingStore =
        EncryptedPairingStore(encryptedKv(c, "gw_pairing") { it.put("last_error", EncryptedPairingStore.RESET_MESSAGE) })
    @Provides @Singleton fun signer(): DeviceSigner = AndroidKeystoreSigner()
    @Provides @Singleton fun gateway(@ApplicationContext c: Context): FirebaseGateway = AndroidFirebaseGateway(c)
    @Provides @Singleton fun bootstrap(g: FirebaseGateway) = FirebaseBootstrap(g)
    @Provides @Singleton fun api(): PairingApi = OkHttpPairingApi()
    @Provides @Singleton fun sims(@ApplicationContext c: Context): SimReader = AndroidSimReader(c)
    @Provides @Singleton fun gatewayState(@ApplicationContext c: Context) = GatewayState(PrefsKv(c, "gw_state"))
    @Provides @Singleton fun ledger(@ApplicationContext c: Context) = JobLedger(PrefsKv(c, "gw_jobs"))
    /** Counters and settings live in the encrypted, self-healing store; the premium list and country codes are resources. */
    @Provides @Singleton fun limiter(@ApplicationContext c: Context) = SendLimiter(
        encryptedKv(c, "gw_limits"),
        SendLimiter.parsePrefixes(c.resources.openRawResource(R.raw.premium_prefixes).bufferedReader().use { it.readText() }),
        SendLimiter.parseCallingCodes(c.resources.openRawResource(R.raw.country_calling_codes).bufferedReader().use { it.readText() }),
    )
    @Provides @Singleton fun gatewayApi(store: PairingStore, signer: DeviceSigner, state: GatewayState): GatewayApi =
        OkHttpGatewayApi(store, signer, state)
    @Provides @Singleton fun smsGateway(@ApplicationContext c: Context): SmsManagerGateway = AndroidSmsManagerGateway(c)
    @Provides @Singleton fun reporter(api: GatewayApi, ledger: JobLedger, state: GatewayState) = JobReporter(api, ledger, state)
    @Provides @Singleton fun runner(api: GatewayApi, sms: SmsManagerGateway, ledger: JobLedger, reporter: JobReporter, state: GatewayState, limiter: SendLimiter) =
        SendRunner(api, SmsSender(sms, ledger, limiter), ledger, reporter, state)
    @Provides @Singleton fun doorbell(@ApplicationContext c: Context, store: PairingStore, state: GatewayState) =
        DoorbellProcessor(store, state, WorkDoorbellActions(c, state))
    @Provides @Singleton fun tokenSync(boot: FirebaseBootstrap, store: PairingStore, api: GatewayApi, state: GatewayState) = FcmTokenSync(boot, store, api, state)

    @Provides @Singleton
    fun repository(@ApplicationContext c: Context, api: PairingApi, signer: DeviceSigner, boot: FirebaseBootstrap, store: PairingStore, sims: SimReader) =
        PairingRepository(api, signer, boot, store, sims,
            deviceName = "${Build.MANUFACTURER.replaceFirstChar { it.uppercase() }} ${Build.MODEL}", model = Build.MODEL,
            defaultFcm = FcmOptions.fromJson(BuildConfig.DEFAULT_FCM_JSON),
            playServices = { GoogleApiAvailability.getInstance().isGooglePlayServicesAvailable(c) == ConnectionResult.SUCCESS })

    @Provides @Singleton fun session(repo: PairingRepository, api: PairingApi) = PairingSession(repo, api)
}
