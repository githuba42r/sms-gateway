package com.a42r.smsgateway.di

import android.content.Context
import android.os.Build
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.JobLedger
import com.a42r.smsgateway.data.PrefsKv
import com.a42r.smsgateway.doorbell.DoorbellProcessor
import com.a42r.smsgateway.doorbell.WorkDoorbellActions
import com.a42r.smsgateway.fcm.TokenRefreshHandler
import com.a42r.smsgateway.fcm.UnsupportedTokenUploader
import com.a42r.smsgateway.net.GatewayApi
import com.a42r.smsgateway.net.OkHttpGatewayApi
import com.a42r.smsgateway.sms.AndroidSmsManagerGateway
import com.a42r.smsgateway.sms.JobReporter
import com.a42r.smsgateway.sms.SendRunner
import com.a42r.smsgateway.sms.SmsManagerGateway
import com.a42r.smsgateway.sms.SmsSender
import com.a42r.smsgateway.data.EncryptedPairingStore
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
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.android.qualifiers.ApplicationContext
import dagger.hilt.components.SingletonComponent
import javax.inject.Singleton

@Module
@InstallIn(SingletonComponent::class)
object AppModule {
    @Provides @Singleton fun store(@ApplicationContext c: Context): PairingStore = EncryptedPairingStore(c)
    @Provides @Singleton fun signer(): DeviceSigner = AndroidKeystoreSigner()
    @Provides @Singleton fun gateway(@ApplicationContext c: Context): FirebaseGateway = AndroidFirebaseGateway(c)
    @Provides @Singleton fun bootstrap(g: FirebaseGateway) = FirebaseBootstrap(g)
    @Provides @Singleton fun api(): PairingApi = OkHttpPairingApi()
    @Provides @Singleton fun sims(@ApplicationContext c: Context): SimReader = AndroidSimReader(c)
    @Provides @Singleton fun gatewayState(@ApplicationContext c: Context) = GatewayState(PrefsKv(c, "gw_state"))
    @Provides @Singleton fun ledger(@ApplicationContext c: Context) = JobLedger(PrefsKv(c, "gw_jobs"))
    @Provides @Singleton fun gatewayApi(store: PairingStore, signer: DeviceSigner, state: GatewayState): GatewayApi =
        OkHttpGatewayApi(store, signer, state)
    @Provides @Singleton fun smsGateway(@ApplicationContext c: Context): SmsManagerGateway = AndroidSmsManagerGateway(c)
    @Provides @Singleton fun reporter(api: GatewayApi, ledger: JobLedger, state: GatewayState) = JobReporter(api, ledger, state)
    @Provides @Singleton fun runner(api: GatewayApi, sms: SmsManagerGateway, ledger: JobLedger, reporter: JobReporter, state: GatewayState) =
        SendRunner(api, SmsSender(sms, ledger), ledger, reporter, state)
    @Provides @Singleton fun doorbell(@ApplicationContext c: Context, store: PairingStore, state: GatewayState) =
        DoorbellProcessor(store, state, WorkDoorbellActions(c, state))
    @Provides @Singleton fun tokens(state: GatewayState) = TokenRefreshHandler(state, UnsupportedTokenUploader())

    @Provides @Singleton
    fun repository(api: PairingApi, signer: DeviceSigner, boot: FirebaseBootstrap, store: PairingStore, sims: SimReader) =
        PairingRepository(api, signer, boot, store, sims,
            deviceName = "${Build.MANUFACTURER.replaceFirstChar { it.uppercase() }} ${Build.MODEL}", model = Build.MODEL)
}
