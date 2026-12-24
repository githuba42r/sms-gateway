package com.a42r.smsgateway.di

import android.content.Context
import android.os.Build
import com.a42r.smsgateway.data.DoorbellInbox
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
    @Provides @Singleton fun inbox(@ApplicationContext c: Context) = DoorbellInbox(c)

    @Provides @Singleton
    fun repository(api: PairingApi, signer: DeviceSigner, boot: FirebaseBootstrap, store: PairingStore, sims: SimReader) =
        PairingRepository(api, signer, boot, store, sims,
            deviceName = "${Build.MANUFACTURER.replaceFirstChar { it.uppercase() }} ${Build.MODEL}", model = Build.MODEL)
}
