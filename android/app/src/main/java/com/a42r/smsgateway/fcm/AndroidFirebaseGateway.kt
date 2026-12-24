package com.a42r.smsgateway.fcm

import android.content.Context
import android.util.Log
import com.google.android.gms.tasks.Task
import com.google.firebase.FirebaseApp
import com.google.firebase.FirebaseOptions
import com.google.firebase.messaging.FirebaseMessaging
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import kotlinx.coroutines.suspendCancellableCoroutine

/** Runtime (no google-services.json) initialisation of the named FirebaseApp. */
class AndroidFirebaseGateway(private val context: Context) : FirebaseGateway {

    private fun app(): FirebaseApp? =
        FirebaseApp.getApps(context).firstOrNull { it.name == FirebaseBootstrap.APP_NAME }

    /** The named app's FirebaseMessaging (FirebaseMessaging.getInstance() would need the default app). */
    private fun messaging(): FirebaseMessaging =
        (app() ?: error("FirebaseApp ${FirebaseBootstrap.APP_NAME} not initialised")).get(FirebaseMessaging::class.java)

    override fun currentOptions(): FcmOptions? = app()?.options?.let {
        FcmOptions(it.projectId.orEmpty(), it.applicationId, it.apiKey.orEmpty(), it.gcmSenderId.orEmpty())
    }

    override fun initialize(options: FcmOptions) {
        val o = FirebaseOptions.Builder()
            .setProjectId(options.projectId)
            .setApplicationId(options.applicationId)
            .setApiKey(options.apiKey)
            .setGcmSenderId(options.gcmSenderId)
            .build()
        FirebaseApp.initializeApp(context, o, FirebaseBootstrap.APP_NAME)
        Log.i(TAG, "FirebaseApp '${FirebaseBootstrap.APP_NAME}' initialised at runtime (project ${options.projectId.take(4)}…)")
    }

    override suspend fun fetchToken(): String = messaging().token.await()

    override suspend fun deleteToken() { messaging().deleteToken().await() }

    override fun deleteApp() { app()?.delete() }

    private suspend fun <T> Task<T>.await(): T = suspendCancellableCoroutine { c ->
        addOnCompleteListener { t ->
            if (t.isSuccessful) c.resume(t.result) else c.resumeWithException(t.exception ?: RuntimeException("task failed"))
        }
    }

    private companion object { const val TAG = "GwFcm" }
}
